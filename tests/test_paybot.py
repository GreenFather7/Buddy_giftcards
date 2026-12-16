"""Buddy Pay: что отдаём странице из сводки и как считаем звёзды по дням.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import paybot  # noqa: E402
from dashboard.client import AuthError  # noqa: E402

COLS = ["id", "user_id", "payer_id", "is_gift", "is_admin", "date", "amount", "pro_days", "refunded", "refunded_at"]


def star(i, day, amount=100, admin=False, refunded=False):
    return [i, 1000 + i, 1000 + i, False, admin, day + " 00:00:00", amount, 31, refunded, None]


class FakeClient:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def get(self, path, **params):
        self.calls.append((path, params))
        if self.fail:
            raise self.fail
        if path == "/stats":
            return {"days": 30, "server_time": "2026-12-16 12:35:04", "admins_excluded": [1, 2],
                    "people_with_active_bot_pro_now": 462, "by_day": [{"day": "2026-12-16", "bots_created": 47}]}
        if params.get("after") is None:
            return {"columns": COLS, "rows": [star(1, "2026-12-16"), star(2, "2026-12-16", 500)], "next_after": 2}
        return {"columns": COLS, "rows": [star(3, "2026-12-15", admin=True), star(4, "2026-12-15", refunded=True),
                                          star(5, "2026-12-15", 900)], "next_after": None}


class PayBotTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")

    def tearDown(self):
        self.dir.cleanup()

    def test_sanitize_drops_admin_ids_and_limits_sizes(self):
        out = paybot.sanitize({"admins_excluded": [1], "label": "x\u0000y" * 100, "list": list(range(100)),
                               "nan": float("nan"), "deep": {"a": {"b": {"c": {"d": {"e": {"f": 1}}}}}}})
        self.assertNotIn("admins_excluded", out)
        self.assertEqual(len(out["label"]), 80)
        self.assertEqual(len(out["list"]), 60)
        self.assertIsNone(out["nan"])
        self.assertIsNone(out["deep"]["a"]["b"]["c"]["d"]["e"])

    def test_stars_by_day_without_admins_and_refunds_across_pages(self):
        bot = paybot.PayBot(self.path, FakeClient())
        bot.refresh()
        st = bot.state()
        self.assertEqual(st["stars_by_day"], {"2026-12-16": {"payments": 2, "stars": 600},
                                              "2026-12-15": {"payments": 1, "stars": 900}})
        self.assertNotIn("admins_excluded", st["stats"])
        self.assertEqual(st["stats"]["people_with_active_bot_pro_now"], 462)
        self.assertEqual(bot.client.calls[1][1]["from"], "2026-11-16")
        again = paybot.PayBot(self.path, FakeClient())            # сводка переживает перезапуск
        self.assertEqual(again.state()["stars_by_day"], st["stars_by_day"])
        bot.db.close()
        again.db.close()

    def test_bad_key_is_not_retried_soon(self):
        bot = paybot.PayBot(self.path, FakeClient(fail=AuthError(401, "нет")))
        waits = []
        bot.stop_event.wait = lambda seconds: (waits.append(seconds), bot.stop_event.set())
        bot._run()
        self.assertEqual(waits, [paybot.RETRY_AUTH])
        self.assertEqual(len(bot.client.calls), 1)
        self.assertEqual(bot.state()["state"], "error")
        bot.db.close()


if __name__ == "__main__":
    unittest.main()
