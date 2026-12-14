"""Запросы для страницы. Все функции только читают локальную базу.

Период везде — полуинтервал [from, to) во времени сервера базы.
Деньги считаются по заказам, по которым получены деньги (orders.state = 1).
"""
import datetime as dt

DIMS = ("product", "channel", "method", "label")
FMT = "%Y-%m-%d %H:%M:%S"
GRAINS = ("hour", "day", "week", "month")
MAX_BUCKETS = 430

BUCKET_SQL = {
    "hour": "substr({c},1,13)",
    "day": "substr({c},1,10)",
    "week": "date(substr({c},1,10),'weekday 0','-6 days')",
    "month": "substr({c},1,7)",
}


def parse_ts(value):
    value = (value or "").strip().replace("T", " ")
    if len(value) == 10:
        value += " 00:00:00"
    return dt.datetime.strptime(value[:19], FMT)


def fmt_ts(value):
    return value.strftime(FMT)


def _filter(dim, val, alias=""):
    if dim in DIMS and val not in (None, ""):
        return " AND %s%s=?" % (alias, dim), [val]
    return "", []


def _ratio(part, whole):
    return round(part / whole, 4) if whole else None


def _reg_from(con):
    """С какого момента известны настоящие даты прихода пользователей."""
    row = con.execute("SELECT value FROM meta WHERE key='reg_from'").fetchone()
    return (row[0] if row else "") or ""


def _attempt_days(a, b):
    """Дни, которые задевает период (попытки хранятся по дням)."""
    last = parse_ts(b) - dt.timedelta(seconds=1)
    return a[:10], fmt_ts(last)[:10]


def _attempts(con, a, b, dim, val):
    if dim in ("method", "label") and val not in (None, ""):
        return None, None  # попытку нельзя отнести к способу оплаты или источнику
    flt, params = _filter(dim, val)
    d1, d2 = _attempt_days(a, b)
    n, paid = con.execute(
        "SELECT COALESCE(SUM(n),0), COALESCE(SUM(paid),0) FROM attempts WHERE day>=? AND day<=?" + flt,
        [d1, d2] + params).fetchone()
    return n, paid


def kpi(con, a, b, dim=None, val=None):
    """Главные цифры периода."""
    flt, params = _filter(dim, val)
    n, rub, profit, buyers, stars, blind_n, blind_rub = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(rub),0), COALESCE(SUM(profit),0), COUNT(DISTINCT user_id), "
        "COALESCE(SUM(CASE WHEN product='stars' THEN qty END),0), "
        "COALESCE(SUM(profit IS NULL),0), COALESCE(SUM(CASE WHEN profit IS NULL THEN rub END),0) "
        "FROM orders WHERE ts>=? AND ts<? AND state=1" + flt, [a, b] + params).fetchone()
    bad_n, bad_rub = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(rub),0) FROM orders WHERE ts>=? AND ts<? AND state=2" + flt,
        [a, b] + params).fetchone()
    if flt:
        oflt, _ = _filter(dim, val, "o.")
        new_buyers = con.execute(
            "SELECT COUNT(DISTINCT o.user_id) FROM orders o JOIN buyers b ON b.user_id=o.user_id "
            "WHERE o.ts>=? AND o.ts<? AND o.state=1" + oflt + " AND b.first_ts>=? AND b.first_ts<?",
            [a, b] + params + [a, b]).fetchone()[0]
    else:
        new_buyers = con.execute(
            "SELECT COUNT(*) FROM buyers WHERE first_ts>=? AND first_ts<?", (a, b)).fetchone()[0]
    reg_from = _reg_from(con)
    ua = max(a, reg_from)
    if b <= reg_from:
        new_users = None  # до этой даты время прихода пользователей в базе не записано
    elif not flt:
        new_users = con.execute(
            "SELECT COUNT(*) FROM users WHERE reg>=? AND reg<?", (ua, b)).fetchone()[0]
    elif dim == "label":
        new_users = con.execute(
            "SELECT COUNT(*) FROM users WHERE reg>=? AND reg<? AND label=?", (ua, b, val)).fetchone()[0]
    else:
        new_users = None  # новые пользователи не делятся по товару, каналу и способу оплаты
    attempts, paid = _attempts(con, a, b, dim, val)
    return {
        "orders": n, "rub": round(rub), "profit": round(profit), "buyers": buyers,
        "stars": stars, "avg": round(rub / n) if n else 0,
        # Маржа — по заказам, у которых прибыль записана.
        "margin": _ratio(profit, rub - blind_rub),
        "noprofit_orders": blind_n, "noprofit_rub": round(blind_rub),
        "new_buyers": new_buyers, "new_users": new_users,
        "users_from": reg_from if (reg_from and a < reg_from < b) else None,
        "attempts": attempts, "attempts_paid": paid,
        "conv": _ratio(paid, attempts) if attempts else None,
        "bad_orders": bad_n, "bad_rub": round(bad_rub),
    }


