"""Журнал действий BuddyVPN (dashboard/vpnactions.py): проверка строк, слова, дочитывание страниц, карточка и сводка.

Запуск: python3 -m unittest discover -s tests
"""
import json
import os
import sqlite3
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import live, vpnactions as va  # noqa: E402
from dashboard.client import AuthError  # noqa: E402


def act(eid, at, action="start", channel="bot", kind="command", tg="555", day=None, **more):
    return dict({"event_id": eid, "at": at, "day": day or at[:10], "telegram_id": tg, "channel": channel,
                 "kind": kind, "action": action, "latest_for_user": True}, **more)


def receipt(eid, at, tg="555"):
    return act(eid, at, "paid", "ledger", "receipt", tg, item="basic / monthly", amount="70", currency="VPN_UNITS")


class FakeClient:
    """Вход: окно строк (свежие сверху) страницами по limit; считает чтения."""

    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def read(self, product, section, limit=200, offset=None, **_):
        assert (product, section) == ("vpn", "actions")
        offset = offset or 0
        self.calls.append(offset)
        page = self.rows[offset:offset + limit]
        nxt = offset + limit if offset + limit < len(self.rows) else None
        return {"rows": page, "total": len(self.rows), "next_offset": nxt}


class CleanTest(unittest.TestCase):
    def test_action_is_checked_time_to_utc_and_extra_kept_without_private(self):
        row = va.clean(act("e1", "2026-12-21T10:38:08.841+03:00", "duration", kind="tap", months=1, devices=2,
                           username="someone", gap_after_seconds=3600))
        self.assertEqual(row[:9], ("e1", "2026-12-21 07:38:08", "2026-12-21", "555", "bot", "tap", "duration", 1, None))
        self.assertEqual(row[10], 3600)
        self.assertEqual(json.loads(row[11]), {"devices": 2})

    def test_receipts_and_broken_rows_are_skipped(self):
        self.assertIsNone(va.clean(receipt("r1", "2026-12-21T07:00:00Z")))
        self.assertIsNone(va.clean(act("e2", "вчера")))
        self.assertIsNone(va.clean(act("e3", "2026-12-21T07:00:00Z", tg="@nick")))
        self.assertIsNone(va.clean(act("e4", "2026-12-21T07:00:00Z", action="Start Now!")))
        self.assertIsNone(va.clean("строка"))


class WordsTest(unittest.TestCase):
    def test_known_actions_in_russian_with_term_and_code(self):
        self.assertEqual(va.text("bot", "tap", "renew"), "нажал «Продлить»")
        self.assertEqual(va.text("bot", "tap", "duration", months=3), "выбрал срок: 3 мес.")
        self.assertEqual(va.text("api", "error", "tribute_checkout", status_code=502), "счёт Tribute не создался (код 502)")

    def test_unknown_action_by_channel_and_kind(self):
        self.assertEqual(va.text("app", "view", "settings"), "приложение: экран settings")
        self.assertEqual(va.text("app", "hidden", "home"), "приложение: свернул (home) — мог уйти в банк")
        self.assertEqual(va.text("web", "click", "x"), "web: click x")

    def test_mark_complaint_and_pause(self):
        self.assertEqual(va.mark("price", 2700), "«Что-то не получилось?»: цена · потом пауза 45 мин")
        self.assertEqual(va.mark(None, 3 * 3600 + 5), "потом пауза 3 ч")
        self.assertEqual(va.mark(None, 3 * 86400), "потом пауза 3 дн.")
        self.assertIsNone(va.mark(None, None))


class ReaderTest(unittest.TestCase):
    def setUp(self):
        old = [act("o%d" % i, "2026-12-21T07:%02d:00Z" % (i % 60)) for i in range(250)]
        self.client = FakeClient(old[::-1] + [receipt("r%d" % i, "2026-12-01T07:00:00Z") for i in range(100)])
        self.reader = va.Reader()

    def tick(self):
        return self.reader.tick(self.client, sleep=lambda s: None)

    def test_first_read_takes_whole_window_then_nothing_until_first_page_changes(self):
        self.assertEqual(len(self.tick()), 250)                      # квитанции не храним
        self.assertEqual(self.client.calls, [0, 200])
        self.client.calls.clear()
        self.assertEqual(self.tick(), [])
        self.assertEqual(self.client.calls, [0])

    def test_new_rows_on_top_are_read_until_known_rows_go(self):
        self.tick()
        self.client.calls.clear()
        self.client.rows = [act("n1", "2026-12-21T09:00:00Z", "renew", kind="tap")] + self.client.rows
        got = self.tick()
        self.assertEqual([r[0] for r in got], ["n1"])
        self.assertEqual(self.client.calls, [0])                     # на первой же странице пошли старые — дальше не читаем

    def test_changed_row_is_saved_again(self):
        self.tick()
        rows = list(self.client.rows)
        rows[0] = dict(rows[0], gap_after_seconds=1800, latest_for_user=None)
        self.client.rows = rows
        self.assertEqual([(r[0], r[10]) for r in self.tick()], [(rows[0]["event_id"], 1800)])

    def test_key_not_accepted_goes_up(self):
        class Refusing:
            def read(self, *a, **k):
                raise AuthError(401, "ключ проектов не принят")
        with self.assertRaises(AuthError):
            va.Reader().tick(Refusing(), sleep=lambda s: None)


