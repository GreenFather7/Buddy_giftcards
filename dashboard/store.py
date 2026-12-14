"""Локальная копия данных в SQLite и правила расчёта.

Сырые таблицы (invoices, games, users) повторяют API. Из них строятся:
  orders   — оплаченные заказы всех товаров в одном виде (по ним считаются деньги);
  buyers   — итоги по каждому покупателю;
  attempts — попытки покупки по дням (для конверсии в оплату);
  user_days — новые пользователи по дням.

Правила взяты из справочника API (/api/agent/guide):
  * деньги получены — статусы PAID_STATUSES; рубли и USDT в строке — одна сумма;
  * строки админов, промокодов (PROMO) и тестов антифрода (AFTEST) исключаются;
  * один экран оплаты = несколько строк invoices, поэтому попытки считаются
    склейкой строк, а не по строкам.
"""
import calendar
import json
import os
import secrets
import sqlite3
import threading
import time

PAID_STATUSES = {"PAYMENT COMPLETED", "PROCESSING", "TRANSACTION_COMPLETED", "COMPLETED"}
# Оплачен, но деньги возвращены или выдать не удалось.
PROBLEM_STATUSES = {"NOT FOUND", "FAILED", "REFUNDED"}
GAME_PAID = {"PAID", "PROCESSING", "SUCCESS", "STUCK"}
GAME_PROBLEM = {"FAIL", "REFUNDED"}
EXCLUDED_PROVIDERS = {"PROMO", "AFTEST"}
PROFIT_SANITY = 2  # |прибыль| > 2 выручек — недостоверна (правило из справочника)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, user_id INTEGER, label TEXT, lang TEXT, reg TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS users_uid ON users(user_id);
CREATE INDEX IF NOT EXISTS users_reg ON users(reg);
CREATE INDEX IF NOT EXISTS users_admin ON users(user_id) WHERE is_admin=1;

CREATE TABLE IF NOT EXISTS invoices(
  id INTEGER PRIMARY KEY, user_id INTEGER, date TEXT, status TEXT, provider TEXT,
  product TEXT, channel TEXT, recipient TEXT, stars INTEGER, months INTEGER,
  gift_id INTEGER, gram INTEGER, rub REAL, profit REAL, paid INTEGER, promo INTEGER,
  self INTEGER);
CREATE INDEX IF NOT EXISTS invoices_date ON invoices(date);
CREATE INDEX IF NOT EXISTS invoices_user ON invoices(user_id);

CREATE TABLE IF NOT EXISTS games(
  id INTEGER PRIMARY KEY, user_id INTEGER, created TEXT, paid_at TEXT, status TEXT,
  product TEXT, channel TEXT, method TEXT, title TEXT, rub REAL, profit REAL,
  paid INTEGER);

