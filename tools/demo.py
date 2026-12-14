"""Пробный запуск страницы без ключа API: выдуманные оплаты, которые «приходят» каждые несколько секунд.

Нужен, чтобы смотреть и править оформление. Данные живут во временной папке и
исчезают после остановки. Настоящий API и настоящая база не используются.

Запуск: python3 tools/demo.py [--port 8799] [--every 4]
"""
import argparse
import datetime as dt
import logging
import os
import random
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dashboard import web  # noqa: E402
from dashboard.store import Store  # noqa: E402

INV_COLS = ["id", "user_id", "amount_in_stars", "amount_in_rubles", "amount_in_usdt", "amount_in_ton",
            "status", "date", "provider", "profit_rub", "profit_usdt", "profit_ton", "source",
            "product_type", "premium_months", "topup_amount_ton", "gift_id", "recipient_hash",
            "self_purchase"]
USER_COLS = ["id", "user_id", "start_params", "language", "registration_date", "is_admin"]
GAME_COLS = ["id", "user_id", "product_type", "region", "voucher_name", "net_amount", "amount", "status",
             "created_at", "wata_price", "paid_via", "source", "paid_at"]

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


class DemoSyncer:
    """Вместо настоящей синхронизации: всегда «на связи»."""

    def __init__(self):
        self.status = {"phase": "live", "progress": 1.0, "step": "", "last_ok": time.time(), "error": None}


class DemoConfig:
    host, poll_seconds, password = "127.0.0.1", 30, ""
    static_dir = os.path.join(ROOT, "static")

    def __init__(self, port):
        self.port = port


class Feeder:
    """Придумывает строки счетов и игровых заказов в формате API."""

    def __init__(self, seed=7):
        self.rnd = random.Random(seed)
        self.next_invoice = 1
        self.next_game = 1000001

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


def open_store(path):
    """Пустая база с настройками пробного бота."""
    store = Store(path)
    store.time_offset = BOT_UTC_OFFSET_HOURS * 3600
    store.usdt_rub, store.ton_usd = 80.0, 2.0
    return store


def bot_now(store):
    return dt.datetime.strptime(store.now(), FMT)


def seed(store, feeder):
    """История за HISTORY_DAYS дней до текущей минуты."""
    rnd = feeder.rnd
    now = bot_now(store)
    day0 = now.replace(hour=0, minute=0, second=0)
    users = []
    for i in range(1, USERS + 1):
        reg = now - dt.timedelta(days=rnd.uniform(0, HISTORY_DAYS + 20), seconds=rnd.randint(0, 86399))
        users.append([i, i * 7919, rnd.choice([None, None, None, "777123", "mailing28"]), "ru", reg.strftime(FMT), False])
    store.upsert_users(USER_COLS, users)

    invoices, games = [], []
    for back in range(HISTORY_DAYS, -1, -1):
        day = day0 - dt.timedelta(days=back)
        volume = int(ORDERS_PER_DAY * rnd.uniform(0.75, 1.25) * (1 + (HISTORY_DAYS - back) / (HISTORY_DAYS * 2.5)))
        for hour in rnd.choices(range(24), HOUR_WEIGHTS, k=volume):
            when = day + dt.timedelta(hours=hour, minutes=rnd.randint(0, 59), seconds=rnd.randint(0, 59))
            if when > now:
                continue
            if rnd.random() < GAME_SHARE:
                games.append(feeder.game(when))
                continue
            invoices.append(feeder.invoice(when))
            for _ in range(UNPAID_PER_PAID):
                invoices.append(feeder.invoice(when, paid=False))
    store.upsert_invoices(INV_COLS, invoices, fresh=True)
    store.upsert_games(GAME_COLS, games)
    store.rebuild_all()
    store.set_meta("ready", "1")
    store.ready = True
    store.db.commit()
    store.bump()


def add_payments(store, feeder, count):
    """Записывает count новых оплат «прямо сейчас» — так же, как это делает настоящая синхронизация."""
    now = bot_now(store)
    rows = [feeder.invoice(now) for _ in range(count)]
    ids, users, days = store.upsert_invoices(INV_COLS, rows)
    store.derive(ids, [], users, days)
    store.db.commit()
    store.bump()
    return [row[0] for row in rows]


def feed_forever(store, feeder, syncer, every, stop):
    """Новые оплаты приходят по одной-две раз в несколько секунд."""
    rnd = feeder.rnd
    while not stop.wait(rnd.uniform(every * 0.5, every * 1.5)):
        add_payments(store, feeder, rnd.choice([1, 1, 1, 2]))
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
        seed(store, feeder)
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
