"""Запросы для страницы. Все функции только читают локальную базу.

Период везде — полуинтервал [from, to) во времени сервера базы.
Деньги считаются по заказам, по которым получены деньги (orders.state = 1).
"""
import datetime as dt

from .store import BOTS, FEEDS, USER_TABLES, reg_key

DIMS = ("product", "channel", "method", "label", "bot")
# Номера заказов у ботов пересекаются — на странице их различает приставка.
ORDER_PREFIX = {0: "", 1: "S-", 2: "G-", 3: "T-"}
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


def _reg_starts(con):
    """С какого момента у каждого бота известны настоящие даты прихода пользователей."""
    saved = dict(con.execute("SELECT key, value FROM meta WHERE key LIKE 'reg_from%'"))
    return {bot: saved.get(reg_key(bot)) or "" for bot in BOTS}


def _user_scope(dim, val):
    """Чьих новых пользователей считать: (боты, метка источника). None — по этому разрезу они не делятся."""
    if dim not in DIMS or val in (None, ""):
        return BOTS, None
    if dim == "bot":
        return ((val,) if val in BOTS else ()), None
    if dim == "label":
        return BOTS, val
    return None  # новые пользователи не делятся по товару, каналу и способу оплаты


def _known_from(scope, starts):
    """С какого момента есть хоть чьи-то настоящие даты прихода (каждый бот считается со своей даты)."""
    return min([starts[bot] for bot in scope[0]] or [""]) if scope else ""


def _new_users(con, a, b, scope, starts, bucket=None):
    """Новые пользователи за период по всем ботам из scope: число или, с bucket, {ключ столбика: число}.

    Человек, пришедший в два бота, считается в каждом: это приход в бота, а не новый человек.
    """
    bots, label = scope
    out = {}
    for bot in bots:
        sql = "SELECT %s, COUNT(*) FROM %s WHERE reg>=? AND reg<?" % (bucket or "0", USER_TABLES[bot])
        args = [max(a, starts[bot]), b]
        if label is not None:
            sql, args = sql + " AND label=?", args + [label]
        for key, n in con.execute(sql + " GROUP BY 1", args):
            out[key] = out.get(key, 0) + n
    return out if bucket else out.get(0, 0)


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


def _people_ready(con):
    """Люди, смотревшие цену, уже посчитаны за всю историю (после обновления это делает синхронизация)."""
    row = con.execute("SELECT value FROM meta WHERE key='lookers_ready'").fetchone()
    return bool(row) and row[0] == "1"


def _people(con, a, b, dim, val, key=None):
    """Люди, смотревшие цену (открывали экран оплаты), по ключу key (столбик, товар…) или всего (ключ 0).

    Человек считается один раз за период или столбик. Значение: (людей, купили, ушли после одной цены).
    """
    flt, params = _filter(dim, val)
    d1, d2 = _attempt_days(a, b)
    rows = con.execute(
        "SELECT k, COUNT(*), COALESCE(SUM(p>0),0), COALESCE(SUM(p=0 AND n=1),0) FROM ("
        "  SELECT %s AS k, user_id, SUM(n) AS n, SUM(paid) AS p FROM lookers"
        "  WHERE day>=? AND day<=?%s GROUP BY k, user_id"
        ") GROUP BY k" % (key or "0", flt), [d1, d2] + params)
    return {row[0]: row[1:] for row in rows}


