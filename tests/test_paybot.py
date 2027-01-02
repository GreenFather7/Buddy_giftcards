"""Buddy Pay: что отдаём странице из сводки и как считаем звёзды по дням.

Запуск: python3 -m unittest discover -s tests
"""
import datetime as dt
import os
import sqlite3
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
    def __init__(self, fail=None, stats=None):
        self.calls, self.fail, self.stats = [], fail, stats

    def get(self, path, **params):
        self.calls.append((path, params))
        if self.fail:
            raise self.fail
        if path == "/stats":
            return self.stats or {"days": 30, "server_time": "2026-12-16 12:35:04", "admins_excluded": [1, 2],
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


class ProPulseTest(unittest.TestCase):
    """Pro (Buddy Pay) на главном экране: сумма за сегодня, в общем итоге, дни копятся у нас."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.bot = paybot.PayBot(self.path, FakeClient())
        self.con = sqlite3.connect(self.path)

    def tearDown(self):
        self.con.close()
        self.bot.db.close()
        self.dir.cleanup()

    def test_today_yesterday_and_all_time_in_rub(self):
        self.bot.refresh()                                          # 16-го 600 звёзд, 15-го 900
        paybot.save_days(self.bot.db, {"2026-12-09": {"payments": 1, "stars": 200}})             # и неделю назад 200
        self.bot.db.commit()
        noon = dt.datetime(2026, 12, 16, 9, 0, tzinfo=dt.timezone.utc)   # 12:00 по Москве
        pro = paybot.pulse(self.con, 1.3, noon)
        self.assertEqual(pro["stars"], {"today": 600, "yesterday": 900, "week": 200, "total": 1700,
                                        "yesterday_same": 450, "week_same": 100})
        self.assertEqual(pro["rub"]["today"], 780)
        projects = {"rub": {"today": 100, "yesterday_same": 50, "yesterday": 200, "week_same": 10, "week": 20, "total": 1000},
                    "today": {}}
        paybot.add_to_pulse(projects, pro)
        self.assertEqual(projects["rub"]["today"], 880)
        self.assertEqual((projects["rub"]["week_same"], projects["rub"]["week"]), (140, 280))
        self.assertEqual(projects["rub"]["total"], 1000 + 2210)
        self.assertEqual(projects["today"]["pro"], {"XTR": 600})

    def test_days_stay_after_they_leave_the_window(self):
        self.bot.refresh()
        paybot.save_days(self.bot.db, {"2026-12-16": {"payments": 3, "stars": 700}})   # следующая сводка — без 15-го
        self.bot.db.commit()
        days = dict(self.con.execute("SELECT day, stars FROM pay_days").fetchall())
        self.assertEqual(days, {"2026-12-15": 900, "2026-12-16": 700})      # 15-е не пропало, 16-е обновилось


def bot_stats(server_time, by_day, alive_active, alive_waiting, deleted):
    return {"days": 30, "server_time": server_time, "since": "2026-11-16 12:35:04", "by_day": by_day,
            "bots_by_status_all_time": {"deleted": deleted, "active": alive_active, "waiting": alive_waiting}}


def bot_day(day, made, gone, granted=0, revoked=0, clicks=0):
    return {"day": day, "bots_created": made, "bots_deleted": gone, "bot_pro_granted": granted,
            "bot_pro_revoked": revoked, "start_clicks": clicks}


class BotDaysTest(unittest.TestCase):
    """Боты людей по дням: живых на конец дня — назад от «сейчас»; история не теряется, когда день уходит из окна входа."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")

    def tearDown(self):
        self.dir.cleanup()

    def test_alive_counted_back_from_now_and_history_outlives_the_window(self):
        first = bot_stats("2026-12-16 12:35:04", [bot_day("2026-11-16", 1, 0),          # неполный первый день окна
                                                  bot_day("2026-12-15", 4, 1, 3, 1, 50),
                                                  bot_day("2026-12-16", 3, 2, 2, 2, 20)], 8, 2, 5)
        bot = paybot.PayBot(self.path, FakeClient(stats=first))
        bot.refresh()
        days = bot.state()["bot_days"]
        self.assertEqual(days, [
            {"day": "2026-12-15", "created": 4, "deleted": 1, "pro_granted": 3, "pro_revoked": 1, "clicks": 50, "alive": 9},
            {"day": "2026-12-16", "created": 3, "deleted": 2, "pro_granted": 2, "pro_revoked": 2, "clicks": 20, "alive": 10},
        ])                                                    # сейчас живы 8 + 2 = 10; вчера: 10 − 3 + 2 = 9
        later = bot_stats("2026-12-17 09:00:00", [bot_day("2026-12-16", 3, 2, 2, 2, 20), bot_day("2026-12-17", 5, 0)], 13, 2, 5)
        bot.client.stats = later
        bot.refresh()
        days = {d["day"]: d for d in bot.state()["bot_days"]}
        self.assertEqual(sorted(days), ["2026-12-15", "2026-12-16", "2026-12-17"])   # 15-е ушло из окна, но осталось у нас
        self.assertEqual((days["2026-12-17"]["alive"], days["2026-12-16"]["alive"]), (15, 10))
        again = paybot.PayBot(self.path, FakeClient(stats=later))                     # переживает перезапуск
        self.assertEqual(len(again.state()["bot_days"]), 3)
        bot.db.close()
        again.db.close()

    def test_bad_numbers_and_days_are_skipped(self):
        stats = bot_stats("2026-12-16 12:35:04", [bot_day("x", 1, 1), bot_day("2026-12-16", -3, "9", True, None)], 1, 0, 0)
        bot = paybot.PayBot(self.path, FakeClient(stats=stats))
        bot.refresh()
        self.assertEqual(bot.state()["bot_days"], [{"day": "2026-12-16", "created": 0, "deleted": 0, "pro_granted": 0,
                                                     "pro_revoked": 0, "clicks": 0, "alive": 1}])
        bot.db.close()


