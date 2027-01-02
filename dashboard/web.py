"""Веб-сервер: отдаёт страницу и JSON для неё. Без внешних зависимостей.

Сама страница (оболочка приложения) открыта всем — в ней нет данных.
Данные (/api/…) отдаются только после входа: владельцу — по паролю, партнёрам — по личной ссылке."""
import datetime as dt
import gzip
import hashlib
import hmac
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import typing
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import (campaign, events, gptjourney, gptpeople, gptstats, green, insights, live as live_data, newyear, oneoff, paybot, raffle,
               queries, vpnactions, winback, weekdays, widget)
from .sender import SEND_FROM, SEND_UNTIL
from .joinform import Refused
from .todaygift import NOTHING as NO_GIFT
from .partners import INVITE_DAYS, Partners

log = logging.getLogger("web")

LABELS = {
    "product": {
        "stars": "Звёзды", "premium": "Premium", "topup": "Gram", "gift": "Подарки",
        "steam": "Steam", "playstation": "PlayStation", "appstore": "App Store",
        "xbox": "Xbox", "roblox": "Roblox", "nintendo": "Nintendo", "gplay": "Google Play",
        "netflix": "Netflix", "spotify": "Spotify",
    },
    "bot": {"stars": "Бот звёзд", "gram": "Gram-бот", "steam": "Steam-бот"},
    "channel": {"bot": "Бот", "miniapp": "Мини-апп", "site": "Сайт", "widget": "Виджет (старый)",
                "manual": "Ручной счёт админа"},
    "method": {
        "ANTILOPAY": "СБП · Antilopay", "PAYPEAR": "СБП · PayPear", "PARSERPAY": "СБП · ParserPay",
        "LAVA": "СБП · Lava", "WATA": "СБП · Wata", "TRIBUTE": "Карта · Tribute",
        "CRYPTOBOT": "USDT · CryptoBot", "TON": "TON",
    },
    "label": {"organic": "Пришли сами", "referral": "По реферальной ссылке"},
}


DATA_PATHS = ("/api/overview", "/api/breakdown", "/api/weekdays", "/api/buyers", "/api/payments", "/api/user",
              "/api/replay", "/api/missed", "/api/winback")

TEST_PER_HOUR = 60       # пробных сообщений себе в час — не больше (одобрение пачки текстов — десятки проб подряд)
SESSION_COOKIE = "buddy_session"
SESSION_DAYS = 90        # вход помнится столько дней с последнего открытия
LOGIN_TRIES = 8          # неверных паролей с одного адреса…
LOGIN_TRIES_ALL = 200    # …и со всех адресов вместе…
LOGIN_WINDOW = 600       # …за столько секунд
MAX_BODY = 4096
# Анкета партнёра открывается внутри Telegram, в том числе в его веб-версии (рамка). Остальные страницы — как были.
JOIN_PAGE = "join.html"
JOIN_HEADERS = {"X-Frame-Options": None,
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                                           "frame-ancestors https://web.telegram.org; base-uri 'none'"}
PREFIX_RE = re.compile(r"^/[A-Za-z0-9._~/-]{0,80}$")
RANGE_RE = re.compile(r"bytes=([0-9]{0,15})-([0-9]{0,15})")     # какой кусок видео просят
DIGITS_RE = re.compile(r"[0-9]{1,12}")       # срок и номер в куке: только ASCII-цифры (у «²» isdigit() тоже правда)

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/webp", ".webp")    # Python 3.10 на сервере этого типа не знает


def byte_range(asked, size):
    """Кусок файла из заголовка Range: (начало, конец включительно); None — отдать целиком, () — такого куска нет."""
    found = RANGE_RE.fullmatch(asked or "")
    if not found or not (found[1] or found[2]):
        return None
    if not found[1]:                             # «последние N байт»
        last = min(int(found[2]), size)
        return (size - last, size - 1) if last else ()
    start, end = int(found[1]), min(int(found[2] or size - 1), size - 1)
    if start >= size:
        return ()
    return (start, end) if start <= end else None


class Visitor(typing.NamedTuple):
    left: int                       # сколько секунд ещё действует вход (0 — не вошёл)
    partner: typing.Optional[int]   # номер партнёра; None — владелец


NOBODY = Visitor(0, None)


