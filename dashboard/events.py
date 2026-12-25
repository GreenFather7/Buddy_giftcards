"""Действия людей в ботах: что человек делал — запускал бота, какие разделы открывал, что выбирал, где остановился.

Источники (API ботов, тот же ключ): у бота звёзд и Gram-бота — журнал bot_events (запуск, кнопки, ввод, экран
оплаты, отказы бота, мини-приложение), у Steam-бота — funnel_events (заход, раздел, регион, товар, счёт, ошибки).
У бота звёзд ещё экраны оплаты pay_nudges: что выбрал (звёзды, Premium, подарок), по какой цене (подписчика или
обычной), оплатил ли — для догоняющих сообщений.

Храним KEEP_DAYS дней (боты хранят 120–180). Забираем в проходе синхронизации, не больше PAGES страниц за проход
у каждого источника: первая загрузка растягивается на несколько минут и не задерживает оплаты.
Время — в часах бота звёзд, как у оплат: у Gram-бота — со сдвигом его базы, у Steam-бота журнал в UTC.
Тексты людей боты не отдают (detail — только имя кнопки, шаг, причина); админов не храним.
"""
import calendar
import json
import logging
import sqlite3
import time

from .client import ApiError
from .eventtext import PRODUCT_NAMES, describe, rub_text  # noqa: F401  (describe — для страницы и тестов)

log = logging.getLogger("events")

