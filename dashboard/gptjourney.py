"""Путь каждого человека в GPT-боте, его заказы и генерации, письма, которые бот отправляет сам, и сводки входа.

Разделы входа Green Live (только чтение; появились в декабре 2026):
  people      — по каждому: откуда пришёл, кто пригласил, когда заблокировал бота, сколько действий и дней активности,
                когда впервые нажал меню, подарок и оплату, когда впервые упёрся в стену лимита; сколько запросов, сколько
                удалось, сорвалось и отменено, по видам (чат, картинки, видео, голос, музыка), сколько токенов списано,
                сколько заказов (и сколько висит неоплаченных), покупок и денег. Счётчики — за период: берём всё, что вход
                помнит (WINDOW_DAYS, но не раньше начала событий EVENTS_SINCE);
  orders      — каждый заказ, и неоплаченный: что, каким способом, сколько, статус, за сколько секунд оплатил;
  generations — каждый запуск: задача, модель, статус, причина сбоя, чем оплачен, сколько стоил, доставлен ли.
                За длинный период вход отвечает «слишком много строк» — читаем день за днём (тяжёлый день — по задачам);
  reminders   — письма, которые бот отправляет сам (d1-all, d4-photo, d10-alive, t-3days, t-last): по дням, а с user —
                по одному человеку. По одному читаем только тех, кого рассылка GPT выбрала сегодня (gpt_letters): если бот
                сам писал человеку за последние BOT_REST_DAYS дней, наше сообщение не уходит (sender._hold);
  остальные   — сводки (воронка по источникам, когорты, подарок, оплата, сбои, события и действия по дням, своя система
                возврата бота «в тени»): храним строки как есть в gpt_stats, по дням копится история.
Переписку вход не отдаёт. Время — в часах бота звёзд (как gpt_people). Имён и ников здесь нет.
"""
import datetime as dt
import json
import logging
import re
import time

from .client import ApiError
from .gptpeople import WINDOW_DAYS, _flag, _when
from .live import DAY, DIGITS, STAMP, _count, _number, _text

log = logging.getLogger("gpt")

