"""Отправка сообщений возврата от имени бота звёзд (Telegram Bot API: только sendRichMessage и getChat).

Работает, только если на сервере задан токен бота (STARS_BOT_TOKEN, `install.sh bot-token`) и рассылка
включена во вкладке «Возвраты» (meta wb_send='on'). Токен — только в адресе запроса к api.telegram.org;
в журнал, ответы страницы и ошибки он не попадает, перенаправления не выполняем.

Пишем сегодняшним выбранным вне контроля, с SEND_FROM до SEND_UNTIL по часам бота, пачками по BATCH
с паузой PAUSE (лимиты Telegram), и не больше дневного лимита (wb_cap) — даже если включили после выбора.
Отметка «отправлено» сохраняется сразу после каждого сообщения: перезапуск посреди пачки не даст повтора.
Сообщение — Rich Message Telegram: заголовок-приветствие по имени из профиля, ниже текст с жирным
и анимированными эмодзи бота (у Premium — значок срока человека: 3, 6 или 12 месяцев), а внутри сообщения —
кнопка из меню бота (Premium, «Купить звёзды», главное меню): нажатие обрабатывает сам бот и сразу открывает
раздел (заменяет наше сообщение своим меню или присылает его следом).
Сначала пишем тем, чьё имя уже известно; остальным — после NAME_WAIT (имена подтягиваются после выбора).
Заблокировал бота (403) или Telegram прямо пишет, что чата нет, — отметка ok=0: больше не пишем.
Другой отказ (400) — значит, что-то не так с самим сообщением: человека не трогаем, рассылку ставим на паузу.
429 — ждём, сколько скажет Telegram. Токен не принят (401) — останавливаемся на час.
"""
import calendar
import json
import logging
import sqlite3
import threading
import time
import urllib.error
import urllib.request

from . import campaign
from .winback import sending

log = logging.getLogger("sender")

API = "https://api.telegram.org"
SEND_FROM, SEND_UNTIL = 17, 21     # часы бота (Москва): выбор в 17:00, пишем вечером, до девяти
BATCH = 20
PAUSE = 1.5                        # секунд между пачками: ~13 сообщений в секунду — ниже лимита Telegram
IDLE = 20
RETRY_AUTH = 3600
MAX_TRIES = 3
WAIT_MAX = 120                     # дольше по просьбе Telegram (429) за раз не ждём
RETRY_BAD = 600                    # Telegram отклонил само сообщение — пауза, чтобы не слать вслепую
SEND = "sendRichMessage"
# Проба: имя — настоящее, из профиля получателя; Premium — на 12 месяцев; подарок — медведь (№1 каталога бота).
TEST_EXAMPLE = {"звёзды": "500\u00a0звёзд", "дата": "20 декабря", "месяцев": 12, "подарок": 1}   # подарок — медведь
GONE = ("chat not found", "user is deactivated", "peer_id_invalid", "user not found", "bot was blocked")


def blocked(exc):
    """Писать этому человеку больше нельзя (а не «что-то не так с сообщением»): текст отметки или None."""
    if exc.code == 403:
        return "заблокировал бота"
    if exc.code == 400 and any(word in exc.text.lower() for word in GONE):
        return "нет такого чата"
    return None


def _ts(now):
    """Время бота строкой → секунды (считаем как UTC: обратно — через gmtime, сдвиг не важен)."""
    return calendar.timegm(time.strptime(now[:19], "%Y-%m-%d %H:%M:%S"))


