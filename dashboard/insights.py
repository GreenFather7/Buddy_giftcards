"""Что работает: почему одни платят, а другие нет, и как возвращаются бросившие оплату.

По экранам оплаты бота звёзд (pay_screens) за последние дни: доля оплаченных в разрезах — впервые ли человек
покупает, цена подписчика или обычная, товар и сумма, время, который это экран за сутки, откуда пришёл, было ли перед
этим наше сообщение. Каждая связь проверяется отдельно у новичков и у вернувшихся: так видно, держится ли она сама
по себе (подписчики платят чаще — потому что подписка или потому что они постоянные?).

Возвраты: кто бросил экран и в течение недели всё-таки купил — что было между: наше сообщение (какая группа), подписка
на канал (следующий экран — уже по цене подписчика), напоминание бота или сам.

Это связи, а не доказательства: каждая находка — гипотеза, её проверяет рассылка с контролем (campaign.py).
"""
import math
from collections import defaultdict

DAYS = 30
MIN_N = 50                 # меньше стольких экранов в разрезе — не показываем (цифра случайная)
STRONG_Z = 3.0             # насколько уверенно отличие от среднего, чтобы назвать его связью
COMEBACK_DAYS = 7

DIMENSIONS = (
    ("buyer", "Покупал ли раньше"),
    ("price", "Цена звёзд"),
    ("product", "Что покупает"),
    ("amount", "Сколько звёзд"),
    ("attempt", "Который экран за сутки"),
    ("daypart", "Время суток"),
    ("source", "Откуда пришёл"),
    ("message", "Наше сообщение до этого"),
)
PRODUCTS = {"stars": "звёзды", "premium": "Premium", "gift": "подарки"}


def _amount(product, stars):
    if product != "stars" or not stars:
        return None
    return "50" if stars <= 50 else "51–100" if stars <= 100 else "101–250" if stars <= 250 \
        else "251–500" if stars <= 500 else "больше 500"


def _daypart(ts):
    h = int(ts[11:13])
    return "ночь (0–6)" if h < 7 else "утро (7–11)" if h < 12 else "день (12–17)" if h < 18 else "вечер (18–23)"


def _source(label):
    lab = (label or "").lower()
    if lab in ("organic", "", "start"):
        return "сам нашёл бота"
    return "по реферальной ссылке" if lab.isdigit() or "ref" in lab else "реклама и другие боты"


def _screens(con, now, days):
    return con.execute(
        "SELECT p.user_id, p.ts, p.product, p.stars, p.price_kind, p.paid, "
        "(SELECT COUNT(*) FROM orders o WHERE o.user_id=p.user_id AND o.state=1 AND o.ts<p.ts), "
        "(SELECT COUNT(*) FROM pay_screens q WHERE q.user_id=p.user_id AND q.ts<p.ts AND q.ts>=datetime(p.ts,'-1 day')), "
        "(SELECT u.label FROM users u WHERE u.user_id=p.user_id LIMIT 1), "
        "(SELECT w.reason FROM winback w WHERE w.user_id=p.user_id AND w.sent IS NOT NULL AND w.ok=1 AND w.sent<p.ts "
        "AND w.sent>=datetime(p.ts,'-2 days') ORDER BY w.sent DESC LIMIT 1) "
        "FROM pay_screens p WHERE p.paid IN (0,1) AND p.ts>=datetime(?, ?) AND p.ts<=?",
        (now, "-%d days" % days, now)).fetchall()


def _features(row):
    uid, ts, product, stars, price, paid, before, tries, label, reason = row
    return {
        "buyer": "впервые" if not before else "2–3-я покупка" if before <= 2 else "постоянный (4-я и дальше)",
        "price": ({"sub": "цена подписчика", "regular": "обычная цена"}.get(price) if product == "stars" else None),
        "product": PRODUCTS.get(product, product),
        "amount": _amount(product, stars),
        "attempt": "первый экран" if not tries else "второй экран" if tries == 1 else "третий и дальше",
        "daypart": _daypart(ts),
        "source": _source(label),
        "message": "было за 2 дня до экрана" if reason else "не было",
    }