CREATE TABLE IF NOT EXISTS orders(
  kind INTEGER, id INTEGER, user_id INTEGER, ts TEXT, seen TEXT, product TEXT,
  channel TEXT, method TEXT, label TEXT, rub REAL, profit REAL, qty INTEGER,
  title TEXT, state INTEGER, self INTEGER,
  PRIMARY KEY(kind, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS orders_ts ON orders(ts);
CREATE INDEX IF NOT EXISTS orders_seen ON orders(seen);
CREATE INDEX IF NOT EXISTS orders_user ON orders(user_id, ts);

CREATE TABLE IF NOT EXISTS buyers(
  user_id INTEGER PRIMARY KEY, first_ts TEXT, last_ts TEXT, n INTEGER, rub REAL,
  profit REAL);
CREATE INDEX IF NOT EXISTS buyers_first ON buyers(first_ts);

CREATE TABLE IF NOT EXISTS attempts(
  day TEXT, product TEXT, channel TEXT, n INTEGER, paid INTEGER,
  PRIMARY KEY(day, product, channel)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS user_days(day TEXT PRIMARY KEY, n INTEGER) WITHOUT ROWID;
"""

NOT_ADMIN = "user_id NOT IN (SELECT user_id FROM users WHERE is_admin=1)"

# Заказ попадает в orders, если по нему приходили деньги и он не служебный.
ORDERS_FROM_INVOICES = """
INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self)
SELECT 0, i.id, i.user_id, i.date,
       CASE WHEN i.date >= :recent THEN :now ELSE i.date END,
       i.product, i.channel, i.provider,
       COALESCE((SELECT u.label FROM users u WHERE u.user_id=i.user_id LIMIT 1), 'organic'),
       i.rub, CASE WHEN i.paid=1 THEN i.profit ELSE 0 END,
       CASE i.product WHEN 'stars' THEN i.stars WHEN 'premium' THEN i.months
                      WHEN 'topup' THEN i.gram WHEN 'gift' THEN i.gift_id END,
       NULL, i.paid, i.self
FROM invoices i
WHERE i.paid>0 AND i.promo=0 AND i.{not_admin} {extra}
ON CONFLICT(kind,id) DO UPDATE SET
  user_id=excluded.user_id, ts=excluded.ts, product=excluded.product,
  channel=excluded.channel, method=excluded.method, label=excluded.label,
  rub=excluded.rub, profit=excluded.profit, qty=excluded.qty, state=excluded.state,
  self=excluded.self
"""

ORDERS_FROM_GAMES = """
INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self)
SELECT 1, g.id, g.user_id, g.created,
       CASE WHEN g.created >= :recent THEN :now ELSE COALESCE(g.paid_at, g.created) END,
       g.product, g.channel, g.method,
       COALESCE((SELECT u.label FROM users u WHERE u.user_id=g.user_id LIMIT 1), 'organic'),
       g.rub, CASE WHEN g.paid=1 THEN COALESCE(g.profit,0) ELSE 0 END,
       NULL, g.title, g.paid, NULL
FROM games g
WHERE g.paid>0 AND g.{not_admin} {extra}
ON CONFLICT(kind,id) DO UPDATE SET
  user_id=excluded.user_id, ts=excluded.ts, product=excluded.product,
  channel=excluded.channel, method=excluded.method, label=excluded.label,
  rub=excluded.rub, profit=excluded.profit, title=excluded.title, state=excluded.state
"""

# Попытка покупки = один экран оплаты: строки одного человека с одним товаром,
# получателем и количеством за день склеиваются в одну (так советует справочник).
ATTEMPTS_FROM_INVOICES = """
INSERT INTO attempts(day, product, channel, n, paid)
SELECT d, product, channel, COUNT(*), SUM(p) FROM (
  SELECT substr(date,1,10) AS d, product, channel, MAX(paid>0) AS p
  FROM invoices
  WHERE promo=0 AND {not_admin} {extra}
  GROUP BY substr(date,1,10), user_id, product, channel, recipient, stars, months, gift_id, gram
) GROUP BY d, product, channel
"""

ATTEMPTS_FROM_GAMES = """
INSERT INTO attempts(day, product, channel, n, paid)
SELECT substr(created,1,10), product, channel, COUNT(*), SUM(paid>0)
FROM games WHERE {not_admin} {extra}
GROUP BY 1, 2, 3
ON CONFLICT(day,product,channel) DO UPDATE SET n=n+excluded.n, paid=paid+excluded.paid
"""


def norm_ts(value):
    if not value:
        return None
    return str(value)[:19].replace("T", " ")


def source_label(start_params):
    """Метка источника из /start: число — рефералка, пусто — органика, иначе кампания."""
    s = (start_params or "").strip()
    if not s or s.lower() == "default":
        return "organic"
    if s.lstrip("-").isdigit():
        return "referral"
    return s[:48]


class Store:
    def __init__(self, db_path):
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.db_path = db_path
        self.db = self._connect()
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._lock = threading.Lock()
        self.version = int(self.get_meta("version", "1"))
        self.ready = self.get_meta("ready") == "1"
        self.usdt_rub = float(self.get_meta("usdt_rub", "0") or 0)
        self.ton_usd = float(self.get_meta("ton_usd", "0") or 0)
        self.steam_fee = float(self.get_meta("steam_fee", "0.02") or 0.02)
        self.gifts = json.loads(self.get_meta("gifts", "{}") or "{}")
        self.time_offset = float(self.get_meta("time_offset", "0") or 0)
        self.reg_from = self.get_meta("reg_from", "") or ""

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=60, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA cache_size=-64000")
        return db

    def reader(self):
        """Отдельное соединение только для чтения — для веб-запросов."""
        db = sqlite3.connect(self.db_path, timeout=30)
        db.execute("PRAGMA query_only=1")
        db.execute("PRAGMA temp_store=MEMORY")
        return db

    # ---- служебное -------------------------------------------------------

    def get_meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        self.db.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )

    def secret(self, name):
        """Случайный секрет: создаётся один раз и переживает перезапуск. Вызывать до запуска синхронизации."""
        value = self.get_meta(name)
        if not value:
            value = secrets.token_hex(32)
            self.set_meta(name, value)
            self.db.commit()
        return value

    def bump(self):
        self.version += 1
        self.set_meta("version", self.version)
        self.db.commit()

    def now(self):
        """Текущее время сервера базы (все даты в данных — в нём)."""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + self.time_offset))

    def set_server_time(self, server_time):
        ts = calendar.timegm(time.strptime(norm_ts(server_time), "%Y-%m-%d %H:%M:%S"))
        self.time_offset = ts - time.time()
        self.set_meta("time_offset", self.time_offset)

    def apply_settings(self, settings):
        rates = settings.get("rates") or {}
        if rates.get("usdt_rub"):
            self.usdt_rub = float(rates["usdt_rub"])
        if rates.get("ton_usd"):
            self.ton_usd = float(rates["ton_usd"])
        fee = (settings.get("games") or {}).get("steam_playwallet_fee_estimate")
        if fee is not None:
            self.steam_fee = float(fee)
        catalog = (settings.get("gifts") or {}).get("catalog") or []
        self.gifts = {str(g["id"]): g.get("emoji") or "" for g in catalog if "id" in g}
        self.set_meta("usdt_rub", self.usdt_rub)
        self.set_meta("ton_usd", self.ton_usd)
        self.set_meta("steam_fee", self.steam_fee)
        self.set_meta("gifts", json.dumps(self.gifts, ensure_ascii=False))
        self.db.commit()

    # ---- приём строк из API ---------------------------------------------

    def upsert_users(self, cols, rows):
        """Возвращает (дни регистрации затронутых строк, изменился ли список админов)."""
        c = {name: i for i, name in enumerate(cols)}
        days, admins_changed = set(), False
        out = []
        for r in rows:
            reg = norm_ts(r[c["registration_date"]])
            is_admin = 1 if r[c["is_admin"]] else 0
            if is_admin:
                admins_changed = True
            if reg:
                days.add(reg[:10])
            out.append((r[c["id"]], r[c["user_id"]], source_label(r[c["start_params"]]),
                        r[c["language"]], reg, is_admin))
        self.db.executemany(
            "INSERT OR REPLACE INTO users(id,user_id,label,lang,reg,is_admin) VALUES(?,?,?,?,?,?)", out)
        return days, admins_changed

    def _invoice_tuple(self, c, r):
        status = (r[c["status"]] or "").strip().upper()
        paid = 1 if status in PAID_STATUSES else 2 if status in PROBLEM_STATUSES else 0
        provider = (r[c["provider"]] or "LAVA").strip().upper()
        usdt_rub, ton_rub = self.usdt_rub, self.ton_usd * self.usdt_rub
        # ₽-эквивалент: рубли, иначе USDT по курсу, иначе TON по курсу.
        rub = r[c["amount_in_rubles"]] or 0
        if not rub:
            rub = (r[c["amount_in_usdt"]] or 0) * usdt_rub or (r[c["amount_in_ton"]] or 0) * ton_rub
        profit = r[c["profit_rub"]]
        if profit is None and r[c["profit_usdt"]] is not None:
            profit = r[c["profit_usdt"]] * usdt_rub
        if profit is None and r[c["profit_ton"]] is not None:
            profit = r[c["profit_ton"]] * ton_rub
        # Правило бота: прибыль больше двух выручек по модулю — недостоверна,
        # считаем её незаписанной (иначе один сбойный заказ ломает итог).
        if profit is not None and rub and abs(profit) > PROFIT_SANITY * rub:
            profit = None
        return (
            r[c["id"]], r[c["user_id"]], norm_ts(r[c["date"]]), status, provider,
            (r[c["product_type"]] or "stars").lower(), (r[c["source"]] or "bot").lower(),
            r[c["recipient_hash"]], r[c["amount_in_stars"]], r[c["premium_months"]],
            r[c["gift_id"]], r[c["topup_amount_ton"]],
            round(float(rub), 2), None if profit is None else round(float(profit), 2),
            paid, 1 if provider in EXCLUDED_PROVIDERS else 0,
            None if r[c["self_purchase"]] is None else int(bool(r[c["self_purchase"]])),
        )

    def upsert_invoices(self, cols, rows, fresh=False):
        """Записывает строки счетов. Возвращает (id изменённых, их покупатели, их дни).

        fresh=True — первая загрузка: без сравнения с тем, что уже лежит в базе.
        """
        c = {name: i for i, name in enumerate(cols)}
        tuples = [self._invoice_tuple(c, r) for r in rows]
        if not tuples:
            return [], set(), set()
        if not fresh:
            lo, hi = min(t[0] for t in tuples), max(t[0] for t in tuples)
            old = {row[0]: row[1:] for row in self.db.execute(
                "SELECT id,status,provider,rub,profit,paid FROM invoices WHERE id>=? AND id<=?", (lo, hi))}
            tuples = [t for t in tuples if old.get(t[0]) != (t[3], t[4], t[12], t[13], t[14])]
        self.db.executemany(
            "INSERT OR REPLACE INTO invoices(id,user_id,date,status,provider,product,channel,recipient,"
            "stars,months,gift_id,gram,rub,profit,paid,promo,self) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            tuples)
        return ([t[0] for t in tuples], {t[1] for t in tuples},
                {t[2][:10] for t in tuples if t[2]})

    def _game_tuple(self, c, r):
        status = (r[c["status"]] or "").strip()
        up = status.upper()
        paid = 1 if up in GAME_PAID else 2 if up in GAME_PROBLEM else 0
        product = (r[c["product_type"]] or "steam").lower()
        amount = float(r[c["amount"]] or 0)
        net = r[c["net_amount"]]
        # Прибыль игр в базе не хранится — оценка, как в отчёте владельца.
        if product == "steam":
            profit = amount - float(net or 0) * (1 + self.steam_fee)
            title = "Steam на %s ₽" % ("%g" % net if net is not None else "?")
        else:
            cost = r[c["wata_price"]] if r[c["wata_price"]] is not None else net
            profit = amount - float(cost or 0)
            title = r[c["voucher_name"]] or product
            if r[c["region"]]:
                title = "%s (%s)" % (title, r[c["region"]])
        source = (r[c["source"]] or "bot").lower()
        return (
            r[c["id"]], r[c["user_id"]], norm_ts(r[c["created_at"]]), norm_ts(r[c["paid_at"]]),
            status, product, "bot" if source == "gta" else source,
            (r[c["paid_via"]] or "").upper() or None, title, round(amount, 2),
            round(profit, 2), paid,
        )

    def upsert_games(self, cols, rows):
        c = {name: i for i, name in enumerate(cols)}
        tuples = [self._game_tuple(c, r) for r in rows]
        if not tuples:
            return [], set(), set()
        lo, hi = min(t[0] for t in tuples), max(t[0] for t in tuples)
        old = {row[0]: row[1:] for row in self.db.execute(
            "SELECT id,status,rub,profit,paid FROM games WHERE id>=? AND id<=?", (lo, hi))}
        tuples = [t for t in tuples if old.get(t[0]) != (t[4], t[9], t[10], t[11])]
        self.db.executemany(
            "INSERT OR REPLACE INTO games(id,user_id,created,paid_at,status,product,channel,method,"
            "title,rub,profit,paid) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", tuples)
        return ([t[0] for t in tuples], {t[1] for t in tuples},
                {t[2][:10] for t in tuples if t[2]})

    # ---- производные таблицы --------------------------------------------

    def _fill_tmp(self, name, values):
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS %s(v PRIMARY KEY) WITHOUT ROWID" % name)
        self.db.execute("DELETE FROM %s" % name)
        self.db.executemany("INSERT OR IGNORE INTO %s(v) VALUES(?)" % name, [(v,) for v in values])

    def derive(self, invoice_ids, game_ids, user_ids, days, live=True):
        """Пересчитывает производные таблицы только для затронутых строк."""
        now = self.now()
        # «Оплачен только что» — заказ создан недавно и мы впервые видим его оплаченным.
        recent = time.strftime("%Y-%m-%d %H:%M:%S",
                               time.gmtime(time.time() + self.time_offset - 2 * 3600))
        times = {"now": now, "recent": recent if live else "9999"}
        db = self.db
        if invoice_ids:
            self._fill_tmp("chg_inv", invoice_ids)
            db.execute(
                "DELETE FROM orders WHERE kind=0 AND id IN (SELECT v FROM chg_inv) AND id NOT IN ("
                "SELECT id FROM invoices WHERE id IN (SELECT v FROM chg_inv) AND paid>0 AND promo=0 AND %s)"
                % NOT_ADMIN)
            db.execute(ORDERS_FROM_INVOICES.format(
                not_admin=NOT_ADMIN, extra="AND i.id IN (SELECT v FROM chg_inv)"), times)
        if game_ids:
            self._fill_tmp("chg_game", game_ids)
            db.execute(
                "DELETE FROM orders WHERE kind=1 AND id IN (SELECT v FROM chg_game) AND id NOT IN ("
                "SELECT id FROM games WHERE id IN (SELECT v FROM chg_game) AND paid>0 AND %s)" % NOT_ADMIN)
            db.execute(ORDERS_FROM_GAMES.format(
                not_admin=NOT_ADMIN, extra="AND g.id IN (SELECT v FROM chg_game)"), times)
        if user_ids:
            self._fill_tmp("chg_user", user_ids)
            db.execute("DELETE FROM buyers WHERE user_id IN (SELECT v FROM chg_user)")
            db.execute(
                "INSERT INTO buyers(user_id,first_ts,last_ts,n,rub,profit) "
                "SELECT user_id, MIN(ts), MAX(ts), COUNT(*), SUM(rub), COALESCE(SUM(profit),0) FROM orders "
                "WHERE state=1 AND user_id IN (SELECT v FROM chg_user) GROUP BY user_id")
        for day in sorted(days):
            self._attempts_for_day(day)

    def _attempts_for_day(self, day):
        nxt = day + " 99"
        db = self.db
        db.execute("DELETE FROM attempts WHERE day=?", (day,))
        db.execute(ATTEMPTS_FROM_INVOICES.format(
            not_admin=NOT_ADMIN, extra="AND date>=? AND date<?"), (day, nxt))
        db.execute(ATTEMPTS_FROM_GAMES.format(
            not_admin=NOT_ADMIN, extra="AND created>=? AND created<?"), (day, nxt))

    def recount_user_days(self, days):
        for day in days:
            n = self.db.execute("SELECT COUNT(*) FROM users WHERE reg>=? AND reg<?",
                                (max(day, self.reg_from), day + " 99")).fetchone()[0]
            self.db.execute("INSERT OR REPLACE INTO user_days(day,n) VALUES(?,?)", (day, n))

    def detect_reg_start(self):
        """Дата, с которой у пользователей записано настоящее время прихода.

        У старых пользователей в базе бота дата регистрации проставлена одним
        махом (сотни тысяч строк в один час) — это перенос, а не приход людей.
        Всё, что раньше конца этого часа, новыми пользователями не считаем.
        """
        db = self.db
        total = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        top = db.execute("SELECT substr(reg,1,13) AS h, COUNT(*) AS c FROM users "
                         "WHERE reg IS NOT NULL GROUP BY h ORDER BY c DESC LIMIT 1").fetchone()
        self.reg_from = ""
        if top and total > 1000 and top[1] > 0.2 * total:
            self.reg_from = db.execute("SELECT datetime(?, '+1 hour')",
                                       (top[0] + ":00:00",)).fetchone()[0]
        self.set_meta("reg_from", self.reg_from)

    def rebuild_all(self):
        """Полный пересчёт производных таблиц из сырых (после первой загрузки
        и при смене списка админов)."""
        db = self.db
        times = {"now": self.now(), "recent": "9999"}
        db.execute("DELETE FROM orders WHERE kind=0 AND id NOT IN ("
                   "SELECT id FROM invoices WHERE paid>0 AND promo=0 AND %s)" % NOT_ADMIN)
        db.execute("DELETE FROM orders WHERE kind=1 AND id NOT IN ("
                   "SELECT id FROM games WHERE paid>0 AND %s)" % NOT_ADMIN)
        db.execute(ORDERS_FROM_INVOICES.format(not_admin=NOT_ADMIN, extra=""), times)
        db.execute(ORDERS_FROM_GAMES.format(not_admin=NOT_ADMIN, extra=""), times)
        db.execute("DELETE FROM buyers")
        db.execute("INSERT INTO buyers(user_id,first_ts,last_ts,n,rub,profit) "
                   "SELECT user_id, MIN(ts), MAX(ts), COUNT(*), SUM(rub), COALESCE(SUM(profit),0) "
                   "FROM orders WHERE state=1 GROUP BY user_id")
        db.execute("DELETE FROM attempts")
        db.execute(ATTEMPTS_FROM_INVOICES.format(not_admin=NOT_ADMIN, extra=""))
        db.execute(ATTEMPTS_FROM_GAMES.format(not_admin=NOT_ADMIN, extra=""))
        self.detect_reg_start()
        db.execute("DELETE FROM user_days")
        db.execute("INSERT INTO user_days(day,n) SELECT substr(reg,1,10), COUNT(*) FROM users "
                   "WHERE reg IS NOT NULL AND reg>=? GROUP BY 1", (self.reg_from,))
        db.commit()
