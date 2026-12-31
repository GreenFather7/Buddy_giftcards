"""Пробный запуск страницы без ключа API: выдуманные оплаты, которые «приходят» каждые несколько секунд.

Нужен, чтобы смотреть и править оформление. Данные живут во временной папке и
исчезают после остановки. Настоящий API и настоящая база не используются.
В пробных данных три бота, как в настоящих: бот звёзд, Gram-бот и Steam-бот.

Запуск: python3 tools/demo.py [--port 8799] [--every 4]
"""
import argparse
import datetime as dt
import json
import logging
import os
import random
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dashboard import campaign, events, friendtest, gptstats, green, oneoff, raffle, sender, web, winback  # noqa: E402
from dashboard.live import Live  # noqa: E402
from dashboard import paybot  # noqa: E402
from dashboard.paybot import PayBot  # noqa: E402
from dashboard.people import People  # noqa: E402
from dashboard.queries import ORDER_PREFIX  # noqa: E402
from dashboard.store import FEEDS, Store  # noqa: E402

INV_COLS = ["id", "user_id", "amount_in_stars", "amount_in_rubles", "amount_in_usdt", "amount_in_ton",
            "status", "date", "provider", "profit_rub", "profit_usdt", "profit_ton", "source",
            "product_type", "premium_months", "topup_amount_ton", "gift_id", "recipient_hash",
            "self_purchase"]
USER_COLS = ["id", "user_id", "start_params", "language", "registration_date", "is_admin"]
GAME_COLS = ["id", "user_id", "product_type", "region", "voucher_name", "net_amount", "amount", "status",
             "created_at", "wata_price", "paid_via", "source", "paid_at"]
GRAM_COLS = ["id", "user_id", "is_admin", "topup_amount_ton", "amount_in_rubles", "amount_in_usdt", "status",
             "date", "provider", "source", "product_type", "profit_rub", "profit_usdt", "recipient_hash"]
STEAM_COLS = ["id", "user_id", "is_admin", "product_type", "region", "voucher_name", "net_amount", "amount",
              "wata_price", "via_fazer", "status", "paid_via", "source", "created_at", "paid_at"]

FMT = "%Y-%m-%d %H:%M:%S"
BOT_UTC_OFFSET_HOURS = 3          # время бота в пробных данных — московское
HISTORY_DAYS = 45
USERS = 4000
ORDERS_PER_DAY = 420
UNPAID_PER_PAID = 2               # на одну оплату — две брошенные попытки
GAME_SHARE = 0.08
# Доля оплат по часам суток: ночью тихо, вечером пик.
HOUR_WEIGHTS = [2, 1, 1, 1, 1, 1, 2, 3, 4, 5, 6, 6, 7, 7, 7, 7, 8, 9, 10, 11, 11, 9, 6, 4]
PROVIDERS = ["ANTILOPAY", "PAYPEAR", "LAVA", "WATA", "TRIBUTE", "CRYPTOBOT"]
SOURCES = ["bot", "bot", "bot", "miniapp", "miniapp", "site"]
STAR_PACKS = [50, 100, 150, 250, 350, 500, 750, 1000, 1500, 2500]
STAR_PRICE_RUB = 1.62
PREMIUM_RUB = {3: 1190, 6: 1590, 12: 2890}
GAMES = [("steam", None, None), ("roblox", "RU", "ROBUX 400 Roblox"), ("playstation", "TR", "PSN 250 TL")]
BOT_WEIGHTS = {"stars": 70, "gram": 8, "steam": 22}      # как оплаты делятся между ботами
BOT_USERS = {"gram": 300, "steam": 1500}                 # сколько людей пришло в другие боты
USDT_RUB = 80.0
GRAM_PACKS = [1, 2, 5, 10, 20, 50]
GRAM_USDT = 1.05                  # цена одного Gram
TRIBUTE_MARKUP = 1.112            # надбавка Tribute, её платит покупатель
STEAM_TOPUPS = [100, 250, 500, 1000, 2000]
# (товар, регион, название карты, закупочная цена ₽)
CARDS = [
    ("playstation", "TR", "TRY 250 PlayStation", 690), ("playstation", "IN", "INR 1000 PlayStation", 1150),
    ("appstore", "US", "USD 10 App Store", 940), ("appstore", "TR", "TRY 100 App Store", 310),
    ("xbox", "US", "USD 15 Xbox", 1390), ("roblox", "RU", "ROBUX 800 Roblox", 870),
    ("nintendo", "US", "USD 20 Nintendo", 1850), ("gplay", "TR", "TRY 100 Google Play", 300),
    ("netflix", "TR", "TRY 200 Netflix", 560), ("spotify", "US", "USD 10 Spotify", 930),
]
KIND = {feed.table: feed.kind for feed in FEEDS}


class DemoSyncer:
    """Вместо настоящей синхронизации: всегда «на связи»."""

    green = "demo"          # раздел smartAIbot включён: отчёт выдуманный (demo_green)

    def __init__(self):
        self.status = {"phase": "live", "progress": 1.0, "step": "", "last_ok": time.time(), "error": None,
                       "bots": {bot: {"state": "live", "progress": 1.0, "error": None} for bot in BOT_USERS},
                       "green": {"state": "live", "error": None}}


# Доли групп последнего действия у затихших в пробном отчёте smartAIbot.
DEMO_STEPS = (("other_action", .37), ("message", .33), ("command", .22), ("menu", .07), ("payment_screen", .01))