EVENTS_SINCE = dt.date(2026, 11, 2)   # с этого дня вход пишет события (events_available_since)
PAGE = 200
MAX_PAGES = 600
PAUSE = 0.3                # секунд между запросами: вход не наш, не торопим его
EVERY = 3 * 3600           # путь людей, генерации и сводки — перечитывать
ORDERS_EVERY = 10 * 60     # свежие заказы (брошенные оплаты) — чаще
ORDERS_FRESH_DAYS = 2
STATS_DAYS = 30            # сводки по дням — за столько дней (раньше — уже сохранены)
BOT_REST_DAYS = 7          # бот сам писал человеку за столько дней — наше сообщение не шлём (как winback.REST_DAYS)
LETTER_DAYS = 30           # письма бота человеку — за столько дней
LETTERS_BATCH = 100        # за один проход проверяем столько человек
TASKS = ("chat", "image", "video", "music", "voice")
CODE = re.compile(r"^[\w().:+/ #-]{1,80}$")
PRIVATE = {"telegram_id", "user", "user_id", "inviter_id", "username", "first_name", "last_name", "name"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS gpt_journey(
  user_id INTEGER PRIMARY KEY, source TEXT, inviter INTEGER, new_user INTEGER, blocked TEXT,
  actions INTEGER, active_days INTEGER, first_action TEXT, last_action TEXT, messages INTEGER, first_message TEXT,
  first_start TEXT, menu_click TEXT, gift_click TEXT, checkout_click TEXT, first_wall TEXT,
  refusals INTEGER, requests INTEGER, completed INTEGER, failed INTEGER, cancelled INTEGER,
  first_request TEXT, last_request TEXT, first_success TEXT, last_success TEXT,
  chats INTEGER, images INTEGER, videos INTEGER, voices INTEGER, music INTEGER,
  charged_tokens INTEGER, usd REAL, orders INTEGER, pending INTEGER, purchases INTEGER,
  first_paid TEXT, last_paid TEXT, paid_rub REAL, paid_xtr REAL, updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS gpt_journey_blocked ON gpt_journey(blocked);
CREATE TABLE IF NOT EXISTS gpt_orders(
  user_id INTEGER NOT NULL, opened_raw TEXT NOT NULL, method TEXT NOT NULL, product TEXT NOT NULL, opened TEXT NOT NULL,
  paid TEXT, refunded TEXT, status TEXT, confirmed INTEGER, quoted_rub REAL, paid_amount REAL, currency TEXT,
  credits INTEGER, recurring INTEGER, pay_seconds REAL, source TEXT,
  PRIMARY KEY(user_id, opened_raw, method, product)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS gpt_orders_opened ON gpt_orders(opened);
CREATE TABLE IF NOT EXISTS gpt_gens(
  user_id INTEGER NOT NULL, started_raw TEXT NOT NULL, task TEXT NOT NULL, model TEXT NOT NULL, day TEXT NOT NULL,
  at TEXT, status TEXT, failure TEXT, funding TEXT, billing TEXT, cost_tokens INTEGER, charged_tokens INTEGER, usd REAL,
  uploads INTEGER, fallback INTEGER, delivered TEXT, attempts INTEGER, queue_ms INTEGER, delivery_ms INTEGER,
  PRIMARY KEY(user_id, started_raw, task, model)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS gpt_gens_day ON gpt_gens(day);
CREATE TABLE IF NOT EXISTS gpt_letters(user_id INTEGER NOT NULL, day TEXT NOT NULL, letter TEXT NOT NULL,
  sent INTEGER, pressed INTEGER, PRIMARY KEY(user_id, day, letter)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS gpt_letter_checks(user_id INTEGER PRIMARY KEY, checked TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS gpt_stats(section TEXT NOT NULL, bucket TEXT NOT NULL, key TEXT NOT NULL, data TEXT NOT NULL,
  PRIMARY KEY(section, bucket, key)) WITHOUT ROWID;
"""

# (столбец у нас, поле входа, вид) — вид: when (время → часы бота), count, num, code, flag, tg (Telegram ID)
JOURNEY = (("source", "source", "code"), ("inviter", "inviter_id", "tg"), ("new_user", "new_user", "flag"),
           ("blocked", "blocked_at", "when"), ("actions", "actions", "count"), ("active_days", "active_days", "count"),
           ("first_action", "first_action", "when"), ("last_action", "last_action", "when"),
           ("messages", "messages", "count"), ("first_message", "first_message", "when"),
           ("first_start", "first_start", "when"), ("menu_click", "menu_click", "when"),
           ("gift_click", "gift_click", "when"), ("checkout_click", "checkout_click", "when"),
           ("first_wall", "first_wall", "when"), ("refusals", "refusals", "count"), ("requests", "requests", "count"),
           ("completed", "completed", "count"), ("failed", "failed", "count"), ("cancelled", "cancelled", "count"),
           ("first_request", "first_request", "when"), ("last_request", "last_request", "when"),
           ("first_success", "first_success", "when"), ("last_success", "last_success", "when"),
           ("chats", "chats", "count"), ("images", "images", "count"), ("videos", "videos", "count"),
           ("voices", "voices", "count"), ("music", "music", "count"), ("charged_tokens", "charged_tokens", "count"),
           ("usd", "known_usd", "num"), ("orders", "recorded_orders", "count"), ("pending", "pending", "count"),
           ("purchases", "purchases", "count"), ("first_paid", "first_paid", "when"), ("last_paid", "last_paid", "when"),
           ("paid_rub", "paid_rub", "num"), ("paid_xtr", "paid_xtr", "num"))
ORDERS = (("opened", "opened", "when"), ("paid", "paid", "when"), ("refunded", "refunded", "when"),
          ("status", "status", "code"), ("confirmed", "confirmed", "flag"), ("quoted_rub", "quoted_rub", "num"),
          ("paid_amount", "paid_amount", "num"), ("currency", "currency", "code"), ("credits", "credits", "count"),
          ("recurring", "recurring", "flag"), ("pay_seconds", "payment_seconds", "num"), ("source", "source", "code"))
GENS = (("at", "started", "when"), ("status", "status", "code"), ("failure", "failure", "code"),
        ("funding", "funding", "code"), ("billing", "billing", "code"), ("cost_tokens", "cost_tokens", "count"),
        ("charged_tokens", "charged_tokens", "count"), ("usd", "known_usd", "num"), ("uploads", "uploads", "count"),
        ("fallback", "fallback", "flag"), ("delivered", "delivered", "when"), ("attempts", "attempts", "count"),
        ("queue_ms", "queue_ms", "count"), ("delivery_ms", "delivery_ms", "count"))
# Сводки: раздел → (поле дня или None — снимок за период, поля ключа строки, принимает ли from/to)
STATS = {"reminders": ("bucket", ("letter", "free"), True), "events": ("bucket", ("action",), True),
         "failures": ("bucket", ("task", "model", "failure", "billing", "funding"), True),
         "checkout": ("bucket", ("method", "product"), True), "gifts": ("bucket", (), True),
         "cohorts": ("day", (), True), "funnel": (None, ("source",), True),
         "actions": ("day", ("action",), False),
         "retention": ("day", ("kind", "segment", "source", "variant", "hour", "scope"), False),
         "sources": (None, ("source",), False)}


# ---- проверка того, что пришло со входа ----

def _tg(value):
    value = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    return int(value) if DIGITS.match(value) and int(value) > 0 else None


def _code(value, limit=80):
    value = _text(value, limit)
    return value if value and CODE.match(value) else None


def _value(kind, value, shift):
    if kind == "when":
        return _when(value, shift)
    if kind == "count":
        return _count(value)
    if kind == "num":
        return _number(value)
    if kind == "flag":
        return _flag(value)
    if kind == "tg":
        return _tg(value)
    return _code(value)


def _fields(row, spec, shift):
    return tuple(_value(kind, row.get(name), shift) for _, name, kind in spec)


def clean_journey(row, shift):
    """Строка раздела people → (user_id, …по JOURNEY); без Telegram ID — None."""
    uid = _tg(row.get("telegram_id")) if isinstance(row, dict) else None
    return (uid,) + _fields(row, JOURNEY, shift) if uid else None


def clean_order(row, shift):
    """Строка раздела orders → (user_id, opened_raw, method, product, …по ORDERS); непонятная — None."""
    if not isinstance(row, dict):
        return None
    uid, raw = _tg(row.get("telegram_id")), row.get("opened")
    if not uid or not isinstance(raw, str) or not STAMP.match(raw):
        return None
    return (uid, raw, _code(row.get("method")) or "", _code(row.get("product")) or "") + _fields(row, ORDERS, shift)


def clean_gen(row, day, shift):
    """Строка раздела generations → (user_id, started_raw, task, model, day, …по GENS); непонятная — None."""
    if not isinstance(row, dict):
        return None
    uid, raw = _tg(row.get("telegram_id")), row.get("started")
    if not uid or not isinstance(raw, str) or not STAMP.match(raw):
        return None
    return (uid, raw, _code(row.get("task")) or "", _code(row.get("model")) or "", day) + _fields(row, GENS, shift)


def _plain(row):
    """Строка сводки как есть, но только простые значения и без личного."""
    out = {}
    for key, value in row.items():
        if not isinstance(key, str) or key in PRIVATE or len(key) > 60:
            continue
        if isinstance(value, str):
            out[key] = _text(value, 600)
        elif value is None or isinstance(value, (bool, int, float)):
            out[key] = value
    return out


# ---- чтение входа ----

def first_day(today):
    return max(today - dt.timedelta(days=WINDOW_DAYS - 1), EVENTS_SINCE)


def _span(first, last):
    return {"from": first.isoformat(), "to": last.isoformat()}


def read_all(client, section, pause=None, stop=None, **params):
    """Все страницы раздела → (строки, шапка первой страницы без строк). pause None — PAUSE."""
    pause = PAUSE if pause is None else pause
    rows, head, offset = [], None, 0
    for _ in range(MAX_PAGES):
        if stop is not None and stop.is_set():
            break
        page = client.read("ai", section, limit=PAGE, offset=offset or None, **params)
        if head is None:
            head = {k: v for k, v in page.items() if k != "rows"}
        got = page.get("rows") if isinstance(page.get("rows"), list) else []
        rows += got
        nxt = page.get("next_offset")
        if not got or not isinstance(nxt, int) or isinstance(nxt, bool) or nxt <= offset:
            break
        offset = nxt
        if pause:
            time.sleep(pause)
    return rows, head or {}


def _unique(items):
    out, seen = [], set()
    for item in items:
        if item and item[:4] not in seen:
            seen.add(item[:4])
            out.append(item)
    return out


def fetch_people(client, today, shift, pause=None, stop=None):
    """Путь каждого за всё, что помнит вход → (строки, сколько всего у входа)."""
    rows, head = read_all(client, "people", pause, stop, **_span(first_day(today), today))
    out, seen = [], set()
    for item in (clean_journey(r, shift) for r in rows):
        if item and item[0] not in seen:
            seen.add(item[0])
            out.append(item)
    return out, _count(head.get("total"))


def fetch_orders(client, first, today, shift, pause=None, stop=None):
    rows, _ = read_all(client, "orders", pause, stop, **_span(first, today))
    return _unique(clean_order(r, shift) for r in rows)


def fetch_gens_day(client, day, shift, pause=None, stop=None):
    """Генерации одного дня; тяжёлый день («слишком много строк») — по задачам; не вышло и так — пропускаем день."""
    try:
        rows, _ = read_all(client, "generations", pause, stop, **_span(day, day))
    except ApiError as exc:
        if exc.status != 400:
            raise
        rows = []
        for task in TASKS:
            try:
                part, _ = read_all(client, "generations", pause, stop, task=task, **_span(day, day))
            except ApiError as again:
                if again.status != 400:
                    raise
                log.warning("ai: генерации %s (%s): вход не отдаёт — пропускаю", day, task)
                continue
            rows += part
    return _unique(clean_gen(r, day.isoformat(), shift) for r in rows)


def fetch_stats(client, today, pause=None, stop=None):
    """Сводки → {раздел: строки}. Раздел, которого вход не отдаёт (400), пропускаем."""
    pause = PAUSE if pause is None else pause
    out = {}
    for section, (_, _, dated) in STATS.items():
        if stop is not None and stop.is_set():
            break
        params = _span(max(today - dt.timedelta(days=STATS_DAYS - 1), EVENTS_SINCE), today) if dated else {}
        try:
            rows, _ = read_all(client, section, pause, stop, **params)
        except ApiError as exc:
            if exc.status != 400:
                raise
            log.warning("ai: сводка %s: вход не отдаёт", section)
            continue
        out[section] = [_plain(r) for r in rows if isinstance(r, dict)]
        if pause:
            time.sleep(pause)
    return out


def fetch_letters(client, uid, today):
    """Письма бота одному человеку за LETTER_DAYS дней → [(день, письмо, отправлено, нажато)]."""
    page = client.read("ai", "reminders", user=uid, limit=PAGE,
                       **_span(today - dt.timedelta(days=LETTER_DAYS - 1), today))
    out = []
    for row in page.get("rows") or []:
        if isinstance(row, dict) and isinstance(row.get("bucket"), str) and DAY.match(row["bucket"]):
            letter = _code(row.get("letter"), 40)
            if letter:
                out.append((row["bucket"], letter, _count(row.get("sent")) or 0, _count(row.get("pressed")) or 0))
    return out


# ---- хранение (транзакцию закрывает вызывающий) ----

def _upsert(db, table, cols, keys, rows):
    if not rows:
        return
    rest = [c for c in cols if c not in keys]
    db.executemany("INSERT INTO %s(%s) VALUES(%s) ON CONFLICT(%s) DO UPDATE SET %s" % (
        table, ",".join(cols), ",".join("?" * len(cols)), ",".join(keys),
        ",".join("%s=excluded.%s" % (c, c) for c in rest)), rows)


def save_people(db, rows, now, total=None):
    cols = ("user_id",) + tuple(c for c, _, _ in JOURNEY) + ("updated",)
    _upsert(db, "gpt_journey", cols, ("user_id",), [tuple(r) + (now,) for r in rows])
    save_meta(db, "gpt_journey", {"at": now, "rows": len(rows), "total": total})


def save_orders(db, rows):
    cols = ("user_id", "opened_raw", "method", "product") + tuple(c for c, _, _ in ORDERS)
    _upsert(db, "gpt_orders", cols, cols[:4], rows)


def save_gens(db, rows, keep_from):
    cols = ("user_id", "started_raw", "task", "model", "day") + tuple(c for c, _, _ in GENS)
    _upsert(db, "gpt_gens", cols, cols[:4], rows)
    db.execute("DELETE FROM gpt_gens WHERE day<?", (keep_from.isoformat(),))


def save_stats(db, section, rows):
    """Строки сводки: по дням — заменяем пришедшие дни (старые копятся), снимок за период — целиком."""
    field, keys, _ = STATS[section]
    if field is None:
        db.execute("DELETE FROM gpt_stats WHERE section=?", (section,))
    else:
        days = sorted({r.get(field) for r in rows if isinstance(r.get(field), str) and DAY.match(r[field])})
        db.executemany("DELETE FROM gpt_stats WHERE section=? AND bucket=?", [(section, d) for d in days])
    out = []
    for row in rows:
        bucket = row.get(field) if field else ""
        if field and not (isinstance(bucket, str) and DAY.match(bucket)):
            continue
        out.append((section, bucket, "|".join(str(row.get(k, "")) for k in keys), json.dumps(row, ensure_ascii=False)))
    db.executemany("INSERT OR REPLACE INTO gpt_stats(section,bucket,key,data) VALUES(?,?,?,?)", out)


def save_letters(db, uid, rows, now):
    db.executemany("INSERT INTO gpt_letters(user_id,day,letter,sent,pressed) VALUES(?,?,?,?,?) "
                   "ON CONFLICT(user_id,day,letter) DO UPDATE SET sent=excluded.sent, pressed=excluded.pressed",
                   [(uid,) + tuple(r) for r in rows])
    db.execute("INSERT INTO gpt_letter_checks(user_id,checked) VALUES(?,?) "
               "ON CONFLICT(user_id) DO UPDATE SET checked=excluded.checked", (uid, now))


def save_meta(db, key, value):
    db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value, ensure_ascii=False)))


def meta(con, key):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    try:
        return json.loads(row[0]) if row else None
    except (TypeError, ValueError):
        return None


# ---- что из этого берёт рассылка ----

def unchecked(con, day, limit=LETTERS_BATCH):
    """Кого рассылка GPT выбрала сегодня (и кому ещё не писали и не решили), а писем бота сегодня не проверяли."""
    return [uid for (uid,) in con.execute(
        "SELECT DISTINCT w.user_id FROM winback w LEFT JOIN gpt_letter_checks c ON c.user_id=w.user_id "
        "WHERE w.day=? AND w.reason LIKE 'gpt\\_%' ESCAPE '\\' AND w.sent IS NULL AND w.skipped IS NULL "
        "AND (c.checked IS NULL OR c.checked<?) ORDER BY w.user_id LIMIT ?", (day, day, limit))]


def checked(con, uid, day):
    return con.execute("SELECT 1 FROM gpt_letter_checks WHERE user_id=? AND checked>=?", (uid, day)).fetchone() is not None


def bot_letter(con, uid, day):
    """Письмо, которое бот сам отправил человеку за последние BOT_REST_DAYS дней (по day), → (день, письмо) или None."""
    since = (dt.date.fromisoformat(day[:10]) - dt.timedelta(days=BOT_REST_DAYS - 1)).isoformat()
    return con.execute("SELECT day, letter FROM gpt_letters WHERE user_id=? AND day>=? AND sent>0 "
                       "ORDER BY day DESC LIMIT 1", (uid, since)).fetchone()


# Для sender: та же проверка внутри SQL по строке winback (контроль — так же, как те, кому пишем)
BOT_WROTE_SQL = ("EXISTS(SELECT 1 FROM gpt_letters l WHERE l.user_id=winback.user_id AND l.sent>0 "
                 "AND l.day>=date(winback.day, '-%d days'))" % (BOT_REST_DAYS - 1))
CHECKED_SQL = "EXISTS(SELECT 1 FROM gpt_letter_checks c WHERE c.user_id=winback.user_id AND c.checked>=winback.day)"


def blocked(con):
    """Кто заблокировал GPT-бот (по входу)."""
    try:
        return {uid for (uid,) in con.execute("SELECT user_id FROM gpt_journey WHERE blocked IS NOT NULL")}
    except Exception:     # таблицы ещё нет
        return set()


# ---- для страницы ----

def profile(con, user_id):
    """Путь человека, его заказы, последние генерации и письма бота — для карточки (или None)."""
    uid = int(user_id)
    try:
        row = con.execute("SELECT %s, updated FROM gpt_journey WHERE user_id=?"
                          % ",".join(c for c, _, _ in JOURNEY), (uid,)).fetchone()
        orders = con.execute(
            "SELECT opened, product, method, status, confirmed, quoted_rub, paid_amount, currency, credits, paid "
            "FROM gpt_orders WHERE user_id=? ORDER BY opened DESC LIMIT 10", (uid,)).fetchall()
        gens = con.execute("SELECT at, task, model, status, failure, funding, charged_tokens FROM gpt_gens "
                           "WHERE user_id=? ORDER BY at DESC LIMIT 10", (uid,)).fetchall()
        letters = con.execute("SELECT day, letter, pressed FROM gpt_letters WHERE user_id=? AND sent>0 "
                              "ORDER BY day DESC LIMIT 10", (uid,)).fetchall()
    except Exception:     # таблиц ещё нет
        return None
    if not (row or orders or gens or letters):
        return None
    out = dict(zip(tuple(c for c, _, _ in JOURNEY) + ("updated",), row)) if row else {}
    out.pop("inviter", None)
    out["invited"] = bool(row and row[1])
    out["orders_list"] = [dict(zip(("opened", "product", "method", "status", "confirmed", "rub", "paid_amount",
                                    "currency", "credits", "paid"), r)) for r in orders]
    out["gens"] = [dict(zip(("at", "task", "model", "status", "failure", "funding", "tokens"), r)) for r in gens]
    out["letters"] = [dict(zip(("day", "letter", "pressed"), r)) for r in letters]
    return out


def bot_mail(con, today, days=14):
    """Что GPT-бот рассылает сам (письма по дням) и его своя система возврата — для вкладки «Возвраты»."""
    since = (today - dt.timedelta(days=days - 1)).isoformat()
    letters = {}
    try:
        rows = con.execute("SELECT bucket, data FROM gpt_stats WHERE section='reminders' AND bucket>=?", (since,)).fetchall()
        shadow = con.execute("SELECT bucket, data FROM gpt_stats WHERE section='retention' AND bucket="
                             "(SELECT MAX(bucket) FROM gpt_stats WHERE section='retention')").fetchall()
    except Exception:     # таблицы ещё нет
        return None
    for day, data in rows:
        r = json.loads(data)
        name = r.get("letter") or "?"
        x = letters.setdefault(name, {"letter": name, "free": bool(r.get("free")), "sent": 0, "pressed": 0,
                                      "mature": 0, "succeeded": 0, "purchased": 0, "first": day, "last": day})
        for ours, theirs in (("sent", "sent"), ("pressed", "pressed_24h"), ("mature", "mature_24h"),
                             ("succeeded", "succeeded_24h"), ("purchased", "purchased_24h")):
            x[ours] += _count(r.get(theirs)) or 0
        x["first"], x["last"] = min(x["first"], day), max(x["last"], day)
    return {"days": days, "letters": sorted(letters.values(), key=lambda x: -x["sent"]),
            "retention": _shadow(shadow), "updated": (meta(con, "gpt_journey") or {}).get("at")}


def _shadow(rows):
    """Своя система возврата бота: режим, доля, сколько подходит и по сегментам — сколько человек и пример текста."""
    if not rows:
        return None
    out, segments = {"day": rows[0][0]}, {}
    for _, data in rows:
        r = json.loads(data)
        if r.get("kind") == "summary":
            out.update({k: r.get(k) for k in ("mode", "share", "eligible", "result_hours", "history_days")})
        elif r.get("kind") == "preview":
            key = (r.get("segment") or "?", r.get("variant") or "?")
            s = segments.setdefault(key, {"segment": key[0], "variant": key[1], "people": 0, "example": r.get("example")})
            s["people"] += _count(r.get("people")) or 0
    out["segments"] = sorted(segments.values(), key=lambda s: (s["segment"], s["variant"]))
    return out
