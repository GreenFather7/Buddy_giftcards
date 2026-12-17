"""Buddy Pay (@Buddy_PayBot): PRO в музыкальных ботах — за созданного бота, за звёзды, по акции и промокодам.

Раз в 5 минут: сводка /stats?days=30 (вход сам кэширует её на 5 минут) и оплаты звёздами за 31 день из
/data/stars — в сводке по дням есть только их число, суммы по дням считаем сами (без админов и возвращённых).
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
SCHEMA = """
CREATE TABLE IF NOT EXISTS live_meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pay_days(day TEXT PRIMARY KEY, payments INTEGER NOT NULL, stars REAL NOT NULL) WITHOUT ROWID;
"""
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


def save_days(db, by_day):
    """Звёзды Pro по дням — копим у себя: вход отдаёт только последние 31 день, а «за всё время» не должно
    уменьшаться. Свежие дни перезаписываем (возвраты и поздние оплаты). Транзакцию закрывает вызывающий."""
    db.executemany("INSERT INTO pay_days(day,payments,stars) VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET "
                   "payments=excluded.payments, stars=excluded.stars",
                   [(day, int(v.get("payments") or 0), float(v.get("stars") or 0)) for day, v in (by_day or {}).items()
                    if isinstance(day, str) and len(day) == 10 and isinstance(v, dict)])


MOSCOW = dt.timezone(dt.timedelta(hours=3))


def pulse(con, rate, now=None):
    """Pro (Buddy Pay) для главного экрана: звёзды сегодня, вчера и за всё время — и в рублях по курсу звезды.
    Время оплат вход не отдаёт (только день), поэтому «вчера к этому часу» — вчерашние звёзды в той же доле суток."""
    now = now or dt.datetime.now(dt.timezone.utc)
    local = now.astimezone(MOSCOW)
    today, yesterday = local.date().isoformat(), (local.date() - dt.timedelta(days=1)).isoformat()
    day = dict(con.execute("SELECT day, stars FROM pay_days WHERE day IN (?, ?)", (today, yesterday)).fetchall())
    total = con.execute("SELECT COALESCE(SUM(stars), 0) FROM pay_days").fetchone()[0]
    share = (local.hour * 60 + local.minute) / 1440
    stars = {"today": day.get(today, 0), "yesterday": day.get(yesterday, 0), "total": total}
    stars["yesterday_same"] = round(stars["yesterday"] * share)
    return {"stars": stars, "rub": {k: round(v * rate, 2) for k, v in stars.items()}}


def add_to_pulse(projects, pro):
    """Pro — в общую сумму проектов главного экрана и в столбики под ней (как оплата звёздами)."""
    rub = projects["rub"]
    for key in ("today", "yesterday_same", "yesterday", "total"):
        rub[key] = round(rub[key] + pro["rub"][key], 2)
    projects["today"]["pro"] = {"XTR": pro["stars"]["today"]}
    projects["pro"] = pro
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

    def get(self, path, **params):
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
            out = json.loads(body.decode("utf-8"))
        except ValueError:
            raise ApiError(0, "Buddy Pay ответил не JSON")
        if not isinstance(out, dict):
            raise ApiError(0, "Buddy Pay ответил не объект")
        return out


class PayBot:
    def __init__(self, db_path, client):
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.db.commit()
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
        self.saved = {"stats": stats, "stars_by_day": self._stars(since), "fetched": time.time()}
        self.db.execute("INSERT INTO live_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (SAVED, json.dumps(self.saved, ensure_ascii=False)))
        save_days(self.db, self.saved["stars_by_day"])
        self.db.commit()
        self.version += 1

    def state(self):
        """Для страницы: сводка, суммы звёзд по дням и как давно получены."""
        saved = self.saved or {}
        fetched = saved.get("fetched")
        return dict(self.status, name="Buddy Pay", stats=saved.get("stats"), stars_by_day=saved.get("stars_by_day") or {},
                    age=None if not fetched else round(time.time() - fetched))
