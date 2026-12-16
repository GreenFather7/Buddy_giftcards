"""Живые данные проектов smartAIbot (ai) и BuddyVPN (vpn) со входа Green Live (только чтение).

Оплаты — ожиданием (wait): вход держит запрос, пока не появится оплата или возврат, и отдаёт свежую первую
страницу. Строки храним по (product, id): повтор обновляет прежнюю (например, отметку возврата).
Вход помнит 90 дней — у нас история копится дольше; раз в час перечитываем всё (возвраты старых покупок).
Сводки — по дням, база пользователей и подписки VPN — раз в 2 минуты (вход пересчитывает их так же).
Ключ — только в заголовке Authorization и только на сервере; перенаправления не выполняем.
Имена и ники покупателей храним для страницы, в журнал не пишем.
"""
import datetime as dt
import json
import logging
import math
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .client import ApiError, AuthError

log = logging.getLogger("live")

PRODUCTS = {"ai": "smartAIbot", "vpn": "BuddyVPN"}
SECTIONS = ("payments", "daily", "overview", "subscriptions")
WAIT = 25                 # сколько вход держит запрос оплат без изменений
PAGE = 200
AGG_EVERY = 120
FULL_EVERY = 3600
DAILY_DAYS = 35
RETRY_AUTH = 3600         # ключ не принят — не стучимся час и ничего не повторяем
RETRY_MAX = 300
LAST_ROWS = 12
PULSE_MINUTES = 15        # кометы на главном экране — только свежие оплаты (догрузка старых не прилетает)
PULSE_ROWS = 12
MOSCOW = dt.timezone(dt.timedelta(hours=3))
FMT = "%Y-%m-%d %H:%M:%S"

DAY = re.compile(r"^\d{4}-\d\d-\d\d$")
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$")
CURRENCY = re.compile(r"^[A-Z_]{2,12}$")
USERNAME = re.compile(r"^[A-Za-z0-9_]{1,32}$")
DIGITS = re.compile(r"^\d{1,20}$")
DAILY_COUNTS = ("registrations", "inviters", "invited", "payments", "payers", "first_purchases", "refunded_orders",
                "active", "writers", "generations", "completed", "subscriptions_created")
OVERVIEW_COUNTS = ("users", "active_plans", "blocked", "active_24h", "active_7d", "active_30d", "trial_used",
                   "unexpired_paid_or_granted", "unexpired_trials", "expired")

SCHEMA = """
CREATE TABLE IF NOT EXISTS live_payments(
  product TEXT NOT NULL, id TEXT NOT NULL, paid_at TEXT NOT NULL, day TEXT NOT NULL, refunded INTEGER NOT NULL,
  title TEXT, amount REAL, currency TEXT, method TEXT, purchase_no INTEGER,
  telegram_id TEXT, username TEXT, first_name TEXT,
  PRIMARY KEY(product, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS live_payments_time ON live_payments(product, paid_at);
CREATE TABLE IF NOT EXISTS live_daily(product TEXT NOT NULL, day TEXT NOT NULL, data TEXT NOT NULL,
  PRIMARY KEY(product, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS live_meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
"""
COLS = ("id", "paid_at", "day", "refunded", "title", "amount", "currency", "method", "purchase_no",
        "telegram_id", "username", "first_name")


# ---- проверка того, что пришло со входа ----

def _text(value, limit):
    if not isinstance(value, str):
        return None
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())[:limit]
    return out or None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) and out >= 0 else None


def _count(value):
    out = _number(value)
    return int(out) if out is not None else None


def utc(stamp):
    """'2026-12-16T08:14:32.284+00:00' → '2026-12-16 08:14:32' по UTC; не дата — ValueError."""
    if not isinstance(stamp, str) or not STAMP.match(stamp):
        raise ValueError("не дата: %r" % (stamp,))
    # Доли секунды отбрасываем: Python до 3.11 не разбирает их, если знаков не 3 и не 6 (а вход шлёт и «.28»)
    when = dt.datetime.fromisoformat(re.sub(r"\.\d+", "", stamp).replace("Z", "+00:00"))
    return when.astimezone(dt.timezone.utc).strftime(FMT)


def clean_payment(row):
    """Строка оплаты → кортеж по COLS; непонятная строка — None."""
    if not isinstance(row, dict):
        return None
    pid = _text(row.get("id"), 100)
    day = row.get("day")
    try:
        paid = utc(row.get("paid_at"))
    except ValueError:
        return None
    if not pid or not isinstance(day, str) or not DAY.match(day):
        return None
    currency = row.get("currency") if isinstance(row.get("currency"), str) and CURRENCY.match(row["currency"]) else None
    tg = row.get("telegram_id")
    tg = str(tg) if isinstance(tg, (str, int)) and not isinstance(tg, bool) and DIGITS.match(str(tg)) else None
    username = row.get("username") if isinstance(row.get("username"), str) and USERNAME.match(row["username"]) else None
    purchase = _count(row.get("purchase_no"))
    return (pid, paid, day, 1 if row.get("refunded") is True else 0,
            _text(row.get("title"), 60) or _text(row.get("item"), 60), _number(row.get("amount")), currency,
            _text(row.get("method"), 30), purchase if purchase else None, tg, username, _text(row.get("first_name"), 64))