def _cell(n, p, base):
    rate = p / n
    z = (rate - base) / math.sqrt(base * (1 - base) / n) if 0 < base < 1 else 0
    return {"n": n, "paid": p, "rate": round(100 * rate, 1), "diff": round(100 * (rate - base), 1),
            "strong": abs(z) >= STRONG_Z}


def drivers(con, now, days=DAYS):
    """Доля оплаченных экранов в разрезах: всего и отдельно у новичков и у вернувшихся (держится ли связь сама)."""
    rows = _screens(con, now, days)
    if not rows:
        return {"screens": 0, "rate": None, "dims": []}
    feats = [(_features(r), r[5]) for r in rows]
    base = sum(p for _, p in feats) / len(feats)
    strata = {"впервые": [f for f in feats if f[0]["buyer"] == "впервые"],
              "уже покупал": [f for f in feats if f[0]["buyer"] != "впервые"]}
    sbase = {k: (sum(p for _, p in v) / len(v) if v else 0) for k, v in strata.items()}
    out = []
    for key, title in DIMENSIONS:
        acc = defaultdict(lambda: [0, 0])
        by = defaultdict(lambda: defaultdict(lambda: [0, 0]))
        for f, p in feats:
            v = f[key]
            if v is None:
                continue
            acc[v][0] += 1
            acc[v][1] += p
            s = "впервые" if f["buyer"] == "впервые" else "уже покупал"
            by[v][s][0] += 1
            by[v][s][1] += p
        values = []
        for v, (n, p) in sorted(acc.items(), key=lambda x: -x[1][0]):
            if n < MIN_N:
                continue
            cell = dict(_cell(n, p, base), value=v)
            if key != "buyer":            # та же связь внутри новичков и внутри вернувшихся
                cell["within"] = {s: _cell(m, q, sbase[s]) for s, (m, q) in by[v].items() if m >= MIN_N}
            values.append(cell)
        if values:
            out.append({"key": key, "title": title, "values": values})
    return {"screens": len(rows), "rate": round(100 * base, 1), "dims": out,
            "strata": {k: round(100 * v, 1) for k, v in sbase.items()}}


