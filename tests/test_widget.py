"""Виджет для айфона: одноразовый код → ключ телефона, по ключу — только суммы (dashboard/widget.py).

Запуск: python3 -m unittest discover -s tests
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dashboard import widget as W  # noqa: E402
from test_web import WebTest  # noqa: E402


class DevicesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "w.db")
        self.book = W.Widgets(self.path, lambda text: "отпечаток:" + text[::-1])

    def tearDown(self):
        self.book.close()
        self.dir.cleanup()

    def test_code_gives_one_key_and_neither_is_stored_as_is(self):
        code = self.book.new_code(now=1000)
        key = self.book.exchange(code, now=1100)
        self.assertTrue(self.book.check(key, now=1200))
        self.assertIsNone(self.book.exchange(code, now=1201))            # код одноразовый
        self.assertFalse(self.book.check(code, now=1202))
        self.assertFalse(self.book.check(key + "x", now=1203))
        saved = repr(sqlite3.connect(self.path).execute("SELECT * FROM widgets").fetchall())
        self.assertNotIn(code, saved)
        self.assertNotIn(key, saved)

    def test_reopening_the_window_keeps_recent_codes_and_old_ones_expire(self):
        codes = [self.book.new_code(now=1000 + n) for n in range(W.CODES_KEPT + 1)]
        self.assertIsNone(self.book.exchange(codes[0], now=1100))         # живут только последние несколько
        self.assertIsNotNone(self.book.exchange(codes[1], now=1100))      # окно открыли ещё раз — скопированное работает
        self.assertIsNone(self.book.exchange(codes[-1], now=1100 + W.CODE_LIFE))
        self.book.remove(self.book.listing()[0]["id"])
        self.assertEqual(self.book.listing(), [])                         # неоткрытый код — не телефон

    def test_removed_phone_loses_access_and_others_keep_it(self):
        keys = [self.book.exchange(self.book.new_code(now=n), now=n) for n in (1000, 2000)]
        phones = self.book.listing()
        self.assertEqual([p["created"] for p in phones], [1000, 2000])
        self.assertTrue(self.book.remove(phones[0]["id"]))
        self.assertFalse(self.book.remove(phones[0]["id"]))
        self.assertEqual([self.book.check(k, now=3000) for k in keys], [False, True])
        self.assertEqual(self.book.listing()[0]["seen"], 3000)
        again = W.Widgets(self.path, lambda text: "другой пароль:" + text)     # сменили пароль — ключи не подходят
        self.assertFalse(again.check(keys[1]))
        again.close()

    def test_bad_values_and_too_many_phones(self):
        for bad in (None, "", 5, "wcode-", "x" * 500, "ключ"):
            self.assertIsNone(self.book.exchange(bad))
            self.assertFalse(self.book.check(bad))
        for n in range(W.MAX_PHONES):
            self.book.exchange(self.book.new_code(now=n), now=n)
        with self.assertRaises(ValueError):
            self.book.new_code()


LIVE = {
    "now": "2026-12-22 11:20:30", "sync": {"ready": True, "age": 12},
    "today": {"rub": 50000, "orders": 160}, "yesterday_same_time": {"rub": 49000}, "yesterday": {"rub": 185000},
    "week_same_time": {"rub": 48000}, "week": {"rub": 195000}, "usual": {"same": 40805, "day": 168741, "weeks": 8},
    "day": {"orders": 160, "avg": 312, "profit": 5100, "buyers": 140, "new_buyers": 60},
    "pace": {"today": [100] * 12 + [0] * 12, "yesterday": [50] * 24, "week": [10] * 24},
    "feed": [{"user_id": "777", "name": "Секретный"}],
    "projects": {"star_rub": 1.5, "today": {"ai": {"RUB": 200, "XTR": 100}, "vpn": {"VPN_UNITS": 40}, "pro": {"XTR": 1000}},
                 "rub": {"today": 1910, "yesterday_same": 1000, "yesterday": 4000, "week_same": 2000, "week": 3000,
                         "pace": {"today": [1] * 24, "week": [2] * 24, "yesterday": [0] * 24}},
                 "rows": [{"telegram_id": "888", "first_name": "Тоже секрет"}]},
}


class SummaryTest(unittest.TestCase):
    def test_same_sums_as_the_main_screen_and_no_people(self):
        out = W.summary(LIVE)
        self.assertEqual((out["now"], out["today"]), ("2026-12-22 11:20:30", 51910))
        self.assertEqual(out["yesterday"], {"same": 50000, "day": 189000})
        self.assertEqual(out["week"], {"same": 50000, "day": 198000})
        self.assertEqual(out["usual"], {"same": 40805, "day": 168741})
        self.assertEqual(out["pace"]["today"], [101] * 12 + [1] * 12)
        self.assertEqual(out["pace"]["week"], [12] * 24)
        self.assertEqual(out["projects"], [["Звёзды", 50000], ["GPT", 350], ["VPN", 60], ["Pro", 1500]])
        self.assertEqual(out["day"], {"orders": 160, "avg": 312, "profit": 5100, "new_buyers": 60})
        text = json.dumps(out, ensure_ascii=False)
        for secret in ("777", "888", "екрет"):
            self.assertNotIn(secret, text)

    def test_without_projects_and_history(self):
        bare = dict(LIVE, projects=None, week=None, week_same_time=None, usual=None, pace=dict(LIVE["pace"], week=None))
        out = W.summary(bare)
        self.assertEqual((out["today"], out["week"], out["usual"], out["pace"]["week"]), (50000, None, None, None))
        self.assertEqual(out["projects"], [["Звёзды", 50000]])


class WidgetWebTest(WebTest):
    def bearer(self, key):
        return self.call("GET", "/api/widget", headers={"Authorization": "Bearer " + key})

    def test_owner_connects_a_phone_that_sees_only_sums(self):
        self.store.ready = True
        owner = {"Cookie": self.login()[3]}
        self.assertEqual(self.call("POST", "/api/widgets", {"action": "new"})[0], 401)           # без входа нельзя
        status, _, made = self.call("POST", "/api/widgets", {"action": "new"}, owner)
        self.assertEqual(status, 200)
        status, resp, got = self.call("POST", "/api/widget/key", {"code": made["code"]})
        self.assertEqual(status, 200)
        self.assertIsNone(resp.getheader("Set-Cookie"))
        self.assertEqual(self.call("POST", "/api/widget/key", {"code": made["code"]})[0], 401)

        status, _, body = self.bearer(got["key"])
        self.assertEqual((status, body["today"]), (200, 0))
        self.assertNotIn("feed", body)
        for path in ("/api/live", "/api/buyers?from=2026-01-01&to=2026-02-01", "/api/widgets"):   # больше ничего не открывает
            self.assertEqual(self.call("GET", path, headers={"Authorization": "Bearer " + got["key"]})[0], 401, path)

        phones = self.call("GET", "/api/widgets", headers=owner)[2]["phones"]
        self.assertEqual(len(phones), 1)
        self.assertEqual(self.call("POST", "/api/widgets", {"action": "remove", "id": phones[0]["id"]}, owner)[0], 200)
        self.assertEqual(self.bearer(got["key"])[0], 401)

    def test_partner_cannot_connect_phones(self):
        owner = {"Cookie": self.login()[3]}
        made = self.call("POST", "/api/partners", {"action": "add", "name": "Партнёр"}, owner)[2]
        resp = self.call("POST", "/api/invite", {"code": made["code"]})[1]
        partner = {"Cookie": resp.getheader("Set-Cookie").split(";")[0]}
        self.assertEqual(self.call("GET", "/api/widgets", headers=partner)[0], 403)
        self.assertEqual(self.call("POST", "/api/widgets", {"action": "new"}, partner)[0], 403)

    def test_guessing_is_limited_but_does_not_lock_the_owner_or_a_good_phone(self):
        self.store.ready = True
        owner = {"Cookie": self.login()[3]}
        code = self.call("POST", "/api/widgets", {"action": "new"}, owner)[2]["code"]
        key = self.call("POST", "/api/widget/key", {"code": code})[2]["key"]
        self.assertEqual(self.call("GET", "/api/widget")[0], 401)                  # совсем без ключа
        answers = [self.bearer("wkey-" + "a" * 32)[0] for _ in range(12)]
        self.assertEqual((answers[0], answers[-1]), (401, 429))
        self.assertEqual(self.bearer(key)[0], 200)
        self.assertEqual(self.login()[0], 200)
        self.assertEqual(self.call("POST", "/api/widgets", {"action": "что-то"}, owner)[0], 400)
        self.assertEqual(self.call("POST", "/api/widgets", {"action": "remove", "id": 999}, owner)[0], 404)

    def test_while_history_loads_the_widget_is_told_to_wait(self):
        self.store.ready = False
        owner = {"Cookie": self.login()[3]}
        code = self.call("POST", "/api/widgets", {"action": "new"}, owner)[2]["code"]
        key = self.call("POST", "/api/widget/key", {"code": code})[2]["key"]
        self.assertEqual(self.bearer(key)[0], 503)


class OpenPageTest(WebTest):
    password = ""

    def test_without_a_password_there_is_no_widget(self):
        self.assertEqual(self.call("GET", "/api/widget")[0], 404)
        self.assertEqual(self.call("POST", "/api/widgets", {"action": "new"})[0], 404)
        self.assertEqual(self.call("POST", "/api/widget/key", {"code": "wcode-" + "a" * 24})[0], 404)


del WebTest          # его проверки идут в test_web.py


if __name__ == "__main__":
    unittest.main()