class FakeLive:
    def __init__(self, client):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript(live.SCHEMA)
        self.close = self.db.close
        self.client, self.version, self.stop_event, self.lock = client, 0, threading.Event(), threading.Lock()

    def _save(self, write):
        with self.lock:
            write(self.db)
            self.db.commit()


class RunTest(unittest.TestCase):
    def test_one_pass_saves_and_stops(self):
        client = FakeClient([act("e1", "2026-12-21T07:38:08Z"), receipt("r1", "2026-12-21T07:30:00Z")])
        fake = FakeLive(client)
        self.addCleanup(fake.close)
        reader_tick = va.Reader.tick

        def tick_then_stop(self, c, sleep):
            out = reader_tick(self, c, sleep)
            fake.stop_event.set()
            return out
        va.Reader.tick = tick_then_stop
        try:
            va.run(fake)
        finally:
            va.Reader.tick = reader_tick
        self.assertEqual(fake.db.execute("SELECT event_id FROM vpn_actions").fetchall(), [("e1",)])
        self.assertEqual(fake.version, 1)

    def test_key_not_accepted_waits_an_hour_and_does_not_repeat(self):
        class Refusing:
            calls = 0

            def read(self, *a, **k):
                Refusing.calls += 1
                raise AuthError(401, "ключ проектов не принят")
        fake = FakeLive(Refusing())
        self.addCleanup(fake.close)
        waits = []

        def wait(seconds):
            waits.append(seconds)
            fake.stop_event.set()
            return True
        fake.stop_event.wait = wait
        va.run(fake)
        self.assertEqual((Refusing.calls, waits), (1, [live.RETRY_AUTH]))


class PageTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(live.SCHEMA + va.SCHEMA)
        rows = [act("a1", "2026-12-21T07:38:00Z", tg="555"),
                act("a2", "2026-12-21T07:39:00Z", "renew", kind="tap", tg="555"),
                act("a3", "2026-12-21T07:40:00Z", "tribute_checkout", "api", "request", tg="555"),
                act("a4", "2026-12-21T07:40:01Z", "tribute_checkout", "api", "success", tg="555", gap_after_seconds=7200),
                act("a5", "2026-12-21T08:00:00Z", tg="777"),
                act("a6", "2026-12-20T20:00:00Z", tg="888", day="2026-12-20")]
        va.save(self.db, [va.clean(r) for r in rows])
        self.db.execute("INSERT INTO live_payments(product,id,paid_at,day,refunded,amount,currency,telegram_id,first_name) "
                        "VALUES('vpn','p1','2026-12-21 07:41:00','2026-12-21',0,70,'VPN_UNITS','555','Аня')")

    def test_person_newest_first_in_moscow_time_without_requests(self):
        got = va.person(self.db, 555)
        self.assertEqual([(x["ts"], x["text"]) for x in got], [
            ("2026-12-21 10:40:01", "создан счёт Tribute"), ("2026-12-21 10:39:00", "нажал «Продлить»"),
            ("2026-12-21 10:38:00", "открыл бота")])
        self.assertEqual((got[0]["bot"], got[0]["mark"]), ("сервер", "потом пауза 2 ч"))
        self.assertEqual(va.person(self.db, 999), [])

    def test_report_for_days_people_top_last_and_who_paid(self):
        rep = va.report(self.db, "2026-12-21", "2026-12-21")
        self.assertEqual((rep["people"], rep["actions"], rep["paid"]), (2, 4, 1))
        self.assertEqual(rep["top"][0], {"text": "открыл бота", "count": 2, "people": 2})
        self.assertEqual([x["ts"] for x in rep["last"]][:2], ["2026-12-21 08:00:00", "2026-12-21 07:40:01"])
        self.assertEqual((rep["last"][1]["first_name"], rep["last"][0]["first_name"]), ("Аня", None))
        self.assertEqual(rep["since"], "2026-12-20 23:00:00")

    def test_no_journal_yet(self):
        empty = sqlite3.connect(":memory:")
        self.addCleanup(empty.close)
        self.assertEqual(va.person(empty, 1), [])
        self.assertIsNone(va.report(empty, "2026-12-21", "2026-12-21"))


if __name__ == "__main__":
    unittest.main()