class Sessions:
    """Вход один раз: дальше браузер или приложение предъявляет подписанную куку.

    Кука владельца — «срок.подпись», партнёра — «p<номер>.срок.подпись». В подпись партнёра входит его
    секрет из базы: удалили партнёра — его куки больше не подходят. Ключ подписи зависит от пароля,
    поэтому смена пароля завершает все входы, и партнёров тоже."""

    def __init__(self, password, secret, partners=None):
        self._password = password.encode("utf-8")
        self._key = hmac.new(secret.encode("utf-8"), b"session:" + self._password, hashlib.sha256).digest()
        self._partners = partners

    def check(self, password):
        return hmac.compare_digest(password.encode("utf-8"), self._password)

    def _sign(self, exp, partner=None, nonce=""):
        text = str(exp) if partner is None else "p%d:%s:%d" % (partner, nonce, exp)
        return hmac.new(self._key, text.encode("ascii"), hashlib.sha256).hexdigest()

    def issue(self, now=None, partner=None):
        exp = int((time.time() if now is None else now) + SESSION_DAYS * 86400)
        if partner is None:
            return "%d.%s" % (exp, self._sign(exp))
        return "p%d.%d.%s" % (partner, exp, self._sign(exp, partner, self._partners.nonce(partner)))

    def who(self, token, now=None):
        """Чей вход в куке и сколько он ещё действует."""
        parts = (token or "").split(".")
        partner, nonce = None, ""
        if len(parts) == 3:
            head = parts.pop(0)
            if head[:1] != "p" or not DIGITS_RE.fullmatch(head[1:]) or self._partners is None:
                return NOBODY
            partner = int(head[1:])
            nonce = self._partners.nonce(partner)
            if not nonce:
                return NOBODY
        if len(parts) != 2:
            return NOBODY
        exp, sig = parts
        if not DIGITS_RE.fullmatch(exp):
            return NOBODY
        if not hmac.compare_digest(sig.encode("utf-8"), self._sign(int(exp), partner, nonce).encode("ascii")):
            return NOBODY
        left = max(0, int(exp) - int(time.time() if now is None else now))
        return Visitor(left, partner) if left else NOBODY

    def left(self, token, now=None):
        """Сколько секунд ещё действует вход (0 — не действует)."""
        return self.who(token, now).left

    def fingerprint(self, text):
        """Отпечаток кода или ключа виджета для базы: зависит от пароля, как и подпись входа."""
        return hmac.new(self._key, b"widget:" + text.encode("utf-8"), hashlib.sha256).hexdigest()


class Throttle:
    """Ограничение подбора пароля и ссылок партнёров.

    С одного адреса — не больше LOGIN_TRIES неверных попыток за окно. Общий поток неверных попыток со всех
    адресов (LOGIN_TRIES_ALL) только отвечает «подождите» на неверный пароль, а верный пускает: иначе чужой
    перебор с нескольких десятков адресов запер бы вход самому владельцу."""

    def __init__(self):
        self._fails = {}
        self._all = []
        self._lock = threading.Lock()

    def wait(self, address, now=None):
        """Через сколько секунд этому адресу можно пробовать снова (0 — можно сейчас)."""
        now = time.time() if now is None else now
        edge = now - LOGIN_WINDOW
        with self._lock:
            if len(self._fails) > 1000:
                self._fails = {k: v for k, v in self._fails.items() if v[-1] > edge}
            mine = [t for t in self._fails.get(address, ()) if t > edge]
            if len(mine) >= LOGIN_TRIES:
                return int(mine[0] + LOGIN_WINDOW - now) + 1
            return 0

    def crowded(self, now=None):
        """Через сколько секунд стихнет общий поток неверных попыток со всех адресов (0 — его нет)."""
        now = time.time() if now is None else now
        edge = now - LOGIN_WINDOW
        with self._lock:
            self._all = [t for t in self._all if t > edge]
            if len(self._all) >= LOGIN_TRIES_ALL:
                return int(self._all[0] + LOGIN_WINDOW - now) + 1
            return 0

    def fail(self, address, now=None):
        now = time.time() if now is None else now
        with self._lock:
            self._fails.setdefault(address, []).append(now)
            self._all.append(now)

    def ok(self, address):
        with self._lock:
            self._fails.pop(address, None)


HOLD_SECONDS = 10     # столько открытая страница ждёт новую оплату в одном запросе (без оплат — просто свежие цифры)
HOLD_STEP = 0.2
HOLD_MAX = 40         # больше стольких страниц разом не держим: остальные спрашивают раз в 10 секунд, как раньше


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


SLOW_DAYS = 31        # периоды длиннее месяца…
SLOW_EVERY = 300      # …пересчитываются не чаще раза в столько секунд


