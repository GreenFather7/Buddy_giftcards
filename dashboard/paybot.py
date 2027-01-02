"""Buddy Pay (@Buddy_PayBot): PRO в музыкальных ботах — за созданного бота, за звёзды, по акции и промокодам.

Раз в 5 минут: сводка /stats?days=30 (вход сам кэширует её на 5 минут) и оплаты звёздами за 31 день из
/data/stars — в сводке по дням есть только их число, суммы по дням считаем сами (без админов и возвращённых).
Каждые LIVE_EVERY секунд — новые оплаты звёздами (после последнего номера): для комет и ленты главного экрана.
Время оплаты вход не отдаёт (только день), поэтому время оплаты — когда мы её увидели (точность — LIVE_EVERY).
Ключ — BUDDY_PAY_KEY, только в заголовке и только на сервере; перенаправления не выполняем.
Ключ не принят — пауза на час, ничего не повторяем (вход может закрыть адрес после череды неверных ключей).
На страницу личного не отдаём: из оплат берём только день, сумму и отметки; ID админов из сводки убираем.
"""
import datetime as dt
import json
import logging
import math
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .client import ApiError, AuthError

log = logging.getLogger("paybot")

EVERY = 300
RETRY_SOON = 120
RETRY_AUTH = 3600
DAYS = 30
STARS_PAGE = 20000
MAX_PAGES = 20
LIVE_EVERY = 5           # новые оплаты PRO звёздами — так часто (вход отдаёт их по номеру после последнего)
LIVE_KEEP_DAYS = 3
PULSE_MINUTES = 15        # кометы — только свежие оплаты
PULSE_ROWS = 12
FEED_MAX = 300
FMT = "%Y-%m-%d %H:%M:%S"
TITLES = {31: "PRO на месяц", 182: "PRO на полгода", 365: "PRO на год"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS live_meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pay_days(day TEXT PRIMARY KEY, payments INTEGER NOT NULL, stars REAL NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pay_live(id INTEGER PRIMARY KEY, seen TEXT NOT NULL, day TEXT NOT NULL, amount INTEGER NOT NULL,
  pro_days INTEGER, payer TEXT, gift INTEGER NOT NULL, backfill INTEGER NOT NULL, username TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS bot_days(day TEXT PRIMARY KEY, created INTEGER NOT NULL, deleted INTEGER NOT NULL,
  pro_granted INTEGER NOT NULL, pro_revoked INTEGER NOT NULL, clicks INTEGER NOT NULL, alive INTEGER) WITHOUT ROWID;
"""
BOT_DAY_FIELDS = (("created", "bots_created"), ("deleted", "bots_deleted"), ("pro_granted", "bot_pro_granted"),
                  ("pro_revoked", "bot_pro_revoked"), ("clicks", "start_clicks"))
BOT_HISTORY_DAYS = 400
CURSOR = "pay_live_after"
PAGE_LIVE = 200
SAVED = "paybot"
HIDDEN_KEYS = {"admins_excluded"}


def sanitize(value, depth=0):
    """Только простые значения разумного размера: строки — текстом до 80 знаков, списки — до 60 строк."""
    if depth > 5:
        return None
    if isinstance(value, dict):
        return {str(k)[:60]: sanitize(v, depth + 1) for k, v in list(value.items())[:80] if str(k) not in HIDDEN_KEYS}
    if isinstance(value, list):
        return [sanitize(v, depth + 1) for v in value[:60]]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())[:80]
    return None


def star_days(columns, rows):
    """Строки таблицы stars → {день: {"payments": n, "stars": сумма}} без админов и возвращённых."""
    try:
        i_day, i_amount = columns.index("date"), columns.index("amount")
    except (ValueError, AttributeError):
        raise ApiError(0, "Buddy Pay: в таблице оплат нет даты или суммы")
    i_admin = columns.index("is_admin") if "is_admin" in columns else None
    i_back = columns.index("refunded") if "refunded" in columns else None
    out = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < len(columns):
            continue
        day, amount = row[i_day], row[i_amount]
        if not isinstance(day, str) or len(day) < 10 or isinstance(amount, bool) or not isinstance(amount, (int, float)):
            continue
        if (i_admin is not None and row[i_admin] is True) or (i_back is not None and row[i_back] is True):
            continue
        slot = out.setdefault(day[:10], {"payments": 0, "stars": 0})
        slot["payments"] += 1
        slot["stars"] += amount
    return out


def live_rows(columns, rows):
    """Строки таблицы stars → оплаты для живой ленты: номер, день, звёзды, дни PRO, плательщик, подарок.
    Админов и возвращённые пропускаем; непонятные строки — тоже."""
    try:
        at = {name: columns.index(name) for name in ("id", "date", "amount")}
    except (ValueError, AttributeError):
        raise ApiError(0, "Buddy Pay: в таблице оплат нет номера, даты или суммы")
    col = lambda row, name: row[columns.index(name)] if name in columns else None
    out = []
    for row in rows:
        if not isinstance(row, list) or len(row) < len(columns):
            continue
        pid, day, amount = row[at["id"]], row[at["date"]], row[at["amount"]]
        if isinstance(pid, bool) or not isinstance(pid, int) or not isinstance(day, str) or len(day) < 10:
            continue
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0:
            continue
        if col(row, "is_admin") is True or col(row, "refunded") is True:
            continue
        payer = col(row, "payer_id") or col(row, "user_id")
        payer = str(payer) if isinstance(payer, int) and not isinstance(payer, bool) and payer > 0 else None
        days = col(row, "pro_days")
        out.append({"id": pid, "day": day[:10], "amount": int(amount), "payer": payer,
                    "pro_days": days if isinstance(days, int) and not isinstance(days, bool) else None,
                    "gift": col(row, "is_gift") is True})
    return out


def title(pro_days, gift):
    """«PRO на год», «PRO на 45 дн. · подарок»."""
    text = TITLES.get(pro_days) or ("PRO на %d дн." % pro_days if pro_days else "PRO")
    return text + (" · подарок" if gift else "")


def save_days(db, by_day):
    """Звёзды Pro по дням — копим у себя: вход отдаёт только последние 31 день, а «за всё время» не должно
    уменьшаться. Свежие дни перезаписываем (возвраты и поздние оплаты). Транзакцию закрывает вызывающий."""
    db.executemany("INSERT INTO pay_days(day,payments,stars) VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET "
                   "payments=excluded.payments, stars=excluded.stars",
                   [(day, int(v.get("payments") or 0), float(v.get("stars") or 0)) for day, v in (by_day or {}).items()
                    if isinstance(day, str) and len(day) == 10 and isinstance(v, dict)])


def _count(value):
    """Неотрицательное целое из сводки; всё прочее (строки, True, NaN, минус) — 0."""
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    return int(value) if ok else 0


def _is_day(value):
    try:
        return isinstance(value, str) and len(value) == 10 and dt.date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def alive_now(stats):
    """Сколько ботов людей живо сейчас: все статусы, кроме «удалён» (вход считает их за всё время)."""
    by_status = stats.get("bots_by_status_all_time")
    if not isinstance(by_status, dict):
        return None
    return sum(_count(v) for k, v in by_status.items() if k != "deleted")


def save_bot_days(db, stats):
    """Боты людей по дням — копим у себя: вход отдаёт 30 дней, а динамику хочется видеть дольше.
    Живых на конец дня считаем назад от «сейчас»: вчера = сегодня − (создано сегодня − удалено сегодня).
    Первый день окна входа неполный (окно начинается посреди суток) — его не пишем, чтобы не испортить
    сохранённый полный. Транзакцию закрывает вызывающий."""
    days = sorted((d for d in (stats.get("by_day") or []) if isinstance(d, dict) and _is_day(d.get("day"))),
                  key=lambda d: d["day"])
    partial = str(stats.get("since") or "")[:10]
    alive, rows = alive_now(stats), []
    for d in reversed(days):
        counts = [_count(d.get(src)) for _, src in BOT_DAY_FIELDS]
        if d["day"] != partial:
            rows.append((d["day"], *counts, alive))
        if alive is not None:
            alive = max(0, alive - counts[0] + counts[1])
    cols = [name for name, _ in BOT_DAY_FIELDS] + ["alive"]
    db.executemany("INSERT INTO bot_days(day,%s) VALUES(?,%s) ON CONFLICT(day) DO UPDATE SET %s" % (
        ",".join(cols), ",".join("?" * len(cols)), ", ".join("%s=excluded.%s" % (c, c) for c in cols)), rows)


def bot_history(con, limit=BOT_HISTORY_DAYS):
    """История ботов людей для страницы: последние limit дней, от ранних к поздним."""
    cols = ["day"] + [name for name, _ in BOT_DAY_FIELDS] + ["alive"]
    rows = con.execute("SELECT %s FROM bot_days ORDER BY day DESC LIMIT ?" % ",".join(cols), (limit,)).fetchall()
    return [dict(zip(cols, r)) for r in reversed(rows)]


MOSCOW = dt.timezone(dt.timedelta(hours=3))


def day_stars(con, day):
    """Звёзды Pro за сутки по Москве; дня нет в базе — 0."""
    row = con.execute("SELECT stars FROM pay_days WHERE day=?", (day,)).fetchone()
    return row[0] if row else 0


def pulse(con, rate, now=None):
    """Pro (Buddy Pay) для главного экрана: звёзды сегодня, вчера, неделю назад и за всё время — и в рублях по курсу звезды.
    Время оплат вход не отдаёт (только день), поэтому «к этому часу» — звёзды того дня в той же доле суток."""
    now = now or dt.datetime.now(dt.timezone.utc)
    local = now.astimezone(MOSCOW)
    today, yesterday, week = ((local.date() - dt.timedelta(days=ago)).isoformat() for ago in (0, 1, 7))
    day = dict(con.execute("SELECT day, stars FROM pay_days WHERE day IN (?, ?, ?)", (today, yesterday, week)).fetchall())
    total = con.execute("SELECT COALESCE(SUM(stars), 0) FROM pay_days").fetchone()[0]
    share = (local.hour * 60 + local.minute) / 1440
    stars = {"today": day.get(today, 0), "yesterday": day.get(yesterday, 0), "week": day.get(week, 0), "total": total}
    stars.update(yesterday_same=round(stars["yesterday"] * share), week_same=round(stars["week"] * share))
    comets, rows = live_feed(con, rate, now)
    return {"stars": stars, "rub": {k: round(v * rate, 2) for k, v in stars.items()}, "feed": comets, "rows": rows}


def live_feed(con, rate, now):
    """Оплаты Pro для комет (последние PULSE_MINUTES минут) и для ленты за сегодня — в том же виде, что у GPT и VPN.
    Оплаты, которые были до первого запуска (backfill), в ленту не идут: их время неизвестно."""
    since = (now - dt.timedelta(minutes=PULSE_MINUTES)).astimezone(dt.timezone.utc).strftime(FMT)
    today = now.astimezone(MOSCOW).date().isoformat()
    comets = [{"product": "pro", "id": str(pid), "paid_at": seen, "amount": amount, "currency": "XTR"}
              for pid, seen, amount in con.execute(
                  "SELECT id, seen, amount FROM pay_live WHERE backfill=0 AND seen>=? ORDER BY seen DESC LIMIT ?",
                  (since, PULSE_ROWS))]
    rows = [{"product": "pro", "id": str(pid), "ts": ts, "title": title(days, gift), "amount": amount, "currency": "XTR",
             "purchase_no": None, "telegram_id": payer, "username": username, "first_name": name,
             "rub": round(amount * rate)}
            for pid, ts, amount, days, gift, payer, username, name in con.execute(
                "SELECT id, strftime('%Y-%m-%d %H:%M:%S', seen, '+3 hours'), amount, pro_days, gift, payer, username, name "
                "FROM pay_live WHERE backfill=0 AND day=? ORDER BY seen DESC LIMIT ?", (today, FEED_MAX))]
    return comets, rows


def add_to_pulse(projects, pro):
    """Pro — в общую сумму проектов главного экрана, в столбики под ней, в кометы и в ленту (как оплата звёздами)."""
    rub = projects["rub"]
    for key in ("today", "yesterday_same", "yesterday", "week_same", "week", "total"):
        rub[key] = round(rub[key] + pro["rub"][key], 2)
    projects["today"]["pro"] = {"XTR": pro["stars"]["today"]}
    projects["feed"] = sorted(projects.get("feed", []) + pro.get("feed", []), key=lambda r: r["paid_at"],
                              reverse=True)[:PULSE_ROWS]
    projects["rows"] = sorted(projects.get("rows", []) + pro.get("rows", []), key=lambda r: r["ts"], reverse=True)
    projects["pro"] = {"stars": pro["stars"], "rub": pro["rub"]}
    return projects


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправления не выполняем: иначе ключ из заголовка ушёл бы на другой адрес."""

    def redirect_request(self, *args, **kwargs):
        return None


class PayClient:
    def __init__(self, base, key, timeout=60):
        self.base = base.rstrip("/")
        self.key = key
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _fetch(self, path, **params):
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        req = urllib.request.Request(self.base + path + ("?" + query if query else ""), headers={
            "Authorization": "Bearer " + self.key, "Accept": "application/json", "User-Agent": "buddy-dashboard/1.0"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = resp.read(20_000_000)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthError(exc.code, "ключ Buddy Pay не принят")
            raise ApiError(exc.code, "Buddy Pay ответил %s" % exc.code)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiError(0, "нет связи с Buddy Pay: %s" % exc)
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            raise ApiError(0, "Buddy Pay ответил не JSON")

    def get(self, path, **params):
        out = self._fetch(path, **params)
        if not isinstance(out, dict):
            raise ApiError(0, "Buddy Pay ответил не объект")
        return out

    def get_list(self, path, **params):
        """Как get, но ответ — список (так вход отдаёт /people)."""
        out = self._fetch(path, **params)
        return out if isinstance(out, list) else []


def people(client, ids):
    """Имена и ники по Telegram ID (вход отдаёт список); непонятное — пропускаем."""
    out = {}
    for start in range(0, len(ids), 200):
        answer = client.get_list("/people", ids=",".join(ids[start:start + 200]))
        for row in answer:
            if isinstance(row, dict) and isinstance(row.get("user_id"), int):
                name = row.get("name") if isinstance(row.get("name"), str) else None
                username = row.get("username") if isinstance(row.get("username"), str) else None
                out[str(row["user_id"])] = (sanitize(username) or None, sanitize(name) or None)
    return out


class PayBot:
    def __init__(self, db_path, client):
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
        # Пишут два потока через одно соединение — по очереди (_lock). И каждый раз «with self.db»: сбой отменяет запись.
        # Иначе она висит открытой до перезапуска, журнал базы не очищается и съедает весь диск (01.01.2027: 12 ГБ за ночь).
        self._lock = threading.Lock()
        self.client = client
        self.version = 0
        self.status = {"state": "wait", "error": None}
        row = self.db.execute("SELECT value FROM live_meta WHERE key=?", (SAVED,)).fetchone()
        self.saved = json.loads(row[0]) if row else None       # прошлая сводка переживает перезапуск
        if self.saved:                                          # дни Pro из прошлой сводки — сразу, до первого обновления
            save_days(self.db, self.saved.get("stars_by_day"))
            self.db.commit()
        self.stop_event = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name="paybot", daemon=True).start()
        threading.Thread(target=self._run_live, name="paybot-live", daemon=True).start()

    def _run_live(self):
        while not self.stop_event.is_set():
            try:
                self.poll()
                wait = LIVE_EVERY
            except AuthError:
                wait = RETRY_AUTH                # о ключе уже пишет сводка — тут просто ждём
            except Exception as exc:  # фоновый поток не должен умирать
                log.warning("Buddy Pay, новые оплаты: %s", exc)
                wait = RETRY_SOON
            self.stop_event.wait(wait)

    def poll(self, now=None):
        """Новые оплаты PRO звёздами — после последнего виденного номера; время — когда увидели.
        В первый раз берём сегодняшние как уже бывшие (backfill): их время неизвестно, комет по ним нет.
        Возвращает, сколько новых."""
        now = now or dt.datetime.now(dt.timezone.utc)
        today = now.astimezone(MOSCOW).date().isoformat()
        with self._lock:
            row = self.db.execute("SELECT value FROM live_meta WHERE key=?", (CURSOR,)).fetchone()
        first = row is None
        after = int(row[0]) if row and str(row[0]).isdigit() else 0
        if after:
            page = self.client.get("/data/stars", after=after, limit=PAGE_LIVE)
        else:                                   # номера ещё нет: сегодняшние (а их нет — ждём первую)
            page = self.client.get("/data/stars", **{"from": today, "limit": PAGE_LIVE})
        columns = page.get("columns") if isinstance(page.get("columns"), list) else []
        rows = [r for r in live_rows(columns, page.get("rows") or []) if r["id"] > after]
        with self._lock:
            known = {pid for (pid,) in self.db.execute("SELECT id FROM pay_live")} if not after else set()
        rows = [r for r in rows if r["id"] not in known]
        i_id = columns.index("id") if "id" in columns else None
        raw_ids = [r[i_id] for r in (page.get("rows") or []) if i_id is not None and isinstance(r, list)
                   and len(r) > i_id and isinstance(r[i_id], int) and not isinstance(r[i_id], bool)]
        top = max([after] + raw_ids)              # и мимо строк админов — чтобы не спрашивать их снова
        seen = now.astimezone(dt.timezone.utc).strftime(FMT)
        names = {} if first or not rows else people(self.client, sorted({r["payer"] for r in rows if r["payer"]}))
        with self._lock, self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO pay_live(id,seen,day,amount,pro_days,payer,gift,backfill,username,name) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                [(r["id"], seen, r["day"], r["amount"], r["pro_days"], r["payer"], 1 if r["gift"] else 0, 1 if first else 0)
                 + names.get(r["payer"], (None, None)) for r in rows])
            self.db.execute("INSERT INTO live_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (CURSOR, str(top)))
            self.db.execute("DELETE FROM pay_live WHERE day < ?",
                            ((now.astimezone(MOSCOW).date() - dt.timedelta(days=LIVE_KEEP_DAYS)).isoformat(),))
        fresh = 0 if first else len(rows)
        if fresh:
            self.version += 1
        return fresh

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.refresh()
                self.status = {"state": "live", "error": None}
                wait = EVERY
            except AuthError:
                self.status = {"state": "error", "error": "ключ не принят — следующая попытка через час"}
                log.error("ключ Buddy Pay не принят, пауза на час")
                wait = RETRY_AUTH
            except Exception as exc:  # фоновый поток не должен умирать
                self.status = {"state": "error", "error": str(exc)[:200]}
                log.warning("Buddy Pay: %s", exc)
                wait = RETRY_SOON
            self.stop_event.wait(wait)

    def _stars(self, since):
        columns, rows, after = None, [], None
        for _ in range(MAX_PAGES):
            page = self.client.get("/data/stars", **{"from": since, "limit": STARS_PAGE, "after": after})
            columns = page.get("columns") if isinstance(page.get("columns"), list) else columns
            rows += page.get("rows") or []
            after = page.get("next_after")
            if after is None:
                break
        return star_days(columns or [], rows)

    def refresh(self):
        stats = sanitize(self.client.get("/stats", days=DAYS))
        today = str(stats.get("server_time") or "")[:10]
        try:
            since = (dt.date.fromisoformat(today) - dt.timedelta(days=DAYS)).isoformat()
        except ValueError:
            raise ApiError(0, "Buddy Pay: непонятное время сервера")
        stars_by_day = self._stars(since)
        with self._lock, self.db:
            save_days(self.db, stars_by_day)
            save_bot_days(self.db, stats)
            saved = {"stats": stats, "stars_by_day": stars_by_day, "bot_days": bot_history(self.db), "fetched": time.time()}
            self.db.execute("INSERT INTO live_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (SAVED, json.dumps(saved, ensure_ascii=False)))
        self.saved = saved
        self.version += 1

    def state(self):
        """Для страницы: сводка, суммы звёзд по дням и как давно получены."""
        saved = self.saved or {}
        fetched = saved.get("fetched")
        return dict(self.status, name="Buddy Pay", stats=saved.get("stats"), stars_by_day=saved.get("stars_by_day") or {},
                    bot_days=saved.get("bot_days") or [], age=None if not fetched else round(time.time() - fetched))
