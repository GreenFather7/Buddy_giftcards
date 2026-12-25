"""Клиент API статистики (только чтение).

Ключ передаётся только в заголовке Authorization. Клиент сам держит паузу
между запросами и останавливается при неверном ключе: API блокирует адрес
на час после 10 неверных ключей за 10 минут.

Тем же ключом читаются разделы других ботов (/gram, /steam). Отказ раздела
общую паузу не включает: раздел могут выключить при исправном ключе.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__("%s: %s" % (status, message))
        self.status = status


class AuthError(ApiError):
    """Ключ не принят. Повторять запросы нельзя, пока ключ не исправят."""


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправление — только на тот же адрес API и по https: иначе ключ из заголовка ушёл бы чужому."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if new.scheme != old.scheme or new.netloc != old.netloc:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameHostRedirect)


class ApiClient:
    MIN_INTERVAL = 0.6  # секунд между запросами: не больше ~100 в минуту при лимите 120
    BUSY_WAIT = 20      # пауза после ответа «слишком много запросов»…
    BUSY_TRIES = 6      # …и сколько таких пауз подряд терпим, прежде чем сдаться до следующего прохода

    def __init__(self, base_url, api_key, timeout=40):
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self._lock = threading.Lock()
        self._last = 0.0
        self.auth_blocked_until = 0.0

    def get(self, path, params=None, guard=True):
        """guard=False — запрос в раздел другого бота: его отказ не останавливает остальные запросы."""
        if time.time() < self.auth_blocked_until:
            raise AuthError(401, "ключ API не принят, запросы приостановлены")
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": "Bearer " + self.api_key,
                "Accept": "application/json",
                "User-Agent": "buddy-dashboard/1.0",
            },
        )
        with self._lock:
            wait = self.MIN_INTERVAL - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                with _OPENER.open(req, timeout=self.timeout) as resp:
                    body = resp.read()
            except urllib.error.HTTPError as exc:
                detail = exc.read()[:300].decode("utf-8", "replace")
                if exc.code in (401, 403):
                    if guard:
                        # Не долбим API неверным ключом: пауза 20 минут.
                        self.auth_blocked_until = time.time() + 20 * 60
                    raise AuthError(exc.code, detail or "ключ API не принят")
                raise ApiError(exc.code, detail)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise ApiError(0, "нет связи с API: %s" % exc)
            finally:
                self._last = time.time()
        try:
            return json.loads(body)
        except ValueError:
            raise ApiError(0, "API вернул не JSON")

    def rows(self, table, after=None, limit=20000, section="", patient=True):
        """Одна страница таблицы: (колонки, строки, next_after). section — раздел другого бота: /gram, /steam.

        Долгий запрос API обрывает ответом 503 — тогда уменьшаем страницу.
        patient=False — на «слишком много запросов» не ждём, а сразу отдаём ошибку.
        """
        busy = 0
        while True:
            try:
                data = self.get(section + "/data/" + table, {"after": after, "limit": limit}, guard=not section)
                return data["columns"], data["rows"], data.get("next_after")
            except ApiError as exc:
                if exc.status == 503 and limit > 500:
                    limit = max(500, limit // 2)
                    continue
                if exc.status == 429 and patient and busy < self.BUSY_TRIES:
                    busy += 1
                    time.sleep(self.BUSY_WAIT)
                    continue
                raise
