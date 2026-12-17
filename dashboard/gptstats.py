"""GPT (smartAIbot): лимиты и модели — разделы limits и models входа Green Live (только чтение).

Лимиты. Вход считает сводку за любой период (from/to): сколько людей упёрлись в бесплатные лимиты, в каких
задачах (чат, картинки, видео, музыка, голос), сколько раз бот отказал и сколько оплатили после первого упора;
и сколько бесплатно дают в неделю. Забираем сводку за каждый период страницы проекта вместе с первой страницей
людей — те, кто упёрся последним, сверху (вход отдаёт не больше PEOPLE_MAX за раз — больше и не храним).

Модели. Запросы по дням, задаче, модели и исходу (выполнен, ошибка, отменён), кредиты и себестоимость в долларах.
Копим у себя по дням (вход хранит недолго) и складываем за период сами.

Имена и ники упёршихся — только для страницы владельца (как у оплат); в журнал не пишутся.
"""
import datetime as dt
import json

from .client import ApiError
from .live import DAY, DIGITS, PERIODS, USERNAME, _count, _number, _text, utc

TASKS = ("chat", "image", "video", "music", "voice")
SUMMARY = ("registered", "hit", "not_hit", "refusals", "paid_after_first_hit")
PEOPLE_MAX = 200          # столько упёршихся вход отдаёт одной страницей (больше не принимает)
PAGE = 200
MODEL_DAYS = 7            # модели за столько дней перечитываем каждый раз (свежие дни ещё меняются)…
MODEL_FIRST_DAYS = 90     # …а в первый раз — всё, что вход помнит
MODEL_ROWS_MAX = 20000
MODEL_KEEP_DAYS = 400
MODELS_SHOWN = 40


def bounds(period, today):
    """Первый и последний день периода страницы проекта (по Москве)."""
    back, days = PERIODS[period]
    last = today - dt.timedelta(days=back)
    return last - dt.timedelta(days=days - 1), last