def _people_conv(people, att):
    """Конверсия по людям; пока люди не посчитаны — по попыткам, как раньше."""
    if people is not None:
        return _ratio(people[1], people[0]) if people[0] else None
    return _ratio(att[1], att[0]) if (att and att[0]) else None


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
    scope, starts = _user_scope(dim, val), _reg_starts(con)
    reg_from = _known_from(scope, starts)
    if scope is None or b <= reg_from:
        new_users = None  # по этому разрезу не делятся или до этой даты время прихода в базе не записано
    else:
        new_users = _new_users(con, a, b, scope, starts)
    attempts, paid = _attempts(con, a, b, dim, val)
    people = None
    if attempts is not None and _people_ready(con):
        people = _people(con, a, b, dim, val).get(0, (0, 0, 0))
    return {
        "orders": n, "rub": round(rub), "profit": round(profit), "buyers": buyers,
        "stars": stars, "avg": round(rub / n) if n else 0,
        # Маржа — по заказам, у которых прибыль записана.
        "margin": _ratio(profit, rub - blind_rub),
        "noprofit_orders": blind_n, "noprofit_rub": round(blind_rub),
        "new_buyers": new_buyers, "new_users": new_users,
        "users_from": reg_from if (reg_from and a < reg_from < b) else None,
        "attempts": attempts, "attempts_paid": paid,
        # Конверсия — по людям: из смотревших цену сколько купили. По попыткам — для сравнения.
        "conv": _people_conv(people, (attempts, paid)),
        "conv_attempts": _ratio(paid, attempts) if attempts else None,
        "people": people[0] if people else None, "people_paid": people[1] if people else None,
        "left": people[0] - people[1] if people else None, "left_one": people[2] if people else None,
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
    scope, starts = _user_scope(dim, val), _reg_starts(con)
    reg_from = _known_from(scope, starts)
    if scope and (grain == "hour" or scope[1] is not None):
        users = _new_users(con, a, b, scope, starts, BUCKET_SQL[grain].format(c="reg"))
    elif scope and scope[0]:
        d1, d2 = _attempt_days(a, b)
        users = dict(con.execute(
            "SELECT %s AS k, SUM(n) FROM user_days WHERE day>=? AND day<=? AND bot IN (%s) GROUP BY k"
            % (BUCKET_SQL[grain].format(c="day"), ",".join("?" * len(scope[0]))), (d1, d2) + tuple(scope[0])))

    tries, people = {}, None
    can_conv = grain != "hour" and not (dim in ("method", "label") and val)
    if can_conv:
        d1, d2 = _attempt_days(a, b)
        day_key = BUCKET_SQL[grain].format(c="day")
        tries = {row[0]: row[1:] for row in con.execute(
            "SELECT %s AS k, SUM(n), SUM(paid) FROM attempts WHERE day>=? AND day<=?%s GROUP BY k"
            % (day_key, flt), [d1, d2] + params)}
        if _people_ready(con):
            people = _people(con, a, b, dim, val, day_key)

    out = []
    cur = _floor(da, grain)
    while cur < db_:
        nxt = _next(cur, grain)
        key = _key(cur, grain)
        n, rub, profit, buyers = money.get(key, (0, 0, 0, 0))
        att = tries.get(key)
        ppl = (people.get(key) or (0, 0, 0)) if people is not None else None
        out.append({
            "k": key,
            "from": fmt_ts(max(cur, da)), "to": fmt_ts(min(nxt, db_)),
            "orders": n, "rub": round(rub or 0), "profit": round(profit or 0), "buyers": buyers,
            "new_users": users.get(key, 0) if scope and fmt_ts(nxt) > reg_from else None,
            "conv": _people_conv(ppl, att),
            "attempts": att[0] if att else (0 if can_conv else None),
            "people": ppl[0] if ppl else (0 if people is not None else None),
            "left": ppl[0] - ppl[1] if ppl else (0 if people is not None else None),
            # Период ещё идёт: столбик неполный, сравнивать его с прошлым рано.
            "partial": cur <= dnow < nxt,
        })
        cur = nxt
    return grain, out


WEEK = dt.timedelta(days=7)
DAY_SUMS = ("rub", "profit", "orders", "buyers")            # считаются по времени оплаты — годятся и за неполный день
DAY_FIGURES = DAY_SUMS + ("new_users", "conv", "left")


def _week_before(con, da, end, now, first, dim, val):
    """Те же дни неделей раньше — для сравнения вторника со вторником: по строке на каждый день графика.

    Сегодняшний день ещё идёт, поэтому и прошлый берём только до этого же часа; то, что известно лишь за целые
    сутки (кто смотрел цену, новые люди), за него не сравниваем. День раньше первой оплаты — None.
    """
    _, rows = series(con, fmt_ts(da - WEEK), fmt_ts(end - WEEK), "day", now, dim, val)
    cut = end.time() != dt.time()
    return [None if not first or row["k"] < first[:10] else
            dict({key: row[key] if key in DAY_SUMS or not (cut and i == len(rows) - 1) else None for key in DAY_FIGURES},
                 day=row["k"])
            for i, row in enumerate(rows)]


def overview(con, a, b, grain, now, dim=None, val=None):
    """Цифры периода, те же цифры за предыдущий такой же период, ряд для графика и (по дням) те же дни неделей раньше."""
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
    week = _week_before(con, da, end, now, first, dim, val) if grain == "day" and da < end else None
    return {"from": a, "to": b, "now": now, "grain": grain, "kpi": cur, "prev": prev, "series": rows, "week": week}


# ---- разрезы ----------------------------------------------------------------

def breakdown(con, by, a, b, now, dim=None, val=None, top=14):
    """Период по товарам, ботам, каналам, способам оплаты или источникам + сравнение с прошлым."""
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

    tries, people = {}, None
    if by in ("product", "channel", "bot") and not (dim in ("method", "label") and val):
        d1, d2 = _attempt_days(a, fmt_ts(end))
        tries = {row[0]: row[1:] for row in con.execute(
            "SELECT %s, SUM(n), SUM(paid) FROM attempts WHERE day>=? AND day<=?%s GROUP BY 1"
            % (by, flt), [d1, d2] + params)}
        if _people_ready(con):
            people = _people(con, a, fmt_ts(end), dim, val, by)

    keys = set(cur) | set(prev)
    rows = []
    for key in keys:
        n, rub, profit, buyers = cur.get(key, (0, 0, 0, 0))
        pn, prub, pprofit, _ = prev.get(key, (0, 0, 0, 0))
        att = tries.get(key)
        ppl = people.get(key) if people is not None else None
        rows.append({
            "key": key, "orders": n, "rub": round(rub or 0), "profit": round(profit or 0),
            "buyers": buyers,
            "prev_rub": round(prub or 0) if has_prev else None,
            "prev_orders": pn if has_prev else None,
            "prev_profit": round(pprofit or 0) if has_prev else None,
            "conv": _people_conv(ppl, att) if people is None or ppl else None,
            "attempts": att[0] if att else None,
            "people": ppl[0] if ppl else None,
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
    # Цифры — начало Telegram ID; иначе — часть имени или ника (из тех, кого статистика уже узнала у ботов).
    text = " ".join((q or "").lower().replace("@", " ").split())[:40]
    digits = "".join(ch for ch in text if ch.isdigit())[:20]
    if text and text == digits:
        where += " AND CAST(user_id AS TEXT) LIKE ?"
        args.append(digits + "%")
    elif text:
        pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where += " AND user_id IN (SELECT user_id FROM people WHERE search LIKE ? ESCAPE '\\')"
        args.append(pattern)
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


ORDER_COLS = "kind,id,user_id,ts,seen,product,channel,method,rub,profit,qty,title,state,self,bot"


def order_id(kind, oid):
    """Номер заказа, как его показывает страница: с приставкой бота."""
    return "%s%d" % (ORDER_PREFIX.get(kind, "X%d-" % kind), oid)


def _order(row):
    kind, oid, uid, ts, seen, product, channel, method, rub, profit, qty, title, state, self_, bot = row
    return {
        "id": order_id(kind, oid), "user_id": str(uid), "ts": ts, "seen": seen,
        "bot": bot, "product": product, "channel": channel, "method": method, "rub": round(rub or 0),
        "profit": round(profit or 0), "qty": qty, "title": title, "state": state,
        "self": self_,
    }


def _with_first(con, orders):
    """Помечает первую оплату покупателя за всё время во всех ботах (на странице — «новый»).

    Первая оплата — самая ранняя из тех, где деньги получены (state=1): возвраты покупкой не считаются.
    """
    ids = sorted({int(o["user_id"]) for o in orders if o["state"] == 1})
    first = {}
    if ids:
        first = dict(con.execute("SELECT user_id, first_ts FROM buyers WHERE user_id IN (%s)"
                                 % ",".join("?" * len(ids)), ids))
    return [dict(o, first=o["state"] == 1 and first.get(int(o["user_id"])) == o["ts"]) for o in orders]


def payments(con, a, b, dim=None, val=None, offset=0, limit=50):
    flt, params = _filter(dim, val)
    where = "ts>=? AND ts<?" + flt
    total = con.execute("SELECT COUNT(*) FROM orders WHERE " + where, [a, b] + params).fetchone()[0]
    rows = con.execute(
        "SELECT %s FROM orders WHERE %s ORDER BY ts DESC LIMIT ? OFFSET ?" % (ORDER_COLS, where),
        [a, b] + params + [int(limit), int(offset)]).fetchall()
    return {"total": total, "rows": _with_first(con, [_order(r) for r in rows]), "offset": int(offset)}


def user(con, user_id):
    """Карточка покупателя: итоги за всё время, покупки по месяцам и по товарам."""
    uid = int(user_id)
    # Человек мог прийти в любой из ботов: берём сведения из первого, где он есть (бот звёзд — первым).
    info, home = None, BOTS[0]
    for bot in BOTS:
        info = con.execute(
            "SELECT reg, label, lang FROM %s WHERE user_id=? LIMIT 1" % USER_TABLES[bot], (uid,)).fetchone()
        if info:
            home = bot
            break
    life = con.execute(
        "SELECT first_ts, last_ts, n, rub, profit FROM buyers WHERE user_id=?", (uid,)).fetchone()
    orders = _with_first(con, [_order(r) for r in con.execute(
        "SELECT %s FROM orders WHERE user_id=? ORDER BY ts DESC LIMIT 500" % ORDER_COLS, (uid,))])
    months = [{"k": k, "orders": n, "rub": round(rub or 0), "profit": round(profit or 0)}
              for k, n, rub, profit in con.execute(
                  "SELECT substr(ts,1,7), COUNT(*), SUM(rub), SUM(profit) FROM orders "
                  "WHERE user_id=? AND state=1 GROUP BY 1 ORDER BY 1", (uid,))]
    products = [{"key": k, "orders": n, "rub": round(rub or 0), "profit": round(profit or 0)}
                for k, n, rub, profit in con.execute(
                    "SELECT product, COUNT(*), SUM(rub), SUM(profit) FROM orders "
                    "WHERE user_id=? AND state=1 GROUP BY 1 ORDER BY 3 DESC", (uid,))]
    tries = paid = 0
    for feed in FEEDS:
        if feed.shape == "invoices":       # один экран оплаты — несколько строк: склеиваем
            sql = ("SELECT COUNT(*), COALESCE(SUM(p),0) FROM (SELECT MAX(paid>0) AS p FROM %s "
                   "WHERE user_id=? AND promo=0 GROUP BY %s)" % (feed.table, feed.screen))
        else:
            sql = "SELECT COUNT(*), COALESCE(SUM(paid>0),0) FROM %s WHERE user_id=?" % feed.table
        feed_tries, feed_paid = con.execute(sql, (uid,)).fetchone()
        tries, paid = tries + feed_tries, paid + feed_paid
    n = life[2] if life else 0
    reg, reg_from = (info[0] if info else None), _reg_starts(con)[home]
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
        "attempts": tries, "attempts_paid": paid,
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


REPLAY_LIMIT = 20000      # оплат в одном повторе дня: с запасом, обычный день — сотни


def replay(con, now):
    """Оплаты одного дня для «звездопада» на живом экране: [секунда от начала суток, ₽] по порядку.

    День — сегодня до текущей минуты; пока сегодня оплат нет (сразу после полуночи) — вчера целиком.
    """
    today = parse_ts(now).replace(hour=0, minute=0, second=0)

    def paid(start, end):
        rows = con.execute(
            "SELECT ts, rub FROM orders WHERE ts>=? AND ts<? AND state=1 ORDER BY ts, kind, id LIMIT ?",
            (fmt_ts(start), end, REPLAY_LIMIT))
        return [[int((parse_ts(ts) - start).total_seconds()), round(rub or 0)] for ts, rub in rows]

    orders = paid(today, now)
    if orders:
        return {"day": now[:10], "today": True, "until": int((parse_ts(now) - today).total_seconds()),
                "orders": orders}
    yesterday = today - dt.timedelta(days=1)
    return {"day": fmt_ts(yesterday)[:10], "today": False, "until": 24 * 3600,
            "orders": paid(yesterday, fmt_ts(today))}


MISSED_DAYS = 31          # дальше в прошлое пропущенные оплаты не ищем
MISSED_LIMIT = 5000       # и больше стольких (самых свежих) не отдаём


def missed(con, now, since):
    """Оплаты, которые статистика заметила начиная с момента since: [номер, ₽, входит ли в сегодня] по порядку.

    Нужны странице, чтобы при открытии показать всё, что пришло, пока её не открывали. Секунда since
    входит в ответ: показанные в эту же секунду оплаты страница отбрасывает сама, по номерам.
    """
    since = max(since, fmt_ts(parse_ts(now) - dt.timedelta(days=MISSED_DAYS)))
    rows = con.execute(
        "SELECT kind, id, rub, ts FROM ("
        "  SELECT kind, id, rub, ts, seen FROM orders WHERE seen>=? AND state=1"
        "  ORDER BY seen DESC, kind DESC, id DESC LIMIT ?"
        ") ORDER BY seen, kind, id", (since, MISSED_LIMIT))
    today = now[:10]
    return {"since": since,
            "orders": [[order_id(kind, oid), round(rub or 0), int(ts[:10] == today)] for kind, oid, rub, ts in rows]}


STAR_RATE_DAYS = 30
STAR_RATE_DEFAULT = 1.3   # ₽ за звезду, пока в боте нет продаж звёзд с известной закупкой


def star_rub(con, now):
    """Сколько рублей стоит одна звезда: закупочная цена звёзд в боте (сумма минус прибыль) за 30 дней.

    По ней звёзды, которыми платят в smartAIbot и VPN, пересчитываются в рубли на главном экране.
    """
    since = fmt_ts(parse_ts(now) - dt.timedelta(days=STAR_RATE_DAYS))
    cost, qty = con.execute(
        "SELECT SUM(rub-profit), SUM(qty) FROM orders WHERE state=1 AND product='stars' AND qty>0 "
        "AND profit IS NOT NULL AND ts>=?", (since,)).fetchone()
    return round(cost / qty, 3) if qty and cost and cost > 0 else STAR_RATE_DEFAULT


def live(con, now):
    """Живой экран: счётчики, сегодня против вчера и того же дня прошлой недели к этому же часу, темп по часам и лента."""
    n, rub, profit, stars = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(rub),0), COALESCE(SUM(profit),0), "
        "COALESCE(SUM(CASE WHEN product='stars' THEN qty END),0) FROM orders WHERE state=1").fetchone()
    buyers_n = con.execute("SELECT COUNT(*) FROM buyers").fetchone()[0]
    users_n = sum(con.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0] for table in USER_TABLES.values())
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
    has_week = bool(first_order) and first_order[:10] <= fmt_ts(day0 - WEEK)[:10]     # истории меньше недели — не сравниваем
    feed = _with_first(con, [_order(r) for r in con.execute(
        "SELECT %s FROM orders WHERE state=1 ORDER BY seen DESC, id DESC LIMIT 30" % ORDER_COLS)])
    starts = [s for s in (first_order, first_user) if s]
    return {
        "now": now,
        "first": min(starts)[:10] if starts else now[:10],
        "total": {"orders": n, "rub": round(rub), "profit": round(profit), "stars": stars,
                  "buyers": buyers_n, "users": users_n},
        "today": slice_(day0, dnow + dt.timedelta(seconds=1)),
        "yesterday_same_time": slice_(day0 - one, dnow - one),
        "yesterday": slice_(day0 - one, day0),
        "week_same_time": slice_(day0 - WEEK, dnow - WEEK) if has_week else None,
        "week": slice_(day0 - WEEK, day0 - WEEK + one) if has_week else None,
        # Цифры сегодняшнего дня для плиток — те же правила, что и в разделе «График».
        "day": kpi(con, fmt_ts(day0), fmt_ts(day0 + one)),
        "pace": {"today": _hourly_rub(con, day0), "yesterday": _hourly_rub(con, day0 - one),
                 "week": _hourly_rub(con, day0 - WEEK) if has_week else None},
        "feed": feed,
    }