def demo_green(store, rnd):
    """Отчёт smartAIbot для пробной страницы: семь полных дней и сегодня до этой минуты (цифры выдуманные)."""
    now = bot_now(store)

    def day(when, part=1.0):
        active = int(rnd.randint(1000, 1850) * part)
        requests = int(active * rnd.uniform(3.8, 5.2))
        return {"day": when.date().isoformat(), "active": active, "writers": int(active * rnd.uniform(.84, .92)),
                "requests": requests, "completed": int(requests * rnd.uniform(.985, .995))}

    observed = rnd.randint(15000, 18000)
    quiet = int(observed * rnd.uniform(.6, .7))
    return green.clean({
        "as_of": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        "time_zone": "Europe/Moscow",
        "daily": [day(now - dt.timedelta(days=back)) for back in range(7, 0, -1)],
        "today": day(now, (now.hour * 60 + now.minute) / 1440),
        "inactivity": {"inactive_7d": quiet, "observed_30d": observed},
        "inactive_steps": [{"step": step, "people": int(quiet * share)} for step, share in DEMO_STEPS],
    })


def seed_green_history(store, rnd, days=28):
    """Будто статистика копила отчёты smartAIbot месяц: полные дни, затихшие по дням и вчерашние отметки «к этому часу»."""
    now = bot_now(store)
    for back in range(days, 0, -1):
        when = now - dt.timedelta(days=back)
        active = int(rnd.randint(1000, 1700) * (1 + (days - back) * 0.004))
        requests = int(active * rnd.uniform(3.8, 5.2))
        store.db.execute("INSERT OR REPLACE INTO green_days VALUES(?,?,?,?,?,?,?)",
                         (when.date().isoformat(), active, int(active * .88), requests, int(requests * .99),
                          10000 + (days - back) * 30 + rnd.randint(0, 60), 16500))
    yesterday = (now - dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    total = rnd.randint(1100, 1600)
    for step in range(0, 24 * 12):
        at = yesterday + dt.timedelta(minutes=5 * step)
        part = (step + 1) / (24 * 12)
        active = int(total * part)
        store.db.execute("INSERT OR REPLACE INTO green_points VALUES(?,?,?,?,?)",
                         (at.strftime("%Y-%m-%d %H:%M"), active, int(active * .88), active * 4, int(active * 3.96)))
    store.db.commit()


class DemoConfig:
    host, poll_seconds, password = "127.0.0.1", 30, ""
    static_dir = os.path.join(ROOT, "static")

    def __init__(self, port):
        self.port = port


class Feeder:
    """Придумывает строки заказов трёх ботов в формате API."""

    def __init__(self, seed=7):
        self.rnd = random.Random(seed)
        self.next_invoice = 1
        self.next_game = 1000001
        self.next_gram = 1
        self.next_steam = 1

    def gram_screen(self, when, paid=True):
        """Экран оплаты Gram-бота: две строки в одну секунду (Tribute и CryptoBot), оплачена не больше одной."""
        rnd = self.rnd
        user, amount, source = rnd.randint(1, USERS) * 7919, rnd.choice(GRAM_PACKS), rnd.choice(["bot", "bot", "miniapp"])
        usdt = round(amount * GRAM_USDT, 2)
        price = {"TRIBUTE": round(usdt * USDT_RUB * TRIBUTE_MARKUP), "CRYPTOBOT": round(usdt * USDT_RUB)}
        winner = rnd.choice(["TRIBUTE", "TRIBUTE", "CRYPTOBOT"]) if paid else None
        rows = []
        for provider, rub in price.items():
            done = provider == winner
            rows.append([self.next_gram, user, False, amount, rub, usdt,
                         "COMPLETED" if done else rnd.choice(["WAITING FOR PAYMENT", "EXPIRED"]), when.strftime(FMT),
                         provider, source, "topup", round(rub * rnd.uniform(0.2, 0.3), 2) if done else None, None,
                         "%08x" % rnd.getrandbits(32)])
            self.next_gram += 1
        return rows

    def steam_order(self, when, paid=True):
        """Заказ Steam-бота: пополнение Steam или гифт-карта, один экран — одна строка."""
        rnd = self.rnd
        if rnd.random() < 0.3:
            product, region, voucher, cost = "steam", None, None, None
            net = rnd.choice(STEAM_TOPUPS)
            amount = round(net * 1.1)
        else:
            product, region, voucher, cost = rnd.choice(CARDS)
            net, amount = cost, round(cost * rnd.uniform(1.08, 1.16))
        row = [self.next_steam, rnd.randint(1, USERS) * 7919, False, product, region, voucher, net, amount, cost, False,
               "Success" if paid else rnd.choice(["WaitingPayment", "Pending", "Expired"]),
               rnd.choice(["antilopay", "antilopay", "cryptobot"]) if paid else None,
               rnd.choice(["bot", "bot", "bot", "miniapp", "widget"]), when.strftime(FMT),
               (when + dt.timedelta(seconds=50)).strftime(FMT) if paid else None]
        self.next_steam += 1
        return row

    def invoice(self, when, paid=True):
        rnd = self.rnd
        user = rnd.randint(1, USERS) * 7919
        kind = rnd.choices(["stars", "premium", "gift", "topup"], [70, 14, 10, 6])[0]
        stars = months = gram = gift = None
        if kind == "stars":
            stars = rnd.choice(STAR_PACKS)
            rub = round(stars * STAR_PRICE_RUB)
        elif kind == "premium":
            months = rnd.choice(list(PREMIUM_RUB))
            rub = PREMIUM_RUB[months]
        elif kind == "gift":
            gift = rnd.randint(1, 6)
            rub = rnd.choice([149, 249, 449, 899])
        else:
            gram = rnd.choice([1, 2, 5, 10])
            rub = gram * 310
        row = [self.next_invoice, user, stars, rub, None, None,
               "COMPLETED" if paid else "WAITING FOR PAYMENT", when.strftime(FMT), rnd.choice(PROVIDERS),
               round(rub * rnd.uniform(0.06, 0.16), 2) if paid else None, None, None, rnd.choice(SOURCES),
               kind, months, gram, gift, "%08x" % rnd.getrandbits(32), rnd.random() < 0.8]
        self.next_invoice += 1
        return row

    def game(self, when):
        rnd = self.rnd
        product, region, voucher = rnd.choice(GAMES)
        net = rnd.choice([100, 250, 500, 1000]) if product == "steam" else rnd.choice([349.0, 879.0])
        amount = round(net * 1.09, 2)
        row = [self.next_game, rnd.randint(1, USERS) * 7919, product, region, voucher, net, amount, "Success",
               when.strftime(FMT), net, "antilopay", "bot", (when + dt.timedelta(seconds=40)).strftime(FMT)]
        self.next_game += 1
        return row


# Каталог подарков пробного бота: те же значки, что у настоящего (gift_id в пробных заказах — 1…6).
DEMO_GIFTS = [{"id": i, "emoji": emoji} for i, emoji in enumerate("💝🧸🌹🎂🚀💍", start=1)]


def open_store(path):
    """Пустая база с настройками пробного бота."""
    store = Store(path)
    store.time_offset = BOT_UTC_OFFSET_HOURS * 3600
    store.apply_settings({"rates": {"usdt_rub": 80.0, "ton_usd": 2.0}, "gifts": {"catalog": DEMO_GIFTS}})
    return store


def bot_now(store):
    return dt.datetime.strptime(store.now(), FMT)


def sale(feeder, when, bot):
    """Одна оплата в боте и брошенные попытки рядом с ней: {сырая таблица: строки}, оплаченная — первой."""
    if bot == "gram":
        screens = [feeder.gram_screen(when)] + [feeder.gram_screen(when, paid=False) for _ in range(UNPAID_PER_PAID)]
        paid = next(row for row in screens[0] if row[GRAM_COLS.index("status")] == "COMPLETED")
        return {"gram_invoices": [paid] + [row for screen in screens for row in screen if row is not paid]}
    if bot == "steam":
        return {"steam_games": [feeder.steam_order(when)]
                + [feeder.steam_order(when, paid=False) for _ in range(UNPAID_PER_PAID)]}
    if feeder.rnd.random() < GAME_SHARE:
        return {"games": [feeder.game(when)]}
    return {"invoices": [feeder.invoice(when)] + [feeder.invoice(when, paid=False) for _ in range(UNPAID_PER_PAID)]}


def pick_bot(rnd):
    return rnd.choices(list(BOT_WEIGHTS), list(BOT_WEIGHTS.values()))[0]


def save(store, rows, fresh=False):
    """Записывает строки по сырым таблицам. Возвращает ({вид заказа: id изменённых}, покупатели, дни)."""
    savers = {
        "invoices": lambda batch: store.upsert_invoices(INV_COLS, batch, fresh=fresh),
        "games": lambda batch: store.upsert_games(GAME_COLS, batch),
        "gram_invoices": lambda batch: store.upsert_gram(GRAM_COLS, batch),
        "steam_games": lambda batch: store.upsert_steam(STEAM_COLS, batch),
    }
    changed, buyers, days = {}, set(), set()
    for table, batch in rows.items():
        ids, users, ds = savers[table](batch)
        changed[KIND[table]] = ids
        buyers |= users
        days |= ds
    return changed, buyers, days


def seed_users(store, rnd, now):
    def people(count):
        rows = []
        for i in range(1, count + 1):
            reg = now - dt.timedelta(days=rnd.uniform(0, HISTORY_DAYS + 20), seconds=rnd.randint(0, 86399))
            rows.append([i, i * 7919, rnd.choice([None, None, None, "777123", "mailing28"]), "ru", reg.strftime(FMT), False])
        return rows

    store.upsert_users(USER_COLS, people(USERS))
    for bot, count in BOT_USERS.items():
        store.upsert_users(USER_COLS, people(count), bot=bot)


def seed(store, feeder):
    """История за HISTORY_DAYS дней до текущей минуты."""
    rnd = feeder.rnd
    now = bot_now(store)
    day0 = now.replace(hour=0, minute=0, second=0)
    seed_users(store, rnd, now)

    rows = {}
    for back in range(HISTORY_DAYS, -1, -1):
        day = day0 - dt.timedelta(days=back)
        volume = int(ORDERS_PER_DAY * rnd.uniform(0.75, 1.25) * (1 + (HISTORY_DAYS - back) / (HISTORY_DAYS * 2.5)))
        for hour in rnd.choices(range(24), HOUR_WEIGHTS, k=volume):
            when = day + dt.timedelta(hours=hour, minutes=rnd.randint(0, 59), seconds=rnd.randint(0, 59))
            if when > now:
                continue
            for table, batch in sale(feeder, when, pick_bot(rnd)).items():
                rows.setdefault(table, []).extend(batch)
    save(store, rows, fresh=True)
    store.rebuild_all()
    store.set_meta("ready", "1")
    store.ready = True
    store.db.commit()
    store.bump()


def add_payments(store, feeder, count, bot=None):
    """Записывает count новых оплат «прямо сейчас» — так же, как это делает настоящая синхронизация.

    bot — в каком боте оплаты (по умолчанию — случайно, как в жизни). Возвращает номера заказов, как на странице.
    """
    now = bot_now(store)
    rows, new_ids = {}, []
    for _ in range(count):
        for table, batch in sale(feeder, now, bot or pick_bot(feeder.rnd)).items():
            rows.setdefault(table, []).extend(batch)
            new_ids.append("%s%d" % (ORDER_PREFIX[KIND[table]], batch[0][0]))
    changed, buyers, days = save(store, rows)
    store.derive(changed.get(0, []), changed.get(1, []), buyers, days, more=changed)
    store.sold()
    return new_ids


DEMO_NAMES = ("Алексей", "Мария", "Иван", "Ольга", "Дмитрий", "Анна", "Сергей", "Екатерина", "Никита", "Полина",
              "Артём", "Софья", "Max", "Kate")


class DemoPeopleClient:
    """Вместо /people ботов: выдуманные имена; ник есть у двух третей покупателей."""

    def get(self, path, params=None, guard=True):
        if path != "/people":
            return []
        out = []
        for uid in (int(i) for i in params["ids"].split(",")):
            name = DEMO_NAMES[uid % len(DEMO_NAMES)]
            nick = "" if uid % 3 == 0 else "demo_%s_%d" % (("user", "buyer", "fan")[uid % 3], uid % 10000)
            out.append({"user_id": uid, "username": nick, "name": name})
        return out


class DemoSender:
    """Вместо отправки в Telegram: рассылка «включена», пример себе — будто ушёл."""
    version = 0
    status = {"state": "idle", "error": None, "bot": "buddy_demo_bot"}
    bots = ("stars", "steam")                 # у Gram-бота в демо токена нет — вкладка покажет подсказку
    bot_status = {"stars": {"state": "idle", "error": None}, "steam": {"state": "idle", "error": None}}

    def test(self, chat_id, variant_id):
        return None, "Демо: пример никуда не отправлен"


class DemoTelegram:
    """Вместо Telegram для разового письма: каждый седьмой «закрыл бота», остальным «дошло»."""

    def call(self, method, payload=None):
        time.sleep(0.05)
        if method == "sendRichMessage" and payload["chat_id"] % 7 == 0:
            raise sender.TelegramError(403, "Forbidden: bot was blocked by the user")
        return {"first_name": "Дима"} if method == "getChat" else {"rich_message": payload["rich_message"]}


def seed_raffle(store, rnd, now):
    """Письмо о розыгрыше: вчера и сегодня, половине людей без письма."""
    db = store.db
    db.executescript(raffle.SCHEMA)
    people = [u for (u,) in db.execute("SELECT user_id FROM buyers LIMIT 400")]
    for back, chosen in ((1, people[:200]), (0, people[200:])):
        day = (now - dt.timedelta(days=back)).strftime("%Y-%m-%d")
        db.execute("INSERT OR REPLACE INTO raffle_days(day,url,at) VALUES(?,?,?)",
                   (day, "https://t.me/nft/LightSword-1923%d" % back, day + " 00:00:05"))
        db.executemany("INSERT INTO raffle_letters(user_id,day,tickets,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                       [(uid, day, rnd.choice([1, 2]), c, day + " 00:00:05", None if c else day + " 00:00:05", None if c else 1)
                        for uid in chosen for c in [int(rnd.random() < raffle.HOLD)]])
    db.commit()