# ---- ряд по времени ---------------------------------------------------------

def auto_grain(a, b):
    span = (parse_ts(b) - parse_ts(a)).total_seconds() / 3600
    if span <= 49:
        return "hour"
    if span <= 93 * 24:
        return "day"
    if span <= 400 * 24:
        return "week"
    return "month"


def _floor(d, grain):
    if grain == "hour":
        return d.replace(minute=0, second=0, microsecond=0)
    d = d.replace(hour=0, minute=0, second=0, microsecond=0)
    if grain == "week":
        return d - dt.timedelta(days=d.weekday())
    if grain == "month":
        return d.replace(day=1)
    return d


def _next(d, grain):
    if grain == "hour":
        return d + dt.timedelta(hours=1)
    if grain == "day":
        return d + dt.timedelta(days=1)
    if grain == "week":
        return d + dt.timedelta(days=7)
    return (d.replace(day=28) + dt.timedelta(days=7)).replace(day=1)


def _key(d, grain):
    if grain == "hour":
        return d.strftime("%Y-%m-%d %H")
    if grain == "month":
        return d.strftime("%Y-%m")
    return d.strftime("%Y-%m-%d")


def series(con, a, b, grain, now, dim=None, val=None):
    """Столбики графика: по одному на час, день, неделю или месяц."""
    da, db_, dnow = parse_ts(a), parse_ts(b), parse_ts(now)
    if grain not in GRAINS:
        grain = auto_grain(a, b)
    # Слишком мелкая сетка на длинном периоде — укрупняем.
    for g in GRAINS[GRAINS.index(grain):]:
        grain = g
        step = {"hour": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}[g]
        if (db_ - da).total_seconds() / step <= MAX_BUCKETS:
            break

    flt, params = _filter(dim, val)
    expr = BUCKET_SQL[grain].format(c="ts")
    money = {row[0]: row[1:] for row in con.execute(
        "SELECT %s AS k, COUNT(*), SUM(rub), SUM(profit), COUNT(DISTINCT user_id) "
        "FROM orders WHERE ts>=? AND ts<? AND state=1%s GROUP BY k" % (expr, flt), [a, b] + params)}

    users = {}
    reg_from = _reg_from(con)
    if not flt or dim == "label":
        if grain == "hour" or dim == "label":
            uexpr = BUCKET_SQL[grain].format(c="reg")
            ufl, upar = (" AND label=?", [val]) if dim == "label" else ("", [])
            users = dict(con.execute(
                "SELECT %s AS k, COUNT(*) FROM users WHERE reg>=? AND reg<?%s GROUP BY k" % (uexpr, ufl),
                [max(a, reg_from), b] + upar))
        else:
            d1, d2 = _attempt_days(a, b)
            users = dict(con.execute(
                "SELECT %s AS k, SUM(n) FROM user_days WHERE day>=? AND day<=? GROUP BY k"
                % BUCKET_SQL[grain].format(c="day"), (d1, d2)))

    tries = {}
    can_conv = grain != "hour" and not (dim in ("method", "label") and val)
    if can_conv:
        d1, d2 = _attempt_days(a, b)
        tries = {row[0]: row[1:] for row in con.execute(
            "SELECT %s AS k, SUM(n), SUM(paid) FROM attempts WHERE day>=? AND day<=?%s GROUP BY k"
            % (BUCKET_SQL[grain].format(c="day"), flt), [d1, d2] + params)}

    out = []
    cur = _floor(da, grain)
    while cur < db_:
        nxt = _next(cur, grain)
        key = _key(cur, grain)
        n, rub, profit, buyers = money.get(key, (0, 0, 0, 0))
        att = tries.get(key)
        out.append({
            "k": key,
            "from": fmt_ts(max(cur, da)), "to": fmt_ts(min(nxt, db_)),
            "orders": n, "rub": round(rub or 0), "profit": round(profit or 0), "buyers": buyers,
            "new_users": (users.get(key, 0)
                          if (not flt or dim == "label") and fmt_ts(nxt) > reg_from else None),
            "conv": _ratio(att[1], att[0]) if (att and att[0]) else None,
            "attempts": att[0] if att else (0 if can_conv else None),
            # Период ещё идёт: столбик неполный, сравнивать его с прошлым рано.
            "partial": cur <= dnow < nxt,
        })
        cur = nxt
    return grain, out


