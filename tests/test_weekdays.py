"""Проверка «обычного вторника»: сегодня против всех таких же дней недели (dashboard/weekdays.py).

Запуск: python3 -m unittest discover -s tests
"""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import live, paybot, weekdays  # noqa: E402
from dashboard.store import Store  # noqa: E402
from test_live import pay  # noqa: E402
from test_rules import INV_COLS, USER_COLS, inv  # noqa: E402

NOW = "2026-06-30 12:00:00"                       # вторник
TUESDAYS = [(dt.date(2026, 6, 30) - dt.timedelta(days=7 * i)).isoformat() for i in range(1, 11)]   # от свежих к старым


class WeekdaysTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.store.usdt_rub, self.store.ton_usd = 80.0, 2.0
        self.store.upsert_users(USER_COLS, [[1, 10, None, "ru", "2026-01-01 10:00:00", False]])

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def load(self, invoices):
        self.store.upsert_invoices(INV_COLS, invoices, fresh=True)
        self.store.rebuild_all()
        return self.store.reader()

    def tuesdays(self, count, more=()):
        """Каждый прошлый вторник: утром 100, 200, 300… (чем старше, тем больше), вечером ещё 1000."""
        rows = []
        for i, day in enumerate(TUESDAYS[:count]):
            rows.append(inv(2 * i + 1, 10, "COMPLETED", day + " 09:00:00", rub=100 * (i + 1), recipient="m%d" % i))
            rows.append(inv(2 * i + 2, 10, "COMPLETED", day + " 20:00:00", rub=1000, recipient="e%d" % i))
        return self.load(rows + list(more))

    def test_usual_is_the_middle_of_the_last_eight_same_weekdays(self):
        con = self.tuesdays(10, [inv(90, 10, "COMPLETED", "2026-06-29 09:00:00", rub=99999, recipient="x")])   # понедельник — мимо
        # к полудню: середина 100…800 — 450; девятый и десятый вторники уже не в счёт
        self.assertEqual(weekdays.usual(con, NOW), {"same": 450, "day": 1450, "weeks": 8})

    def test_one_burst_does_not_move_the_usual_day(self):
        con = self.tuesdays(8, [inv(90, 10, "COMPLETED", TUESDAYS[7] + " 10:00:00", rub=500000, recipient="x")])
        self.assertEqual(weekdays.usual(con, NOW)["same"], 450)

    def test_a_day_without_payments_counts_as_zero(self):
        con = self.load([inv(1, 10, "COMPLETED", TUESDAYS[4] + " 09:00:00", rub=100)])
        self.assertEqual(weekdays.usual(con, NOW), {"same": 0, "day": 0, "weeks": 5})

    def test_too_little_history_has_no_usual_day(self):
        self.assertEqual(weekdays.report(self.load([]), NOW)["days"], [])
        self.assertIsNone(weekdays.usual(self.tuesdays(3), NOW))
        self.assertIsNotNone(weekdays.usual(self.tuesdays(4), NOW))

    def test_projects_are_added_as_in_the_day_sum(self):
        con = self.tuesdays(4)                                       # к полудню 100, 200, 300, 400
        projects = live.Live(self.store.db_path, client=None)
        projects.save_payments("ai", [pay(str(i), day + "T08:00:00Z", day, amount="1000")        # 11:00 по Москве
                                      for i, day in enumerate(TUESDAYS[:4])])
        projects.save_payments("vpn", [pay(str(i), day + "T10:00:00Z", day, amount="10", currency="XTR")   # 13:00
                                       for i, day in enumerate(TUESDAYS[:4])])
        self.assertEqual(weekdays.usual(con, NOW, 2.0), {"same": 1250, "day": 2270, "weeks": 4})
        self.assertEqual(weekdays.usual(con, NOW)["same"], 250)      # проекты выключены — только бот звёзд
        pro = sqlite3.connect(self.store.db_path)
        pro.executescript(paybot.SCHEMA)
        paybot.save_days(pro, {day: {"payments": 1, "stars": 100} for day in TUESDAYS[:4]})
        pro.commit()
        pro.close()
        # Pro знаем только за сутки: к полудню — половина
        self.assertEqual(weekdays.usual(con, NOW, 2.0, pro=True), {"same": 1350, "day": 2470, "weeks": 4})

    def test_report_has_every_day_and_same_hour_for_todays_weekday(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-22 09:00:00", rub=100, profit=10),               # понедельник, начало истории
            inv(2, 10, "COMPLETED", "2026-06-23 11:59:59", rub=200, profit=20, recipient="b"),
            inv(3, 20, "COMPLETED", "2026-06-23 18:00:00", rub=300, profit=30, recipient="c"),
            inv(4, 10, "REFUNDED", "2026-06-23 08:00:00", rub=900, recipient="d"),
            inv(5, 10, "COMPLETED", "2026-06-30 08:00:00", rub=50, profit=5, recipient="e"),
        ])
        rep = weekdays.report(con, NOW)
        self.assertEqual((rep["today"], rep["weeks"], rep["least"]), ("2026-06-30", 8, 4))
        self.assertEqual([d["k"] for d in rep["days"]], ["2026-06-%d" % n for n in range(22, 31)])
        by = {d["k"]: d for d in rep["days"]}
        self.assertEqual({key: by["2026-06-23"][key] for key in ("rub", "profit", "orders", "buyers")},
                         {"rub": 500, "profit": 50, "orders": 2, "buyers": 2})
        self.assertEqual(by["2026-06-23"]["same"], {"rub": 200, "profit": 20, "orders": 1, "buyers": 1})
        self.assertEqual((by["2026-06-24"]["rub"], by["2026-06-24"].get("same")), (0, None))      # не вторник — «к этому часу» не нужно
        self.assertEqual(by["2026-06-30"]["same"]["rub"], 50)

    def test_report_follows_the_filter_and_starts_with_its_first_payment(self):
        con = self.load([
            inv(1, 10, "COMPLETED", "2026-06-22 09:00:00", rub=100),
            inv(2, 10, "COMPLETED", "2026-06-28 09:00:00", rub=200, recipient="b", product="premium"),
        ])
        rep = weekdays.report(con, NOW, "product", "premium")
        self.assertEqual([(d["k"], d["rub"]) for d in rep["days"]], [("2026-06-28", 200), ("2026-06-29", 0), ("2026-06-30", 0)])
        self.assertEqual(weekdays.report(con, NOW, "product", "нет такого")["days"], [])


if __name__ == "__main__":
    unittest.main()