def seed_screens(store, rnd, now):
    """Экраны оплаты на выдуманных данных: новички платят редко, вернувшиеся — часто; часть бросивших возвращается."""
    db = store.db
    db.executescript(events.SCHEMA)
    buyers = [u for (u,) in db.execute("SELECT user_id FROM buyers LIMIT 400")]
    sid = 1
    for i in range(1500):
        returning = buyers and rnd.random() < 0.45
        uid = rnd.choice(buyers) if returning else 9_000_000 + i
        when = now - dt.timedelta(hours=rnd.uniform(1, 24 * 29))
        stars = rnd.choice([50, 50, 100, 100, 150, 250, 500, 1000])
        price = "sub" if rnd.random() < (0.6 if returning else 0.35) else "regular"
        rate = (0.68 if returning else 0.09) + (0.05 if price == "sub" and returning else 0) - (0.15 if stars >= 1000 else 0)
        paid = 1 if rnd.random() < rate else 0
        db.execute("INSERT INTO pay_screens(id,user_id,ts,product,stars,price_kind,paid,reminded) VALUES(?,?,?,?,?,?,?,?)",
                   (sid, uid, when.strftime("%Y-%m-%d %H:%M:%S"), "stars", stars, price, paid, 1))
        sid += 1
        if not paid and rnd.random() < 0.1:       # вернулся и купил позже
            back = when + dt.timedelta(hours=rnd.uniform(0.3, 60))
            db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,"
                       "self,bot) VALUES(9,?,?,?,?,'stars','bot','SBP','',175,20,?,'',1,1,'stars')",
                       (sid, uid, back.strftime("%Y-%m-%d %H:%M:%S"), back.strftime("%Y-%m-%d %H:%M:%S"), stars))
    db.commit()


