"""Пробный запуск (tools/demo.py): выдуманные данные собираются, новая оплата доходит до живого экрана.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import demo  # noqa: E402
from dashboard import queries  # noqa: E402


MIDDAY = "2026-06-02 15:30:00"


class DemoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = demo.open_store(os.path.join(self.tmp.name, "demo.db"))
        self.store.now = lambda: MIDDAY          # иначе сразу после полуночи «сегодня» пустое
        self.feeder = demo.Feeder()
        demo.seed(self.store, self.feeder)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def live(self):
        return queries.live(self.store.reader(), self.store.now())

    def test_seed_fills_every_part_of_the_live_screen(self):
        # Arrange / Act
        live = self.live()

        # Assert
        self.assertTrue(self.store.ready)
        self.assertGreater(live["total"]["rub"], 0)
        self.assertGreater(live["yesterday"]["rub"], 0)
        self.assertGreater(sum(live["pace"]["yesterday"]), 0)
        self.assertEqual(round(sum(live["pace"]["yesterday"])), live["yesterday"]["rub"])
        self.assertEqual(round(sum(live["pace"]["today"])), live["today"]["rub"])
        self.assertGreater(live["day"]["attempts"], live["day"]["orders"])     # есть брошенные попытки — конверсия не 100%
        self.assertEqual(len(live["feed"]), 30)

    def test_new_payment_reaches_the_feed_and_todays_revenue(self):
        # Arrange
        before = self.live()

        # Act
        new_ids = demo.add_payments(self.store, self.feeder, 2)
        after = self.live()

        # Assert
        self.assertEqual(sorted(order["id"] for order in after["feed"][:2]), sorted(new_ids))
        self.assertEqual(after["today"]["orders"], before["today"]["orders"] + 2)
        self.assertGreater(after["today"]["rub"], before["today"]["rub"])
        self.assertNotIn(after["feed"][0]["id"], {order["id"] for order in before["feed"]})

    def test_seed_has_sales_and_abandoned_attempts_in_all_three_bots(self):
        # Act
        rows = queries.breakdown(self.store.reader(), "bot", "2026-01-01 00:00:00", MIDDAY, MIDDAY)["rows"]

        # Assert
        self.assertEqual({row["key"] for row in rows if row["rub"] > 0}, {"stars", "gram", "steam"})
        for row in rows:
            self.assertGreater(row["attempts"], row["orders"], row["key"])

    def test_new_payment_of_another_bot_reaches_the_feed(self):
        for bot, prefix in (("gram", "G-"), ("steam", "T-")):
            # Act
            new_ids = demo.add_payments(self.store, self.feeder, 1, bot=bot)
            newest = self.live()["feed"][0]

            # Assert
            self.assertEqual(([newest["id"]], newest["bot"]), (new_ids, bot))
            self.assertTrue(newest["id"].startswith(prefix))


if __name__ == "__main__":
    unittest.main()
