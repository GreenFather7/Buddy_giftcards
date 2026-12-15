"""Три бота в одной статистике: бот звёзд, Gram-бот и Steam-бот (Steam и гифт-карты).

Правила — из справочников API: /api/agent/guide, /api/agent/gram/guide, /api/agent/steam/guide.
Запуск: python3 -m unittest discover -s tests
"""
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import queries  # noqa: E402
from dashboard.store import Store  # noqa: E402

INV_COLS = ["id", "user_id", "amount_in_stars", "amount_in_rubles", "amount_in_usdt", "amount_in_ton",
            "status", "date", "provider", "profit_rub", "profit_usdt", "profit_ton", "source",
            "product_type", "premium_months", "topup_amount_ton", "gift_id", "recipient_hash",
            "self_purchase"]
GAME_COLS = ["id", "user_id", "product_type", "region", "voucher_name", "net_amount", "amount", "status",
             "created_at", "wata_price", "paid_via", "source", "paid_at"]
USER_COLS = ["id", "user_id", "start_params", "language", "registration_date", "is_admin"]
# У других ботов в строках больше колонок, чем нужно статистике, — лишние просто не читаются.
GRAM_COLS = ["id", "user_id", "is_admin", "topup_amount_ton", "amount_in_rubles", "amount_in_usdt", "status",
             "date", "provider", "source", "product_type", "profit_rub", "profit_usdt", "recipient_hash",
             "payer_device"]
STEAM_COLS = ["id", "user_id", "is_admin", "product_type", "region", "voucher_name", "net_amount", "amount",
              "wata_price", "via_fazer", "status", "paid_via", "source", "created_at", "paid_at", "account_hash"]

DAY, NEXT_DAY = "2026-06-01 00:00:00", "2026-06-02 00:00:00"


def stars_invoice(i, user, date, rub=100, profit=10, status="COMPLETED"):
    return [i, user, 50, rub, None, None, status, date, "ANTILOPAY", profit, None, None, "bot", "stars",
            None, None, None, "aa", True]


def stars_game(i, user, date, amount=1100, net=1000, status="Success"):
    return [i, user, "steam", None, None, net, amount, status, date, None, "antilopay", "bot", None]


def gram(i, user, date, provider="TRIBUTE", status="WAITING FOR PAYMENT", rub=460, usdt=5.0, profit=None,
         amount=5, admin=False, source="bot"):
    return [i, user, admin, amount, rub, usdt, status, date, provider, source, "topup", profit, None, "ab", None]


def steam(i, user, date, product="steam", status="Success", amount=1100, net=1000, wata=None, fazer=False,
          source="bot", region=None, name=None, admin=False, via="antilopay", paid_at=None):
    return [i, user, admin, product, region, name, net, amount, wata, fazer, status, via, source, date,
            paid_at, "cd"]


class BotsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.store.usdt_rub, self.store.ton_usd = 80.0, 2.0
        self.store.upsert_users(USER_COLS, [
            [1, 10, None, "ru", "2026-05-01 10:00:00", False],
            [2, 20, "777", "ru", "2026-05-02 10:00:00", False],
        ])

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def load(self, invoices=(), games=(), gram_rows=(), steam_rows=()):
        if invoices:
            self.store.upsert_invoices(INV_COLS, list(invoices), fresh=True)
        if games:
            self.store.upsert_games(GAME_COLS, list(games))
        if gram_rows:
            self.store.upsert_gram(GRAM_COLS, list(gram_rows))
        if steam_rows:
            self.store.upsert_steam(STEAM_COLS, list(steam_rows))
        self.store.rebuild_all()
        return self.store.reader()

    def test_first_payment_of_a_buyer_in_any_bot_is_marked_new(self):
        # Arrange: покупатель 10 впервые платит в боте звёзд, потом в Steam-боте; 20 — только в Steam-боте,
        # у 30 первая оплата вернулась (она не считается покупкой)
        con = self.load(
            invoices=[stars_invoice(1, 10, "2026-06-01 10:00:00"), stars_invoice(2, 10, "2026-06-01 11:00:00"),
                      stars_invoice(3, 30, "2026-06-01 09:00:00", status="REFUNDED"),
                      stars_invoice(4, 30, "2026-06-01 09:30:00")],
            steam_rows=[steam(1, 10, "2026-06-01 12:00:00"), steam(2, 20, "2026-06-01 13:00:00")])

        # Act
        feed = queries.live(con, "2026-06-01 23:00:00")["feed"]
        paid = queries.payments(con, DAY, NEXT_DAY)["rows"]

        # Assert
        marks = {o["id"]: o["first"] for o in feed}
        self.assertEqual(marks, {"1": True, "2": False, "T-1": False, "T-2": True, "4": True})
        self.assertEqual({o["id"]: o["first"] for o in paid}, {"1": True, "2": False, "3": False, "4": True,
                                                                "T-1": False, "T-2": True})
        self.assertEqual([o["first"] for o in queries.user(con, "10")["list"]], [False, False, True])

    def test_gram_screen_is_one_attempt_and_paid_row_is_revenue(self):
        # Arrange: один экран оплаты Gram-бота — две строки в одну секунду (Tribute и CryptoBot)
        con = self.load(gram_rows=[
            gram(1, 10, "2026-06-01 12:00:00", "TRIBUTE", "COMPLETED", rub=460, profit=120),
            gram(2, 10, "2026-06-01 12:00:00", "CRYPTOBOT", rub=414),
            gram(3, 20, "2026-06-01 12:05:00", "TRIBUTE", "EXPIRED"),
            gram(4, 20, "2026-06-01 12:05:00", "CRYPTOBOT"),
            # Оплата USDT: выручка — сумма в USDT по курсу, а не «цена в рублях без надбавки»
            gram(5, 20, "2026-06-01 12:30:00", "TRIBUTE", "EXPIRED", rub=92, usdt=1.0, amount=1),
            gram(6, 20, "2026-06-01 12:30:00", "CRYPTOBOT", "COMPLETED", rub=82, usdt=1.0, profit=15, amount=1),
            gram(7, 77, "2026-06-01 12:40:00", "TRIBUTE", "COMPLETED", profit=120, admin=True),   # проверка админа
            gram(8, 10, "2026-06-01 13:00:00", "TRIBUTE", "REFUNDED"),
        ])

        # Act
        k = queries.kpi(con, DAY, NEXT_DAY, "bot", "gram")
        rows = queries.payments(con, DAY, NEXT_DAY, "bot", "gram")["rows"]

        # Assert
        self.assertEqual((k["orders"], k["rub"], k["profit"], k["buyers"]), (2, 540, 135, 2))
        self.assertEqual((k["bad_orders"], k["bad_rub"]), (1, 460))
        self.assertEqual((k["attempts"], k["attempts_paid"], k["conv_attempts"]), (4, 3, 0.75))
        self.assertEqual((k["people"], k["people_paid"], k["conv"]), (2, 2, 1.0))   # по людям: оба купили
        paid = [r for r in rows if r["state"] == 1]
        self.assertEqual({(r["id"], r["bot"], r["product"], r["qty"], r["method"]) for r in paid},
                         {("G-1", "gram", "topup", 5, "TRIBUTE"), ("G-6", "gram", "topup", 1, "CRYPTOBOT")})

    def test_gram_screen_rows_written_a_second_apart_are_one_attempt(self):
        # Arrange: у части экранов вторая строка записана секундой позже первой (видно в настоящих данных)
        con = self.load(gram_rows=[
            gram(1, 10, "2026-06-01 12:00:00", "CRYPTOBOT"),
            gram(2, 10, "2026-06-01 12:00:01", "TRIBUTE", "COMPLETED", profit=120),
            # через полминуты тот же покупатель открыл такой же экран ещё раз — это вторая попытка
            gram(3, 10, "2026-06-01 12:00:30", "TRIBUTE"),
            gram(4, 10, "2026-06-01 12:00:30", "CRYPTOBOT"),
            # Tribute был недоступен — у экрана одна строка
            gram(5, 20, "2026-06-01 12:10:00", "CRYPTOBOT"),
        ])

        # Act
        k = queries.kpi(con, DAY, NEXT_DAY, "bot", "gram")

        # Assert
        self.assertEqual((k["attempts"], k["attempts_paid"]), (3, 1))

    def test_row_without_a_date_does_not_break_the_totals(self):
        con = self.load(
            gram_rows=[gram(1, 10, None, "TRIBUTE"),
                       gram(2, 10, "2026-06-01 12:00:00", "TRIBUTE", "COMPLETED", profit=10)],
            steam_rows=[steam(1, 10, None, status="WaitingPayment"), steam(2, 10, "2026-06-01 13:00:00")])

        k = queries.kpi(con, DAY, NEXT_DAY)

        self.assertEqual((k["orders"], k["attempts"]), (2, 2))

    def test_gram_usdt_row_uses_fallback_rate_when_rate_is_unknown(self):
        self.store.usdt_rub = 0
        con = self.load(gram_rows=[gram(1, 10, "2026-06-01 12:00:00", "CRYPTOBOT", "COMPLETED", rub=82, usdt=1.0)])
        self.assertEqual(queries.kpi(con, DAY, NEXT_DAY)["rub"], 90)

    def test_steam_bot_profit_estimate_channels_and_statuses(self):
        con = self.load(steam_rows=[
            steam(1, 10, "2026-06-01 10:00:00"),                                              # PlayWallet: 1100 − 1000×1,02
            steam(2, 10, "2026-06-01 10:10:00", wata=1040, fazer=True),                       # FazerCards: 1100 − 1040
            steam(3, 20, "2026-06-01 11:00:00", "playstation", amount=800, net=700, wata=700, source="widget",
                  region="TR", name="TRY 250 PlayStation"),                                   # «Кошелёк» — канал бота
            steam(4, 20, "2026-06-01 11:30:00", "appstore", amount=500, net=0, wata=500, source="manual"),
            steam(5, 30, "2026-06-01 12:00:00", "xbox", "WaitingPayment", via=None),
            steam(6, 30, "2026-06-01 12:01:00", "roblox", "Pending", via=None),
            steam(7, 30, "2026-06-01 12:02:00", "netflix", "Expired", via=None),
            steam(8, 30, "2026-06-01 12:03:00", "gplay", "Fail", amount=300, wata=250),
            steam(9, 77, "2026-06-01 12:04:00", admin=True),                                  # проверка админа
            steam(10, 40, "2026-06-01 13:00:00", "appstore", "Success", amount=350, net=300, wata=None,
                  source="miniapp", region="US", name="USD 5 App Store"),                     # себестоимости нет — номинал
            steam(11, 50, "2026-06-01 13:10:00", "steam", "Paid"),                            # на проверке антифрода — не считаем
            steam(12, 50, "2026-06-01 13:20:00", "steam", "Processing"),                      # закупка у поставщика — не считаем
        ])

        k = queries.kpi(con, DAY, NEXT_DAY, "bot", "steam")
        rows = {r["id"]: r for r in queries.payments(con, DAY, NEXT_DAY, "bot", "steam")["rows"]}
        channels = {r["key"]: r["orders"] for r in
                    queries.breakdown(con, "channel", DAY, NEXT_DAY, NEXT_DAY, "bot", "steam")["rows"]}

        self.assertEqual((k["orders"], k["rub"], k["profit"], k["buyers"]), (5, 3850, 290, 3))
        self.assertEqual((k["bad_orders"], k["bad_rub"]), (1, 300))
        self.assertEqual((k["attempts"], k["attempts_paid"]), (11, 6))            # Paid и Processing — ещё не оплата
        self.assertEqual([rows[i]["profit"] for i in ("T-1", "T-2", "T-3", "T-4", "T-10")], [80, 60, 100, 0, 50])
        self.assertEqual((rows["T-1"]["title"], rows["T-3"]["title"], rows["T-4"]["title"]),
                         ("Steam на 1000 ₽", "TRY 250 PlayStation (TR)", "Ручной счёт"))
        self.assertEqual(rows["T-1"]["method"], "ANTILOPAY")
        self.assertEqual(channels, {"bot": 3, "manual": 1, "miniapp": 1})
        self.assertNotIn("T-9", rows)
        self.assertNotIn("T-11", rows)                                                        # выдачи ещё нет
        self.assertNotIn("T-12", rows)

    def test_same_ids_in_different_bots_stay_separate_orders(self):
        con = self.load(
            invoices=[stars_invoice(1, 10, "2026-06-01 10:00:00"), stars_invoice(2, 20, "2026-06-01 10:30:00", status="CREATED")],
            games=[stars_game(1, 10, "2026-06-01 11:00:00")],
            gram_rows=[gram(1, 10, "2026-06-01 12:00:00", "TRIBUTE", "COMPLETED", profit=120)],
            steam_rows=[steam(1, 10, "2026-06-01 13:00:00")])

        ids = [r["id"] for r in queries.payments(con, DAY, NEXT_DAY)["rows"]]
        bots = {r["key"]: (r["orders"], r["rub"], r["attempts"]) for r in
                queries.breakdown(con, "bot", DAY, NEXT_DAY, NEXT_DAY)["rows"]}
        total = queries.kpi(con, DAY, NEXT_DAY)

        self.assertEqual(sorted(ids), ["1", "G-1", "S-1", "T-1"])
        self.assertEqual(bots, {"stars": (2, 1200, 3), "gram": (1, 460, 1), "steam": (1, 1100, 1)})
        self.assertEqual((total["orders"], total["rub"], total["attempts"], total["attempts_paid"]), (4, 2760, 5, 4))

    def test_one_person_buying_in_three_bots_is_one_buyer(self):
        con = self.load(
            invoices=[stars_invoice(1, 10, "2026-06-01 10:00:00")],
            gram_rows=[gram(1, 10, "2026-06-01 12:00:00", "TRIBUTE", "COMPLETED", profit=120),
                       gram(2, 10, "2026-06-01 12:00:00", "CRYPTOBOT")],
            steam_rows=[steam(1, 10, "2026-06-01 13:00:00"), steam(2, 10, "2026-06-01 13:30:00", status="WaitingPayment")])

        card = queries.user(con, 10)

        self.assertEqual(queries.kpi(con, DAY, NEXT_DAY)["buyers"], 1)
        self.assertEqual((card["orders"], card["rub"]), (3, 100 + 460 + 1100))
        self.assertEqual([order["bot"] for order in card["list"]], ["steam", "gram", "stars"])
        self.assertEqual((card["attempts"], card["attempts_paid"]), (4, 3))

    def test_new_users_are_counted_in_every_bot(self):
        self.store.upsert_users(USER_COLS, [[1, 10, None, "ru", "2026-06-01 09:00:00", False],
                                            [2, 30, "promo_x", "ru", "2026-06-01 10:00:00", False]], bot="gram")
        self.store.upsert_users(USER_COLS, [[1, 40, "gta6", "ru", "2026-06-01 11:00:00", False],
                                            [2, 41, "gta6", "ru", "2026-06-02 11:00:00", False]], bot="steam")
        con = self.load()

        def new_users(*scope):
            return queries.kpi(con, DAY, NEXT_DAY, *scope)["new_users"]
        grain, by_day = queries.series(con, DAY, "2026-06-03 00:00:00", "day", "2026-06-03 00:00:00")
        _, by_hour = queries.series(con, DAY, NEXT_DAY, "hour", NEXT_DAY)

        self.assertEqual((new_users(), new_users("bot", "gram"), new_users("bot", "steam"), new_users("bot", "stars")),
                         (3, 2, 1, 0))
        self.assertEqual(new_users("label", "gta6"), 1)
        self.assertEqual([row["new_users"] for row in by_day], [3, 1])
        self.assertEqual(sum(row["new_users"] for row in by_hour), 3)
        self.assertEqual(queries.live(con, "2026-06-01 12:00:00")["total"]["users"], 2 + 2 + 2)

    def test_day_replay_lists_payments_of_all_bots_in_order(self):
        con = self.load(
            invoices=[stars_invoice(1, 10, "2026-06-01 00:00:05", rub=100),
                      stars_invoice(2, 20, "2026-06-01 09:00:00", status="CREATED"),
                      stars_invoice(3, 20, "2026-05-31 23:59:59", rub=900)],
            gram_rows=[gram(1, 10, "2026-06-01 10:00:00", "TRIBUTE", "COMPLETED", rub=460),
                       gram(2, 10, "2026-06-01 10:00:00", "CRYPTOBOT"),
                       gram(3, 10, "2026-06-01 11:00:00", "TRIBUTE", "REFUNDED")],
            steam_rows=[steam(1, 10, "2026-06-01 13:30:00", amount=1100)])

        day = queries.replay(con, "2026-06-01 14:00:00")

        self.assertEqual((day["day"], day["today"], day["until"]), ("2026-06-01", True, 14 * 3600))
        self.assertEqual(day["orders"], [[5, 100], [10 * 3600, 460], [13 * 3600 + 1800, 1100]])
        self.assertEqual(sum(rub for _, rub in day["orders"]), queries.live(con, "2026-06-01 14:00:00")["today"]["rub"])

    def test_day_replay_shows_yesterday_until_the_first_payment_of_today(self):
        con = self.load(invoices=[stars_invoice(1, 10, "2026-06-01 21:00:00", rub=700)])

        day = queries.replay(con, "2026-06-02 00:20:00")
        nothing = queries.replay(con, "2026-06-05 12:00:00")

        self.assertEqual((day["day"], day["today"], day["until"], day["orders"]),
                         ("2026-06-01", False, 24 * 3600, [[21 * 3600, 700]]))
        self.assertEqual((nothing["day"], nothing["orders"]), ("2026-06-04", []))

    def test_missed_payments_are_those_noticed_since_the_mark(self):
        # Arrange
        con = self.load(
            invoices=[stars_invoice(1, 10, "2026-05-31 22:00:00", rub=900),
                      stars_invoice(2, 10, "2026-06-01 09:00:00", rub=100),
                      stars_invoice(3, 20, "2026-06-01 09:00:00", rub=150),
                      stars_invoice(4, 20, "2026-06-01 09:30:00", status="CREATED")],
            gram_rows=[gram(1, 10, "2026-06-01 10:00:00", "TRIBUTE", "COMPLETED", rub=460),
                       gram(2, 10, "2026-06-01 10:00:00", "CRYPTOBOT")],
            steam_rows=[steam(1, 10, "2026-06-01 13:30:00", status="Refunded"),
                        steam(2, 10, "2026-06-01 13:40:00", amount=1100)])
        now = "2026-06-01 14:00:00"

        # Act
        since_morning = queries.missed(con, now, "2026-06-01 09:00:00")
        since_evening = queries.missed(con, now, "2026-05-31 21:00:00")
        nothing = queries.missed(con, now, "2026-06-01 13:40:01")

        # Assert: секунда отметки входит в ответ — уже показанное в эту секунду страница отбрасывает сама
        self.assertEqual(since_morning["orders"], [["2", 100, 1], ["3", 150, 1], ["G-1", 460, 1], ["T-2", 1100, 1]])
        self.assertEqual(since_evening["orders"][0], ["1", 900, 0])     # вчерашняя оплата: в выручку сегодня не входит
        self.assertEqual(len(since_evening["orders"]), 5)
        self.assertEqual(nothing["orders"], [])

    def test_missed_payments_look_back_a_month_at_most(self):
        con = self.load(invoices=[stars_invoice(1, 10, "2026-04-01 10:00:00"),
                                  stars_invoice(2, 10, "2026-05-20 10:00:00", rub=300)])

        out = queries.missed(con, "2026-06-01 14:00:00", "2020-01-01 00:00:00")

        self.assertEqual((out["since"], out["orders"]), ("2026-05-01 14:00:00", [["2", 300, 0]]))

    def test_dates_follow_the_main_bot_clock(self):
        # Arrange: часы бота звёзд — UTC+3, а база Gram-бота живёт по UTC
        self.store.time_offset = 3 * 3600
        self.store.set_bot_time("gram", time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()))

        # Act
        con = self.load(gram_rows=[gram(1, 10, "2026-06-01 09:00:00", "TRIBUTE", "COMPLETED")])

        # Assert
        self.assertEqual(queries.payments(con, DAY, NEXT_DAY)["rows"][0]["ts"], "2026-06-01 12:00:00")
        self.assertEqual(Store(self.store.db_path).shifts["gram"], 3 * 3600)      # сдвиг переживает перезапуск