class LiveClient:
    """Вход Buddy Pay для живых оплат: /data/stars по номеру после after или за день, /people — списком."""

    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def get(self, path, **params):
        self.calls.append((path, params))
        if params.get("after"):
            rows = [r for r in self.rows if r[0] > params["after"]]
        else:
            rows = [r for r in self.rows if r[5][:10] >= params["from"]]
        return {"columns": COLS, "rows": rows, "next_after": None}

    def get_list(self, path, **params):
        return [{"user_id": int(i), "username": "u" + i, "name": "Аня"} for i in params["ids"].split(",")]


class ProLiveTest(unittest.TestCase):
    """Оплаты Pro онлайн: новые — кометой и строкой ленты; бывшие до запуска — только в сумме."""

    NOW = dt.datetime(2026, 12, 17, 13, 0, tzinfo=dt.timezone.utc)     # 16:00 по Москве

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.client = LiveClient([star(10, "2026-12-17"), star(11, "2026-12-17", 500)])
        self.bot = paybot.PayBot(self.path, self.client)
        self.con = sqlite3.connect(self.path)

    def tearDown(self):
        self.con.close()
        self.bot.db.close()
        self.dir.cleanup()

    def test_new_payments_fly_in_and_old_ones_do_not(self):
        self.assertEqual(self.bot.poll(self.NOW), 0)                                   # первый раз — уже бывшие
        comets, rows = paybot.live_feed(self.con, 1.3, self.NOW)
        self.assertEqual((comets, rows), ([], []))
        self.client.rows += [star(12, "2026-12-17", 900), star(13, "2026-12-17", admin=True),
                             star(14, "2026-12-17", refunded=True)]
        later = self.NOW + dt.timedelta(seconds=20)
        self.assertEqual(self.bot.poll(later), 1)
        comets, rows = paybot.live_feed(self.con, 1.3, later)
        self.assertEqual([(c["product"], c["id"], c["amount"], c["currency"]) for c in comets], [("pro", "12", 900, "XTR")])
        self.assertEqual(rows[0]["ts"], "2026-12-17 16:00:20")                          # время — когда увидели, по Москве
        self.assertEqual((rows[0]["title"], rows[0]["rub"], rows[0]["first_name"]), ("PRO на месяц", 1170, "Аня"))
        self.assertEqual(self.client.calls[-1][1]["after"], 11)
        self.assertEqual(self.bot.poll(later + dt.timedelta(seconds=20)), 0)            # курсор — уже за админом и возвратом
        self.assertEqual(self.client.calls[-1][1]["after"], 14)
        old = paybot.live_feed(self.con, 1.3, later + dt.timedelta(minutes=20))[0]
        self.assertEqual(old, [])                                                        # кометы — только свежие

    def test_no_payments_yet_today_then_the_first_one_is_fresh(self):
        self.client.rows = []
        self.assertEqual(self.bot.poll(self.NOW), 0)
        self.client.rows = [star(20, "2026-12-17")]
        self.assertEqual(self.bot.poll(self.NOW + dt.timedelta(seconds=20)), 1)

    def test_main_screen_gets_pro_comets_and_rows(self):
        self.bot.poll(self.NOW)
        self.client.rows.append(star(12, "2026-12-17", 100))
        self.bot.poll(self.NOW)
        projects = {"rub": {"today": 0, "yesterday_same": 0, "yesterday": 0, "week_same": 0, "week": 0, "total": 0},
                    "today": {},
                    "feed": [{"product": "ai", "id": "x", "paid_at": "2026-12-17 12:59:00", "amount": 10, "currency": "RUB"}],
                    "rows": [{"product": "ai", "id": "x", "ts": "2026-12-17 15:59:00"}]}
        paybot.add_to_pulse(projects, paybot.pulse(self.con, 1.3, self.NOW))
        self.assertEqual([r["product"] for r in projects["feed"]], ["pro", "ai"])        # новые сверху
        self.assertEqual([r["product"] for r in projects["rows"]], ["pro", "ai"])


class BusyBaseTest(unittest.TestCase):
    """База занята дольше, чем ждём: после сбоя запись не остаётся открытой, иначе журнал базы растёт без конца."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "t.db")
        self.other = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.other.close)
        self.other.execute("PRAGMA journal_mode=WAL")
        self.other.execute("CREATE TABLE noise(x)")
        self.bot = paybot.PayBot(self.path, FakeClient())
        self.addCleanup(self.bot.db.close)
        self.bot.db.execute("PRAGMA busy_timeout=20")

    def fail_while_busy(self, act):
        self.other.execute("BEGIN IMMEDIATE")
        self.other.execute("INSERT INTO noise VALUES(1)")
        with self.assertRaises(sqlite3.OperationalError):
            act()
        self.other.execute("COMMIT")
        self.assertFalse(self.bot.db.in_transaction)

    def test_summary_recovers_and_journal_is_cleared(self):
        self.fail_while_busy(self.bot.refresh)
        self.bot.refresh()
        self.assertEqual(0, self.other.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0])

    def test_new_payments_recover(self):
        self.fail_while_busy(self.bot.poll)
        self.bot.poll()
        self.assertFalse(self.bot.db.in_transaction)