def comebacks(con, now, days=DAYS, examples=12):
    """Кто бросил экран оплаты и в течение недели всё-таки купил — и что было между: наше сообщение, подписка на канал
    (следующий экран — уже по цене подписчика), напоминание бота или сам."""
    rows = con.execute(
        "SELECT p.user_id, p.ts, p.product, p.stars, p.price_kind, p.reminded, "
        "(SELECT MIN(o.ts) FROM orders o WHERE o.user_id=p.user_id AND o.state=1 AND o.ts>p.ts "
        " AND o.ts<=datetime(p.ts, ?)) "
        "FROM pay_screens p WHERE p.paid=0 AND p.ts>=datetime(?, ?) AND p.ts<=datetime(?, ?) "
        "AND p.ts=(SELECT MAX(q.ts) FROM pay_screens q WHERE q.user_id=p.user_id AND q.paid=0 AND q.ts<=datetime(p.ts,'+1 day'))",
        ("+%d days" % COMEBACK_DAYS, now, "-%d days" % days, now, "-1 hours")).fetchall()
    paths, hours, cases = defaultdict(int), defaultdict(list), []
    abandoned = len(rows)
    for uid, ts, product, stars, price, reminded, back in rows:
        if not back:
            continue
        msg = con.execute("SELECT reason, sent FROM winback WHERE user_id=? AND sent IS NOT NULL AND ok=1 AND sent>? "
                          "AND sent<? ORDER BY sent LIMIT 1", (uid, ts, back)).fetchone()
        sub = price == "regular" and con.execute(
            "SELECT 1 FROM pay_screens WHERE user_id=? AND ts>? AND ts<=? AND price_kind='sub' LIMIT 1",
            (uid, ts, back)).fetchone()
        gap = con.execute("SELECT (julianday(?) - julianday(?)) * 24", (back, ts)).fetchone()[0]
        # Напоминание бота приходило через 10 минут, экран закрывался через 15: его заслуга — только покупка в течение часа.
        path = "после нашего сообщения" if msg else "подписался на канал и купил дешевле" if sub \
            else "после напоминания бота (в течение часа)" if reminded and gap <= 1 else "вернулся сам"
        paths[path] += 1
        hours[path].append(gap)
        if len(cases) < examples * 4:
            cases.append({"user_id": uid, "abandoned": ts, "what": _what(product, stars), "price": price,
                          "message": msg[0] if msg else None, "message_at": msg[1] if msg else None, "paid_at": back,
                          "path": path, "hours": round(gap, 1)})
    back_n = sum(paths.values())
    cases.sort(key=lambda c: c["paid_at"], reverse=True)
    return {"abandoned": abandoned, "returned": back_n, "rate": round(100 * back_n / abandoned, 1) if abandoned else None,
            "paths": [{"path": k, "n": v, "share": round(100 * v / back_n, 1) if back_n else 0,
                       "median_hours": round(sorted(hours[k])[len(hours[k]) // 2], 1)}
                      for k, v in sorted(paths.items(), key=lambda x: -x[1])],
            "cases": cases[:examples]}


def _what(product, stars):
    if product == "stars" and stars:
        return "{:,}".format(stars).replace(",", " ") + " звёзд"
    return PRODUCTS.get(product, product or "")


def hypotheses(dr):
    """Что проверить рассылкой: сильные связи словами — каждая станет тестом с контролем, а не правилом."""
    out = []
    dims = {d["key"]: d for d in dr.get("dims", [])}
    strata = dr.get("strata") or {}
    if strata.get("впервые") is not None and strata.get("уже покупал") is not None:
        gap = strata["уже покупал"] - strata["впервые"]
        if gap >= 20:
            out.append("Новички оплачивают %.0f%% экранов, вернувшиеся — %.0f%%: главный барьер — первая покупка. "
                       "Проверять: напоминание новичку с медведем, доверие (отзывы, «уже купили N человек»), "
                       "маленький первый пакет." % (strata["впервые"], strata["уже покупал"]))
    for key, sub, title in (("price", "цена подписчика", "Цена подписчика"),):
        cell = next((v for v in dims.get(key, {}).get("values", []) if v["value"] == sub), None)
        if cell and cell["strong"]:
            inside = cell.get("within") or {}
            parts = ", ".join("у %s %+.0f п.п." % ("новичков" if s == "впервые" else "вернувшихся", c["diff"])
                              for s, c in sorted(inside.items()))
            out.append("%s: оплачивают %.0f%% (%+.0f п.п. в целом, но %s). Большая часть разницы — потому что "
                       "подписываются постоянные покупатели. Проверять подписку стоит на вернувшихся; новичков она "
                       "почти не двигает." % (title, cell["rate"], cell["diff"], parts))
    for cell in dims.get("amount", {}).get("values", []):
        if cell["strong"] and cell["diff"] <= -10:
            out.append("Крупные заказы (%s звёзд) оплачивают реже: %.0f%%. Проверять: в напоминании предложить "
                       "пакет поменьше или оплату частями." % (cell["value"], cell["rate"]))
            break
    att = next((v for v in dims.get("attempt", {}).get("values", []) if v["value"] == "третий и дальше"), None)
    if att and att["strong"] and att["diff"] > 0:
        out.append("Кто открывает экран оплаты в третий раз за сутки, платит чаще (%.0f%%): человек хочет купить, но "
                   "что-то мешает. Проверять: короткое сообщение с помощью сразу после второго брошенного экрана."
                   % att["rate"])
    return out


def report(con, now):
    """Для вкладки и ежедневного разбора: связи, возвраты, примеры и что проверить."""
    dr = drivers(con, now)
    return {"drivers": dr, "comebacks": comebacks(con, now), "hypotheses": hypotheses(dr), "days": DAYS}
