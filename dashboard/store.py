"""Локальная копия данных в SQLite и правила расчёта.

Сырые таблицы повторяют API трёх ботов (у каждого своя база, номера заказов пересекаются):
  бот звёзд — invoices, games (его раздел игр steam_orders), users;
  Gram-бот  — gram_invoices, gram_users;
  Steam-бот — steam_games (его orders: пополнение Steam и гифт-карты), steam_users.
Из них строятся:
  orders   — оплаченные заказы всех ботов в одном виде (по ним считаются деньги; bot — чей заказ);
  buyers   — итоги по каждому покупателю (человек один во всех ботах — это один Telegram ID);
  attempts — попытки покупки по дням (для конверсии в оплату);
  user_days — новые пользователи по дням и ботам.

Правила взяты из справочников API (/api/agent/guide, /api/agent/gram/guide, /api/agent/steam/guide):
  * оплата считается, только когда заказ выполнен (выдан): COMPLETED у бота звёзд и Gram-бота, Success у игр
    и Steam-бота. «Деньги пришли, но выдачи ещё нет» (PAYMENT COMPLETED, PROCESSING, TRANSACTION_COMPLETED;
    Paid — в том числе на проверке антифрода, Processing) не считается: заказ может и не пройти. Как только
    статус станет «выполнен», оплата появится (обновление перечитывает последние дни);
    рубли и USDT в строке — одна сумма;
  * строки админов, промокодов (PROMO) и тестов антифрода (AFTEST) исключаются;
  * один экран оплаты = несколько строк invoices, поэтому попытки считаются
    склейкой строк, а не по строкам; у игр и у Steam-бота экран — одна строка;
  * Gram-бот: выручка строки Tribute — amount_in_rubles, строки CryptoBot — amount_in_usdt по курсу;
  * Steam-бот: прибыль в базе не хранится — оценка, как у игр бота звёзд.
"""
import calendar
import json
import os
import secrets
import sqlite3
import threading
import time
import typing

from .green import save_history as save_green_history
from .people import SCHEMA as PEOPLE_SCHEMA
from .campaign import VARIANT_COLUMNS, WINBACK_COLUMNS
from .live import PAYMENT_COLUMNS
from .vpndays import COLUMNS as VPN_DAYS_COLUMNS
from .winback import SCHEMA as WINBACK_SCHEMA

# Заказ выполнен (выдан) — только он считается оплатой.
PAID_STATUSES = {"COMPLETED"}
# Оплачен, но деньги возвращены или выдать не удалось.
PROBLEM_STATUSES = {"NOT FOUND", "FAILED", "REFUNDED"}
GAME_PAID = {"SUCCESS"}
GAME_PROBLEM = {"FAIL", "REFUNDED", "STUCK"}              # Stuck — завис у поставщика: проблема выдачи
# Меняется вместе с правилом «что считать оплатой»: при смене база один раз пересчитывает отметки по статусам.
PAID_RULE = "только выполненные, 2026-12-15"
EXCLUDED_PROVIDERS = {"PROMO", "AFTEST"}
PROFIT_SANITY = 2  # |прибыль| > 2 выручек — недостоверна (правило из справочника)
FMT = "%Y-%m-%d %H:%M:%S"

BOTS = ("stars", "gram", "steam")
USER_TABLES = {"stars": "users", "gram": "gram_users", "steam": "steam_users"}
GRAM_USDT_FALLBACK = 90.0   # курс USDT→₽, который берёт отчёт Gram-бота, когда свежего нет
CLOCK_STEP = 900            # разница часов между базами ботов округляется до четверти часа
MANUAL_TITLE = "Ручной счёт"


def reg_key(bot):
    """Под каким ключом в meta лежит дата, с которой у бота записано настоящее время прихода людей."""
    return "reg_from" if bot == "stars" else "reg_from_" + bot

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
-- smartAIbot: его вход хранит 7 дней — полные дни, затихших по дням и «сегодня к этому часу» копим здесь
CREATE TABLE IF NOT EXISTS green_days(day TEXT PRIMARY KEY, active INTEGER, writers INTEGER, requests INTEGER,
  completed INTEGER, quiet INTEGER, seen INTEGER) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS green_points(at TEXT PRIMARY KEY, active INTEGER, writers INTEGER, requests INTEGER,
  completed INTEGER) WITHOUT ROWID;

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