def overview(con, a, b, grain, now, dim=None, val=None):
    """Цифры периода, те же цифры за предыдущий такой же период и ряд для графика."""
    da, db_, dnow = parse_ts(a), parse_ts(b), parse_ts(now)
    end = min(db_, dnow) if da < dnow else db_
    cur = kpi(con, a, fmt_ts(end), dim, val)
    # Сравнение — с предыдущим периодом той же длины, до того же момента:
    # «сегодня к этому часу» против «вчера к этому же часу».
    length = db_ - da
    first = con.execute("SELECT MIN(ts) FROM orders").fetchone()[0]
    prev = None
    pa, pb = da - length, end - length
    if first and pb > parse_ts(first) and length.total_seconds() > 0:
        prev = kpi(con, fmt_ts(pa), fmt_ts(pb), dim, val)
        prev["from"], prev["to"] = fmt_ts(pa), fmt_ts(pb)
    grain, rows = series(con, a, b, grain, now, dim, val)
    return {"from": a, "to": b, "now": now, "grain": grain, "kpi": cur, "prev": prev, "series": rows}


# ---- разрезы ----------------------------------------------------------------

def breakdown(con, by, a, b, now, dim=None, val=None, top=14):
    """Период по товарам, каналам, способам оплаты или источникам + сравнение с прошлым."""
    if by not in DIMS:
        by = "product"
    da, db_, dnow = parse_ts(a), parse_ts(b), parse_ts(now)
    end = min(db_, dnow) if da < dnow else db_
    length = db_ - da
    flt, params = _filter(dim, val)

    def grouped(x, y):
        return {row[0]: row[1:] for row in con.execute(
            "SELECT %s, COUNT(*), SUM(rub), SUM(profit), COUNT(DISTINCT user_id) FROM orders "
            "WHERE ts>=? AND ts<? AND state=1%s GROUP BY 1" % (by, flt), [x, y] + params)}

    cur = grouped(a, fmt_ts(end))
    first = con.execute("SELECT MIN(ts) FROM orders").fetchone()[0]
    has_prev = bool(first) and (end - length) > parse_ts(first)
    prev = grouped(fmt_ts(da - length), fmt_ts(end - length)) if has_prev else {}

    tries = {}
    if by in ("product", "channel") and not (dim in ("method", "label") and val):
        d1, d2 = _attempt_days(a, fmt_ts(end))
        tries = {row[0]: row[1:] for row in con.execute(
            "SELECT %s, SUM(n), SUM(paid) FROM attempts WHERE day>=? AND day<=?%s GROUP BY 1"
            % (by, flt), [d1, d2] + params)}

    keys = set(cur) | set(prev)
    rows = []
    for key in keys:
        n, rub, profit, buyers = cur.get(key, (0, 0, 0, 0))
        pn, prub, pprofit, _ = prev.get(key, (0, 0, 0, 0))
        att = tries.get(key)
        rows.append({
            "key": key, "orders": n, "rub": round(rub or 0), "profit": round(profit or 0),
            "buyers": buyers,
            "prev_rub": round(prub or 0) if has_prev else None,
            "prev_orders": pn if has_prev else None,
            "prev_profit": round(pprofit or 0) if has_prev else None,
            "conv": _ratio(att[1], att[0]) if (att and att[0]) else None,
            "attempts": att[0] if att else None,
        })
    rows.sort(key=lambda r: (-r["rub"], -(r["prev_rub"] or 0)))
    rest = rows[top:]
    rows = rows[:top]
    if rest:
        rows.append({
            "key": None, "others": len(rest),
            "orders": sum(r["orders"] for r in rest), "rub": sum(r["rub"] for r in rest),
            "profit": sum(r["profit"] for r in rest), "buyers": None,
            "prev_rub": sum(r["prev_rub"] or 0 for r in rest) if has_prev else None,
            "prev_orders": sum(r["prev_orders"] or 0 for r in rest) if has_prev else None,
            "prev_profit": sum(r["prev_profit"] or 0 for r in rest) if has_prev else None,
            "conv": None, "attempts": None,
        })
    return {"by": by, "rows": rows, "has_prev": has_prev}


