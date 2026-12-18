"""Люди GPT-бота (ChatGPT Buddy, @Buddy_SIbot; на входе — smartAIbot): профиль каждого для рассылок GPT.

Источник — раздел limits входа Green Live (только чтение): страницами по PAGE отдаёт всех, кто пришёл за последние
WINDOW_DAYS дней (дальше вход не принимает), и по каждому — когда пришёл и когда заходил последний раз, во что упёрся
(сколько раз бот отказал в чате, картинках, видео, музыке и голосе, когда первый и последний раз), сколько бесплатного
осталось на этой неделе и кончилось ли оно, баланс токенов, тариф (Plus, Pro) и до когда, купленные пакеты (картинки,
видео, музыка), платил ли, сколько раз и когда последний раз. Переписки и истории запросов вход не отдаёт.

Перечитываем всё раз в EVERY (поток входа, live.py), между страницами — пауза. Профиль храним у себя и после того,
как человек выпадет из окна входа (тогда он просто перестаёт обновляться). Время — в часах бота звёзд (как у оплат
и выборов рассылки): вход отдаёт его с поясом, переводим сами.
Оплаты GPT для рассылок (купил ли после сообщения, когда покупал) — gpt_pays: те же оплаты входа (live_payments),
без возвратов, во времени бота звёзд и в рублях (звёзды — по курсу).
Имя храним только для обращения в сообщении; ник не храним; в журнал не пишем ни то, ни другое.
"""
import datetime as dt
import json
import logging
import re
import time

from .live import DIGITS, STAMP, _count, _text

log = logging.getLogger("gpt")

WINDOW_DAYS = 90          # дальше вход не принимает
PAGE = 200                # больше одной страницей вход не отдаёт
MAX_PAGES = 600           # 120 тысяч человек — дальше не читаем (защита от бесконечного списка)
PAUSE = 0.3               # секунд между страницами: вход не наш, не торопим его
EVERY = 3 * 3600          # как часто перечитывать всех
TASKS = ("chat", "image", "video", "music", "voice")
FMT = "%Y-%m-%d %H:%M:%S"
STAR_RATE_FALLBACK = 1.3

SCHEMA = """
CREATE TABLE IF NOT EXISTS gpt_people(
  user_id INTEGER PRIMARY KEY, name TEXT, registered TEXT, seen TEXT,
  hit INTEGER, refusals INTEGER, chat INTEGER, image INTEGER, video INTEGER, music INTEGER, voice INTEGER,
  first_hit TEXT, last_hit TEXT, paid_after INTEGER,
  text_left INTEGER, photo_left INTEGER, text_out INTEGER, photo_out INTEGER, start_left INTEGER,
  balance INTEGER, plan TEXT, plan_until TEXT, plan_tokens INTEGER, plan_daily INTEGER,
  photo_units INTEGER, video_units INTEGER, music_units INTEGER,
  payer INTEGER, payments INTEGER, last_paid TEXT, updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS gpt_people_seen ON gpt_people(seen);
CREATE INDEX IF NOT EXISTS gpt_people_reg ON gpt_people(registered);
CREATE TABLE IF NOT EXISTS gpt_pays(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, ts TEXT NOT NULL, rub REAL,
  title TEXT) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS gpt_pays_user ON gpt_pays(user_id, ts);
"""
COLS = ("user_id", "name", "registered", "seen", "hit", "refusals", "chat", "image", "video", "music", "voice",
        "first_hit", "last_hit", "paid_after", "text_left", "photo_left", "text_out", "photo_out", "start_left",
        "balance", "plan", "plan_until", "plan_tokens", "plan_daily", "photo_units", "video_units", "music_units",
        "payer", "payments", "last_paid")
PLAN = re.compile(r"^[a-z_]{1,20}$")


def shift_of(con):
    """На сколько секунд часы бота звёзд впереди UTC (store.time_offset, до минуты)."""
    row = con.execute("SELECT value FROM meta WHERE key='time_offset'").fetchone()
    try:
        return int(round(float(row[0]) / 60.0)) * 60 if row else 0
    except (TypeError, ValueError):
        return 0


def _when(value, shift):
    """'2026-12-16T08:14:32.28+00:00' → '2026-12-16 11:14:32' в часах бота звёзд; не дата — None."""
    if not isinstance(value, str) or not STAMP.match(value):
        return None
    when = dt.datetime.fromisoformat(re.sub(r"\.\d+", "", value).replace("Z", "+00:00"))
    return (when.astimezone(dt.timezone.utc) + dt.timedelta(seconds=shift)).strftime(FMT)


def _flag(value):
    return 1 if value is True else 0 if value is False else None