class TelegramError(Exception):
    def __init__(self, code, text, retry_after=None):
        super().__init__(text)
        self.code, self.text, self.retry_after = code, text, retry_after


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class BotClient:
    """Минимальный клиент Bot API. Текст ошибок — из ответа Telegram, без адреса запроса (в нём токен)."""

    def __init__(self, token, timeout=20):
        self._token = token
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def call(self, method, payload=None):
        req = urllib.request.Request(API + "/bot" + self._token + "/" + method, method="POST",
                                     data=json.dumps(payload or {}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8") or "{}")
            except (ValueError, OSError):
                body = {}
            raise TelegramError(exc.code, str(body.get("description") or "ошибка Telegram")[:200],
                                (body.get("parameters") or {}).get("retry_after")) from None
        except (urllib.error.URLError, OSError, ValueError):
            raise TelegramError(0, "нет связи с Telegram") from None
        if not body.get("ok"):
            raise TelegramError(int(body.get("error_code") or 0), str(body.get("description") or "")[:200])
        return body.get("result")


NAME_WAIT = 600                    # секунд после выбора ждём имя из профиля, потом пишем без обращения


def message(variant, params):
    """Сообщение для sendRichMessage: текст с подстановками и кнопкой раздела внутри.
    None — этому человеку не хватает данных для текста."""
    text = campaign.fill(variant["text"], params)
    if text is None:
        return None
    params = params or {}
    return {"rich_message": campaign.rich_message(text, variant["grp"], variant["button"], params.get("месяцев"),
                                                  variant.get("product"), params.get("подарок"))}


def emoji_note(wanted, sent):
    """Пояснение к пробе: оставил ли Telegram анимированные эмодзи (ответ sendRichMessage — само сообщение)."""
    if not wanted:
        return None
    if not isinstance(sent, dict) or "rich_message" not in sent:
        return "Отправил пример вам в Telegram"
    kept = len(campaign.emoji_ids(sent["rich_message"]))
    log.info("проба рассылки: анимированных эмодзи ушло %d, Telegram оставил %d", wanted, kept)
    if kept >= wanted:
        return "Отправил пример: анимированных эмодзи %d, Telegram их оставил" % wanted
    return ("Отправил пример, но Telegram заменил анимированные эмодзи обычными (оставил %d из %d) — так бывает, "
            "если у владельца бота нет Telegram Premium" % (kept, wanted))


class Sender:
    def __init__(self, db_path, client, now):
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.client = client
        self.now = now                         # часы бота: store.now
        self.stop_event = threading.Event()
        self.version = 0
        self.status = {"state": "wait", "error": None, "bot": None}
        self._lock = threading.Lock()
        self._paused_until = 0.0

    def start(self):
        threading.Thread(target=self._run, name="sender", daemon=True).start()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                sent = self.tick()
            except Exception:  # фоновый поток не должен умирать
                log.exception("сбой рассылки")
                sent = 0
            self.stop_event.wait(PAUSE if sent else IDLE)

    def _auth_failed(self):
        self._paused_until = time.time() + RETRY_AUTH
        self.status = dict(self.status, state="error", error="токен бота не принят — пауза на час")
        log.error("рассылка: токен бота не принят, пауза на час")

    def tick(self, now=None):
        """Одна пачка. Возвращает, сколько сообщений отправлено."""
        now = now or self.now()
        if time.time() < self._paused_until:
            return 0
        with self._lock:
            on = self.db.execute("SELECT value FROM meta WHERE key='wb_send'").fetchone() == ("on",)
            if not on:
                self.status = dict(self.status, state="off", error=None)
                return 0
            if not SEND_FROM <= int(now[11:13]) < SEND_UNTIL:
                self.status = dict(self.status, state="hours", error=None)
                return 0
            day = now[:10]
            _, cap = sending(self.db)
            done = self.db.execute("SELECT COUNT(*) FROM winback WHERE day=? AND control=0 AND sent IS NOT NULL",
                                   (day,)).fetchone()[0]
            if done >= cap:                       # лимит дня — даже если включили после выбора или снизили лимит
                self.status = dict(self.status, state="cap", error=None)
                return 0
            # Сначала те, чьё имя уже знаем; без имени — когда после выбора прошло NAME_WAIT (имя не пришло).
            waited = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(_ts(now) - NAME_WAIT))
            rows = self.db.execute(
                "SELECT w.user_id, w.reason, w.variant, w.params, p.name FROM winback w "
                "LEFT JOIN people p ON p.user_id=w.user_id WHERE w.day=? AND w.control=0 AND w.variant IS NOT NULL "
                "AND w.sent IS NULL AND COALESCE(w.tries,0)<? AND (p.name IS NOT NULL AND p.name<>'' OR w.at<=?) "
                "ORDER BY (p.name IS NULL OR p.name=''), w.user_id LIMIT ?",
                (day, MAX_TRIES, waited, min(BATCH, cap - done))).fetchall()
            if not rows:
                self.status = dict(self.status, state="idle", error=None)
                return 0
            active = campaign.variants(self.db)
            by_id = {v["id"]: v for v in active}
            learned = campaign.weights(self.db) or {}
            sent = self._send_rows(rows, day, now, by_id, active, learned)
            if sent:
                self.version += 1
            return sent

    def _send_rows(self, rows, day, now, by_id, active, learned):
        sent = 0
        for uid, reason, vid, params_json, name in rows:
            params = json.loads(params_json) if params_json else {}
            if campaign.clean_name(name):
                params = dict(params, имя=campaign.clean_name(name))
            variant = by_id.get(vid)
            if variant is None:       # вариант выключили после выбора — берём действующий по тем же долям
                vid = campaign.variant_for(uid, day, reason, params, active, learned.get("variants"))
                variant = by_id.get(vid)
                if variant is not None:
                    self.db.execute("UPDATE winback SET variant=? WHERE day=? AND user_id=?", (vid, day, uid))
            self.db.commit()
            msg = message(variant, params) if variant else None
            if msg is None:
                self._fail(day, uid, "нет подходящего текста", MAX_TRIES)
                continue
            try:
                self.client.call(SEND, dict(msg, chat_id=uid))
            except TelegramError as exc:
                if exc.code == 401:
                    self._auth_failed()
                    break
                if exc.code == 429:
                    self.stop_event.wait(min(WAIT_MAX, int(exc.retry_after or 5)))
                    break
                gone = blocked(exc)
                if gone:
                    self._mark(day, uid, now, 0, gone)
                    sent += 1
                    continue
                if exc.code == 0:
                    self._fail(day, uid, exc.text, 1)
                    self.status = dict(self.status, state="error", error=exc.text)
                    break             # нет связи — попробуем следующей пачкой
                # Отказ из-за самого сообщения: человеку не пишем снова этим днём, рассылку — на паузу.
                self._fail(day, uid, exc.text, MAX_TRIES)
                self._paused_until = time.time() + RETRY_BAD
                self.status = dict(self.status, state="error", error="Telegram отклонил сообщение: " + exc.text)
                log.warning("рассылка: Telegram отклонил сообщение (%s), пауза %d мин", exc.code, RETRY_BAD // 60)
                break
            self._mark(day, uid, now, 1, None)
            sent += 1
        if sent:
            self.status = dict(self.status, state="sending", error=None)
        return sent

    def _mark(self, day, uid, now, ok, error):
        """Отметка «отправлено» — сразу на диск: перезапуск посреди пачки не пошлёт этому человеку второй раз."""
        self.db.execute("UPDATE winback SET sent=?, ok=?, error=? WHERE day=? AND user_id=?", (now, ok, error, day, uid))
        self.db.commit()

    def _fail(self, day, uid, text, tries):
        self.db.execute("UPDATE winback SET tries=COALESCE(tries,0)+?, error=? WHERE day=? AND user_id=?",
                        (tries, text[:200], day, uid))
        self.db.commit()

    def test(self, chat_id, variant_id):
        """Пример варианта одному человеку (себе) прямо сейчас. Возвращает (текст ошибки или None, пояснение
        или None): сколько анимированных эмодзи ушло и сколько из них Telegram оставил в сообщении."""
        with self._lock:
            return self._test(chat_id, variant_id)

    def _test(self, chat_id, variant_id):
        row = self.db.execute("SELECT id, grp, text, button, product FROM wb_variants WHERE id=?",
                              (int(variant_id),)).fetchone()
        if not row:
            return "нет такого варианта", None
        variant = dict(zip(("id", "grp", "text", "button", "product"), row))
        try:
            name = self._name(int(chat_id))
            msg = message(variant, dict(TEST_EXAMPLE, имя=name) if name else TEST_EXAMPLE)
            sent = self.client.call(SEND, dict(msg, chat_id=int(chat_id)))
        except TelegramError as exc:
            if exc.code == 401:
                self._auth_failed()
                return "токен бота не принят", None
            if blocked(exc):
                return "бот не может вам написать: сначала откройте бота и нажмите «Старт»", None
            return exc.text, None
        return None, emoji_note(len(campaign.emoji_ids(msg)), sent)

    def _name(self, chat_id):
        """Имя для пробы — из профиля Telegram получателя (getChat); не вышло — из базы покупателей, как в рассылке."""
        try:
            name = campaign.clean_name((self.client.call("getChat", {"chat_id": chat_id}) or {}).get("first_name"))
        except TelegramError as exc:
            if exc.code == 401:
                raise
            name = None
        if name:
            return name
        row = self.db.execute("SELECT name FROM people WHERE user_id=?", (chat_id,)).fetchone()
        return campaign.clean_name(row[0]) if row else None