def cache_version(path, q, version):
    """С какой версией данных хранить ответ.

    За длинный период новая оплата почти ничего не меняет, а считать долго (люди, смотревшие цену, за год —
    секунды). Такие ответы обновляются раз в несколько минут, а не на каждую оплату.
    """
    if path in ("/api/overview", "/api/breakdown") and q.get("from") and q.get("to"):
        try:
            span = queries.parse_ts(q["to"]) - queries.parse_ts(q["from"])
        except (ValueError, TypeError):
            return version
        if span.days > SLOW_DAYS:
            return "slow-%d" % (time.time() // SLOW_EVERY)
    return version


def make_handler(config, store, syncer):
    cache = Cache()
    # Партнёры есть только при пароле: без него страница и так открыта (только с самого сервера).
    partners = Partners(store.db_path) if config.password else None
    sessions = Sessions(config.password, store.secret("session_secret"), partners) if config.password else None
    throttle = Throttle()
    # Виджеты телефонов — тоже только при пароле. Перебор их ключей считаем отдельно, чтобы не запереть вход владельцу.
    widgets = widget.Widgets(store.db_path, sessions.fingerprint) if sessions else None
    widget_throttle = Throttle()
    static_root = os.path.realpath(config.static_dir)
    people = getattr(syncer, "people", None)       # ники, имена и аватарки покупателей (None — выключено)
    live = getattr(syncer, "live", None)           # проекты smartAIbot и BuddyVPN (None — ключа нет)
    pay = getattr(syncer, "pay", None)             # Buddy Pay (None — ключа нет)
    sender = getattr(syncer, "sender", None)       # рассылки возврата (None — нет токена бота)
    letter = getattr(syncer, "oneoff", None)       # разовое письмо всем (None — нет токена бота звёзд)
    holiday = getattr(syncer, "newyear", None)     # новогоднее письмо GPT-бота (None — нет его токена)
    draw = getattr(syncer, "raffle", None)         # письмо за час до розыгрыша NFT (None — нет токена бота звёзд)
    wallet = getattr(syncer, "wallet", None)       # остаток USDT на кошельках (None — адресов нет)
    campaign_version = [0]                         # решения по рассылкам со страницы: одобрили, включили — пересчитать
    send_hours = (SEND_FROM, SEND_UNTIL)
    test_sends = []                                # когда отправляли пробные сообщения (не чаще TEST_PER_HOUR в час)

    def campaign_write(work):
        """Запись решения по рассылкам своим соединением (основное — у синхронизации)."""
        con = sqlite3.connect(store.db_path, timeout=30)
        try:
            result = work(con)
            con.commit()
        finally:
            con.close()
        campaign_version[0] += 1
        return result

    def named(rows):
        return people.attach(rows) if people else rows

    def data_version():
        """Ответы пересчитываются и при новых оплатах, и когда узнали новых людей."""
        return (store.version, people.version if people else 0, live.version if live else 0, pay.version if pay else 0,
                sender.version if sender else 0, letter.version if letter else 0,
                holiday.version if holiday else 0,
                draw.version if draw else 0, campaign_version[0])

    holds = threading.BoundedSemaphore(HOLD_MAX)
    boot = secrets.token_hex(3)                    # после перезапуска счётчики начинаются заново

    def live_mark():
        """Меняется с каждой новой оплатой: в ботах, в проектах smartAIbot и BuddyVPN, в Buddy Pay."""
        return "%s-%d-%d-%d" % (boot, store.sales, live.version if live else 0, pay.version if pay else 0)

    def hold(mark):
        """Держит запрос живого экрана, пока не придёт новая оплата: страница узнаёт о ней сразу."""
        if not store.ready or not holds.acquire(blocking=False):
            return
        try:
            until = time.time() + HOLD_SECONDS
            while live_mark() == mark and time.time() < until:
                time.sleep(HOLD_STEP)
        finally:
            holds.release()

    def sync_state():
        st = syncer.status
        age = time.time() - st["last_ok"] if st["last_ok"] else None
        return {
            "ready": store.ready, "phase": st["phase"], "progress": round(st["progress"], 3),
            "step": st["step"], "error": st["error"],
            "age": None if age is None else round(age), "poll": config.poll_seconds,
            "version": store.version,
            "bots": st.get("bots") or {},     # Gram-бот и Steam-бот: загружается, работает или сбой
        }

    def ai_state():
        """Раздел smartAIbot: последний отчёт его статистики и как давно он получен. Без ключа — выключен."""
        if getattr(syncer, "green", None) is None:
            return {"enabled": False}
        saved = store.green or {}
        state = syncer.status.get("green") or {"state": "wait", "error": None}
        fetched = saved.get("fetched")
        con = store.reader()
        try:
            past = green.history(con)                    # накопленные дни и «вчера к этому же часу»
        finally:
            con.close()
        return {"enabled": True, "state": state["state"], "error": state["error"], "report": saved.get("report"),
                "age": None if not fetched else round(time.time() - fetched), "history": past}

    def projects_state():
        """Вкладка «Проекты»: оплаты и сводки smartAIbot и BuddyVPN, сводка Buddy Pay. Без ключей — выключено."""
        if live is None and pay is None:
            return {"enabled": False}
        out = {"enabled": True, "projects": [], "paybot": pay.state() if pay else None}
        if live is not None:
            con = store.reader()
            try:
                out["projects"] = [live_data.report(con, p, live.status[p]) for p in live_data.PRODUCTS]
            finally:
                con.close()
        return out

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
        if path == "/api/ai":
            return ai_state()
        if path == "/api/projects":
            return projects_state()
        if path == "/api/project":                       # страница проекта за период: итог, столбики, оплаты
            if live is None:
                return {"enabled": False}
            con = store.reader()
            try:
                rate = queries.star_rub(con, store.now()) if store.ready else queries.STAR_RATE_DEFAULT
                out = dict(live_data.period_report(con, q["product"], q.get("period", "today"), rate,
                                                   q.get("offset", 0), q.get("limit", 50)), enabled=True)
                if out["product"] == "ai":               # у GPT — ещё лимиты (кто упёрся) и модели
                    out.update(gptstats.report(con, "ai", out["period"], out["first"], out["last"]))
                elif out["product"] == "vpn":            # у VPN — что люди делают (журнал действий)
                    out["actions"] = vpnactions.report(con, out["first"], out["last"])
                return out
            finally:
                con.close()
        if path == "/api/live":
            out = {"mark": live_mark(), "sync": sync_state(), "wallet": wallet.state() if wallet else None}
            if store.ready:
                with_con = store.reader()
                try:
                    out.update(queries.live(with_con, store.now()))
                    out["feed"] = winback.mark_returns(with_con, out["feed"])   # купил после нашего сообщения
                    rate = queries.star_rub(with_con, store.now()) if live is not None else None
                    out["usual"] = weekdays.usual(with_con, out["now"], rate, pay is not None)   # обычный такой же день недели
                    if live is not None:                 # оплаты smartAIbot и VPN — своими кометами на том же глобусе
                        out["projects"] = live_data.pulse(with_con, rate)
                        if pay is not None:              # Pro (Buddy Pay) — в общую сумму и своим столбиком
                            paybot.add_to_pulse(out["projects"], paybot.pulse(with_con, rate))
                finally:
                    with_con.close()
                out["feed"] = named(out["feed"])
            return out
        if path not in DATA_PATHS:
            return None
        if not store.ready:
            return {"error": "данные ещё загружаются"}
        con = store.reader()
        try:
            now = store.now()
            if path == "/api/replay":
                day = queries.replay(con, now)
                if live is not None:                     # оплаты smartAIbot и VPN — в том же звездопаде, в рублях
                    extra = live_data.day_orders(con, day["day"], queries.star_rub(con, now),
                                                 day["until"] if day["today"] else None)
                    day = dict(day, orders=sorted(day["orders"] + extra, key=lambda order: order[0]))
                return day
            if path == "/api/winback":
                out = winback.report(con, now)
                try:                                           # что GPT-бот рассылает сам и его своя система возврата
                    out["gpt_bot"] = gptjourney.bot_mail(con, dt.date.fromisoformat(now[:10]))
                except sqlite3.Error:
                    out["gpt_bot"] = None
                try:                                           # что работает: почему платят и как возвращаются
                    out["lab"]["insights"] = insights.report(con, now)
                except sqlite3.OperationalError:                 # журнала экранов оплаты ещё нет
                    out["lab"]["insights"] = None
                out["lab"]["sending"].update(token=sender is not None, state=sender.status if sender else None,
                                             hours=[send_hours[0], send_hours[1]],
                                             bots=list(getattr(sender, "bots", ("stars",))) if sender else [],   # у кого токен
                                             bot_state=dict(getattr(sender, "bot_status", {})) if sender else {},
                                             titles=campaign.BOT_TITLES)
                out["lab"]["oneoff"] = oneoff.report(con, now, letter.status) if letter else None
                out["lab"]["newyear"] = newyear.report(con, now, holiday.status) if holiday else None
                out["lab"]["raffle"] = raffle.report(con, now, draw.status) if draw else None
                return out
            if path == "/api/missed":
                return queries.missed(con, now, queries.fmt_ts(queries.parse_ts(q["since"])))
            if path == "/api/overview":
                a, b = period(q)
                return queries.overview(con, a, b, q.get("g", "auto"), now, dim, val)
            if path == "/api/weekdays":                    # все дни истории: «обычный вторник» и вторники подряд
                return weekdays.report(con, now, dim, val)
            if path == "/api/breakdown":
                a, b = period(q)
                return queries.breakdown(con, q.get("by", "product"), a, b, now, dim, val)
            if path == "/api/buyers":
                a, b = period(q)
                out = queries.buyers(
                    con, a, b, dim, val, q.get("sort", "rub"), q.get("dir", "desc") != "asc",
                    q.get("q", ""), max(0, int(q.get("offset", 0))),
                    min(200, max(1, int(q.get("limit", 50)))))
                return dict(out, rows=named(out["rows"]))
            if path == "/api/payments":
                a, b = period(q)
                out = queries.payments(
                    con, a, b, dim, val, max(0, int(q.get("offset", 0))),
                    min(200, max(1, int(q.get("limit", 50)))))
                return dict(out, rows=named(winback.mark_returns(con, out["rows"])))   # купил после нашего сообщения
            if path == "/api/user":
                out = queries.user(con, q["id"])
                if isinstance(out, dict) and str(q["id"]).isdigit():
                    out = dict(out, winback=winback.person_messages(con, q["id"], now))   # что ему писали и что купил после
                    try:                                             # что делал в ботах: разделы, экраны оплаты
                        out = dict(out, activity=events.person(con, q["id"], now))
                    except sqlite3.OperationalError:                 # журнала ещё нет (первый запуск)
                        pass
                who = people.who(q["id"]) if people else None
                if live is not None and isinstance(out, dict):     # он же в GPT и VPN — по тому же Telegram ID
                    projects = live_data.person(con, q["id"], queries.star_rub(con, now))
                    out = dict(out, projects=projects, vpn=vpnactions.person(con, q["id"]))   # что делал в VPN
                    who = who or projects["who"]                    # в ботах звёзд не знаем — имя из оплат проекта
                if isinstance(out, dict) and str(q["id"]).isdigit():    # в GPT-боте: заходы, лимиты, токены, тариф
                    profile = gptpeople.profile(con, q["id"])
                    journey = gptjourney.profile(con, q["id"])      # путь, заказы, генерации, письма бота
                    if profile or journey:
                        out = dict(out, gpt=dict(profile or {}, journey=journey))
                return dict(out, who=who) if who and isinstance(out, dict) else out
        finally:
            con.close()
        return None

    class Handler(BaseHTTPRequestHandler):
        server_version = "BuddyDashboard"
        sys_version = ""                 # версию Python наружу не показываем

        def version_string(self):
            return self.server_version
        protocol_version = "HTTP/1.1"
        timeout = 75        # молчащее соединение (телефон ушёл из сети) не держит поток вечно

        def log_message(self, fmt, *args):
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, status, body, ctype, extra=None):
            if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "") and not ctype.startswith(("image/", "video/")):
                body = gzip.compress(body, 5)
                extra = dict(extra or {}, **{"Content-Encoding": "gzip"})
            extra = dict(extra or {})
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            headers = dict({
                "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'",
            }, **extra)
            for key, value in headers.items():
                if value is not None:                # None — этой странице такой заголовок не нужен (анкета в Telegram)
                    self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _video(self, data):
            """Видео по кускам: без них айфон его не играет. Имя файла новое у каждой версии — можно хранить сутки."""
            headers = {"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=86400"}
            part = byte_range(self.headers.get("Range"), len(data))
            if part is None:
                self._send(200, data, "video/mp4", headers)
            elif not part:
                self._send(416, b"", "video/mp4", dict(headers, **{"Content-Range": "bytes */%d" % len(data)}))
            else:
                where = "bytes %d-%d/%d" % (part[0], part[1], len(data))
                self._send(206, data[part[0]:part[1] + 1], "video/mp4", dict(headers, **{"Content-Range": where}))

        def _json(self, status, obj, extra=None):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", extra)

        def _cookie(self, name):
            for part in (self.headers.get("Cookie") or "").split(";"):
                key, _, value = part.strip().partition("=")
                if key == name:
                    return value
            return ""

        def _visitor(self):
            """Кто пришёл. Без пароля все — владелец."""
            if sessions is None:
                return Visitor(1, None)
            visitor = sessions.who(self._cookie(SESSION_COOKIE))
            if visitor.left and visitor.partner is not None:
                partners.touch(visitor.partner)
            return visitor

        def _authorized(self):
            return self._visitor().left > 0

        def _owner_only(self):
            """Отказ (код и ответ), если пришёл не владелец; None — владелец, можно."""
            if partners is None:
                return 404, {"error": "это появляется, когда задан пароль"}
            visitor = self._visitor()
            if not visitor.left:
                return 401, {"error": "нужен вход"}
            if visitor.partner is not None:
                return 403, {"error": "этим управляет только владелец"}
            return None

        def _refused_key(self, error):
            """Неверный код или ключ виджета: 401, а после многих попыток с одного адреса — «подождите»."""
            address = self._client()
            wait = widget_throttle.wait(address)
            if wait:
                self._too_many(wait)
                return
            widget_throttle.fail(address)
            self._json(401, {"error": error})

        def _widget_key(self, body):
            """Телефон впервые запустил виджет: одноразовый код меняем на ключ этого телефона."""
            key = widgets.exchange((body or {}).get("code")) if widgets else None
            if widgets is None:
                self._json(404, {"error": "нет такого адреса"})
            elif key is None:
                self._refused_key("Код уже использован или устарел. Скопируйте текст виджета в статистике заново.")
            else:
                log.info("подключён виджет, адрес %s", self._client())
                self._json(200, {"key": key})

        def _widget(self):
            """Цифры для виджета по ключу телефона: только суммы."""
            kind, _, key = (self.headers.get("Authorization") or "").partition(" ")
            if widgets is None:
                self._json(404, {"error": "нет такого адреса"})
            elif kind != "Bearer" or not widgets.check(key.strip()):
                self._refused_key("Виджет отключён. Скопируйте его текст в статистике заново.")
            elif not store.ready:
                self._json(503, {"error": "Статистика загружает историю"})
            else:
                version = data_version()
                body = cache.get("widget", version, 30)
                if body is None:
                    body = json.dumps(widget.summary(api("/api/live", {})), ensure_ascii=False).encode("utf-8")
                    cache.put("widget", version, body)
                self._send(200, body, "application/json; charset=utf-8")

        def _join(self, body):
            """Анкета «Хочу стать партнёром»: без входа, человека подтверждает подпись Telegram (joinform)."""
            form = getattr(syncer, "join", None)
            if form is None:
                self._json(404, {"error": "нет такого адреса"})
                return
            try:
                self._json(200, form.handle(body))
            except Refused as exc:
                self._json(exc.status, {"error": exc.text})

        def _widgets(self, body=None):
            """Окно «Виджет»: подключённые телефоны, новый код, отключение. Только владелец."""
            refusal = self._owner_only()
            self._json(*(refusal or ((200, {"phones": widgets.listing()}) if body is None else widgets.manage(body))))

        def _set_cookie(self, token, max_age):
            # Если страница живёт в подпапке сайта (nginx передаёт X-Forwarded-Prefix),
            # кука действует только в ней и не уходит соседним проектам на том же домене.
            prefix = self.headers.get("X-Forwarded-Prefix") or ""
            path = prefix.rstrip("/") + "/" if PREFIX_RE.match(prefix) else "/"
            value = "%s=%s; Path=%s; Max-Age=%d; HttpOnly; SameSite=Strict" % (SESSION_COOKIE, token, path, max_age)
            if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https":
                value += "; Secure"
            return {"Set-Cookie": value}

        def _client(self):
            """Адрес посетителя. За своим прокси (nginx, Docker) — последний адрес из X-Forwarded-For."""
            peer = self.client_address[0]
            forwarded = (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
            if forwarded:
                try:
                    if ipaddress.ip_address(peer).is_private:
                        return forwarded[:64]
                except ValueError:
                    pass
            return peer

        def _body(self):
            """JSON-объект из тела запроса или None."""
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if size < 0 or size > MAX_BODY or self.headers.get("Transfer-Encoding"):
                self.close_connection = True
                return None
            try:
                obj = json.loads(self.rfile.read(size).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                return None
            return obj if isinstance(obj, dict) else None

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            # У GET тела не бывает: если оно есть, соединение после ответа закрываем — иначе тело
            # прочиталось бы как следующий запрос (подмена запросов за прокси).
            if self.headers.get("Content-Length") or self.headers.get("Transfer-Encoding"):
                self.close_connection = True
            self._safely(self._handle)

        def do_POST(self):
            self._safely(self._post)

        def _safely(self, work):
            """Странный запрос не роняет обработку молча: ответ 400/500, подробности — в журнал."""
            try:
                work()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                log.exception("сбой обработки запроса")
                self.close_connection = True
                try:
                    self._json(500, {"error": "внутренняя ошибка"})
                except OSError:
                    pass

        def _post(self):
            path = urllib.parse.urlsplit(self.path).path
            body = self._body()
            # Вход и выход — только со своей страницы, не с чужого сайта.
            if (self.headers.get("Sec-Fetch-Site") or "same-origin") != "same-origin":
                self._json(403, {"error": "запрос с другого сайта"})
                return
            if path == "/api/logout":
                self._json(200, {"ok": True}, self._set_cookie("", 0))
                return
            if path == "/api/partners":
                self._manage(body)
                return
            if path == "/api/widgets":
                self._widgets(body or {})
                return
            if path == "/api/widget/key":
                self._widget_key(body)
                return
            if path == "/api/join":
                self._join(body or {})
                return
            if path.startswith("/api/winback/"):
                self._campaign(path, body or {})
                return
            if path == "/api/invite":
                self._redeem(body)
                return
            if path != "/api/login":
                self._json(404, {"error": "нет такого адреса"})
                return
            if sessions is None:
                self._json(200, {"ok": True})
                return
            address = self._client()
            if self._throttled(address):
                return
            password = body.get("password") if body else None
            if isinstance(password, str) and sessions.check(password):
                throttle.ok(address)
                self._json(200, {"ok": True}, self._set_cookie(sessions.issue(), SESSION_DAYS * 86400))
                return
            throttle.fail(address)
            log.warning("неверный пароль при входе, адрес %s", address)
            if not self._crowded():
                self._json(401, {"error": "Неверный пароль"})

        def _too_many(self, wait):
            self._json(429, {"error": "Слишком много попыток. Попробуйте через %d мин." % ((wait + 59) // 60)},
                       {"Retry-After": str(wait)})

        def _throttled(self, address):
            """С этого адреса было слишком много неверных попыток — ответ «подождите»."""
            wait = throttle.wait(address)
            if wait:
                self._too_many(wait)
            return bool(wait)

        def _crowded(self):
            """Идёт перебор со многих адресов: на неверную попытку — «подождите» (верная проходит и так)."""
            wait = throttle.crowded()
            if wait:
                self._too_many(wait)
            return bool(wait)

        def _avatar(self, raw_id):
            """Фото покупателя из Telegram (по нику), со своего адреса. Нет фото — 404: страница покажет букву."""
            img = people.avatar(int(raw_id)) if people and raw_id.isascii() and raw_id.isdigit() and len(raw_id) <= 20 else None
            if not img:
                self._send(404, b"", "text/plain; charset=utf-8", {"Cache-Control": "private, max-age=3600"})
                return
            self._send(200, img, "image/jpeg", {"Cache-Control": "private, max-age=86400"})

        def _redeem(self, body):
            """Партнёр открыл свою ссылку: гасим её и запоминаем вход в этом браузере."""
            if partners is None:
                self._json(404, {"error": "нет такого адреса"})
                return
            if self._visitor().left:
                # Уже вошли (например, владелец проверяет ссылку): ссылку не тратим и вход не подменяем.
                self._json(200, {"ok": True, "already": True})
                return
            address = self._client()
            if self._throttled(address):
                return
            pid = partners.redeem(body.get("code") if body else None)
            if pid is None:
                throttle.fail(address)
                log.warning("неверная или старая ссылка партнёра, адрес %s", address)
                if not self._crowded():
                    self._json(401, {"error": "Ссылка уже открыта или устарела. Попросите новую."})
                return
            throttle.ok(address)
            name = partners.name(pid)
            log.info("партнёр «%s» вошёл по ссылке, адрес %s", name, address)
            self._json(200, {"ok": True, "partner": name},
                       self._set_cookie(sessions.issue(partner=pid), SESSION_DAYS * 86400))

        def _campaign(self, path, body):
            """Рассылки возврата: одобрить вариант, предложить свой, включить и выключить, пример себе. Только владелец."""
            if partners is not None:
                refusal = self._owner_only()
                if refusal:
                    self._json(*refusal)
                    return
            elif path in ("/api/winback/sending", "/api/winback/test", "/api/winback/oneoff", "/api/winback/newyear",
                          "/api/winback/raffle"):
                # Без пароля страницу может открыть любой, кто дошёл до порта: писать людям так не даём.
                self._json(403, {"error": "чтобы включать рассылку, задайте пароль страницы (install.sh secrets)"})
                return
            now = store.now()
            try:
                if path == "/api/winback/variant":
                    campaign_write(lambda con: campaign.decide(con, int(body.get("id")), body.get("action"), now))
                elif path == "/api/winback/propose":
                    campaign_write(lambda con: campaign.propose(con, body.get("group"), body.get("text"), body.get("button"),
                                                                body.get("why"), "manual", now, body.get("product") or None))
                elif path == "/api/winback/sending":
                    self._sending(body, now)
                    return
                elif path == "/api/winback/oneoff":
                    if letter is None:
                        raise ValueError("нет токена бота звёзд")
                    campaign_write(lambda con: oneoff.decide(con, body.get("action"), now))
                elif path == "/api/winback/newyear":
                    if holiday is None:
                        raise ValueError("нет токена GPT-бота")
                    campaign_write(lambda con: newyear.decide(con, body.get("action"), now))
                elif path == "/api/winback/raffle":
                    if draw is None:
                        raise ValueError("нет токена бота звёзд")
                    campaign_write(lambda con: raffle.decide(con, body.get("action"), now))
                elif path == "/api/winback/test":
                    self._test_send(body)
                    return
                else:
                    self._json(404, {"error": "нет такого адреса"})
                    return
            except (TypeError, ValueError) as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(200, {"ok": True})

        def _sending(self, body, now):
            on = body.get("on")
            if on is not None and not isinstance(on, bool):
                raise ValueError("on — да или нет")
            if on and sender is None:
                self._json(400, {"error": "нет токена бота: на сервере выполните install.sh bot-token"})
                return
            cap = body.get("cap")
            if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= 20000):
                self._json(400, {"error": "лимит — от 1 до 20000 человек в день"})
                return

            def work(con):
                was_on = con.execute("SELECT value FROM meta WHERE key='wb_send'").fetchone() == ("on",)
                if on and not was_on:
                    # Сегодняшний выбор был замером (без текстов) — пересчитать с текстами и лимитом, чтобы
                    # рассылка пошла сегодня же, а не со следующего вечера. Кому уже ушло — не трогаем.
                    day = now[:10]
                    con.execute("DELETE FROM winback WHERE day=? AND sent IS NULL", (day,))
                    con.execute("DELETE FROM meta WHERE key='winback_day' AND value=?", (day,))
                for key, value in (("wb_send", None if on is None else ("on" if on else "off")),
                                   ("wb_cap", None if cap is None else str(cap))):
                    if value is not None:
                        con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                    (key, value))
                text = ("Рассылка включена" if on else "Рассылка на паузе") if on is not None else "Лимит изменён"
                campaign.note(con, now, "sending", text + ("" if cap is None else ": %d человек в день" % cap))
            campaign_write(work)
            self._json(200, {"ok": True})

        def _test_send(self, body):
            if sender is None:
                self._json(400, {"error": "нет токена бота"})
                return
            hour_ago = time.time() - 3600
            test_sends[:] = [t for t in test_sends if t > hour_ago]
            if len(test_sends) >= TEST_PER_HOUR:
                self._json(429, {"error": "не больше %d пробных сообщений в час" % TEST_PER_HOUR})
                return
            chat = str(body.get("chat_id") or "").strip()
            if not chat.isdigit() or len(chat) > 15:
                self._json(400, {"error": "нужен ваш числовой Telegram ID"})
                return
            test_sends.append(time.time())
            if body.get("oneoff") is True and letter is not None:
                problem, note = letter.test(int(chat))
            elif body.get("newyear") is True and holiday is not None:
                problem, note = holiday.test(int(chat))
            elif body.get("raffle") is True and draw is not None:
                problem, note = draw.test(int(chat))
            else:
                problem, note = sender.test(int(chat), int(body.get("variant")))
            self._json(400 if problem else 200, {"error": problem} if problem else {"ok": True, "note": note})

        def _manage(self, body):
            """Владелец добавляет партнёра, выпускает ему новую ссылку или удаляет его."""
            refusal = self._owner_only()
            if refusal:
                self._json(*refusal)
                return
            action = body.get("action") if body else None
            pid = body.get("id") if body else None
            if action == "add":
                try:
                    made = partners.add(body.get("name"))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                log.info("добавлен партнёр «%s»", made["name"])
                self._json(200, dict(made, ok=True))
                return
            if action not in ("link", "remove") or not isinstance(pid, int) or isinstance(pid, bool):
                self._json(400, {"error": "неверный запрос"})
                return
            if action == "link":
                made = partners.new_link(pid)
                if made is None:
                    self._json(404, {"error": "нет такого партнёра"})
                    return
                log.info("новая ссылка для партнёра «%s»", made["name"])
                self._json(200, dict(made, ok=True))
                return
            name = partners.remove(pid)
            if name is None:
                self._json(404, {"error": "нет такого партнёра"})
                return
            log.info("удалён партнёр «%s»", name)
            self._json(200, {"ok": True})

        def _handle(self):
            url = urllib.parse.urlsplit(self.path)
            path = url.path
            if path == "/api/session":
                extra = None
                visitor = self._visitor() if sessions else NOBODY
                # Пока приложением пользуются, вход продлевается (не чаще раза в сутки).
                if 0 < visitor.left < (SESSION_DAYS - 1) * 86400:
                    extra = self._set_cookie(sessions.issue(partner=visitor.partner), SESSION_DAYS * 86400)
                out = {"auth": sessions is not None, "ok": sessions is None or visitor.left > 0}
                if visitor.left and visitor.partner is not None:
                    out["partner"] = partners.name(visitor.partner)
                self._json(200, out, extra)
                return
            if path == "/api/gift":                          # для бота звёзд, без входа: подарок дня и его эмодзи
                gift = getattr(syncer, "gift", None)
                self._json(200, gift.now if gift else NO_GIFT)
                return
            if path == "/api/widget":
                self._widget()
                return
            if path == "/api/widgets":
                self._widgets()
                return
            if path == "/api/partners":
                refusal = self._owner_only()
                if refusal:
                    self._json(*refusal)
                else:
                    self._json(200, {"partners": partners.listing(), "invite_days": INVITE_DAYS})
                return
            if path.startswith("/api/"):
                if not self._authorized():
                    self._json(401, {"error": "нужен вход"})
                    return
                q = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
                if path == "/api/avatar":
                    self._avatar(q.get("id", ""))
                    return
                mark = q.pop("mark", None) if path == "/api/live" else None
                if mark:
                    hold(mark)
                key = path + "?" + urllib.parse.urlencode(sorted(q.items()))
                # Живой экран и повтор дня зависят от текущей минуты; у пропущенных оплат отметка у каждого
                # устройства своя — такие ответы не копим, чтобы не вытеснять из памяти остальные.
                ttl = 4 if path in ("/api/live", "/api/replay") else 0 if path in ("/api/missed", "/api/ai") \
                    else 10 if path in ("/api/projects", "/api/project") else 300
                version = cache_version(path, q, data_version())
                if path == "/api/live":
                    version = (version, live_mark())
                body = cache.get(key, version, ttl) if ttl else None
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
                    if ttl:
                        cache.put(key, version, body)
                self._send(200, body, "application/json; charset=utf-8")
                return
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            if "\x00" in rel:
                self._send(404, "Не найдено".encode("utf-8"), "text/plain; charset=utf-8")
                return
            full = os.path.realpath(os.path.join(static_root, rel))
            if not (full == static_root or full.startswith(static_root + os.sep)) or not os.path.isfile(full):
                self._send(404, "Не найдено".encode("utf-8"), "text/plain; charset=utf-8")
                return
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/manifest+json", "image/svg+xml"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as fh:
                data = fh.read()
            if ctype == "video/mp4":
                self._video(data)
            else:
                self._send(200, data, ctype, JOIN_HEADERS if rel == JOIN_PAGE else None)

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Посетитель оборвал соединение (ушёл со страницы, пропала сеть) — это не сбой, в журнал не пишем.
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def serve(config, store, syncer):
    return Server((config.host, config.port), make_handler(config, store, syncer))
