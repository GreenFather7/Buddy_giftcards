"""Дни VPN в подарок (dashboard/vpndays.py): начисление, кому дарим и порядок «сначала дни, потом письмо».

Запуск: python3 -m unittest discover -s tests
"""
import http.client
import io
import json
import os
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, sender, vpndays as vd, vpngroups as vg, vpnpeople as vp, vpnwinback as vw, winback  # noqa: E402
from dashboard.client import ApiError, AuthError  # noqa: E402
from dashboard.gptjourney import save_meta  # noqa: E402
from tests.test_winback_vpn import NOW, T, Base, FakeBot, ago  # noqa: E402

FMT = "%Y-%m-%d %H:%M:%S"
KEY = "test-key-not-real-000000"
LABEL, DAYS = vd.GIFTS[vg.WEEK]
UTC_NOW = (T - timedelta(hours=3)).replace(tzinfo=timezone.utc)


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeDays:
    """Метод бота: помнит метки, как настоящий. fail — ошибка вместо ответа (до или после начисления)."""

    def __init__(self, fail=None, lost=False, left=DAYS):
        self.calls, self.given, self.fail, self.lost, self.left = [], {}, fail, lost, left

    def grant(self, uid, days, label):
        self.calls.append((uid, days, label))
        if self.fail and not self.lost:
            raise self.fail
        end = self.given.setdefault((uid, label), UTC_NOW + timedelta(days=self.left))
        if self.fail:
            fail, self.fail = self.fail, None
            raise fail
        return end, False


class ClientTest(unittest.TestCase):
    def ask(self, reply, uid=5, days=7, label="a:1"):
        client = vd.DaysClient("https://bot.example/api/grant", KEY)
        self.opened = mock.Mock(side_effect=reply if isinstance(reply, Exception) else None,
                                return_value=None if isinstance(reply, Exception) else Answer(reply))
        client._opener = mock.Mock(open=self.opened)
        return client.grant(uid, days, label)

    def test_sends_the_agreed_request_and_reads_the_end(self):
        got = self.ask(b'{"ok": true, "applied": true, "created": false, "expiry_at": "2027-01-04T12:00:00.000Z"}')
        self.assertEqual(got, (datetime(2027, 1, 4, 12, tzinfo=timezone.utc), False))
        req = self.opened.call_args[0][0]
        self.assertEqual((req.method, json.loads(req.data)), ("POST", {"telegram_id": 5, "days": 7, "label": "a:1"}))
        self.assertEqual(req.get_header("Authorization"), "Bearer " + KEY)

    def test_unclear_answers_are_not_success(self):
        for body in (b"", b"[]", b'{"ok": false, "expiry_at": "2027-01-04T12:00:00Z"}', b'{"ok": true}', b'{"ok": true, "expiry_at": "soon"}'):
            with self.assertRaises(ApiError) as caught:
                self.ask(body)
            self.assertEqual(caught.exception.status, 0)

    def test_errors_never_show_the_key(self):
        broken = lambda code: urllib.error.HTTPError("https://bot.example", code, "no " + KEY, {}, io.BytesIO(KEY.encode()))   # noqa: E731
        for reply, kind, status in ((broken(401), AuthError, 401), (broken(403), AuthError, 403), (broken(429), ApiError, 429),
                                    (broken(500), ApiError, 500), (urllib.error.URLError(KEY), ApiError, 0), (TimeoutError(KEY), ApiError, 0),
                                    (http.client.IncompleteRead(KEY.encode()), ApiError, 0)):
            with self.assertRaises(kind) as caught:
                self.ask(reply)
            self.assertEqual(caught.exception.status, status)
            self.assertNotIn(KEY, str(caught.exception))

    def test_never_more_than_a_month_and_only_https(self):
        for days in (0, -1, 31, True, 7.0):
            with self.assertRaises(ValueError):
                self.ask(b"{}", days=days)
        for label in ("", "a b", "а", "x" * 65):
            with self.assertRaises(ValueError):
                self.ask(b"{}", label=label)
        with self.assertRaises(ValueError):
            vd.DaysClient("http://bot.example/api/grant", KEY)