OLD_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE orders(
  kind INTEGER, id INTEGER, user_id INTEGER, ts TEXT, seen TEXT, product TEXT,
  channel TEXT, method TEXT, label TEXT, rub REAL, profit REAL, qty INTEGER,
  title TEXT, state INTEGER, self INTEGER,
  PRIMARY KEY(kind, id)) WITHOUT ROWID;
CREATE TABLE attempts(
  day TEXT, product TEXT, channel TEXT, n INTEGER, paid INTEGER,
  PRIMARY KEY(day, product, channel)) WITHOUT ROWID;
CREATE TABLE user_days(day TEXT PRIMARY KEY, n INTEGER) WITHOUT ROWID;
"""


class UpgradeTest(unittest.TestCase):
    def test_database_made_before_other_bots_is_upgraded_in_place(self):
        # Arrange: база прежнего вида — без разреза по ботам
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "old.db")
            old = sqlite3.connect(path)
            old.executescript(OLD_SCHEMA)
            old.execute("INSERT INTO meta VALUES('ready','1')")
            old.execute("INSERT INTO orders VALUES(0,1,10,'2026-06-01 10:00:00','2026-06-01 10:00:00','stars','bot',"
                        "'ANTILOPAY','organic',100,10,50,NULL,1,1)")
            old.execute("INSERT INTO attempts VALUES('2026-06-01','stars','bot',4,1)")
            old.execute("INSERT INTO user_days VALUES('2026-06-01',7)")
            old.commit()
            old.close()

            # Act
            store = Store(path)
            con = store.reader()
            k = queries.kpi(con, DAY, NEXT_DAY, "bot", "stars")
            _, days = queries.series(con, DAY, NEXT_DAY, "day", NEXT_DAY)
            again = Store(path)                                   # повторное открытие ничего не ломает

            # Assert
            self.assertTrue(store.ready)
            self.assertEqual((k["orders"], k["rub"], k["attempts"], k["attempts_paid"]), (1, 100, 4, 1))
            self.assertEqual(days[0]["new_users"], 7)
            self.assertEqual(queries.kpi(again.reader(), DAY, NEXT_DAY)["orders"], 1)
            for db in (con, store.db, again.db):
                db.close()


if __name__ == "__main__":
    unittest.main()
