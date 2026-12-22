"""Дни недели: сегодняшний вторник против всех прошлых вторников.

«Обычный» день — середина (медиана) последних восьми таких же дней недели. Не среднее — его сдвигает один
всплеск (в субботу 31.10.2026 было 3850 оплат за день), и не вся история — за год выручка выросла в разы,
и рядом с прошлой зимой любой день выглядел бы удачным.
"""
import datetime as dt
import statistics

from . import live, paybot
from .queries import FMT, WEEK, _filter, fmt_ts, parse_ts

WEEKS = 8                 # по стольким последним таким же дням считаем обычный
LEAST = 4                 # таких дней меньше — говорить об «обычном» рано
MOSCOW_SHIFT = dt.timedelta(hours=3)      # время в базе бота — московское, оплаты проектов — по UTC
SUMS = ("rub", "profit", "orders", "buyers")
SUMS_SQL = "COALESCE(SUM(rub),0), COALESCE(SUM(profit),0), COUNT(*), COUNT(DISTINCT user_id)"


def _shop_rub(con, start, end):
    return con.execute("SELECT COALESCE(SUM(rub),0) FROM orders WHERE ts>=? AND ts<? AND state=1",
                       (fmt_ts(start), fmt_ts(end))).fetchone()[0]


def usual(con, now, rate=None, pro=False):
    """Обычный такой же день недели для главного экрана: выручка к этому часу и за весь день; истории мало — None.

    Складывается так же, как сумма дня на экране: бот звёзд, проекты (rate — курс звезды; None — проектов нет)
    и Pro (его оплаты знаем только за сутки, поэтому к этому часу берём долю дня — как в paybot.pulse).
    """
    dnow = parse_ts(now)
    day0 = dnow.replace(hour=0, minute=0, second=0)
    first = con.execute("SELECT MIN(ts) FROM orders").fetchone()[0]
    starts = [day0 - WEEK * i for i in range(1, WEEKS + 1)]
    starts = [start for start in starts if first and fmt_ts(start)[:10] >= first[:10]]
    if len(starts) < LEAST:
        return None
    passed = dnow - day0
    same, whole = [], []
    for start in starts:
        day, moment = start.date().isoformat(), start + passed
        to_hour, full = _shop_rub(con, start, moment), _shop_rub(con, start, start + dt.timedelta(days=1))
        if rate is not None:
            to_hour += live.day_rub(con, day, rate, (moment - MOSCOW_SHIFT).strftime(FMT))
            full += live.day_rub(con, day, rate)
        if rate is not None and pro:
            stars = paybot.day_stars(con, day) * rate
            to_hour, full = to_hour + stars * (passed / dt.timedelta(days=1)), full + stars
        same.append(to_hour)
        whole.append(full)
    return {"same": round(statistics.median(same)), "day": round(statistics.median(whole)), "weeks": len(starts)}


def _day_sums(con, where, params):
    return {row[0]: {key: round(value) for key, value in zip(SUMS, row[1:])} for row in con.execute(
        "SELECT substr(ts,1,10), " + SUMS_SQL + " FROM orders WHERE state=1" + where + " GROUP BY 1", params)}


def report(con, now, dim=None, val=None):
    """Все дни истории подряд — для блока «Дни недели»; у таких же дней, как сегодня, ещё и сумма к этому часу (same)."""
    flt, params = _filter(dim, val)
    today, zero = now[:10], dict.fromkeys(SUMS, 0)
    whole = _day_sums(con, flt, params)
    out = {"now": now, "today": today, "weeks": WEEKS, "least": LEAST, "days": []}
    if not whole:
        return out
    last = dt.date.fromisoformat(today)
    same = _day_sums(con, flt + " AND substr(ts,12,8)<=? AND strftime('%w', substr(ts,1,10))=?",
                     params + [now[11:19], str(last.isoweekday() % 7)])
    day = dt.date.fromisoformat(min(whole))
    while day <= last:
        key = day.isoformat()
        row = dict(whole.get(key, zero), k=key)
        out["days"].append(dict(row, same=same.get(key, zero)) if day.weekday() == last.weekday() else row)
        day += dt.timedelta(days=1)
    return out
