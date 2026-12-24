"""Клиент Telegram Bot API для массовой отправки: соединения не закрываем, а берём снова.

sender.BotClient открывает новое соединение на каждое письмо. При 14 письмах в секунду часть соединений с Telegram
терялась по дороге, и отправка вставала (24.12.2026). Здесь соединение остаётся открытым и служит следующим письмам,
а не открылось за CONNECT_TIMEOUT — пробуем ещё раз: письмо на этом шаге точно не ушло.

Ошибки — те же sender.TelegramError: 0 — письмо не ушло, TIMEOUT — запрос отправлен, но ответа нет (могло дойти).
Токен — только в адресе запроса: в текст ошибок и журнал он не попадает.
"""
import http.client
import json
import select
import ssl
import threading
import time

from .sender import TIMEOUT, TelegramError

HOST = "api.telegram.org"
CONNECT_TIMEOUT = 4
CONNECT_TRIES = 3
IDLE_MAX = 15                      # дольше соединение без дела не берём: Telegram мог его закрыть


class KeepClient:
    def __init__(self, token, timeout=20, connect=None):
        """connect(timeout) — новое http.client-соединение (для проверок); обычно — HTTPS к Telegram."""
        self._path, self.timeout = "/bot" + token + "/", timeout
        context = ssl.create_default_context()
        self._connect = connect or (lambda wait: http.client.HTTPSConnection(HOST, timeout=wait, context=context))
        self._idle, self._lock = [], threading.Lock()     # свободные соединения: [(соединение, когда освободилось)]

    def _take(self):
        """Свободное соединение — самое свежее; застоявшиеся и закрытые Telegram выбрасываем. None — нет такого."""
        while True:
            with self._lock:
                if not self._idle:
                    return None
                conn, since = self._idle.pop()
            fresh = time.monotonic() - since < IDLE_MAX
            # Есть что читать до нашего запроса — значит, та сторона закрыла соединение.
            if fresh and conn.sock is not None and not select.select([conn.sock], [], [], 0)[0]:
                return conn
            conn.close()

    def _open(self):
        for _ in range(CONNECT_TRIES):
            conn = self._connect(CONNECT_TIMEOUT)
            try:
                conn.connect()
            except OSError:
                conn.close()
                continue
            conn.sock.settimeout(self.timeout)
            return conn
        raise TelegramError(0, "нет связи с Telegram")

    def call(self, method, payload=None):
        body = json.dumps(payload or {}).encode("utf-8")
        conn = self._take() or self._open()
        try:
            conn.request("POST", self._path + method, body=body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read()
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            raise TelegramError(TIMEOUT, "Telegram не ответил вовремя" if isinstance(exc, TimeoutError)
                                else "ответ Telegram оборвался") from None
        if resp.will_close:
            conn.close()
        else:
            with self._lock:
                self._idle.append((conn, time.monotonic()))
        return _result(resp.status, raw)


def _result(status, raw):
    """Ответ Bot API: result — или TelegramError с кодом, пояснением и сроком ожидания."""
    try:
        answer = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        answer = {}
    if status == 200 and isinstance(answer, dict) and answer.get("ok"):
        return answer.get("result")
    answer = answer if isinstance(answer, dict) else {}
    if status == 200:                  # принял, но ответ непонятен: могло дойти
        raise TelegramError(int(answer.get("error_code") or TIMEOUT), str(answer.get("description") or "ответ Telegram непонятен")[:200])
    raise TelegramError(status, str(answer.get("description") or "ошибка Telegram")[:200],
                        (answer.get("parameters") or {}).get("retry_after"))