def clean_daily(row):
    """Строка «по дням» → (день, словарь известных счётчиков и сумм по валютам); непонятная — None."""
    if not isinstance(row, dict) or not isinstance(row.get("day"), str) or not DAY.match(row["day"]):
        return None
    out = {k: _count(row[k]) for k in DAILY_COUNTS if k in row and _count(row[k]) is not None}
    amounts = row.get("amounts") if isinstance(row.get("amounts"), dict) else {}
    out["amounts"] = {cur: _number(v) for cur, v in amounts.items()
                      if isinstance(cur, str) and CURRENCY.match(cur) and _number(v) is not None}
    return row["day"], out


def clean_overview(row):
    if not isinstance(row, dict):
        return {}
    return {k: _count(row[k]) for k in OVERVIEW_COUNTS if k in row and _count(row[k]) is not None}


def clean_subscriptions(rows):
    out = []
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, dict) and _text(row.get("tariff"), 40):
            out.append({"tariff": _text(row["tariff"], 40), "trial": row.get("trial") is True,
                        **{k: _count(row.get(k)) or 0 for k in ("total", "unexpired", "expiring_7d")}})
    return out[:30]


# ---- вход ----

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправления не выполняем: иначе ключ из заголовка ушёл бы на другой адрес."""

    def redirect_request(self, *args, **kwargs):
        return None


class LiveClient:
    def __init__(self, url, key, timeout=WAIT + 15):
        self.url = url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def read(self, product, section, **params):
        if product not in PRODUCTS or section not in SECTIONS:
            raise ValueError("нет такого раздела")
        query = urllib.parse.urlencode({"product": product, "section": section,
                                        **{k: v for k, v in params.items() if v is not None}})
        req = urllib.request.Request(self.url + "?" + query, headers={
            "Authorization": "Bearer " + self.key, "Accept": "application/json", "User-Agent": "buddy-dashboard/1.0"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = resp.read(5_000_000)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthError(exc.code, "ключ проектов не принят")
            raise ApiError(exc.code, "вход проектов ответил %s" % exc.code)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiError(0, "нет связи со входом проектов: %s" % exc)
        try:
            out = json.loads(body.decode("utf-8"))
        except ValueError:
            raise ApiError(0, "вход проектов ответил не JSON")
        if not isinstance(out, dict):
            raise ApiError(0, "вход проектов ответил не объект")
        return out


# ---- фоновое чтение и хранение ----

class Live:
    def __init__(self, db_path, client):
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()
        self.client = client
        self.version = 0
        self.status = {p: {"state": "wait", "error": None, "as_of": None} for p in PRODUCTS}
        self.stop_event = threading.Event()
        self._lock = threading.Lock()

    def start(self):
        for product in PRODUCTS:
            threading.Thread(target=self._run, args=(product,), name="live-" + product, daemon=True).start()

    def _run(self, product):
        revision, agg_at, full_at, backoff = None, 0.0, 0.0, 5
        while not self.stop_event.is_set():
            try:
                if time.time() >= full_at:
                    revision = self._load_all(product)
                    full_at = time.time() + FULL_EVERY
                if time.time() >= agg_at:
                    self._aggregates(product)
                    agg_at = time.time() + AGG_EVERY
                page = self.client.read(product, "payments", limit=PAGE, revision=revision, wait=WAIT)
                if not page.get("unchanged"):
                    self.save_payments(product, page.get("rows"))
                    revision = page.get("revision") if isinstance(page.get("revision"), str) else None
                self._ok(product, page.get("as_of"))
                backoff = 5
            except AuthError:
                self._fail(product, "ключ не принят — следующая попытка через час")
                log.error("%s: ключ проектов не принят, пауза на час", product)
                self.stop_event.wait(RETRY_AUTH)
            except Exception as exc:  # фоновый поток не должен умирать
                self._fail(product, str(exc)[:200])
                log.warning("%s: %s", product, exc)
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, RETRY_MAX)

    def _ok(self, product, as_of):
        self.status[product] = {"state": "live", "error": None,
                                "as_of": as_of if isinstance(as_of, str) and STAMP.match(as_of) else None}

    def _fail(self, product, text):
        self.status[product] = dict(self.status[product], state="error", error=text)

    def _load_all(self, product):
        """Вся история входа (90 дней) одной версией. Если по ходу пришла оплата — ApiError, повторим."""
        page = self.client.read(product, "payments", limit=PAGE)
        rows, version = list(page.get("rows") or []), page.get("revision")
        while page.get("next_offset") is not None:
            page = self.client.read(product, "payments", limit=PAGE, offset=int(page["next_offset"]))
            if page.get("revision") != version:
                raise ApiError(0, "список оплат обновился по ходу чтения")
            rows += page.get("rows") or []
        self.save_payments(product, rows)
        return version if isinstance(version, str) else None

    def save_payments(self, product, rows):
        """Сохраняет оплаты (повтор обновляет прежнюю строку). Возвращает, сколько строк изменилось."""
        tuples = [t for t in (clean_payment(r) for r in rows or ()) if t]
        if not tuples:
            return 0
        with self._lock:
            before = self.db.total_changes
            self.db.executemany(
                "INSERT INTO live_payments(product,%s) VALUES(?,%s) ON CONFLICT(product,id) DO UPDATE SET %s "
                "WHERE (%s) IS NOT (%s)" % (
                    ",".join(COLS), ",".join("?" * len(COLS)),
                    ",".join("%s=excluded.%s" % (c, c) for c in COLS[1:]),
                    ",".join(COLS[1:]), ",".join("excluded." + c for c in COLS[1:])),
                [(product,) + t for t in tuples])
            self.db.commit()
            changed = self.db.total_changes - before
        if changed:
            self.version += 1
        return changed

    def save_aggregates(self, product, daily, overview, subscriptions=None):
        with self._lock:
            for day, data in (d for d in (clean_daily(r) for r in daily or ()) if d):
                self.db.execute("INSERT INTO live_daily(product,day,data) VALUES(?,?,?) "
                                "ON CONFLICT(product,day) DO UPDATE SET data=excluded.data",
                                (product, day, json.dumps(data, ensure_ascii=False)))
            extra = {"overview": clean_overview(overview)}
            if subscriptions is not None:
                extra["subscriptions"] = clean_subscriptions(subscriptions)
            self.db.execute("INSERT INTO live_meta(key,value) VALUES(?,?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            ("extra_" + product, json.dumps(extra, ensure_ascii=False)))
            self.db.commit()
        self.version += 1

    def _aggregates(self, product):
        daily = self.client.read(product, "daily", limit=DAILY_DAYS).get("rows")
        overview = (self.client.read(product, "overview").get("rows") or [None])[0]
        subs = self.client.read(product, "subscriptions", limit=PAGE).get("rows") if product == "vpn" else None
        self.save_aggregates(product, daily, overview, subs)


# ---- для страницы ----

def _sums(con, product, day, until=None):
    """Оплаты дня (по Москве) без возвращённых; until — только до этого момента UTC (вчера к этому времени)."""
    where, args = "product=? AND day=? AND refunded=0", [product, day]
    if until:
        where += " AND paid_at<=?"
        args.append(until)
    n, payers, first = con.execute("SELECT COUNT(*), COUNT(DISTINCT telegram_id), SUM(purchase_no=1) "
                                   "FROM live_payments WHERE " + where, args).fetchone()
    amounts = con.execute("SELECT currency, SUM(amount) FROM live_payments WHERE " + where +
                          " AND currency IS NOT NULL GROUP BY currency", args)
    return {"payments": n, "payers": payers, "first": first or 0,
            "amounts": {cur: round(total or 0, 2) for cur, total in amounts}}


def report(con, product, status, now=None):
    """Сводка проекта для страницы: сегодня, вчера к этому времени, по дням, база и последние оплаты."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(MOSCOW).date()
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    same_time = (now - dt.timedelta(days=1)).astimezone(dt.timezone.utc).strftime(FMT)
    daily = [dict(json.loads(data), day=day) for day, data in con.execute(
        "SELECT day, data FROM live_daily WHERE product=? ORDER BY day DESC LIMIT 30", (product,))][::-1]
    extra = con.execute("SELECT value FROM live_meta WHERE key=?", ("extra_" + product,)).fetchone()
    last = [dict(zip(("paid_at", "title", "amount", "currency", "method", "purchase_no", "refunded", "username",
                      "first_name"), r)) for r in con.execute(
        "SELECT paid_at, title, amount, currency, method, purchase_no, refunded, username, first_name "
        "FROM live_payments WHERE product=? ORDER BY paid_at DESC LIMIT ?", (product, LAST_ROWS))]
    return dict(status, product=product, name=PRODUCTS[product], today=_sums(con, product, today.isoformat()),
                yesterday_same=_sums(con, product, yesterday, same_time), daily=daily, last=last,
                **(json.loads(extra[0]) if extra else {}))


def pulse(con, now=None):
    """Для главного экрана: оплаты проектов за последние минуты (кометы) и суммы за сегодня по валютам.

    Без имён и ников: глобусу нужны только проект, номер, сумма и валюта. Возвраты не показываем.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(MOSCOW).date().isoformat()
    since = (now - dt.timedelta(minutes=PULSE_MINUTES)).astimezone(dt.timezone.utc).strftime(FMT)
    feed = []
    for product in PRODUCTS:
        feed += [dict(zip(("product", "id", "paid_at", "amount", "currency"), r)) for r in con.execute(
            "SELECT product, id, paid_at, amount, currency FROM live_payments "
            "WHERE product=? AND paid_at>=? AND refunded=0 ORDER BY paid_at DESC LIMIT ?",
            (product, since, PULSE_ROWS))]
    feed.sort(key=lambda row: row["paid_at"], reverse=True)
    return {"feed": feed[:PULSE_ROWS], "today": {p: _sums(con, p, today)["amounts"] for p in PRODUCTS}}