KEEP_DAYS = 180
PAGES = 4
PAGE = 20000
LABELS_EVERY = 6 * 3600
REF_EVERY = 6 * 3600       # рефералы и их балансы (бот звёзд) — целиком, раз в 6 часов: таблицы небольшие
SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  bot TEXT NOT NULL, id TEXT NOT NULL, user_id INTEGER, ts TEXT, kind TEXT, detail TEXT, product TEXT,
  region TEXT, amount REAL, channel TEXT, PRIMARY KEY(bot, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS events_user ON events(user_id, ts);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS pay_screens(
  id INTEGER PRIMARY KEY, user_id INTEGER, ts TEXT, product TEXT, stars INTEGER, months INTEGER, gift_id INTEGER,
  price_kind TEXT, paid INTEGER, reminded INTEGER, closed TEXT);
CREATE INDEX IF NOT EXISTS pay_screens_user ON pay_screens(user_id, ts);
CREATE INDEX IF NOT EXISTS pay_screens_ts ON pay_screens(ts);
"""
# (бот, раздел API, таблица, колонка «что сделал»)
SOURCES = (("stars", "", "bot_events", "event"), ("gram", "/gram", "bot_events", "event"),
           ("steam", "/steam", "funnel_events", "step"))
PAY_SCREENS_RECHECK_DAYS = 3   # экран закрывают и отмечают «оплачен» позже — свежие перечитываем


def _fmt(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(epoch))


def _epoch(ts):
    return calendar.timegm(time.strptime(str(ts)[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S"))


class Events:
    def __init__(self, store, client):
        self.store, self.client = store, client
        self.store.db.executescript(SCHEMA)
        self.store.db.commit()
        self._labels_at = 0
        self._ref_at = 0

    # ---- чтение API ----

    def _page(self, section, table, after, since):
        params = {"limit": PAGE}
        if after:
            params["after"] = after
        else:
            params["from"] = since
        while True:
            try:
                data = self.client.get(section + "/data/" + table, params, guard=not section)
                break
            except ApiError as exc:              # долгий запрос API обрывает ответом 503 — уменьшаем страницу
                if exc.status == 503 and params["limit"] > 1000:
                    params["limit"] //= 2
                    continue
                raise
        return data.get("columns") or [], data.get("rows") or [], data.get("next_after")

    def _when(self, bot, ts):
        """Время события в часах бота звёзд: у Steam-бота журнал в UTC, у Gram-бота — сдвиг его базы."""
        if not ts:
            return None
        if bot == "steam":
            offset = int(round(float(getattr(self.store, "time_offset", 0) or 0) / 60.0)) * 60
            return _fmt(_epoch(str(ts)) + offset)
        if bot == "gram":
            return self.store._ts(ts, "gram")
        return str(ts)[:19]

    def pull(self, now, between=lambda: None):
        """Один проход: новые события каждого бота (не больше PAGES страниц) и свежие экраны оплаты.
        between — что сделать между страницами (быстрое чтение оплат). Возвращает, сколько событий сохранили."""
        db = self.store.db
        since = _fmt(_epoch(now) - KEEP_DAYS * 86400)
        saved = 0
        admins = {uid for (uid,) in db.execute("SELECT user_id FROM steam_users WHERE is_admin=1")}
        for bot, section, table, kind_col in SOURCES:
            key = "ev_after_" + bot
            after = self.store.get_meta(key, "") or None
            for _ in range(PAGES):
                cols, rows, nxt = self._page(section, table, after, since)
                saved += self._save(bot, cols, rows, kind_col, admins if bot == "steam" else ())
                if nxt is not None:
                    after = str(nxt)
                elif rows:
                    i = cols.index("id")
                    after = str(rows[-1][i])
                self.store.set_meta(key, after or "")
                db.commit()
                between()
                if nxt is None:
                    break
        self._pay_screens(now)
        self._labels(now)
        self._referrals()
        return saved

    def _all(self, table):
        """Вся таблица бота звёзд постранично (у таблиц без даты — только после ключа)."""
        cols, rows, after = [], [], None
        for _ in range(50):
            params = {"limit": PAGE}
            if after is not None:
                params["after"] = after
            data = self.client.get("/data/" + table, params, guard=True)
            cols = data.get("columns") or cols
            rows += data.get("rows") or []
            after = data.get("next_after")
            if after is None:
                break
        return cols, rows

    def _referrals(self):
        """Кто кого пригласил (referrals) и реферальные балансы (referral_balance) — заменяем целиком."""
        if time.time() - self._ref_at < REF_EVERY:
            return
        db = self.store.db
        cols, rows = self._all("referrals")
        i = {c: n for n, c in enumerate(cols)}
        pairs = [(r[i["owner_user_id"]], r[i["referral_user_id"]]) for r in rows
                 if "owner_user_id" in i and isinstance(r[i["owner_user_id"]], int) and isinstance(r[i["referral_user_id"]], int)]
        bcols, brows = self._all("referral_balance")
        j = {c: n for n, c in enumerate(bcols)}
        balances = [(r[j["user_id"]], r[j.get("balance")] if "balance" in j else None, r[j["total"]] if "total" in j else None,
                     r[j["status"]] if "status" in j else None) for r in brows if "user_id" in j and r[j["user_id"]]]
        if pairs:                                  # пустой ответ — не стираем то, что было
            db.execute("DELETE FROM ref_pairs")
            db.executemany("INSERT OR IGNORE INTO ref_pairs(owner, ref) VALUES(?,?)", pairs)
        if balances:
            db.execute("DELETE FROM ref_balance")
            db.executemany("INSERT OR REPLACE INTO ref_balance(user_id, balance, total, status) VALUES(?,?,?,?)", balances)
        db.commit()
        self._ref_at = time.time()

    def _save(self, bot, cols, rows, kind_col, admins):
        if not rows:
            return 0
        i = {c: n for n, c in enumerate(cols)}
        get = lambda r, c: r[i[c]] if c in i and i[c] < len(r) else None   # noqa: E731
        out = []
        for r in rows:
            uid = get(r, "user_id")
            if not isinstance(uid, int) or isinstance(uid, bool) or uid in admins:
                continue
            detail = get(r, "detail") if bot != "steam" else (get(r, "source") or get(r, "at"))
            amount = get(r, "amount")
            out.append((bot, str(get(r, "id")), uid, self._when(bot, get(r, "ts")), get(r, kind_col),
                        None if detail is None else str(detail)[:64], get(r, "product"), get(r, "region"),
                        amount if isinstance(amount, (int, float)) and not isinstance(amount, bool) else None,
                        get(r, "channel")))
        self.store.db.executemany(
            "INSERT OR IGNORE INTO events(bot,id,user_id,ts,kind,detail,product,region,amount,channel) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)", out)
        return len(out)

    def _pay_screens(self, now):
        """Экраны оплаты бота звёзд: первый раз — за KEEP_DAYS, потом — последние дни заново (отметки ставятся позже)."""
        db = self.store.db
        first = self.store.get_meta("ev_pay_loaded") != "1"
        days = KEEP_DAYS if first else PAY_SCREENS_RECHECK_DAYS
        after, since = None, _fmt(_epoch(now) - days * 86400)
        for _ in range(PAGES * 3):
            cols, rows, nxt = self._page("", "pay_nudges", after, since)
            i = {c: n for n, c in enumerate(cols)}
            get = lambda r, c: r[i[c]] if c in i and i[c] < len(r) else None   # noqa: E731
            db.executemany(
                "INSERT OR REPLACE INTO pay_screens(id,user_id,ts,product,stars,months,gift_id,price_kind,paid,reminded,"
                "closed) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                [(get(r, "id"), get(r, "user_id"), str(get(r, "created_at") or "")[:19], get(r, "product_type"),
                  get(r, "amount_in_stars"), get(r, "premium_months"), get(r, "gift_id"), get(r, "price_kind"),
                  1 if get(r, "paid_by_close") else (0 if get(r, "closed_at") else None),
                  1 if get(r, "reminder_sent") else 0, get(r, "closed_at")) for r in rows if get(r, "id") is not None])
            db.commit()
            if nxt is None:
                break
            after = nxt
        if first:
            self.store.set_meta("ev_pay_loaded", "1")
            db.commit()

    def _labels(self, now):
        """Подписи кнопок, шагов и разделов из /schema бота звёзд — чтобы в карточке было «Premium», а не код кнопки."""
        if time.time() - self._labels_at < LABELS_EVERY:
            return
        labels = (self.client.get("/schema", guard=True) or {}).get("labels") or {}
        if labels:
            self.store.set_meta("ev_labels", json.dumps(labels, ensure_ascii=False))
            self.store.db.commit()
        self._labels_at = time.time()

    def cleanup(self, now):
        cut = _fmt(_epoch(now) - KEEP_DAYS * 86400)
        # «медведя подарили» храним всегда: по нему решаем, обещать ли медведя (winback._bear_sure)
        self.store.db.execute("DELETE FROM events WHERE ts < ? AND NOT (COALESCE(kind,'')='bonus' AND COALESCE(detail,'') IN "
                              "('first_gift:sent','first_gift:holdout'))", (cut,))
        self.store.db.execute("DELETE FROM pay_screens WHERE ts < ?", (cut,))
        self.store.db.commit()


# ---- для страницы ----

BOT_NAMES = {"stars": "бот звёзд", "steam": "Steam-бот", "gram": "Gram-бот"}
_rub = rub_text


def labels(con):
    row = con.execute("SELECT value FROM meta WHERE key='ev_labels'").fetchone()
    try:
        return json.loads(row[0]) if row else {}
    except (TypeError, ValueError):
        return {}


def _plural(n, one, few, many):
    n = abs(int(n)) % 100
    if 10 < n < 20:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many


def order_text(bot, product, qty, title, self_):
    """Что купили — словами, как в списке оплат на странице: «500 звёзд», «Premium на 3 мес. · другу», «40 Gram»."""
    friend = " · другу" if self_ == 0 else ""
    if title:
        return title
    if product == "stars" and qty:
        return "{:,}".format(int(qty)).replace(",", "\u00a0") + " " + _plural(qty, "звезда", "звезды", "звёзд") + friend
    if product == "premium" and qty:
        return "Premium на %s мес.%s" % (qty, friend)
    if product == "topup":
        return "%s Gram" % qty if bot == "gram" else "Gram · %s TON" % qty
    if product == "gift":
        return "подарок"
    return PRODUCT_NAMES.get(product or "", product or "покупка")


PAID_TEXT = {1: "оплатил", 2: "оплатил, но деньги вернули или заказ не выдан"}
# С этого дня (часы бота звёзд) в отказе «нет своего username» бот звёзд показывает гифку, как его поставить.
USERNAME_GIF_SINCE = "2026-12-20 00:00:00"
NO_USERNAME = "no_own_username"
GIF_SHOWN = " · показал гифку, как поставить"
# Купил себе — значит, username поставил: без него бот звёзд себе не продаёт. Купил другу — просто «после гифки».
GIF_MARKS = {True: "поставил username после гифки", False: "после гифки про username"}
MARK_SCAN = 50             # больше отказов или выборов друга одного человека не разбираем
# Кнопка «Выбрать друга» есть и в боте звёзд, и в его мини-приложении. В боте выбор друга — ввод friend_picked:товар
# (первый 20.12.2026 19:27). В мини-приложении friend/prepare оно зовёт само при каждом открытии (готовит кнопку,
# с 20.12.2026 19:14) — это ещё не выбор; выбрали — friend/picked (первый 20.12.2026 20:54).
# Покупка другу в течение часа после выбора — через кнопку.
FRIEND_PICK = "friend/picked"
FRIEND_PICK_BOT = "friend_picked:"
FRIEND_WINDOW = "+1 hour"
FRIEND_MARK = "подарил через «Выбрать друга»"


def gif_shown(bot, kind, detail, ts):
    """Этот отказ бота звёзд пришёл с гифкой про username."""
    return bot == "stars" and kind == "notice" and detail == NO_USERNAME and (ts or "") >= USERNAME_GIF_SINCE


def username_gif_buys(con, user_id):
    """Покупки в боте звёзд, первые после отказа «нет username» с гифкой: {(kind, id заказа): пометка}."""
    marks = {}
    refusals = con.execute("SELECT ts FROM events WHERE user_id=? AND bot='stars' AND kind='notice' AND detail=? "
                           "AND ts>=? ORDER BY ts LIMIT ?",
                           (int(user_id), NO_USERNAME, USERNAME_GIF_SINCE, MARK_SCAN)).fetchall()
    for (refused,) in refusals:
        first = con.execute("SELECT kind, id, self FROM orders WHERE user_id=? AND bot='stars' AND state=1 AND ts>? "
                            "ORDER BY ts LIMIT 1", (int(user_id), refused)).fetchone()
        if first:
            marks[(first[0], first[1])] = GIF_MARKS[first[2] == 1]
    return marks


def friend_pick_buys(con, user_id):
    """Покупки другу в боте звёзд, первые за час после выбора друга кнопкой: {(kind, id заказа): пометка}."""
    picks = con.execute("SELECT ts FROM events WHERE user_id=? AND bot='stars' AND ((kind='app' AND detail=?) "
                        "OR (kind='input' AND substr(detail, 1, ?)=?)) ORDER BY ts LIMIT ?",
                        (int(user_id), FRIEND_PICK, len(FRIEND_PICK_BOT), FRIEND_PICK_BOT, MARK_SCAN)).fetchall()
    found = (con.execute("SELECT kind, id FROM orders WHERE user_id=? AND bot='stars' AND state=1 AND self=0 "
                         "AND ts>=? AND ts<datetime(?, ?) ORDER BY ts LIMIT 1",
                         (int(user_id), picked, picked, FRIEND_WINDOW)).fetchone() for (picked,) in picks)
    return {tuple(first): FRIEND_MARK for first in found if first}


def _join_marks(*parts):
    """Пометки к одной покупке из разных источников — через точку: «после гифки про username · подарил через…»."""
    keys = {key for part in parts for key in part}
    return {key: " · ".join(part[key] for part in parts if key in part) for key in keys}


def payments(con, user_id, names, limit=20):
    """Оплаты человека во всех ботах и в GPT — для журнала, в часах бота звёзд.
    Время — момент оплаты: у игр бота звёзд и Steam-бота его отдаёт сам бот (paid_at). У счетов бота звёзд и
    Gram-бота в заказе только время счёта, поэтому — когда статистика заметила оплату (seen; опрос раз в
    полминуты, отстаёт меньше минуты), а у старых заказов, загруженных историей, — время счёта.
    Покупка после отказа «нет username» с гифкой и покупка другу после «Выбрать друга» помечены (mark)."""
    marks = _join_marks(username_gif_buys(con, user_id), friend_pick_buys(con, user_id))
    out = []
    for bot, ts, product, qty, title, rub, state, self_, kind, oid in con.execute(
            "SELECT o.bot, COALESCE(CASE o.kind WHEN 1 THEN g.paid_at WHEN 3 THEN s.paid_at ELSE o.seen END, o.ts), "
            "o.product, o.qty, o.title, o.rub, o.state, o.self, o.kind, o.id FROM orders o "
            "LEFT JOIN games g ON o.kind=1 AND g.id=o.id LEFT JOIN steam_games s ON o.kind=3 AND s.id=o.id "
            "WHERE o.user_id=? AND o.state IN (1,2) ORDER BY o.ts DESC LIMIT ?", (int(user_id), limit)):
        row = {"ts": ts, "bot": names.get(bot, bot), "paid": state == 1,
               "text": "%s: %s · %s" % (PAID_TEXT[state], order_text(bot, product, qty, title, self_), _rub(rub))}
        mark = marks.get((kind, oid))
        out.append(dict(row, mark=mark) if mark else row)
    try:
        gpt = con.execute("SELECT ts, rub, title FROM gpt_pays WHERE user_id=? ORDER BY ts DESC LIMIT ?",
                          (int(user_id), limit)).fetchall()
    except sqlite3.OperationalError:                 # оплат GPT ещё нет (входа GPT нет)
        gpt = []
    for ts, rub, title in gpt:
        what = " · ".join(p for p in (title, _rub(rub) if rub is not None else None) if p)
        out.append({"ts": ts, "bot": names.get("gpt", "GPT-бот"), "paid": True,
                    "text": "оплатил в GPT" + (": " + what if what else "")})
    return out


# Чем закончился экран оплаты. Бот звёзд отмечал это сам через 15 минут, но с 18.12.2026 12:29 не отмечает. Тогда смотрим
# на заказ: счёт бот создаёт вместе с экраном, не дальше 10 секунд. Сверка с отметками бота: из 8 655 «не оплатил»
# разошлись 7. Нет такого счёта и 15 минут прошло — не оплатил (бот в эти 15 минут засчитывал и соседний экран).
SCREEN_PAID_SQL = (
    "COALESCE(p.paid, CASE WHEN EXISTS(SELECT 1 FROM orders o WHERE o.user_id=p.user_id AND o.bot='stars' AND o.state IN (1,2) "
    "AND o.product=p.product AND o.ts BETWEEN datetime(p.ts,'-10 seconds') AND datetime(p.ts,'+10 seconds')) THEN 1 "
    "WHEN p.ts<datetime(?,'-15 minutes') THEN 0 END)")


def person(con, user_id, now, limit=40):
    """Последние действия человека во всех ботах (сначала новые) — вместе с нашими рассылками ему (ours) и его
    оплатами (paid) — и его экраны оплаты в боте звёзд."""
    from . import campaign, winback   # здесь, а не наверху: winback сам не зависит от журнала действий
    lab = labels(con)
    acts = [{"ts": ts, "bot": BOT_NAMES.get(bot, bot),
             "text": describe((bot, kind, detail, product, region, amount), lab)
             + (GIF_SHOWN if gif_shown(bot, kind, detail, ts) else "")}
            for bot, kind, detail, product, region, amount, ts in con.execute(
                "SELECT bot, kind, detail, product, region, amount, ts FROM events WHERE user_id=? "
                "ORDER BY ts DESC LIMIT ?", (int(user_id), limit))]
    titles = {g["key"]: g["title"] for g in winback.GROUPS}
    for sent, reason, ok in con.execute("SELECT sent, reason, ok FROM winback WHERE user_id=? AND control=0 "
                                        "AND sent IS NOT NULL ORDER BY sent DESC LIMIT 20", (int(user_id),)):
        acts.append({"ts": sent, "bot": campaign.BOT_TITLES.get(campaign.bot_of(reason), ""), "ours": True,
                     "text": "получил нашу рассылку «%s»" % titles.get(reason, reason) if ok != 0
                     else "наша рассылка «%s» не дошла: бот заблокирован" % titles.get(reason, reason)})
    acts += payments(con, user_id, campaign.BOT_TITLES)
    acts = sorted(acts, key=lambda a: a["ts"] or "", reverse=True)[:limit]
    screens = [{"ts": ts, "what": _screen_text(product, stars, months), "price": price_kind,
                "paid": paid} for ts, product, stars, months, price_kind, paid in con.execute(
                    "SELECT p.ts, p.product, p.stars, p.months, p.price_kind, " + SCREEN_PAID_SQL + " FROM pay_screens p "
                    "WHERE p.user_id=? ORDER BY p.ts DESC LIMIT 20", (now, int(user_id)))]
    return {"actions": acts, "screens": screens}


def _screen_text(product, stars, months):
    if product == "stars" and stars:
        return "{:,}".format(stars).replace(",", " ") + " звёзд"
    if product == "premium" and months:
        return "Premium на %s мес." % months
    if product == "gift":
        return "подарок"
    return PRODUCT_NAMES.get(product or "", product or "")