class DaysBase(Base):
    def setUp(self):
        super().setUp()
        self.db.execute("UPDATE wb_variants SET status='active', decided=? WHERE grp IN (?,?)", (ago(2), vg.WEEK, vg.LOST))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        vd.set_open(self.db, True)
        no_control = mock.patch.object(winback, "in_control", lambda day, uid: False)
        no_control.start()
        self.addCleanup(no_control.stop)

    def people(self, *rows):
        self.db.executemany("INSERT OR REPLACE INTO vpn_people(%s) VALUES(?,?,?,?,?,?,?,?)" % ",".join(vp.COLS), rows)
        save_meta(self.db, vp.META, {"as_of": NOW})
        self.db.commit()

    def groups(self):
        return {uid: group for uid, (group, _) in self.picked().items()}

    def gave(self, uid, state=vd.GIVEN, until=None, letter=True):
        """Дни начислены; letter — и письмо о них ушло."""
        self.db.execute("INSERT INTO vpn_days(user_id,label,days,state,at,until) VALUES(?,?,?,?,?,?)", (uid, LABEL, DAYS, state, ago(8), until))
        if letter and state == vd.GIVEN:
            self.written(uid)

    def written(self, uid, reason=vg.WEEK, days=8, ok=1, control=0):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        (ago(days)[:10], uid, reason, control, ago(days), None if control else ago(days), ok))


class GiveTest(DaysBase):
    def give(self, client, uid=1, now=NOW):
        return vd.give(self.db, client, uid, vg.WEEK, now, 10800)

    def test_gives_once_and_keeps_the_end_in_bot_time(self):
        api = FakeDays()
        self.assertTrue(self.give(api))
        self.assertTrue(self.give(api))
        self.assertEqual(api.calls, [(1, DAYS, LABEL)])
        self.assertEqual(vd.until(self.db), {1: T + timedelta(days=DAYS)})

    def test_lost_answer_is_asked_again_with_the_same_label(self):
        api = FakeDays(ApiError(0, "нет связи"), lost=True)
        with self.assertRaises(ApiError):
            self.give(api)
        self.assertEqual(self.db.execute("SELECT state FROM vpn_days").fetchall(), [(vd.ASKED,)])
        self.assertTrue(self.give(api))
        self.assertEqual((len(api.given), len(api.calls)), (1, 2))

    def test_month_is_the_ceiling_for_one_person(self):
        add = "INSERT INTO vpn_days(user_id,label,days,state,at) VALUES(?,?,?,?,?)"
        self.db.execute(add, (1, "month", 30, vd.GIVEN, ago(5)))
        self.db.execute(add, (2, "month", 30, vd.ASKED, ago(5)))                    # ответа не было: могло и начислиться
        self.db.execute(add, (3, "month", 30, vd.REFUSED, ago(5)))
        self.db.execute(add, (4, "most", 30 - DAYS, vd.GIVEN, ago(5)))
        api = FakeDays()
        self.assertEqual([self.give(api, uid) for uid in (1, 2, 3, 4)], [False, False, True, True])

    def test_first_part_is_never_exceeded(self):
        with mock.patch.dict(vg.QUOTA, {vg.WEEK: 1}):
            api = FakeDays()
            self.assertEqual([self.give(api, uid) for uid in (1, 2, 1)], [True, False, True])
            self.assertEqual(len(api.calls), 1)

    def test_refusal_after_a_lost_answer_stays_unsure(self):
        for fail in (ApiError(0, "нет связи"), ApiError(429, "предел")):
            with self.assertRaises(ApiError):
                self.give(FakeDays(fail))
        self.assertEqual(self.db.execute("SELECT state FROM vpn_days").fetchall(), [(vd.ASKED,)])

    def test_day_limit(self):
        with mock.patch.object(vd, "DAY_CAP", 1):
            self.assertTrue(self.give(FakeDays(), 1))
            with self.assertRaises(ApiError) as caught:
                self.give(FakeDays(), 2)
            self.assertEqual(caught.exception.status, 429)
            self.assertTrue(self.give(FakeDays(), 1))                               # уже есть — новое начисление не нужно

    def test_days_that_have_run_out_are_not_promised(self):
        self.assertFalse(self.give(FakeDays(left=0)))                               # метка сработала раньше, дни уже прошли
        api = FakeDays()
        self.assertTrue(self.give(api, 2))
        self.assertFalse(self.give(api, 2, ago(-DAYS)))