# ---- покупатели и оплаты ------------------------------------------------------

BUYER_SORT = {
    "rub": "rub", "profit": "profit", "orders": "n", "avg": "rub*1.0/n",
    "last": "last_ts", "first": "first_ts",
}


def buyers(con, a, b, dim=None, val=None, sort="rub", desc=True, q="", offset=0, limit=50):
    flt, params = _filter(dim, val)
    where = "ts>=? AND ts<? AND state=1" + flt
    args = [a, b] + params
    q = "".join(ch for ch in (q or "") if ch.isdigit())[:20]
    if q:
        where += " AND CAST(user_id AS TEXT) LIKE ?"
        args.append(q + "%")
    total = con.execute("SELECT COUNT(DISTINCT user_id) FROM orders WHERE " + where, args).fetchone()[0]
    order = BUYER_SORT.get(sort, "rub") + (" DESC" if desc else " ASC")
    rows = con.execute(
        "SELECT user_id, COUNT(*) AS n, SUM(rub) AS rub, SUM(profit) AS profit, "
        "MIN(ts) AS first_ts, MAX(ts) AS last_ts, MAX(label) FROM orders WHERE %s "
        "GROUP BY user_id ORDER BY %s, user_id LIMIT ? OFFSET ?" % (where, order),
        args + [int(limit), int(offset)]).fetchall()
    life = {}
    if rows:
        marks = ",".join("?" * len(rows))
        life = {r[0]: r[1:] for r in con.execute(
            "SELECT user_id, first_ts, n, rub, profit FROM buyers WHERE user_id IN (%s)" % marks,
            [r[0] for r in rows])}
    out = []
    for uid, n, rub, profit, first_ts, last_ts, label in rows:
        lf = life.get(uid)
        out.append({
            "user_id": str(uid), "orders": n, "rub": round(rub or 0), "profit": round(profit or 0),
            "avg": round((rub or 0) / n) if n else 0, "first": first_ts, "last": last_ts,
            "label": label, "is_new": bool(lf and lf[0] >= a),
            "life_orders": lf[1] if lf else n, "life_rub": round(lf[2]) if lf else round(rub or 0),
            "life_profit": round(lf[3] or 0) if lf else round(profit or 0),
        })
    return {"total": total, "rows": out, "offset": int(offset)}


ORDER_COLS = "kind,id,user_id,ts,seen,product,channel,method,rub,profit,qty,title,state,self"


def _order(row):
    kind, oid, uid, ts, seen, product, channel, method, rub, profit, qty, title, state, self_ = row
    return {
        "id": ("S-%d" % oid) if kind else str(oid), "user_id": str(uid), "ts": ts, "seen": seen,
        "product": product, "channel": channel, "method": method, "rub": round(rub or 0),
        "profit": round(profit or 0), "qty": qty, "title": title, "state": state,
        "self": self_,
    }


def payments(con, a, b, dim=None, val=None, offset=0, limit=50):
    flt, params = _filter(dim, val)
    where = "ts>=? AND ts<?" + flt
    total = con.execute("SELECT COUNT(*) FROM orders WHERE " + where, [a, b] + params).fetchone()[0]
    rows = con.execute(
        "SELECT %s FROM orders WHERE %s ORDER BY ts DESC LIMIT ? OFFSET ?" % (ORDER_COLS, where),
        [a, b] + params + [int(limit), int(offset)]).fetchall()
    return {"total": total, "rows": [_order(r) for r in rows], "offset": int(offset)}


