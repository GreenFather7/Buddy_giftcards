"""Конверсия по людям: из тех, кто смотрел цену (открывал экран оплаты), сколько купили.

Человек, сравнивающий суммы, открывает несколько экранов, а покупатель он один. За период человек
считается один раз: смотрел в понедельник, купил в среду — за неделю он «купил».
Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dashboard import queries  # noqa: E402
from dashboard.store import Store  # noqa: E402
from test_bots import INV_COLS, STEAM_COLS, steam  # noqa: E402

D1, D2, D3 = "2026-06-01 00:00:00", "2026-06-02 00:00:00", "2026-06-03 00:00:00"


def screen(i, user, date, stars, paid=False):
    """Счёт в боте звёзд на stars звёзд: каждая другая сумма — отдельный экран оплаты."""
    return [i, user, stars, stars * 1.6, None, None, "COMPLETED" if paid else "CREATED", date, "ANTILOPAY",
            stars * 0.2 if paid else None, None, None, "bot", "stars", None, None, None, "aa", True]


class PeopleTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.store.usdt_rub, self.store.ton_usd = 80.0, 2.0
        self.store.upsert_invoices(INV_COLS, [
            # 10 сравнил три суммы и купил одну
            screen(1, 10, "2026-06-01 10:00:00", 50), screen(2, 10, "2026-06-01 10:01:00", 100),
            screen(3, 10, "2026-06-01 10:02:00", 500, paid=True),
            # 20 посмотрел одну цену и ушёл, а купил на следующий день
            screen(4, 20, "2026-06-01 11:00:00", 50), screen(5, 20, "2026-06-02 09:00:00", 50, paid=True),
            # 30 перебрал две суммы и ушёл
            screen(6, 30, "2026-06-01 12:00:00", 50), screen(7, 30, "2026-06-01 12:01:00", 100),
        ], fresh=True)
        self.store.upsert_steam(STEAM_COLS, [steam(1, 40, "2026-06-01 13:00:00")])
        self.store.rebuild_all()
        self.con = self.store.reader()

    def tearDown(self):
        self.con.close()
        self.store.db.close()
        self.dir.cleanup()

    def test_people_who_compared_prices_count_once(self):
        k = queries.kpi(self.con, D1, D2)

        self.assertEqual((k["attempts"], k["attempts_paid"]), (7, 2))
        self.assertEqual((k["people"], k["people_paid"]), (4, 2))
        self.assertEqual(k["conv"], 0.5)                         # по людям: 10 и 40 из четырёх
        self.assertEqual(k["conv_attempts"], round(2 / 7, 4))     # по попыткам — как было раньше
        self.assertEqual((k["left"], k["left_one"]), (2, 1))      # 20 смотрел одну цену, 30 — две

    def test_in_a_longer_period_a_person_who_came_back_and_bought_is_a_buyer(self):
        k = queries.kpi(self.con, D1, D3)

        self.assertEqual((k["people"], k["people_paid"], k["conv"]), (4, 3, 0.75))
        self.assertEqual((k["left"], k["left_one"]), (1, 0))

    def test_breakdown_and_days_are_counted_by_people_too(self):
        rows = {r["key"]: r for r in queries.breakdown(self.con, "product", D1, D2, D2)["rows"]}
        self.assertEqual((rows["stars"]["conv"], rows["stars"]["people"]), (round(1 / 3, 4), 3))
        self.assertEqual(rows["steam"]["conv"], 1.0)

        _, days = queries.series(self.con, D1, D3, "day", D3)
        self.assertEqual([(d["conv"], d["people"], d["left"]) for d in days], [(0.5, 4, 2), (1.0, 1, 0)])

    def test_a_new_payment_moves_the_person_to_buyers(self):
        ids, users, days = self.store.upsert_invoices(INV_COLS, [screen(6, 30, "2026-06-01 12:00:00", 50, paid=True)])
        self.store.derive(ids, [], users, days, live=False)
        self.store.db.commit()

        self.assertEqual(queries.kpi(self.con, D1, D2)["people_paid"], 3)

    def test_before_people_are_counted_conversion_stays_by_attempts(self):
        self.store.db.execute("DELETE FROM meta WHERE key='lookers_ready'")
        self.store.db.commit()

        k = queries.kpi(self.con, D1, D2)

        self.assertEqual(k["conv"], round(2 / 7, 4))
        self.assertIsNone(k["people"])


if __name__ == "__main__":
    unittest.main()