CREATE TABLE IF NOT EXISTS gram_users(
  id INTEGER PRIMARY KEY, user_id INTEGER, label TEXT, lang TEXT, reg TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS gram_users_uid ON gram_users(user_id);
CREATE INDEX IF NOT EXISTS gram_users_reg ON gram_users(reg);

CREATE TABLE IF NOT EXISTS steam_users(
  id INTEGER PRIMARY KEY, user_id INTEGER, label TEXT, lang TEXT, reg TEXT,
  is_admin INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS steam_users_uid ON steam_users(user_id);
CREATE INDEX IF NOT EXISTS steam_users_reg ON steam_users(reg);

CREATE TABLE IF NOT EXISTS gram_invoices(
  id INTEGER PRIMARY KEY, user_id INTEGER, date TEXT, status TEXT, provider TEXT,
  product TEXT, channel TEXT, recipient TEXT, stars INTEGER, months INTEGER,
  gift_id INTEGER, gram INTEGER, rub REAL, profit REAL, paid INTEGER, promo INTEGER,
  self INTEGER, is_admin INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS gram_invoices_date ON gram_invoices(date);
CREATE INDEX IF NOT EXISTS gram_invoices_user ON gram_invoices(user_id);

CREATE TABLE IF NOT EXISTS steam_games(
  id INTEGER PRIMARY KEY, user_id INTEGER, created TEXT, paid_at TEXT, status TEXT,
  product TEXT, channel TEXT, method TEXT, title TEXT, rub REAL, profit REAL,
  paid INTEGER, is_admin INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS steam_games_created ON steam_games(created);
CREATE INDEX IF NOT EXISTS steam_games_user ON steam_games(user_id);

CREATE TABLE IF NOT EXISTS orders(
  kind INTEGER, id INTEGER, user_id INTEGER, ts TEXT, seen TEXT, product TEXT,
  channel TEXT, method TEXT, label TEXT, rub REAL, profit REAL, qty INTEGER,
  title TEXT, state INTEGER, self INTEGER, bot TEXT NOT NULL DEFAULT 'stars',
  PRIMARY KEY(kind, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS orders_ts ON orders(ts);
CREATE INDEX IF NOT EXISTS orders_seen ON orders(seen);
CREATE INDEX IF NOT EXISTS orders_user ON orders(user_id, ts);

CREATE TABLE IF NOT EXISTS buyers(
  user_id INTEGER PRIMARY KEY, first_ts TEXT, last_ts TEXT, n INTEGER, rub REAL,
  profit REAL);
CREATE INDEX IF NOT EXISTS buyers_first ON buyers(first_ts);

"""

ATTEMPTS_TABLE = """
CREATE TABLE IF NOT EXISTS attempts(
  day TEXT, bot TEXT, product TEXT, channel TEXT, n INTEGER, paid INTEGER,
  PRIMARY KEY(day, bot, product, channel)) WITHOUT ROWID"""
USER_DAYS_TABLE = """
CREATE TABLE IF NOT EXISTS user_days(day TEXT, bot TEXT, n INTEGER, PRIMARY KEY(day, bot)) WITHOUT ROWID"""
# Кто смотрел цену: человек, день и сколько экранов оплаты открыл / оплатил. Отсюда конверсия по людям:
# сравнивая суммы, человек открывает несколько экранов, а покупатель он один.
LOOKERS_TABLE = """
CREATE TABLE IF NOT EXISTS lookers(
  day TEXT, bot TEXT, product TEXT, channel TEXT, user_id INTEGER, n INTEGER, paid INTEGER,
  PRIMARY KEY(day, bot, product, channel, user_id)) WITHOUT ROWID"""
SCHEMA += ATTEMPTS_TABLE + ";" + USER_DAYS_TABLE + ";" + LOOKERS_TABLE + ";" + PEOPLE_SCHEMA   # ники и имена — для поиска покупателей
SCHEMA += WINBACK_SCHEMA                    # возвраты: кого выбрали для напоминания и что из этого вышло

NOT_ADMIN = "user_id NOT IN (SELECT user_id FROM users WHERE is_admin=1)"

# Экран оплаты Gram-бота — пара строк (Tribute и CryptoBot) одного покупателя на одну сумму. По справочнику
# они создаются в одну секунду, но примерно у каждого сотого экрана вторая строка записана секундой позже,
# поэтому пару ищем в пределах секунды. Ключ экрана — меньший номер из пары.
GRAM_SCREEN = """(SELECT MIN(o.id) FROM gram_invoices o
  WHERE o.user_id=gram_invoices.user_id AND o.gram IS gram_invoices.gram
    AND o.product=gram_invoices.product AND o.channel=gram_invoices.channel
    AND (o.id=gram_invoices.id OR o.provider<>gram_invoices.provider)
    AND abs(strftime('%s', o.date) - strftime('%s', gram_invoices.date)) <= 1)"""


class Feed(typing.NamedTuple):
    """Откуда берутся заказы: одна сырая таблица одного бота."""
    kind: int        # orders.kind — вместе с номером заказа это ключ
    bot: str
    table: str
    users: str       # пользователи того же бота (метка источника)
    shape: str       # вид строк: invoices или games
    not_admin: str   # условие «не проверка админа»
    screen: str      # по чему строки склеиваются в один экран оплаты (у games экран — одна строка)


FEEDS = (
    Feed(0, "stars", "invoices", "users", "invoices", NOT_ADMIN,
         "substr(date,1,10), user_id, product, channel, recipient, stars, months, gift_id, gram"),
    Feed(1, "stars", "games", "users", "games", NOT_ADMIN, ""),
    Feed(2, "gram", "gram_invoices", "gram_users", "invoices", "is_admin=0", GRAM_SCREEN),
    Feed(3, "steam", "steam_games", "steam_users", "games", "is_admin=0", ""),
)
PAID_ROWS = {"invoices": "paid>0 AND promo=0", "games": "paid>0"}
DATE_COL = {"invoices": "date", "games": "created"}

# Заказ попадает в orders, если по нему приходили деньги и он не служебный.
ORDERS_SQL = {
    "invoices": """
INSERT INTO orders(kind,id,bot,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self)
SELECT {kind}, i.id, '{bot}', i.user_id, i.date,
       CASE WHEN i.date >= :recent THEN :now ELSE i.date END,
       i.product, i.channel, i.provider,
       COALESCE((SELECT u.label FROM {users} u WHERE u.user_id=i.user_id LIMIT 1), 'organic'),
       i.rub, CASE WHEN i.paid=1 THEN i.profit ELSE 0 END,
       CASE i.product WHEN 'stars' THEN i.stars WHEN 'premium' THEN i.months
                      WHEN 'topup' THEN i.gram WHEN 'gift' THEN i.gift_id END,
       NULL, i.paid, i.self
FROM {table} i
WHERE i.paid>0 AND i.promo=0 AND i.{not_admin} {extra}
ON CONFLICT(kind,id) DO UPDATE SET
  bot=excluded.bot, user_id=excluded.user_id, ts=excluded.ts, product=excluded.product,
  channel=excluded.channel, method=excluded.method, label=excluded.label,
  rub=excluded.rub, profit=excluded.profit, qty=excluded.qty, state=excluded.state,
  self=excluded.self
""",
    "games": """
INSERT INTO orders(kind,id,bot,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self)
SELECT {kind}, i.id, '{bot}', i.user_id, i.created,
       CASE WHEN i.created >= :recent THEN :now ELSE COALESCE(i.paid_at, i.created) END,
       i.product, i.channel, i.method,
       COALESCE((SELECT u.label FROM {users} u WHERE u.user_id=i.user_id LIMIT 1), 'organic'),
       i.rub, CASE WHEN i.paid=1 THEN COALESCE(i.profit,0) ELSE 0 END,
       NULL, i.title, i.paid, NULL
FROM {table} i
WHERE i.paid>0 AND i.{not_admin} {extra}
ON CONFLICT(kind,id) DO UPDATE SET
  bot=excluded.bot, user_id=excluded.user_id, ts=excluded.ts, product=excluded.product,
  channel=excluded.channel, method=excluded.method, label=excluded.label,
  rub=excluded.rub, profit=excluded.profit, title=excluded.title, state=excluded.state
""",
}

# Попытка покупки = один экран оплаты: его строки склеиваются в одну (так советуют справочники).
ATTEMPTS_SQL = {
    "invoices": """
INSERT INTO attempts(day, bot, product, channel, n, paid)
SELECT d, '{bot}', product, channel, COUNT(*), SUM(p) FROM (
  SELECT substr(date,1,10) AS d, product, channel, MAX(paid>0) AS p
  FROM {table}
  WHERE promo=0 AND date IS NOT NULL AND {not_admin} {extra}
  GROUP BY {screen}
) WHERE true GROUP BY d, product, channel
ON CONFLICT(day,bot,product,channel) DO UPDATE SET n=n+excluded.n, paid=paid+excluded.paid
""",
    "games": """
INSERT INTO attempts(day, bot, product, channel, n, paid)
SELECT substr(created,1,10), '{bot}', product, channel, COUNT(*), SUM(paid>0)
FROM {table} WHERE created IS NOT NULL AND {not_admin} {extra}
GROUP BY 1, 3, 4
ON CONFLICT(day,bot,product,channel) DO UPDATE SET n=n+excluded.n, paid=paid+excluded.paid
""",
}


# Те же экраны оплаты, что в ATTEMPTS_SQL, но по людям.
LOOKERS_SQL = {
    "invoices": """
INSERT INTO lookers(day, bot, product, channel, user_id, n, paid)
SELECT d, '{bot}', product, channel, user_id, COUNT(*), SUM(p) FROM (
  SELECT substr(date,1,10) AS d, user_id, product, channel, MAX(paid>0) AS p
  FROM {table}
  WHERE promo=0 AND date IS NOT NULL AND {not_admin} {extra}
  GROUP BY {screen}
) WHERE true GROUP BY d, product, channel, user_id
ON CONFLICT(day,bot,product,channel,user_id) DO UPDATE SET n=n+excluded.n, paid=paid+excluded.paid
""",
    "games": """
INSERT INTO lookers(day, bot, product, channel, user_id, n, paid)
SELECT substr(created,1,10), '{bot}', product, channel, user_id, COUNT(*), SUM(paid>0)
FROM {table} WHERE created IS NOT NULL AND {not_admin} {extra}
GROUP BY 1, 3, 4, 5
ON CONFLICT(day,bot,product,channel,user_id) DO UPDATE SET n=n+excluded.n, paid=paid+excluded.paid
""",
}


BUYERS_SQL = ("INSERT INTO buyers(user_id,first_ts,last_ts,n,rub,profit) "
              "SELECT user_id, MIN(ts), MAX(ts), COUNT(*), SUM(rub), COALESCE(SUM(profit),0) "
              "FROM orders WHERE state=1")


def orders_sql(feed, extra=""):
    return ORDERS_SQL[feed.shape].format(kind=feed.kind, bot=feed.bot, table=feed.table, users=feed.users,
                                         not_admin=feed.not_admin, extra=extra)


def attempts_sql(feed, extra=""):
    return ATTEMPTS_SQL[feed.shape].format(bot=feed.bot, table=feed.table, not_admin=feed.not_admin,
                                           screen=feed.screen, extra=extra)


def lookers_sql(feed, extra=""):
    return LOOKERS_SQL[feed.shape].format(bot=feed.bot, table=feed.table, not_admin=feed.not_admin,
                                          screen=feed.screen, extra=extra)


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
        self._upgrade()
        self.db.commit()
        self._lock = threading.Lock()
        self.version = int(self.get_meta("version", "1"))
        self.sales = 0             # растёт с каждой новой оплатой: её ждёт открытая страница
        self.ready = self.get_meta("ready") == "1"
        self.usdt_rub = float(self.get_meta("usdt_rub", "0") or 0)
        self.ton_usd = float(self.get_meta("ton_usd", "0") or 0)
        self.steam_fee = float(self.get_meta("steam_fee", "0.02") or 0.02)
        self.gifts = json.loads(self.get_meta("gifts", "{}") or "{}")
        self.green = json.loads(self.get_meta("green", "null") or "null")   # последний отчёт smartAIbot
        self.time_offset = float(self.get_meta("time_offset", "0") or 0)
        # На сколько секунд сдвигать даты других ботов, чтобы они шли по часам бота звёзд.
        self.shifts = {bot: int(float(self.get_meta("shift_" + bot, "0") or 0)) for bot in BOTS[1:]}
        self.reg_starts = {bot: self.get_meta(reg_key(bot), "") or "" for bot in BOTS}

    @property
    def reg_from(self):
        """С какого момента у бота звёзд записано настоящее время прихода пользователей."""
        return self.reg_starts["stars"]

    def _upgrade(self):
        """Приводит базу, созданную до появления других ботов, к нынешнему виду. Данные сохраняются."""
        db = self.db

        def columns(table):
            return {row[1] for row in db.execute("PRAGMA table_info(%s)" % table)}

        steps = []
        if "bot" not in columns("orders"):
            steps.append("ALTER TABLE orders ADD COLUMN bot TEXT NOT NULL DEFAULT 'stars'")
        if "bot" not in columns("attempts"):
            steps += ["ALTER TABLE attempts RENAME TO attempts_before_bots", ATTEMPTS_TABLE,
                      "INSERT INTO attempts(day,bot,product,channel,n,paid) "
                      "SELECT day,'stars',product,channel,n,paid FROM attempts_before_bots",
                      "DROP TABLE attempts_before_bots"]
        if "bot" not in columns("user_days"):
            steps += ["ALTER TABLE user_days RENAME TO user_days_before_bots", USER_DAYS_TABLE,
                      "INSERT INTO user_days(day,bot,n) SELECT day,'stars',n FROM user_days_before_bots",
                      "DROP TABLE user_days_before_bots"]
        have = columns("wb_variants")   # у варианта рассылки — товар (звёзды, подарки, Gram)
        steps += ["ALTER TABLE wb_variants ADD COLUMN %s %s" % (name, kind)
                  for name, kind in VARIANT_COLUMNS.items() if have and name not in have]
        have = columns("winback")       # умные рассылки: срок, вариант текста, подстановки, ошибка отправки
        steps += ["ALTER TABLE winback ADD COLUMN %s %s" % (name, kind)
                  for name, kind in WINBACK_COLUMNS.items() if name not in have]
        have = columns("live_payments")  # оплаты проектов: с автопродлением ли покупка
        steps += ["ALTER TABLE live_payments ADD COLUMN %s %s" % (name, kind)
                  for name, kind in PAYMENT_COLUMNS.items() if name not in have]
        have = columns("vpn_days")       # подаренные дни VPN: написали ли человеку, что второй месяц включён
        steps += ["ALTER TABLE vpn_days ADD COLUMN %s %s" % (name, kind)
                  for name, kind in VPN_DAYS_COLUMNS.items() if have and name not in have]
        if not steps:
            return
        db.execute("BEGIN")          # всё или ничего: прерванное обновление не оставит базу наполовину переделанной
        try:
            for sql in steps:
                db.execute(sql)
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise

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

    def begin(self):
        """Встать в очередь на запись — до первого чтения, по которому решаем, что писать.

        Обычный BEGIN занимает базу только на первой записи. Если между чтением и записью успел записать кто-то
        другой (рассылка пишет несколько раз в секунду), SQLite отказывает сразу, не дожидаясь очереди.
        """
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")

    def bump(self):
        self.version += 1
        self.set_meta("version", self.version)
        self.db.commit()

    def sold(self):
        """Записали новую оплату: страница, которая ждёт её (web.py), получит ответ сразу."""
        self.bump()
        self.sales += 1            # после записи: кто увидел новый счёт, увидит и саму оплату

    def newest_sale(self):
        return self.db.execute("SELECT MAX(seen) FROM orders").fetchone()[0]

    def now(self):
        """Текущее время сервера базы (все даты в данных — в нём)."""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + self.time_offset))

    def set_server_time(self, server_time):
        ts = calendar.timegm(time.strptime(norm_ts(server_time), "%Y-%m-%d %H:%M:%S"))
        self.time_offset = ts - time.time()
        self.set_meta("time_offset", self.time_offset)

    def set_bot_time(self, bot, server_time):
        """Запоминает, на сколько часы базы другого бота расходятся с часами бота звёзд."""
        ts = calendar.timegm(time.strptime(norm_ts(server_time), FMT))
        shift = int(round((self.time_offset - (ts - time.time())) / CLOCK_STEP)) * CLOCK_STEP
        if shift != self.shifts.get(bot):
            self.shifts[bot] = shift
            self.set_meta("shift_" + bot, shift)

    def _ts(self, value, bot):
        """Дата строки другого бота в часах бота звёзд."""
        ts, shift = norm_ts(value), self.shifts.get(bot, 0)
        if not ts or not shift:
            return ts
        return time.strftime(FMT, time.gmtime(calendar.timegm(time.strptime(ts, FMT)) + shift))

    def set_green(self, report):
        """Последний отчёт smartAIbot: в памяти — для страницы, в базе — чтобы пережить перезапуск."""
        self.green = {"report": report, "fetched": time.time()}
        self.set_meta("green", json.dumps(self.green, ensure_ascii=False))
        save_green_history(self.db, report)
        self.db.commit()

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
        fresh = {str(g["id"]): g["emoji"] for g in catalog if "id" in g and g.get("emoji")}
        # Подарок, убранный из каталога, остаётся в памяти: по нему есть старые заказы, и у них свой значок.
        self.gifts = {**self.gifts, **fresh}
        self.set_meta("usdt_rub", self.usdt_rub)
        self.set_meta("ton_usd", self.ton_usd)
        self.set_meta("steam_fee", self.steam_fee)
        self.set_meta("gifts", json.dumps(self.gifts, ensure_ascii=False))
        self.db.commit()

    # ---- приём строк из API ---------------------------------------------

    def upsert_users(self, cols, rows, bot="stars"):
        """Возвращает (дни регистрации затронутых строк, изменился ли список админов)."""
        c = {name: i for i, name in enumerate(cols)}
        days, admins_changed = set(), False
        out = []
        for r in rows:
            reg = self._ts(r[c["registration_date"]], bot)
            is_admin = 1 if r[c["is_admin"]] else 0
            if is_admin:
                admins_changed = True
            if reg:
                days.add(reg[:10])
            out.append((r[c["id"]], r[c["user_id"]], source_label(r[c["start_params"]]),
                        r[c["language"]], reg, is_admin))
        self.db.executemany(
            "INSERT OR REPLACE INTO %s(id,user_id,label,lang,reg,is_admin) VALUES(?,?,?,?,?,?)"
            % USER_TABLES[bot], out)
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

    # ---- другие боты -----------------------------------------------------

    def _save_changed(self, table, columns, tuples, watch):
        """Пишет в сырую таблицу только строки, у которых изменились значимые поля (watch — их номера).

        Возвращает (id изменённых, их покупатели, их дни) — по ним пересчитываются итоги.
        """
        if not tuples:
            return [], set(), set()
        lo, hi = min(t[0] for t in tuples), max(t[0] for t in tuples)
        old = {row[0]: row[1:] for row in self.db.execute(
            "SELECT id,%s FROM %s WHERE id>=? AND id<=?" % (",".join(columns[i] for i in watch), table), (lo, hi))}
        changed = [t for t in tuples if old.get(t[0]) != tuple(t[i] for i in watch)]
        self.db.executemany("INSERT OR REPLACE INTO %s(%s) VALUES(%s)" % (
            table, ",".join(columns), ",".join("?" * len(columns))), changed)
        return ([t[0] for t in changed], {t[1] for t in changed}, {t[2][:10] for t in changed if t[2]})

    GRAM_COLUMNS = ("id", "user_id", "date", "status", "provider", "product", "channel", "recipient", "stars",
                    "months", "gift_id", "gram", "rub", "profit", "paid", "promo", "self", "is_admin")
    STEAM_COLUMNS = ("id", "user_id", "created", "paid_at", "status", "product", "channel", "method", "title",
                     "rub", "profit", "paid", "is_admin")

    def _gram_tuple(self, c, r):
        status = (r[c["status"]] or "").strip().upper()
        paid = 1 if status in PAID_STATUSES else 2 if status in PROBLEM_STATUSES else 0
        provider = (r[c["provider"]] or "TRIBUTE").strip().upper()
        rate = self.usdt_rub or GRAM_USDT_FALLBACK
        usdt = float(r[c["amount_in_usdt"]] or 0)
        # У строки CryptoBot amount_in_rubles — цена без надбавки Tribute, это не выручка.
        rub = usdt * rate if provider == "CRYPTOBOT" and usdt else float(r[c["amount_in_rubles"]] or 0) or usdt * rate
        profit = r[c["profit_rub"]]
        if profit is None and r[c["profit_usdt"]] is not None:
            profit = r[c["profit_usdt"]] * rate
        if profit is not None and rub and abs(profit) > PROFIT_SANITY * rub:
            profit = None
        return (
            r[c["id"]], r[c["user_id"]], self._ts(r[c["date"]], "gram"), status, provider,
            (r[c["product_type"]] or "topup").lower(), (r[c["source"]] or "bot").lower(),
            r[c["recipient_hash"]], None, None, None, r[c["topup_amount_ton"]],
            round(rub, 2), None if profit is None else round(float(profit), 2),
            paid, 1 if provider in EXCLUDED_PROVIDERS else 0, None, 1 if r[c["is_admin"]] else 0,
        )

    def upsert_gram(self, cols, rows):
        """Строки заказов Gram-бота. Возвращает (id изменённых, их покупатели, их дни)."""
        c = {name: i for i, name in enumerate(cols)}
        return self._save_changed("gram_invoices", self.GRAM_COLUMNS, [self._gram_tuple(c, r) for r in rows],
                                  watch=(3, 4, 12, 13, 14, 17))

    def _steam_tuple(self, c, r):
        status = (r[c["status"]] or "").strip()
        up = status.upper()
        paid = 1 if up in GAME_PAID else 2 if up in GAME_PROBLEM else 0
        product = (r[c["product_type"]] or "steam").lower()
        source = (r[c["source"]] or "bot").lower()
        amount = float(r[c["amount"]] or 0)
        net, cost = r[c["net_amount"]], r[c["wata_price"]]
        # Прибыль в базе Steam-бота не хранится — оценка по его же правилам (/steam/guide).
        if product == "steam" and not r[c["via_fazer"]]:
            profit = amount - float(net or 0) * (1 + self.steam_fee)          # закупка через PlayWallet
        else:
            profit = amount - float(cost if cost is not None else net or 0)   # FazerCards и гифт-карты
        if source == "manual":
            title = MANUAL_TITLE                                              # счёт админа: название скрыто
        elif product == "steam":
            title = "Steam на %s ₽" % ("%g" % net if net is not None else "?")
        else:
            title = r[c["voucher_name"]] or product
            if r[c["region"]]:
                title = "%s (%s)" % (title, r[c["region"]])
        return (
            r[c["id"]], r[c["user_id"]], self._ts(r[c["created_at"]], "steam"), self._ts(r[c["paid_at"]], "steam"),
            status, product, "bot" if source == "widget" else source,          # «Кошелёк» — канал бота
            (r[c["paid_via"]] or "").upper() or None, title, round(amount, 2), round(profit, 2), paid,
            1 if r[c["is_admin"]] else 0,
        )

    def upsert_steam(self, cols, rows):
        """Строки заказов Steam-бота (Steam и гифт-карты). Возвращает то же, что upsert_gram."""
        c = {name: i for i, name in enumerate(cols)}
        return self._save_changed("steam_games", self.STEAM_COLUMNS, [self._steam_tuple(c, r) for r in rows],
                                  watch=(4, 9, 10, 11, 12))

    # ---- производные таблицы --------------------------------------------

    def _fill_tmp(self, name, values):
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS %s(v PRIMARY KEY) WITHOUT ROWID" % name)
        self.db.execute("DELETE FROM %s" % name)
        self.db.executemany("INSERT OR IGNORE INTO %s(v) VALUES(?)" % name, [(v,) for v in values])

    def derive(self, invoice_ids, game_ids, user_ids, days, live=True, more=None):
        """Пересчитывает производные таблицы только для затронутых строк.

        invoice_ids, game_ids — изменённые строки бота звёзд; more — любой таблицы: {orders.kind: [id, …]}.
        """
        now = self.now()
        # «Оплачен только что» — заказ создан недавно и мы впервые видим его оплаченным.
        recent = time.strftime(FMT, time.gmtime(time.time() + self.time_offset - 2 * 3600))
        times = {"now": now, "recent": recent if live else "9999"}
        db = self.db
        changed = {0: invoice_ids, 1: game_ids, **(more or {})}
        for feed in FEEDS:
            if not changed.get(feed.kind):
                continue
            self._fill_tmp("chg_rows", changed[feed.kind])
            db.execute(
                "DELETE FROM orders WHERE kind=? AND id IN (SELECT v FROM chg_rows) AND id NOT IN ("
                "SELECT id FROM %s WHERE id IN (SELECT v FROM chg_rows) AND %s AND %s)"
                % (feed.table, PAID_ROWS[feed.shape], feed.not_admin), (feed.kind,))
            db.execute(orders_sql(feed, "AND i.id IN (SELECT v FROM chg_rows)"), times)
        if user_ids:
            self._fill_tmp("chg_user", user_ids)
            db.execute("DELETE FROM buyers WHERE user_id IN (SELECT v FROM chg_user)")
            db.execute(BUYERS_SQL + " AND user_id IN (SELECT v FROM chg_user) GROUP BY user_id")
        for day in sorted(days):
            self._attempts_for_day(day)

    def _attempts_for_day(self, day):
        nxt = day + " 99"
        self.db.execute("DELETE FROM attempts WHERE day=?", (day,))
        self.db.execute("DELETE FROM lookers WHERE day=?", (day,))
        for feed in FEEDS:
            col = DATE_COL[feed.shape]
            between = "AND %s>=? AND %s<?" % (col, col)
            self.db.execute(attempts_sql(feed, between), (day, nxt))
            self.db.execute(lookers_sql(feed, between), (day, nxt))

    @property
    def lookers_ready(self):
        return self.get_meta("lookers_ready") == "1"

    def fill_lookers(self):
        """Люди, смотревшие цену, за всю историю — один раз после обновления, дальше они пишутся вместе с попытками."""
        self.db.execute("DELETE FROM lookers")
        for feed in FEEDS:
            self.db.execute(lookers_sql(feed))
        self.set_meta("lookers_ready", "1")
        self.db.commit()

    def recount_user_days(self, days, bot="stars"):
        for day in days:
            n = self.db.execute("SELECT COUNT(*) FROM %s WHERE reg>=? AND reg<?" % USER_TABLES[bot],
                                (max(day, self.reg_starts[bot]), day + " 99")).fetchone()[0]
            self.db.execute("INSERT OR REPLACE INTO user_days(day,bot,n) VALUES(?,?,?)", (day, bot, n))

    def detect_reg_start(self, bot="stars"):
        """Дата, с которой у пользователей бота записано настоящее время прихода.

        У старых пользователей в базе бота дата регистрации проставлена одним
        махом (сотни тысяч строк в один час) — это перенос, а не приход людей.
        Всё, что раньше конца этого часа, новыми пользователями не считаем.
        """
        db, table = self.db, USER_TABLES[bot]
        total = db.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
        top = db.execute("SELECT substr(reg,1,13) AS h, COUNT(*) AS c FROM %s "
                         "WHERE reg IS NOT NULL GROUP BY h ORDER BY c DESC LIMIT 1" % table).fetchone()
        start = ""
        if top and total > 1000 and top[1] > 0.2 * total:
            start = db.execute("SELECT datetime(?, '+1 hour')", (top[0] + ":00:00",)).fetchone()[0]
        self.reg_starts[bot] = start
        self.set_meta(reg_key(bot), start)

    def _rebuild_user_days(self, bot):
        self.detect_reg_start(bot)
        self.db.execute("DELETE FROM user_days WHERE bot=?", (bot,))
        self.db.execute("INSERT INTO user_days(day,bot,n) SELECT substr(reg,1,10), ?, COUNT(*) FROM %s "
                        "WHERE reg IS NOT NULL AND reg>=? GROUP BY 1" % USER_TABLES[bot],
                        (bot, self.reg_starts[bot]))

    def _rebuild_orders(self, feed):
        self.db.execute("DELETE FROM orders WHERE kind=? AND id NOT IN (SELECT id FROM %s WHERE %s AND %s)"
                        % (feed.table, PAID_ROWS[feed.shape], feed.not_admin), (feed.kind,))
        self.db.execute(orders_sql(feed), {"now": self.now(), "recent": "9999"})

    def apply_paid_rule(self):
        """Один раз после смены правила оплаты: пересчитать отметку «оплачен» по сохранённым статусам и итоги.

        Отметка, когда статистика заметила оплату (seen), у уже известных заказов не меняется — кометы за
        старые дни не полетят. Возвращает, был ли пересчёт."""
        if self.get_meta("paid_rule") == PAID_RULE:
            return False

        def mark(done, problem):
            quoted = lambda statuses: ",".join("'%s'" % x for x in sorted(statuses))   # статусы — наши константы
            return ("CASE WHEN UPPER(TRIM(status)) IN (%s) THEN 1 WHEN UPPER(TRIM(status)) IN (%s) THEN 2 ELSE 0 END"
                    % (quoted(done), quoted(problem)))

        db = self.db
        for table, done, problem in (("invoices", PAID_STATUSES, PROBLEM_STATUSES),
                                     ("gram_invoices", PAID_STATUSES, PROBLEM_STATUSES),
                                     ("games", GAME_PAID, GAME_PROBLEM),
                                     ("steam_games", GAME_PAID, GAME_PROBLEM)):
            expr = mark(done, problem)
            db.execute("UPDATE %s SET paid=%s WHERE paid IS NOT %s" % (table, expr, expr))
        if self.ready:
            self.rebuild_all()
        self.set_meta("paid_rule", PAID_RULE)
        db.commit()
        self.bump()
        return True

    def rebuild_all(self):
        """Полный пересчёт производных таблиц из сырых (после первой загрузки
        и при смене списка админов)."""
        db = self.db
        for feed in FEEDS:
            self._rebuild_orders(feed)
        db.execute("DELETE FROM buyers")
        db.execute(BUYERS_SQL + " GROUP BY user_id")
        db.execute("DELETE FROM attempts")
        db.execute("DELETE FROM lookers")
        for feed in FEEDS:
            db.execute(attempts_sql(feed))
            db.execute(lookers_sql(feed))
        self.set_meta("lookers_ready", "1")
        for bot in BOTS:
            self._rebuild_user_days(bot)
        db.commit()

    def adopt_bot(self, bot):
        """После первой загрузки ещё одного бота: его заказы, покупатели, попытки и новые пользователи.

        Остальные итоги не трогаются — на большой базе это секунды вместо полного пересчёта.
        """
        db = self.db
        feeds = [feed for feed in FEEDS if feed.bot == bot]
        for feed in feeds:
            self._rebuild_orders(feed)
        db.execute("DELETE FROM buyers WHERE user_id IN (SELECT user_id FROM orders WHERE bot=?)", (bot,))
        db.execute(BUYERS_SQL + " AND user_id IN (SELECT user_id FROM orders WHERE bot=?) GROUP BY user_id", (bot,))
        db.execute("DELETE FROM attempts WHERE bot=?", (bot,))
        db.execute("DELETE FROM lookers WHERE bot=?", (bot,))
        for feed in feeds:
            db.execute(attempts_sql(feed))
            db.execute(lookers_sql(feed))
        self._rebuild_user_days(bot)
        db.commit()