def seed_gif_buyer(store, now):
    """Журнал одного покупателя: «Купить себе» → отказ «нет username» с гифкой → поставил username и купил.
    Покупка — самая свежая, вверху ленты: по ней видно пометку в карточке."""
    db = store.db
    uid = db.execute("SELECT user_id FROM buyers ORDER BY first_ts DESC LIMIT 1").fetchone()[0]
    stamp = lambda minutes: (now - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    steps = (("start", "new", 9), ("click", "MENU_BUY_SELF", 8.5), ("notice", events.NO_USERNAME, 8.4),
             ("click", "MENU_BUY_SELF", 1.5))
    db.executemany("INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars',?,?,?,?,?)",
                   [("demo-gif-%d" % i, uid, stamp(back), kind, detail) for i, (kind, detail, back) in enumerate(steps)])
    db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,"
               "self,bot) VALUES(9,990001,?,?,?,'stars','bot','SBP','',788,80,500,'',1,1,'stars')",
               (uid, stamp(1), stamp(0.2)))
    db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('ev_labels',?)",
               (json.dumps({"click": {"MENU_BUY_SELF": "«Купить себе»"}}, ensure_ascii=False),))
    db.commit()


def seed_friend_pick(store, now):
    """Журнал второго покупателя: в мини-приложении открыл «Выбрать друга» и подарил звёзды — пометка в карточке."""
    db = store.db
    uid = db.execute("SELECT user_id FROM buyers ORDER BY first_ts DESC LIMIT 1 OFFSET 1").fetchone()[0]
    stamp = lambda minutes: (now - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    steps = (("ui", "open:main", 4), ("app", "friend/prepare", 4), ("ui", "section:stars", 3.9),
             ("app", events.FRIEND_PICK, 3.5), ("ui", "pay:stars:sbp", 3))
    db.executemany("INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars',?,?,?,?,?)",
                   [("demo-pick-%d" % i, uid, stamp(back), kind, detail) for i, (kind, detail, back) in enumerate(steps)])
    db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,"
               "self,bot) VALUES(9,990002,?,?,?,'stars','miniapp','SBP','',1430,140,1000,'',1,0,'stars')",
               (uid, stamp(3), stamp(2.5)))
    db.commit()