class WhoTest(DaysBase):
    def setUp(self):
        super().setUp()
        self.people((1, ago(20), None, None, None, ago(17), None, 0),               # пришёл недавно, не подключался
                    (2, ago(120), None, None, None, ago(117), None, 0),             # давно
                    (3, ago(20), None, ago(18), None, ago(17), None, 0),            # подключался
                    (4, ago(20), None, None, ago(3), ago(17), None, 0),             # заблокировал бота
                    (5, ago(2), None, None, None, ago(-1), None, 0),                # бесплатные дни идут
                    (6, ago(20), None, None, None, ago(17), ago(-9), 1))            # платит

    def test_gift_only_for_recent_who_never_connected(self):
        got = self.groups()
        self.assertEqual((got.get(1), got.get(2)), (vg.WEEK, vg.LOST))
        self.assertEqual({uid for uid, group in got.items() if group == vg.WEEK}, {1})

    def test_without_a_key_or_an_approved_text_everything_is_as_before(self):
        vd.set_open(self.db, False)
        self.assertEqual(self.groups().get(1), vg.LOST)
        vd.set_open(self.db, True)
        self.db.execute("UPDATE wb_variants SET status='pending' WHERE grp=?", (vg.WEEK,))
        self.assertEqual(self.groups().get(1), vg.LOST)

    def test_gift_letter_comes_once(self):
        self.written(1, days=30)
        self.assertNotIn(1, self.groups())

    def test_first_part_is_a_total_not_a_daily_number(self):
        with mock.patch.dict(vg.QUOTA, {vg.WEEK: 2}):
            self.gave(50); self.gave(51, vd.REFUSED); self.written(52, control=1)   # отказ и контроль — не в счёт
            self.assertEqual(vw.big_limits(self.db, NOW[:10])[vg.WEEK], 1)
            self.gave(53, vd.ASKED)
            self.written(53)
            self.assertEqual(vw.big_limits(self.db, NOW[:10])[vg.WEEK], 0)
            winback.assign(self.db, NOW, (vg.BOT,))                                 # остальные ждут итогов, другим письмом их не тратим
            self.assertIsNone(self.db.execute("SELECT reason FROM winback WHERE user_id=1").fetchone())

    def test_days_without_a_letter_are_written_about_next_day(self):
        self.people((1, ago(20), None, None, None, ago(-5), None, 0), (2, ago(120), None, None, None, ago(117), None, 0))
        self.gave(1, until=ago(-5), letter=False)                                   # список людей уже видит новый срок
        with mock.patch.dict(vg.QUOTA, {vg.WEEK: 1}):
            self.assertEqual(self.groups().get(1), vg.WEEK)
            self.assertEqual(vw.big_limits(self.db, NOW[:10])[vg.WEEK], 1)          # место ему оставлено
        self.db.execute("UPDATE vpn_days SET until=?", (ago(8),))
        self.people((1, ago(20), None, None, None, ago(8), None, 0))
        self.assertEqual(self.groups().get(1), vg.LOST)                             # дни прошли: о них уже не пишем

    def test_gift_days_continue_the_trial(self):
        self.people((7, ago(40), None, ago(9), None, ago(37), None, 0))
        self.db.execute("INSERT INTO vpn_days(user_id,label,days,state,at,until) VALUES(7,?,7,?,?,?)", (LABEL, vd.GIVEN, ago(9), ago(2)))
        self.written(7, days=9)
        got = {p[0]: p[1] for p in winback.pick(self.db, NOW, {vg.TRIAL: {"4": 1.0}})}
        self.assertEqual(got.get(7), vg.TRIAL)                                      # попробовал подаренное — предложим оставить


