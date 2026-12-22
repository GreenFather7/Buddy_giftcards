"""Проверка правил расчёта на маленьком наборе строк.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import queries  # noqa: E402
from dashboard.store import Store, source_label  # noqa: E402

INV_COLS = ["id", "user_id", "amount_in_stars", "amount_in_rubles", "amount_in_usdt", "amount_in_ton",
            "status", "date", "provider", "profit_rub", "profit_usdt", "profit_ton", "source",
            "product_type", "premium_months", "topup_amount_ton", "gift_id", "recipient_hash",
            "self_purchase"]
USER_COLS = ["id", "user_id", "start_params", "language", "registration_date", "is_admin"]
GAME_COLS = ["id", "user_id", "product_type", "region", "voucher_name", "net_amount", "amount", "status",
             "created_at", "wata_price", "paid_via", "source", "paid_at"]


def inv(i, user, status, date, provider="ANTILOPAY", rub=100, usdt=None, ton=None, profit=10,
        profit_usdt=None, profit_ton=None, stars=50, product="stars", recipient="aa", source="bot"):
    return [i, user, stars, rub, usdt, ton, status, date, provider, profit, profit_usdt, profit_ton,
            source, product, None, None, None, recipient, True]


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.store.usdt_rub, self.store.ton_usd = 80.0, 2.0
        self.store.upsert_users(USER_COLS, [
            [1, 10, None, "ru", "2026-05-01 10:00:00", False],
            [2, 20, "777", "ru", "2026-05-02 10:00:00", False],
            [3, 99, "promo_x", "ru", "2026-05-02 11:00:00", True],   # админ
        ])

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def load(self, invoices, games=()):
        self.store.upsert_invoices(INV_COLS, invoices, fresh=True)
        if games:
            self.store.upsert_games(GAME_COLS, list(games))
        self.store.rebuild_all()
        return self.store.reader()

    def test_source_label(self):
        self.assertEqual(source_label(None), "organic")
        self.assertEqual(source_label("default"), "organic")
        self.assertEqual(source_label("123456"), "referral")
        self.assertEqual(source_label("mailing28"), "mailing28")

    def test_money_counts_only_completed_orders_and_skips_service_rows(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-01 10:00:00", rub=100, profit=10),
            inv(2, 10, "WAITING FOR PAYMENT", "2026-06-01 10:00:00", provider="CRYPTOBOT"),
            inv(3, 20, "COMPLETED", "2026-06-01 12:00:00", rub=300, profit=30),
            inv(8, 30, "PAYMENT COMPLETED", "2026-06-01 12:10:00", rub=700, profit=70),   # деньги пришли, не выдан
            inv(9, 30, "PROCESSING", "2026-06-01 12:20:00", rub=700, profit=70),          # выдача идёт
            inv(10, 30, "TRANSACTION_COMPLETED", "2026-06-01 12:30:00", rub=700, profit=70),   # перевод отправлен
            inv(4, 99, "COMPLETED", "2026-06-01 13:00:00", rub=5000, profit=500),     # админ
            inv(5, 20, "COMPLETED", "2026-06-01 14:00:00", provider="PROMO", rub=0, profit=-70),
            inv(6, 20, "REFUNDED", "2026-06-01 15:00:00", rub=200, profit=20),
            inv(7, 20, "done", "2026-06-01 16:00:00", rub=900, profit=None),            # старый статус
        ])
        k = queries.kpi(con, "2026-06-01 00:00:00", "2026-06-02 00:00:00")
        self.assertEqual((k["orders"], k["rub"], k["profit"], k["buyers"]), (2, 400, 40, 2))
        self.assertEqual((k["bad_orders"], k["bad_rub"]), (1, 200))

    def test_old_base_is_recounted_once_when_paid_rule_changes(self):
        from dashboard import store as store_mod
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-01 10:00:00", rub=100, profit=10),
            inv(2, 20, "PAYMENT COMPLETED", "2026-06-01 11:00:00", rub=500, profit=50),
        ])
        # база, собранная по старому правилу: «деньги пришли» считались оплатой
        db = self.store.db
        db.execute("UPDATE invoices SET paid=1 WHERE id=2")
        db.execute("INSERT INTO orders(kind,id,bot,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self) "
                   "VALUES(0,2,'stars',20,'2026-06-01 11:00:00','2026-06-01 11:00:00','stars','bot','ANTILOPAY','organic',500,50,50,NULL,1,1)")
        db.execute("UPDATE meta SET value='старое' WHERE key='paid_rule'")
        db.commit()
        seen_before = db.execute("SELECT seen FROM orders WHERE kind=0 AND id=1").fetchone()[0]
        self.store.ready = True
        self.assertTrue(self.store.apply_paid_rule())
        k = queries.kpi(con, "2026-06-01 00:00:00", "2026-06-02 00:00:00")
        self.assertEqual((k["orders"], k["rub"]), (1, 100))                    # не выданный заказ больше не в выручке
        self.assertEqual(db.execute("SELECT seen FROM orders WHERE kind=0 AND id=1").fetchone()[0], seen_before)
        self.assertEqual(self.store.get_meta("paid_rule"), store_mod.PAID_RULE)
        self.assertFalse(self.store.apply_paid_rule())                         # второй раз — ничего не делает

    def test_currency_fallback_and_unreliable_profit(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-01 10:00:00", provider="CRYPTOBOT", rub=0, usdt=2.0,
                profit=None, profit_usdt=0.5),
            inv(2, 10, "COMPLETED", "2026-06-01 11:00:00", provider="TON", rub=0, ton=1.5,
                profit=None, profit_ton=0.25),
            inv(3, 20, "COMPLETED", "2026-06-01 12:00:00", rub=137, profit=-126482.88),
        ])
        k = queries.kpi(con, "2026-06-01", "2026-06-02")
        # 2 USDT × 80 = 160; 1.5 TON × 2 × 80 = 240; третья строка — выручка 137, прибыль недостоверна.
        self.assertEqual(k["rub"], 160 + 240 + 137)
        self.assertEqual(k["profit"], 40 + 40)
        self.assertEqual((k["noprofit_orders"], k["noprofit_rub"]), (1, 137))

    def test_one_screen_is_one_attempt(self):
        con = self.load([
            # один экран оплаты в боте: три строки, оплачена одна
            inv(1, 10, "WAITING FOR PAYMENT", "2026-06-01 10:00:00", provider="ANTILOPAY"),
            inv(2, 10, "COMPLETED", "2026-06-01 10:00:00", provider="TRIBUTE", rub=111),
            inv(3, 10, "WAITING FOR PAYMENT", "2026-06-01 10:00:00", provider="CRYPTOBOT"),
            # другой человек посмотрел и не оплатил
            inv(4, 20, "WAITING FOR PAYMENT", "2026-06-01 11:00:00"),
            inv(5, 20, "WAITING FOR PAYMENT", "2026-06-01 11:00:00", provider="CRYPTOBOT"),
        ])
        k = queries.kpi(con, "2026-06-01", "2026-06-02")
        self.assertEqual((k["attempts"], k["attempts_paid"], k["conv"]), (2, 1, 0.5))

    def test_games_profit_estimate(self):
        con = self.load([], games=[
            [1000001, 10, "steam", None, None, 250.0, 268.0, "Success", "2026-06-01 10:00:00", 250.0,
             "antilopay", "bot", "2026-06-01 10:00:30"],
            [1000002, 20, "roblox", "RU", "ROBUX 100 Roblox", 87.99, 97.0, "Success",
             "2026-06-01 11:00:00", 87.99, "antilopay", "gta", "2026-06-01 11:00:40"],
            [1000003, 20, "roblox", "RU", "ROBUX 100 Roblox", 87.99, 97.0, "WaitingPayment",
             "2026-06-01 12:00:00", None, None, "bot", None],
        ])
        k = queries.kpi(con, "2026-06-01", "2026-06-02")
        self.assertEqual((k["orders"], k["rub"]), (2, 365))
        # Steam: 268 − 250 × 1.02 = 13; карта: 97 − 87.99 = 9.01
        self.assertEqual(k["profit"], 22)
        self.assertEqual((k["attempts"], k["attempts_paid"]), (3, 2))

    def test_gift_catalog_keeps_gifts_that_left_it(self):
        # Arrange: подарок 1 продавался, потом его убрали из каталога бота
        self.store.apply_settings({"gifts": {"catalog": [{"id": 1, "emoji": "🎄"}, {"id": 9, "emoji": "💝"}]}})

        # Act
        self.store.apply_settings({"gifts": {"catalog": [{"id": 9, "emoji": "💖"}, {"id": 10, "emoji": "🧸"}]}})

        # Assert: старые заказы по-прежнему знают свой подарок, новые данные каталога главнее
        self.assertEqual(self.store.gifts, {"1": "🎄", "9": "💖", "10": "🧸"})
        reopened = Store(self.store.db_path)
        self.assertEqual(reopened.gifts, self.store.gifts)
        reopened.db.close()

    def test_series_buckets_and_previous_period(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-01 10:00:00", rub=100),
            inv(2, 10, "COMPLETED", "2026-06-03 10:00:00", rub=300, recipient="bb"),
            inv(3, 20, "COMPLETED", "2026-05-30 10:00:00", rub=50),
        ])
        ov = queries.overview(con, "2026-06-01 00:00:00", "2026-06-04 00:00:00", "auto",
                              "2026-06-03 12:00:00")
        self.assertEqual(ov["grain"], "day")
        self.assertEqual([b["rub"] for b in ov["series"]], [100, 0, 300])
        self.assertEqual([b["partial"] for b in ov["series"]], [False, False, True])
        self.assertEqual(ov["kpi"]["rub"], 400)
        # прошлый период: 29 мая 00:00 – 31 мая 12:00
        self.assertEqual(ov["prev"]["rub"], 50)

    def test_days_are_compared_with_the_same_weekday_a_week_ago(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-05-26 09:00:00", rub=70),                      # вторник, раньше истории ничего нет
            inv(2, 10, "COMPLETED", "2026-05-27 10:00:00", rub=40, recipient="bb"),      # среда, к этому часу
            inv(3, 20, "COMPLETED", "2026-05-27 20:00:00", rub=500, recipient="cc"),     # среда, позже этого часа
            inv(4, 20, "COMPLETED", "2026-06-02 10:00:00", rub=100, recipient="dd"),
            inv(5, 20, "COMPLETED", "2026-06-03 10:00:00", rub=300, recipient="ee"),
        ])
        args = ("2026-06-01 00:00:00", "2026-06-04 00:00:00")
        ov = queries.overview(con, *args, "day", "2026-06-03 12:00:00")
        self.assertEqual([b["rub"] for b in ov["series"]], [0, 100, 300])
        # понедельник — до начала истории; вторник — целиком; среда ещё идёт — прошлая только к этому же часу
        self.assertEqual([w and w["rub"] for w in ov["week"]], [None, 70, 40])
        self.assertEqual([w and w["day"] for w in ov["week"]], [None, "2026-05-26", "2026-05-27"])
        self.assertIsNone(ov["week"][2]["conv"])                 # за неполный день сравниваем только деньги и оплаты
        self.assertIsNone(queries.overview(con, *args, "hour", "2026-06-03 12:00:00")["week"])

    def test_incremental_update_moves_order_to_paid(self):
        self.load([inv(1, 10, "WAITING FOR PAYMENT", "2026-06-01 10:00:00")])
        ids, users, days = self.store.upsert_invoices(
            INV_COLS, [inv(1, 10, "COMPLETED", "2026-06-01 10:00:00", rub=100, profit=10)])
        self.assertEqual(ids, [1])
        self.store.derive(ids, [], users, days)
        self.store.db.commit()
        con = self.store.reader()
        k = queries.kpi(con, "2026-06-01", "2026-06-02")
        self.assertEqual((k["orders"], k["rub"], k["attempts_paid"]), (1, 100, 1))
        user = queries.user(con, 10)
        self.assertEqual((user["orders"], user["rub"], user["profit"]), (1, 100, 10))
        # повторная загрузка той же строки ничего не меняет
        self.assertEqual(self.store.upsert_invoices(
            INV_COLS, [inv(1, 10, "COMPLETED", "2026-06-01 10:00:00", rub=100, profit=10)])[0], [])

    def test_live_has_hourly_pace_and_today_figures(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-02 00:30:00", rub=100, profit=10),
            inv(2, 20, "COMPLETED", "2026-06-02 09:15:00", rub=300, profit=30, recipient="bb"),
            inv(3, 20, "WAITING FOR PAYMENT", "2026-06-02 09:40:00", recipient="cc"),
            inv(4, 10, "COMPLETED", "2026-06-01 09:59:59", rub=50, profit=5),
            inv(5, 10, "COMPLETED", "2026-06-01 23:10:00", rub=70, profit=7, recipient="dd"),
            inv(6, 20, "REFUNDED", "2026-06-02 08:00:00", rub=900, recipient="ee"),
        ])
        live = queries.live(con, "2026-06-02 10:00:00")
        pace = live["pace"]
        # выручка по часам: сегодня и вчера, всегда 24 значения
        self.assertEqual((len(pace["today"]), len(pace["yesterday"])), (24, 24))
        self.assertEqual((pace["today"][0], pace["today"][9], sum(pace["today"])), (100, 300, 400))
        self.assertEqual((pace["yesterday"][9], pace["yesterday"][23], sum(pace["yesterday"])), (50, 70, 120))
        self.assertEqual(live["today"]["rub"], 400)                       # возврат в выручку не входит
        self.assertEqual(live["yesterday_same_time"]["rub"], 50)
        # цифры дня для плиток живого экрана — те же правила, что и в разделе «График»
        day = live["day"]
        self.assertEqual((day["orders"], day["avg"], day["profit"], day["buyers"]), (2, 200, 40, 2))
        self.assertEqual((day["attempts"], day["attempts_paid"], day["conv_attempts"]), (4, 3, 0.75))
        self.assertEqual((day["people_paid"], day["conv"]), (day["people"], 1.0))     # по людям: каждый смотревший купил
        self.assertEqual(day["new_users"], 0)

    def test_live_compares_today_with_the_same_weekday_a_week_ago(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-02 09:15:00", rub=300),
            inv(2, 10, "COMPLETED", "2026-05-26 09:59:59", rub=80, recipient="bb"),      # прошлый вторник к этому часу
            inv(3, 20, "COMPLETED", "2026-05-26 21:00:00", rub=120, recipient="cc"),     # прошлый вторник, позже
        ])
        live = queries.live(con, "2026-06-02 10:00:00")
        self.assertEqual((live["week_same_time"]["rub"], live["week"]["rub"]), (80, 200))
        self.assertEqual((live["pace"]["week"][9], live["pace"]["week"][21]), (80, 120))

    def test_live_without_a_week_of_history_has_nothing_to_compare(self):
        con = self.load([inv(1, 10, "COMPLETED", "2026-06-01 09:15:00", rub=300)])
        live = queries.live(con, "2026-06-02 10:00:00")
        self.assertEqual((live["week_same_time"], live["week"], live["pace"]["week"]), (None, None, None))


if __name__ == "__main__":
    unittest.main()
