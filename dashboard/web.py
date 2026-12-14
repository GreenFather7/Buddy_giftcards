"""Веб-сервер: отдаёт страницу и JSON для неё. Без внешних зависимостей."""
import base64
import gzip
import hmac
import json
import logging
import mimetypes
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import queries

log = logging.getLogger("web")

LABELS = {
    "product": {
        "stars": "Звёзды", "premium": "Premium", "topup": "Gram", "gift": "Подарки",
        "steam": "Steam", "playstation": "PlayStation", "appstore": "App Store",
        "xbox": "Xbox", "roblox": "Roblox", "nintendo": "Nintendo", "gplay": "Google Play",
        "netflix": "Netflix", "spotify": "Spotify",
    },
    "channel": {"bot": "Бот", "miniapp": "Мини-апп", "site": "Сайт", "widget": "Виджет (старый)"},
    "method": {
        "ANTILOPAY": "СБП · Antilopay", "PAYPEAR": "СБП · PayPear", "PARSERPAY": "СБП · ParserPay",
        "LAVA": "СБП · Lava", "WATA": "СБП · Wata", "TRIBUTE": "Карта · Tribute",
        "CRYPTOBOT": "USDT · CryptoBot", "TON": "TON",
    },
    "label": {"organic": "Пришли сами", "referral": "По реферальной ссылке"},
}


DATA_PATHS = ("/api/overview", "/api/breakdown", "/api/buyers", "/api/payments", "/api/user")


class Cache:
    """Ответы живут, пока не изменились данные (и не дольше ttl секунд)."""

    def __init__(self):
        self._data = {}
        self._lock = threading.Lock()

    def get(self, key, version, ttl):
        with self._lock:
            hit = self._data.get(key)
        if hit and hit[0] == version and time.time() - hit[1] < ttl:
            return hit[2]
        return None

    def put(self, key, version, body):
        with self._lock:
            if len(self._data) > 400:
                self._data.clear()
            self._data[key] = (version, time.time(), body)


def make_handler(config, store, syncer):
    cache = Cache()
    expected = None
    if config.password:
        token = ("%s:%s" % (config.user, config.password)).encode("utf-8")
        expected = "Basic " + base64.b64encode(token).decode("ascii")
    static_root = os.path.realpath(config.static_dir)

    def sync_state():
        st = syncer.status
        age = time.time() - st["last_ok"] if st["last_ok"] else None
        return {
            "ready": store.ready, "phase": st["phase"], "progress": round(st["progress"], 3),
            "step": st["step"], "error": st["error"],
            "age": None if age is None else round(age), "poll": config.poll_seconds,
            "version": store.version,
        }

    def period(q):
        a = queries.fmt_ts(queries.parse_ts(q["from"]))
        b = queries.fmt_ts(queries.parse_ts(q["to"]))
        if b <= a:
            raise ValueError("пустой период")
        return a, b

    def api(path, q):
        dim, val = q.get("dim"), q.get("val")
        if path == "/api/meta":
            return {"labels": LABELS, "gifts": store.gifts}
        if path == "/api/live":
            out = {"sync": sync_state()}
            if store.ready:
                with_con = store.reader()
                try:
                    out.update(queries.live(with_con, store.now()))
                finally:
                    with_con.close()
            return out
        if path not in DATA_PATHS:
            return None
        if not store.ready:
            return {"error": "данные ещё загружаются"}
        con = store.reader()
        try:
            now = store.now()
            if path == "/api/overview":
                a, b = period(q)
                return queries.overview(con, a, b, q.get("g", "auto"), now, dim, val)
            if path == "/api/breakdown":
                a, b = period(q)
                return queries.breakdown(con, q.get("by", "product"), a, b, now, dim, val)
            if path == "/api/buyers":
                a, b = period(q)
                return queries.buyers(
                    con, a, b, dim, val, q.get("sort", "rub"), q.get("dir", "desc") != "asc",
                    q.get("q", ""), max(0, int(q.get("offset", 0))),
                    min(200, max(1, int(q.get("limit", 50)))))
            if path == "/api/payments":
                a, b = period(q)
                return queries.payments(
                    con, a, b, dim, val, max(0, int(q.get("offset", 0))),
                    min(200, max(1, int(q.get("limit", 50)))))
            if path == "/api/user":
                return queries.user(con, q["id"])
        finally:
            con.close()
        return None

    class Handler(BaseHTTPRequestHandler):
        server_version = "BuddyDashboard"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, status, body, ctype, extra=None):
            if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                body = gzip.compress(body, 5)
                extra = dict(extra or {}, **{"Content-Encoding": "gzip"})
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _authorized(self):
            if expected is None:
                return True
            got = self.headers.get("Authorization") or ""
            return hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8"))

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            try:
                self._handle()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _handle(self):
            if not self._authorized():
                self._send(401, "Нужен пароль".encode("utf-8"), "text/plain; charset=utf-8",
                           {"WWW-Authenticate": 'Basic realm="Buddy", charset="UTF-8"'})
                return
            url = urllib.parse.urlsplit(self.path)
            path = url.path
            if path.startswith("/api/"):
                q = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
                key = path + "?" + urllib.parse.urlencode(sorted(q.items()))
                ttl = 4 if path == "/api/live" else 300
                body = cache.get(key, store.version, ttl)
                if body is None:
                    try:
                        obj = api(path, q)
                    except (KeyError, ValueError) as exc:
                        self._json(400, {"error": "неверный запрос: %s" % exc})
                        return
                    except Exception:
                        log.exception("ошибка запроса %s", path)
                        self._json(500, {"error": "внутренняя ошибка"})
                        return
                    if obj is None:
                        self._json(404, {"error": "нет такого адреса"})
                        return
                    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                    cache.put(key, store.version, body)
                self._send(200, body, "application/json; charset=utf-8")
                return
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            full = os.path.realpath(os.path.join(static_root, rel))
            if not (full == static_root or full.startswith(static_root + os.sep)) or not os.path.isfile(full):
                self._send(404, "Не найдено".encode("utf-8"), "text/plain; charset=utf-8")
                return
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as fh:
                self._send(200, fh.read(), ctype)

    return Handler


def serve(config, store, syncer):
    server = ThreadingHTTPServer((config.host, config.port), make_handler(config, store, syncer))
    server.daemon_threads = True
    return server