def clean(row, shift):
    """Строка раздела limits → кортеж по COLS; без Telegram ID или непонятная — None."""
    if not isinstance(row, dict):
        return None
    tg = row.get("telegram_id")
    tg = str(tg) if isinstance(tg, (str, int)) and not isinstance(tg, bool) else ""
    if not DIGITS.match(tg) or int(tg) <= 0:
        return None
    tasks = row.get("by_task") if isinstance(row.get("by_task"), dict) else {}
    plan = row.get("plan") if isinstance(row.get("plan"), str) and PLAN.match(row["plan"]) else None
    return (int(tg), _text(row.get("first_name"), 64), _when(row.get("registered_at"), shift),
            _when(row.get("last_seen_at"), shift), _flag(row.get("hit_limit")), _count(row.get("refusals")),
            *(_count(tasks.get(t)) or 0 for t in TASKS),
            _when(row.get("first_hit_at"), shift), _when(row.get("last_hit_at"), shift),
            _flag(row.get("paid_after_first_hit")), _count(row.get("free_text_left")),
            _count(row.get("free_photo_left")), _flag(row.get("free_text_exhausted")),
            _flag(row.get("free_photo_exhausted")), _count(row.get("start_answers_left")),
            _count(row.get("balance_tokens")), plan, _when(row.get("plan_until"), shift),
            _count(row.get("plan_tokens_left")), _count(row.get("plan_daily_left")), _count(row.get("photo_units")),
            _count(row.get("video_units")), _count(row.get("music_units")), _flag(row.get("payer")),
            _count(row.get("payments_count")), _when(row.get("last_paid_at"), shift))


def fetch(client, today, shift, pause=PAUSE, stop=None):
    """Все страницы раздела limits за WINDOW_DAYS дней по today (по Москве). → (строки по COLS, сколько всего
    у входа, бесплатное в неделю). Человек дважды (список сдвинулся по ходу чтения) — берём первую строку."""
    first = (today - dt.timedelta(days=WINDOW_DAYS - 1)).isoformat()
    out, seen, offset, total, free = [], set(), 0, None, None
    for _ in range(MAX_PAGES):
        if stop is not None and stop.is_set():
            break
        page = client.read("ai", "limits", limit=PAGE, offset=offset or None, **{"from": first, "to": today.isoformat()})
        if total is None:
            total = _count(page.get("total"))
            weekly = page.get("weekly_free") if isinstance(page.get("weekly_free"), dict) else {}
            free = {"text": _count(weekly.get("text")), "photo": _count(weekly.get("photo")),
                    "week_start": page.get("week_start") if isinstance(page.get("week_start"), str) else None}
        rows = page.get("rows") or []
        for row in rows if isinstance(rows, list) else ():
            item = clean(row, shift)
            if item and item[0] not in seen:
                seen.add(item[0])
                out.append(item)
        nxt = page.get("next_offset")
        if not rows or not isinstance(nxt, int) or isinstance(nxt, bool) or nxt <= offset:
            break
        offset = nxt
        if pause:
            time.sleep(pause)
    return out, total, free


def save(db, rows, now, total=None, free=None):
    """Профили — поверх прежних (кого вход больше не отдаёт, остаются как были). Транзакцию закрывает вызывающий."""
    marks = ",".join("?" * (len(COLS) + 1))
    db.executemany("INSERT INTO gpt_people(%s,updated) VALUES(%s) ON CONFLICT(user_id) DO UPDATE SET %s"
                   % (",".join(COLS), marks, ",".join("%s=excluded.%s" % (c, c) for c in COLS[1:] + ("updated",))),
                   [tuple(r) + (now,) for r in rows])
    db.execute("INSERT INTO meta(key,value) VALUES('gpt_people',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (json.dumps({"at": now, "rows": len(rows), "total": total, "free": free}),))


def sync_pays(db, shift, rate):
    """Оплаты GPT для рассылок — из оплат входа (live_payments): без возвратов, во времени бота звёзд, в рублях."""
    db.execute("DELETE FROM gpt_pays")
    db.execute(
        "INSERT INTO gpt_pays(id,user_id,ts,rub,title) SELECT id, CAST(telegram_id AS INTEGER), "
        "strftime('%Y-%m-%d %H:%M:%S', paid_at, ?), CASE currency WHEN 'RUB' THEN amount WHEN 'XTR' THEN amount*? "
        "ELSE NULL END, title FROM live_payments WHERE product='ai' AND refunded=0 AND telegram_id GLOB '[0-9]*'",
        ("%+d seconds" % shift, rate))


def status(con):
    """Когда профили обновлялись и сколько людей: для вкладки «Возвраты»."""
    row = con.execute("SELECT value FROM meta WHERE key='gpt_people'").fetchone()
    try:
        return json.loads(row[0]) if row else None
    except (TypeError, ValueError):
        return None


def profile(con, user_id):
    """Профиль человека в GPT-боте для карточки покупателя (или None, если в GPT его нет)."""
    try:
        row = con.execute("SELECT %s, updated FROM gpt_people WHERE user_id=?" % ",".join(COLS[1:]),
                          (int(user_id),)).fetchone()
    except Exception:     # таблицы ещё нет
        return None
    if not row:
        return None
    p = dict(zip(COLS[1:] + ("updated",), row))
    p.pop("name", None)                     # имя в карточке и так есть
    p["tasks"] = {t: p.pop(t) or 0 for t in TASKS}
    return p