def _tasks(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {task: _count(raw.get(task)) or 0 for task in TASKS}


def _stamp(value):
    try:
        return utc(value)
    except ValueError:
        return None


def _day(value):
    return value if isinstance(value, str) and DAY.match(value) else None


def clean_person(row):
    """Строка «кто упёрся» → словарь для страницы; не упёрся или непонятная строка — None."""
    if not isinstance(row, dict) or row.get("hit_limit") is not True:
        return None
    tg = row.get("telegram_id")
    tg = str(tg) if isinstance(tg, (str, int)) and not isinstance(tg, bool) and DIGITS.match(str(tg)) else None
    if not tg:
        return None
    username = row.get("username") if isinstance(row.get("username"), str) and USERNAME.match(row["username"]) else None
    return {"telegram_id": tg, "username": username, "first_name": _text(row.get("first_name"), 64),
            "refusals": _count(row.get("refusals")) or 0, "by_task": _tasks(row.get("by_task")),
            "first_hit": _stamp(row.get("first_hit_at")), "last_hit": _stamp(row.get("last_hit_at")),
            "paid_after": row.get("paid_after_first_hit") is True, "payer": row.get("payer") is True,
            "payments": _count(row.get("payments_count")) or 0, "plan": _text(row.get("plan"), 20),
            "free_text_left": _count(row.get("free_text_left")), "free_photo_left": _count(row.get("free_photo_left")),
            "balance": _count(row.get("balance_tokens"))}


def clean_limits(page):
    """Ответ раздела limits → сводка, бесплатное в неделю и упёршиеся (свежие сверху); непонятный — None."""
    if not isinstance(page, dict) or not isinstance(page.get("summary"), dict):
        return None
    summary = page["summary"]
    free = page.get("weekly_free") if isinstance(page.get("weekly_free"), dict) else {}
    people = [p for p in (clean_person(r) for r in (page.get("rows") or [])[:PEOPLE_MAX]) if p]
    return {"from": _day(page.get("from")), "to": _day(page.get("to")), "week_start": _day(page.get("week_start")),
            "weekly_free": {"text": _count(free.get("text")), "photo": _count(free.get("photo"))},
            "summary": dict({k: _count(summary.get(k)) or 0 for k in SUMMARY}, by_task=_tasks(summary.get("hit_by_task"))),
            "people": people}


def clean_model(row):
    """Строка раздела models → (день, задача, модель, исход, запросов, людей, кредитов, $); непонятная — None."""
    if not isinstance(row, dict) or not _day(row.get("day")):
        return None
    kind, model, status = _text(row.get("type"), 20), _text(row.get("model"), 80), _text(row.get("status"), 20)
    requests = _count(row.get("requests"))
    if not kind or not model or not status or requests is None:
        return None
    return (row["day"], kind, model, status, requests, _count(row.get("users")) or 0, _count(row.get("credits")) or 0,
            _number(row.get("known_cost_usd")))


def fetch(client, product, today, first_time=False):
    """Со входа: сводки лимитов за каждый период страницы и строки моделей. → (лимиты по периодам, модели).
    Период, который вход не принимает (400), пропускаем; остальные ошибки — наверх."""
    iso = dt.date.isoformat
    limits = {}
    for period in PERIODS:
        first, last = bounds(period, today)
        try:
            page = client.read(product, "limits", limit=PEOPLE_MAX, **{"from": iso(first), "to": iso(last)})
        except ApiError as exc:
            if exc.status == 400:
                continue
            raise
        cleaned = clean_limits(page)
        if cleaned:
            limits[period] = cleaned
    since = today - dt.timedelta(days=(MODEL_FIRST_DAYS if first_time else MODEL_DAYS) - 1)
    rows, offset = [], 0
    while len(rows) < MODEL_ROWS_MAX:
        page = client.read(product, "models", limit=PAGE, offset=offset or None, **{"from": iso(since)})
        rows += page.get("rows") or []
        nxt = page.get("next_offset")
        if not isinstance(nxt, int) or nxt <= offset:
            break
        offset = nxt
    return limits, [m for m in (clean_model(r) for r in rows) if m]


def save(db, product, limits, models, today):
    """Сводки лимитов — целиком (как в последнем ответе), модели — по дням (повтор дня заменяет его строки).
    Транзакцию закрывает вызывающий."""
    if limits:
        db.execute("INSERT INTO live_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   ("limits_" + product, json.dumps(limits, ensure_ascii=False)))
    days = sorted({m[0] for m in models})
    if days:
        db.execute("DELETE FROM live_models WHERE product=? AND day BETWEEN ? AND ?", (product, days[0], days[-1]))
        db.executemany("INSERT OR REPLACE INTO live_models(product,day,type,model,status,requests,users,credits,cost) "
                       "VALUES(?,?,?,?,?,?,?,?,?)", [(product,) + m for m in models])
    db.execute("DELETE FROM live_models WHERE product=? AND day < ?",
               (product, (today - dt.timedelta(days=MODEL_KEEP_DAYS)).isoformat()))


def models_report(con, product, first, last):
    """Модели за период: по каждой (задача, модель) — запросов, выполнено, ошибок, отменено, людей (выполнили),
    кредитов и себестоимость; самые загруженные сверху."""
    by = {}
    for kind, model, status, requests, users, credits, cost in con.execute(
            "SELECT type, model, status, SUM(requests), SUM(users), SUM(credits), SUM(cost) FROM live_models "
            "WHERE product=? AND day BETWEEN ? AND ? GROUP BY 1, 2, 3", (product, first, last)):
        row = by.setdefault((kind, model), {"type": kind, "model": model, "requests": 0, "completed": 0, "failed": 0,
                                            "cancelled": 0, "users": 0, "credits": 0, "cost": None})
        row["requests"] += requests or 0
        row["credits"] += credits or 0
        if status in ("completed", "failed", "cancelled"):
            row[status] += requests or 0
        if status == "completed":
            row["users"] += users or 0
        if cost is not None:
            row["cost"] = round((row["cost"] or 0) + cost, 4)
    return sorted(by.values(), key=lambda r: (-r["requests"], r["model"]))[:MODELS_SHOWN]


def report(con, product, period, first, last):
    """Для страницы проекта: лимиты за период (сводка и упёршиеся) и модели с first по last ('ГГГГ-ММ-ДД');
    данных ещё нет — пустые."""
    raw = con.execute("SELECT value FROM live_meta WHERE key=?", ("limits_" + product,)).fetchone()
    try:
        limits = (json.loads(raw[0]) if raw else {}).get(period)
    except ValueError:
        limits = None
    since = con.execute("SELECT MIN(day) FROM live_models WHERE product=?", (product,)).fetchone()[0]
    return {"limits": limits, "models": models_report(con, product, first, last),
            "models_since": since, "one_day": first == last}