def user(con, user_id):
    """Карточка покупателя: итоги за всё время, покупки по месяцам и по товарам."""
    uid = int(user_id)
    info = con.execute(
        "SELECT reg, label, lang FROM users WHERE user_id=? LIMIT 1", (uid,)).fetchone()
    life = con.execute(
        "SELECT first_ts, last_ts, n, rub, profit FROM buyers WHERE user_id=?", (uid,)).fetchone()
    orders = [_order(r) for r in con.execute(
        "SELECT %s FROM orders WHERE user_id=? ORDER BY ts DESC LIMIT 500" % ORDER_COLS, (uid,))]
    months = [{"k": k, "orders": n, "rub": round(rub or 0), "profit": round(profit or 0)}
              for k, n, rub, profit in con.execute(
                  "SELECT substr(ts,1,7), COUNT(*), SUM(rub), SUM(profit) FROM orders "
                  "WHERE user_id=? AND state=1 GROUP BY 1 ORDER BY 1", (uid,))]
    products = [{"key": k, "orders": n, "rub": round(rub or 0), "profit": round(profit or 0)}
                for k, n, rub, profit in con.execute(
                    "SELECT product, COUNT(*), SUM(rub), SUM(profit) FROM orders "
                    "WHERE user_id=? AND state=1 GROUP BY 1 ORDER BY 3 DESC", (uid,))]
    tries, paid = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(p),0) FROM (SELECT MAX(paid>0) AS p FROM invoices "
        "WHERE user_id=? AND promo=0 GROUP BY substr(date,1,10), product, channel, recipient, "
        "stars, months, gift_id, gram)", (uid,)).fetchone()
    g_tries, g_paid = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(paid>0),0) FROM games WHERE user_id=?", (uid,)).fetchone()
    n = life[2] if life else 0
    reg, reg_from = (info[0] if info else None), _reg_from(con)
    return {
        "user_id": str(uid),
        "registered": reg if reg and reg >= reg_from else None,
        "registered_before": reg_from if reg and reg < reg_from else None,
        "label": info[1] if info else None,
        "lang": info[2] if info else None,
        "first": life[0] if life else None, "last": life[1] if life else None,
        "orders": n, "rub": round(life[3]) if life else 0,
        "profit": round(life[4] or 0) if life else 0,
        "avg": round(life[3] / n) if n else 0,
        "attempts": tries + g_tries, "attempts_paid": paid + g_paid,
        "months": months, "products": products, "list": orders,
    }


# ---- живой блок ---------------------------------------------------------------

HOURS_IN_DAY = 24


def _hourly_rub(con, day_start):
    """Выручка по часам одних суток: всегда 24 значения (пустой час — 0), с копейками —
    чтобы сумма по часам сходилась с итогом дня."""
    hours = [0] * HOURS_IN_DAY
    day_end = day_start + dt.timedelta(days=1)
    for hour, rub in con.execute(
            "SELECT CAST(substr(ts,12,2) AS INTEGER), COALESCE(SUM(rub),0) FROM orders "
            "WHERE ts>=? AND ts<? AND state=1 GROUP BY 1", (fmt_ts(day_start), fmt_ts(day_end))):
        if 0 <= hour < HOURS_IN_DAY:
            hours[hour] = round(rub, 2)
    return hours


def live(con, now):
    """Живой экран: счётчики, сегодня против вчера к этому же часу, темп по часам и лента оплат."""
    n, rub, profit, stars = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(rub),0), COALESCE(SUM(profit),0), "
        "COALESCE(SUM(CASE WHEN product='stars' THEN qty END),0) FROM orders WHERE state=1").fetchone()
    buyers_n = con.execute("SELECT COUNT(*) FROM buyers").fetchone()[0]
    users_n = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    first_order = con.execute("SELECT MIN(ts) FROM orders").fetchone()[0]
    first_user = con.execute("SELECT MIN(day) FROM user_days").fetchone()[0]

    dnow = parse_ts(now)
    day0 = dnow.replace(hour=0, minute=0, second=0)

    def slice_(x, y):
        c, r, p, bu = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(rub),0), COALESCE(SUM(profit),0), COUNT(DISTINCT user_id) "
            "FROM orders WHERE ts>=? AND ts<? AND state=1", (fmt_ts(x), fmt_ts(y))).fetchone()
        return {"orders": c, "rub": round(r), "profit": round(p), "buyers": bu}

    one = dt.timedelta(days=1)
    feed = [_order(r) for r in con.execute(
        "SELECT %s FROM orders WHERE state=1 ORDER BY seen DESC, id DESC LIMIT 30" % ORDER_COLS)]
    starts = [s for s in (first_order, first_user) if s]
    return {
        "now": now,
        "first": min(starts)[:10] if starts else now[:10],
        "total": {"orders": n, "rub": round(rub), "profit": round(profit), "stars": stars,
                  "buyers": buyers_n, "users": users_n},
        "today": slice_(day0, dnow + dt.timedelta(seconds=1)),
        "yesterday_same_time": slice_(day0 - one, dnow - one),
        "yesterday": slice_(day0 - one, day0),
        # Цифры сегодняшнего дня для плиток — те же правила, что и в разделе «График».
        "day": kpi(con, fmt_ts(day0), fmt_ts(day0 + one)),
        "pace": {"today": _hourly_rub(con, day0), "yesterday": _hourly_rub(con, day0 - one)},
        "feed": feed,
    }