class SendTest(DaysBase):
    def setUp(self):
        super().setUp()
        self.people((1, ago(20), None, None, None, ago(17), None, 0), (2, ago(20), None, None, None, ago(17), None, 0))
        self.vid = self.db.execute("SELECT id FROM wb_variants WHERE grp=?", (vg.WEEK,)).fetchone()[0]
        self.act(777, "start")

    def choose(self, *uids):
        self.db.executemany("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,?,?,0,?,?,?,'10')",
                            [(NOW[:10], uid, vg.WEEK, ago(0, 5), self.vid, json.dumps({"имя": "Аня"})) for uid in uids])
        self.db.commit()

    def sender(self, days, bot=None):
        self.bot = bot or FakeBot("Анна")
        return sender.Sender(self.store.db_path, {vg.BOT: self.bot}, lambda: NOW, days)

    def row(self, uid=1):
        return self.db.execute("SELECT sent IS NOT NULL, ok, COALESCE(tries,0) FROM winback WHERE user_id=?", (uid,)).fetchone()

    def letters(self):
        return [p for p in self.bot.sent if "rich_message" in p]

    def test_days_first_then_the_letter(self):
        self.choose(1)
        api, order = FakeDays(), []
        bot = FakeBot("Анна")
        real_grant, real_call = api.grant, bot.call
        api.grant = lambda *a: (order.append("дни"), real_grant(*a))[1]
        bot.call = lambda method, payload=None: (order.append(method), real_call(method, payload))[1]
        self.assertEqual(self.sender(api, bot).tick(), 1)
        self.assertEqual([x for x in order if x != "getChat"], [sender.PROBE, "дни", sender.SEND])
        button = self.letters()[0]["rich_message"]["blocks"][-1]["buttons"][0]
        self.assertEqual((button["text"], button["url"]), ("Подключить VPN", vg.BOT_URL + vg.START_MENU))
        self.assertEqual(self.row(), (1, 1, 0))

    def test_no_days_no_letter_and_the_rest_goes_on(self):
        for fail, tries in ((ApiError(0, "нет связи"), 0), (ApiError(500, "сбой"), 0), (ApiError(429, "предел"), 0), (ApiError(400, "нельзя"), sender.MAX_TRIES)):
            self.db.execute("DELETE FROM winback"); self.db.execute("DELETE FROM vpn_days")
            self.choose(1, 2)
            api = FakeDays(fail)
            mine = self.sender(api)
            self.assertEqual((mine.tick(), mine.tick()), (0, 0))                    # второй раз сразу не стучимся
            self.assertEqual((len(api.calls), self.letters()), (1, []))
            self.assertEqual((self.row(1), self.row(2)), ((0, None, tries), (0, None, 0)))
            vid = self.db.execute("SELECT id FROM wb_variants WHERE grp=? AND product='once' LIMIT 1", (vg.BACK,)).fetchone()[0]
            self.db.execute("UPDATE wb_variants SET status='active' WHERE id=?", (vid,))
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,9,?,0,?,?,?,'10')",
                            (NOW[:10], vg.BACK, ago(0, 5), vid, json.dumps({"имя": "Аня", "товар": "once"})))
            self.db.commit()
            self.assertEqual(mine.tick(), 1)                                        # другие письма подарки не держат

    def test_rejected_letter_stops_giving_days(self):
        self.choose(1, 2)
        api, bot = FakeDays(), FakeBot("Анна")
        def call(method, payload=None):
            if method == sender.SEND:
                raise sender.TelegramError(400, "Bad Request: wrong button")
        bot.call = call
        mine = self.sender(api, bot)
        for _ in range(3):
            mine._paused_until = {}
            mine.tick()
        self.assertEqual(len(api.calls), 1)

    def test_wrong_key_stops_gifts_until_restart(self):
        self.choose(1)
        api = FakeDays(AuthError(401, "ключ"))
        mine = self.sender(api)
        mine.tick()
        mine._days_after = 0
        mine.tick()
        self.assertEqual((len(api.calls), self.letters()), (1, []))
        self.assertFalse(vd.is_open(self.db))
        self.sender(FakeDays())                                                     # служба перезапущена с новым ключом
        self.assertTrue(vd.is_open(self.db))

    def test_blocked_bot_gets_no_days(self):
        self.choose(1)
        api, bot = FakeDays(), FakeBot("Анна")
        bot.call = mock.Mock(side_effect=sender.TelegramError(403, "Forbidden: bot was blocked by the user"))
        self.sender(api, bot).tick()
        self.assertEqual((api.calls, self.row()), ([], (1, 0, 0)))

    def test_slow_telegram_before_the_gift_is_not_a_sent_letter(self):
        self.choose(1)
        api, bot = FakeDays(), FakeBot("Анна")
        bot.call = mock.Mock(side_effect=sender.TelegramError(sender.TIMEOUT, "долго"))
        self.sender(api, bot).tick()
        self.assertEqual((api.calls, self.row()), ([], (0, None, 1)))

    def test_without_a_key_letters_wait(self):
        self.choose(1)
        self.sender(None).tick()
        self.assertEqual((self.bot.sent, self.row()), ([], (0, None, 0)))

    def test_connected_himself_meanwhile(self):
        self.choose(1)
        self.people((1, ago(20), None, ago(0, 1), None, ago(17), None, 0))
        api = FakeDays()
        self.sender(api).tick()
        self.assertEqual((api.calls, self.letters()), ([], []))

    def test_judged_by_connections(self):
        for uid, control, online in ((11, 0, ago(4)), (12, 0, None), (13, 1, None)):
            self.written(uid, days=5, control=control)
            self.people((uid, ago(30), None, online, None, ago(27), None, 0))
        self.assertEqual(vw.joined(self.db, NOW)[vg.WEEK], {"send": 2, "send_joined": 1, "control": 1, "control_joined": 0})


class TextTest(Base):
    def test_text_waits_for_approval_and_names_the_same_days(self):
        mine = [v for v in campaign.variants(self.db, ("pending", "active")) if v["grp"] == vg.WEEK]
        self.assertEqual([v["status"] for v in mine], ["pending"])
        self.assertIn("%d дней VPN" % DAYS, mine[0]["text"].replace("\u00a0", " "))
        self.assertIsNone(campaign.check_variant(vg.WEEK, mine[0]["text"], mine[0]["button"]))


if __name__ == "__main__":
    unittest.main()