def seed_campaign(store, now):
    """Умные рассылки на пробных данных: второй вариант у «Пора пополнить», вариант разбора на проверке, журнал."""
    campaign.seed(store.db, winback.GROUPS, now)
    alt = campaign.propose(store.db, "rhythm", "Звёзды кончились? 😉 {звёзды} — как в прошлый раз, в одно касание.",
                           "Взять ещё", "короче и с вопросом", "claude", now)
    campaign.decide(store.db, alt, "approve", now)
    campaign.propose(store.db, "lapsing", "Мы скучали! Звёзды и Premium — по-прежнему за минуту, без лишних шагов.",
                     "Заглянуть", "у «Давно не виделись» пока нет второго варианта — проверяем тёплый тон", "claude", now)
    campaign.note(store.db, now, "review", "Разбор недели: в «Пора пополнить» короткий текст с вопросом возвращает чаще. "
                  "У «Давно не виделись» один вариант — добавил второй на проверку.")
    store.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_cap','800') "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    return alt


def seed_winback(store, rnd, days=24, sent_from=12):
    """Возвраты за прошлые дни: выбор каждый день, бот «пишет» последние sent_from дней — видно и замер, и итог."""
    now = bot_now(store)
    alt = seed_campaign(store, now.strftime("%Y-%m-%d %H:%M:%S"))
    base = {}
    for v in campaign.variants(store.db, ("active", "pending")):
        if v["source"] == "base":
            base.setdefault(v["grp"], v["id"])
    ids = [uid for (uid,) in store.db.execute("SELECT user_id FROM buyers")]
    rows = []
    for back in range(days, 0, -1):
        at = (now - dt.timedelta(days=back)).replace(hour=winback.PICK_HOUR, minute=0, second=0)
        day, stamp = at.strftime("%Y-%m-%d"), at.strftime("%Y-%m-%d %H:%M:%S")
        for uid in rnd.sample(ids, min(len(ids), rnd.randint(120, 260))):
            control = int(winback.in_control(day, uid))
            sent = stamp if back <= sent_from and not control else None
            ok = None if sent is None else int(rnd.random() > 0.04)
            reason = rnd.choice(winback.KEYS[1:] * 3 + winback.KEYS[:1])
            arm = rnd.choice([label for label, _ in campaign.ARMS[reason]])
            variant = None if control else (alt if reason == "rhythm" and rnd.random() < 0.5 else base[reason])
            rows.append((day, uid, reason, control, stamp, 100, sent, ok, arm, variant))
    store.db.executemany("INSERT OR IGNORE INTO winback(day,user_id,reason,control,at,qty,sent,ok,arm,variant) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
    store.db.executemany("INSERT OR IGNORE INTO friend_test(user_id,at,arm,added) VALUES(?,?,?,?)", [
        (uid, at, friendtest.arm_of(uid), at) for uid, at in store.db.execute(
            "SELECT user_id, MAX(ts) FROM orders WHERE bot='stars' AND state=1 AND user_id>0 GROUP BY user_id LIMIT 700")])
    campaign.learn(store.db, now.strftime("%Y-%m-%d %H:%M:%S"), winback.GROUPS)
    store.db.commit()


DEMO_NAMES = ("Аня", "Максим", "Лиза", "Дима", "Катя", "Артём", "Соня", "Илья", None)


def live_payment(rnd, product, when, n, ids=None):
    utc = when.astimezone(dt.timezone.utc)
    moscow = when.astimezone(dt.timezone(dt.timedelta(hours=3)))
    if product == "ai":
        credits = rnd.choice([34, 46, 120, 300])
        star = rnd.random() < 0.15
        item = {"title": "%d ток." % credits, "amount": str(credits * 2 if not star else 90),
                "currency": "XTR" if star else "RUB", "method": "Stars" if star else "SBP"}
    else:
        # как у настоящего VPN: месяц basic — 70 звёзд VPN за устройство, докупка устройства — 130
        title, amount = rnd.choice([("basic / monthly", "70"), ("basic / monthly", "70"), ("basic / monthly", "140"),
                                    ("+1 device", "130")])
        item = {"title": title, "amount": amount, "currency": "VPN_UNITS", "method": "Stars"}
    return dict(item, id="%s:%d" % (product, n), paid_at=utc.strftime("%Y-%m-%dT%H:%M:%S.000+00:00"),
                day=moscow.strftime("%Y-%m-%d"), refunded=rnd.random() < 0.02, purchase_no=rnd.choice([1, 1, 2, 3, 5, 9]),
                telegram_id=str(rnd.choice(ids) if ids and rnd.random() < 0.5 else rnd.randint(10**8, 10**9)),   # половина — покупатели бота звёзд
                username=None, first_name=rnd.choice(DEMO_NAMES))


def seed_live(syncer, store, rnd, days=30):
    """Проекты smartAIbot и BuddyVPN на выдуманных данных: оплаты за 30 дней и сводки (вход не нужен)."""
    syncer.live = Live(store.db_path, client=None)
    now = dt.datetime.now(dt.timezone.utc)
    ids = [uid for (uid,) in store.db.execute("SELECT user_id FROM buyers ORDER BY n DESC LIMIT 300")]
    for product, per_day in (("ai", 16), ("vpn", 9)):
        rows, daily = [], []
        for back in range(days, -1, -1):
            day_rows = []
            for _ in range(rnd.randint(per_day // 2, per_day * 3 // 2)):
                when = now - dt.timedelta(days=back, seconds=rnd.randint(0, 86399))
                if when <= now:
                    day_rows.append(live_payment(rnd, product, when, len(rows) + len(day_rows), ids))
            rows += day_rows
        by_day = {}
        for r in rows:
            d = by_day.setdefault(r["day"], {"day": r["day"], "payments": 0, "payers": 0, "registrations": rnd.randint(60, 400), "amounts": {}})
            if not r["refunded"]:
                d["payments"] += 1
                d["payers"] += 1
                d["amounts"][r["currency"]] = str(float(d["amounts"].get(r["currency"], 0)) + float(r["amount"]))
        syncer.live.save_payments(product, rows)
        overview = {"users": 25960, "active_24h": 1741, "active_7d": 5907, "active_plans": 28} if product == "ai" else \
            {"users": 76567, "unexpired_paid_or_granted": 627, "unexpired_trials": 210}
        subs = [{"tariff": "basic", "trial": False, "total": 2299, "unexpired": 617, "expiring_7d": 134}] if product == "vpn" else None
        syncer.live.save_aggregates(product, list(by_day.values()), overview, subs)
        syncer.live.status[product] = {"state": "live", "error": None, "as_of": now.strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    seed_gpt(syncer.live, rnd, now)
    seed_vpn_actions(syncer.live, rnd, now)


# Пути людей в VPN, как в настоящем журнале: (канал, вид, действие, срок)
VPN_FLOWS = (
    (("bot", "command", "start", None), ("bot", "sent", "renewal", None), ("bot", "tap", "renew", None),
     ("bot", "sent", "payment_methods", None), ("bot", "tap", "duration", 1), ("api", "request", "tribute_checkout", 1),
     ("api", "success", "tribute_checkout", 1)),
    (("bot", "command", "start", None), ("bot", "sent", "app_question", None), ("bot", "tap", "app_no", None),
     ("bot", "sent", "install", None), ("bot", "tap", "install_iphone", None), ("bot", "sent", "install_video", None),
     ("bot", "sent", "ready", None)),
    (("app", "view", "onboarding", None), ("app", "tap", "start_trial", None), ("api", "request", "activate_trial", None),
     ("api", "success", "activate_trial", None), ("app", "view", "home", None), ("app", "view", "connect", None)),
    (("bot", "command", "start", None), ("bot", "tap", "my_key", None), ("bot", "sent", "my_key", None)),
)


def seed_vpn_actions(live, rnd, now):
    """VPN: что люди делают сегодня (журнал действий) — пути из VPN_FLOWS, часть людей — покупатели VPN."""
    from dashboard import vpnactions
    payers = [tg for (tg,) in live.db.execute("SELECT DISTINCT telegram_id FROM live_payments WHERE product='vpn' LIMIT 40")]
    rows, n = [], 0
    for _ in range(26):
        tg = rnd.choice(payers) if payers and rnd.random() < 0.6 else str(rnd.randint(10**8, 10**9))
        when = now - dt.timedelta(minutes=rnd.randint(5, 600))
        flow = rnd.choice(VPN_FLOWS)
        for step, (channel, kind, action, months) in enumerate(flow[:rnd.randint(2, len(flow))]):
            n += 1
            at = (when + dt.timedelta(seconds=step * rnd.randint(4, 40))).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            rows.append({"event_id": "demo-vpn-%d" % n, "at": at, "day": (when + dt.timedelta(hours=3)).strftime("%Y-%m-%d"),
                         "telegram_id": tg, "channel": channel, "kind": kind, "action": action, "months": months,
                         "gap_after_seconds": rnd.choice([None, None, None, 2400, 7200])})
    live.db.executescript(vpnactions.SCHEMA)
    vpnactions.save(live.db, [t for t in (vpnactions.clean(r) for r in rows) if t])
    live.db.commit()
    live.vpn_ready()                              # «Сейчас подходят» у групп рассылок VPN


DEMO_MODELS = (("chat", "gpt-luna", 4000), ("chat", "or:anthropic/claude-haiku-5.5", 60), ("chat", "or:openai/gpt-5.5", 300),
               ("image", "flux-pro", 700), ("video", "veo-4", 120), ("music", "suno-v6", 90), ("voice", "tts-1", 50))


def seed_gpt(live, rnd, now):
    """GPT: лимиты (кто упёрся) и модели на выдуманных данных."""
    today = now.astimezone(dt.timezone(dt.timedelta(hours=3))).date()
    limits = {}
    for period, scale in (("today", 1), ("yesterday", 1), ("7d", 7), ("30d", 28), ("90d", 70)):
        first, last = gptstats.bounds(period, today)
        hit = rnd.randint(130, 170) * scale
        people = []
        for i in range(min(200, hit)):
            last_hit = now - dt.timedelta(minutes=i * 7 * scale + rnd.randint(0, 5))
            tasks = {t: (rnd.randint(1, 3) if rnd.random() < w else 0)
                     for t, w in (("chat", .15), ("image", .6), ("video", .25), ("music", .1), ("voice", .08))}
            if not any(tasks.values()):
                tasks["image"] = 1
            payer = rnd.random() < .12
            people.append({"telegram_id": str(rnd.randint(10**8, 10**9)), "username": None,
                           "first_name": rnd.choice(DEMO_NAMES), "hit_limit": True, "refusals": rnd.randint(1, 6),
                           "by_task": tasks, "last_hit_at": last_hit.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                           "first_hit_at": last_hit.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                           "paid_after_first_hit": payer and rnd.random() < .4, "payer": payer,
                           "payments_count": rnd.randint(1, 4) if payer else 0,
                           "plan": rnd.choice(["plus", "pro", "max"]) if payer and rnd.random() < .5 else None})
        limits[period] = gptstats.clean_limits({
            "from": first.isoformat(), "to": last.isoformat(), "week_start": (today - dt.timedelta(days=today.weekday())).isoformat(),
            "weekly_free": {"text": 50, "photo": 1},
            "summary": {"registered": 26427, "hit": hit, "not_hit": 26427 - hit, "refusals": int(hit * 1.6),
                        "hit_by_task": {"chat": hit // 8, "image": hit // 2, "video": hit // 5, "music": hit // 13, "voice": hit // 15},
                        "paid_after_first_hit": max(1, hit // 22)},
            "rows": people})
    models = []
    for back in range(10):
        day = (today - dt.timedelta(days=back)).isoformat()
        for kind, name, base in DEMO_MODELS:
            done = rnd.randint(base * 8 // 10, base * 12 // 10)
            for status, n in (("completed", done), ("failed", done * rnd.randint(0, 6) // 100), ("cancelled", done // 300)):
                if n:
                    models.append(gptstats.clean_model({"day": day, "type": kind, "model": name, "status": status,
                                                        "requests": n, "users": max(1, n // 5), "credits": n // 3 if kind != "chat" else n // 200,
                                                        "known_cost_usd": round(n * .0006, 4) if status == "completed" else None}))
    live.save_gpt("ai", limits, models, today)


def seed_pay(syncer, store, rnd, days=30):
    """Buddy Pay на выдуманных данных: сводка за 30 дней и звёзды по дням (вход не нужен)."""
    syncer.pay = PayBot(store.db_path, client=None)
    now = bot_now(store)
    by_day, stars = [], {}
    for back in range(days, -1, -1):
        day = (now - dt.timedelta(days=back)).strftime("%Y-%m-%d")
        part = 1.0 if back else now.hour / 24
        made = int(rnd.randint(90, 150) * part)
        by_day.append({"day": day, "bots_created": made, "bots_deleted": int(made * 0.6), "bot_pro_granted": int(made * 0.9),
                       "bot_pro_revoked": int(made * 0.55), "stars_payments": 0, "free_pro": 0, "promo_activated": 0,
                       "start_clicks": int(rnd.randint(2500, 3400) * part)})
        n = int(rnd.randint(5, 14) * part)
        stars[day] = {"payments": n, "stars": sum(rnd.choice([100, 100, 100, 500, 900]) for _ in range(n))}
        by_day[-1]["stars_payments"] = n
    stats = {"days": days, "server_time": now.strftime("%Y-%m-%d %H:%M:%S"), "people_with_active_bot_pro_now": 462,
             "pro_granted": {"for_bot": {"grants": 842, "people": 806}, "stars": {"payments": 300, "stars": 44400}},
             "pro_removed": {"bot_deleted": {"grants": 380, "avg_hours_after_grant": 24.3}},
             "bots_created": {"bots": 902, "owners": 800, "deleted_by_now": 408,
                              "by_status_now": {"active": 343, "waiting": 147, "deleted": 408, "failed": 4},
                              "owners_by_bot_count": [{"bots": 1, "owners": 742}, {"bots": 2, "owners": 30},
                                                      {"bots": 3, "owners": 22}, {"bots": 5, "owners": 6}],
                              "by_project": [{"project": "stars", "bots": 544, "deleted_by_now": 390},
                                             {"project": "gpt", "bots": 162, "deleted_by_now": 3},
                                             {"project": "steam", "bots": 161, "deleted_by_now": 2}],
                              "by_source": [{"source": "Buddy_musicbot_subscribe", "bots": 194},
                                            {"source": "Buddy_musicbot_restore_pro", "bots": 192},
                                            {"source": "search_Buddy_musicbot", "bots": 138}]},
             "bots_deleted": {"bots": 420, "had_pro": 401, "median_hours_after_create": 25.5,
                              "by_hours_after_create": [{"hours": "0–1", "bots": 16}, {"hours": "1–6", "bots": 3},
                                                        {"hours": "24–72", "bots": 401}]},
             "start_clicks": {"clicks": 18563, "people_created_bot_within_24h": 682}, "by_day": by_day}
    stats["bots_by_status_all_time"] = {"active": 343, "waiting": 147, "deleted": 408, "failed": 4}
    paybot.save_bot_days(syncer.pay.db, stats)
    syncer.pay.db.commit()
    syncer.pay.saved = {"stats": stats, "stars_by_day": stars, "bot_days": paybot.bot_history(syncer.pay.db),
                        "fetched": time.time()}
    syncer.pay.status = {"state": "live", "error": None}


class DemoWallet:
    """Остаток USDT и TON на четырёх выдуманных кошельках."""

    def state(self):
        rows = [("…AbCd", 1200.25, 4.35), ("…EfGh", 540.1, 1.62), ("…IjKl", 285.76, 12.08), ("…MnOp", 1402.4, 1530.74)]
        return {"usdt": 3428.51, "age": 90, "rows": [{"name": name, "usdt": usdt, "ton": ton} for name, usdt, ton in rows]}


def feed_forever(store, feeder, syncer, every, stop):
    """Новые оплаты приходят по одной-две раз в несколько секунд; имена покупателей — как от настоящих ботов."""
    rnd, n = feeder.rnd, 10**6
    while not stop.wait(rnd.uniform(every * 0.5, every * 1.5)):
        add_payments(store, feeder, rnd.choice([1, 1, 1, 2]))
        if getattr(syncer, "live", None) and rnd.random() < 0.6:     # оплата smartAIbot или VPN — своя комета
            n += 1
            product = rnd.choice(["ai", "ai", "vpn"])
            syncer.live.save_payments(product, [dict(live_payment(rnd, product, dt.datetime.now(dt.timezone.utc), n),
                                                     refunded=False)])
        syncer.people.refresh(DemoPeopleClient())
        syncer.status["last_ok"] = time.time()


def main():
    parser = argparse.ArgumentParser(description="Пробный запуск страницы статистики на выдуманных данных")
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--every", type=float, default=4.0, help="в среднем секунд между новыми оплатами")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    with tempfile.TemporaryDirectory(prefix="buddy-demo-") as folder:
        store = open_store(os.path.join(folder, "demo.db"))
        feeder, syncer, stop = Feeder(), DemoSyncer(), threading.Event()
        syncer.people = People(store.db_path, fetch=lambda username: None)   # фото не ищем: ники выдуманные
        seed(store, feeder)
        seed_green_history(store, feeder.rnd)
        seed_winback(store, feeder.rnd)
        seed_live(syncer, store, feeder.rnd)
        seed_pay(syncer, store, feeder.rnd)
        seed_screens(store, feeder.rnd, bot_now(store))   # экраны оплаты — для «Что работает»
        seed_gif_buyer(store, bot_now(store))             # купил после гифки про username — пометка в журнале
        seed_friend_pick(store, bot_now(store))           # подарил через «Выбрать друга» — пометка в журнале
        syncer.sender = DemoSender()
        syncer.oneoff = oneoff.Oneoff(store.db_path, DemoTelegram(), lambda: bot_now(store).strftime(FMT))
        syncer.oneoff.start()
        seed_raffle(store, feeder.rnd, bot_now(store))
        syncer.raffle = raffle.Raffle(store.db_path, DemoTelegram(), None, lambda: bot_now(store).strftime(FMT))   # не пишет: API нет
        syncer.wallet = DemoWallet()
        store.set_green(demo_green(store, feeder.rnd))
        server = web.serve(DemoConfig(args.port), store, syncer)
        threading.Thread(target=feed_forever, args=(store, feeder, syncer, args.every, stop), daemon=True).start()
        logging.info("Пробная страница: http://127.0.0.1:%s (данные выдуманные)", args.port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            server.server_close()
            store.db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
