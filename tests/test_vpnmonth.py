"""Второй месяц VPN в подарок (dashboard/vpnmonth.py): кому обещаем, когда начисляем и что отвечаем.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, sender, vpndays as vd, vpngroups as vg, vpnmonth as vm, winback  # noqa: E402
from dashboard.client import ApiError, AuthError  # noqa: E402
from dashboard.store import Store  # noqa: E402
from tests.test_vpndays import DaysBase, FakeDays  # noqa: E402
from tests.test_winback_vpn import NOW, T, FakeBot, ago  # noqa: E402

NIGHT = "2026-12-24 03:00:00"


def at(minutes):
    return (T + timedelta(minutes=minutes)).strftime(vd.FMT)


class MonthBase(DaysBase):
    def setUp(self):
        super().setUp()
        self.db.execute("UPDATE wb_variants SET status='active', decided=? WHERE grp=?", (ago(2), vg.MONTH))
        self.act(777, "start")


class WhoTest(MonthBase):
    def setUp(self):
        super().setUp()
        self.people((1, ago(200), None, ago(40), None, ago(197), ago(35), 2),            # платил и ушёл
                    (2, ago(60), None, ago(58), None, ago(57), None, 0),                 # пробовал, не купил
                    (3, ago(200), None, ago(1), None, ago(197), ago(-9), 3),             # платит сейчас
                    (4, ago(60), None, None, None, ago(57), None, 0),                    # ни разу не подключался
                    (5, ago(5), None, ago(1), None, ago(2), None, 0),                    # дни кончились позавчера: могут заплатить сами
                    (6, ago(400), None, ago(390), None, ago(397), None, 0),              # пробовал больше 11 месяцев назад
                    (7, ago(400), None, ago(300), None, ago(397), ago(200), 1),          # платил давно
                    (8, ago(60), None, ago(58), None, ago(57), ago(-3), 0),              # доступ есть: дни за друга
                    (9, ago(60), None, ago(58), ago(9), ago(57), None, 0),               # заблокировал бота
                    (10, ago(200), None, ago(40), None, ago(197), ago(2), 1))            # срок вышел позавчера

    def test_who_is_promised_the_second_month(self):
        got = {uid: params["товар"] for uid, (group, params) in self.picked().items() if group == vg.MONTH}
        self.assertEqual(got, {1: "month_paid", 2: "month_tried", 7: "month_paid"})

    def test_without_a_key_an_approved_text_or_after_the_holidays_as_before(self):
        usual = {1: vg.BACK, 2: vg.PAST, 7: vg.OLD}
        same = lambda: {uid: group for uid, group in self.groups().items() if uid in usual}   # noqa: E731
        vd.set_open(self.db, False)
        self.assertEqual(same(), usual)
        vd.set_open(self.db, True)
        with mock.patch.object(vg, "MONTH_UNTIL", "2026-12-22"):
            self.assertEqual(same(), usual)
        self.db.execute("UPDATE wb_variants SET status='pending' WHERE grp=? AND product='month_tried'", (vg.MONTH,))
        self.assertEqual(same(), {1: vg.MONTH, 2: vg.PAST, 7: vg.MONTH})                 # одобрен один текст — только его люди

    def test_once_and_never_above_the_ceiling(self):
        self.written(1, vg.MONTH, days=20)
        self.gave(2)                                                                     # уже дарили 7 дней
        got = self.groups()
        self.assertEqual((got.get(1), got.get(2)), (vg.BACK, vg.PAST if 2 in got else None))

    def test_never_connected_get_the_offer_recent_first(self):
        self.people((20, ago(150), None, None, None, ago(147), None, 0), (21, ago(30), None, None, None, ago(27), None, 0),
                    (22, ago(9), None, None, None, ago(6), None, 0), (23, ago(300), None, None, None, ago(297), None, 0),
                    (24, ago(300), None, None, None, None, None, 0))                     # 24 — бесплатные дни не брал: ему их и предлагаем
        self.db.execute("UPDATE wb_variants SET status='pending' WHERE grp=?", (vg.WEEK,))   # «7 дней» одобрят — недавние уйдут туда
        self.assertEqual(self.groups().get(20), vg.LOST)                                 # текст ещё не одобрен
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp=?", (vg.MONTH_NEW,))
        got = self.groups()
        self.assertEqual({u for u, g in got.items() if g == vg.MONTH_NEW}, {4, 20, 21, 23})
        self.assertEqual(got.get(24), vg.FREE)
        items = [i for i in winback.pick(self.db, NOW) if i[1] == vg.MONTH_NEW]
        order = [i[0] for i in sorted(items, key=lambda i: winback.queue_key(i, NOW[:10]))]
        self.assertEqual((set(order[:2]), order[2:]), ({4, 21}, [20, 23]))
        self.written(21, vg.LOST, days=8)                                                # прошлое письмо не мешает
        self.written(20, vg.MONTH_NEW, days=8)                                           # а это — один раз
        got = self.groups()
        self.assertEqual((got.get(21), got.get(20)), (vg.MONTH_NEW, vg.LOST))
        vd.set_open(self.db, False)
        self.assertNotIn(vg.MONTH_NEW, self.groups().values())

    def test_promised_month_is_not_spoiled_by_the_seven_days(self):
        self.people((21, ago(30), None, None, None, ago(27), None, 0), (22, ago(30), None, None, None, ago(27), None, 0))
        self.written(21, vg.MONTH_NEW, days=8)                                           # «7 дней» одобрили позже
        got = self.groups()
        self.assertEqual((got.get(21), got.get(22)), (vg.LOST, vg.WEEK))

    def test_those_who_paid_are_first_in_the_queue(self):
        items = [i for i in winback.pick(self.db, NOW) if i[1] == vg.MONTH]
        got = [i[4]["товар"] for i in sorted(items, key=lambda i: winback.queue_key(i, NOW[:10]))]
        self.assertEqual(got, ["month_paid", "month_paid", "month_tried"])

    def test_bot_writing_itself_silences_only_those_who_never_paid(self):
        with mock.patch("dashboard.vpnwinback.own_mail", lambda con: True):
            self.assertEqual({uid for uid, group in self.groups().items() if group == vg.MONTH}, {1, 7})


class GiveTest(MonthBase):
    def promised(self, uid=1, sent=ago(1), ok=1):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,0,?,?,?)", (sent[:10], uid, vg.MONTH, sent, sent, ok))
        self.db.commit()

    def paid(self, uid=1, ts=ago(0, 1), **kw):
        self.pay(uid, ts, **kw)
        self.db.commit()

    def sender(self, days, bot=None, now=NOW):
        self.bot, self.now = bot or FakeBot("Анна"), now
        return sender.Sender(self.store.db_path, {vg.BOT: self.bot}, lambda: self.now, days)

    def answers(self):
        return [p for p in self.bot.sent if "rich_message" in p]

    def test_connected_himself_before_his_hour_gets_no_letter(self):
        vid = self.db.execute("SELECT id FROM wb_variants WHERE grp=?", (vg.MONTH_NEW,)).fetchone()[0]
        self.db.execute("UPDATE wb_variants SET status='active' WHERE id=?", (vid,))
        self.people((1, ago(30), None, ago(0, 1), None, ago(27), None, 0), (2, ago(30), None, None, None, ago(27), None, 0))
        self.db.executemany("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,?,?,0,?,?,?,'10')",
                            [(NOW[:10], uid, vg.MONTH_NEW, ago(0, 5), vid, '{"имя": "Аня", "очередь": 0}') for uid in (1, 2)])
        self.db.commit()
        mine = self.sender(FakeDays())
        mine.tick(), mine.tick()
        self.assertEqual([p["chat_id"] for p in self.answers()], [2])

    def test_never_connected_who_paid_get_the_same_gift(self):
        self.written(1, vg.MONTH_NEW, days=1), self.paid()
        api = FakeDays(left=60)
        self.assertEqual(self.sender(api).tick(), 1)
        self.assertEqual(api.calls, [(1, 30, vm.LABEL)])

    def test_payment_after_the_letter_brings_the_month_and_an_answer_once(self):
        self.promised(), self.paid()
        api = FakeDays(left=60)
        mine = self.sender(api)
        self.assertEqual((mine.tick(), mine.tick()), (1, 0))
        self.assertEqual(api.calls, [(1, 30, "month_2026_12")])
        blocks = self.answers()[0]["rich_message"]["blocks"]
        self.assertEqual(blocks[0]["text"][-1], "Привет, Аня!")
        self.assertIn({"type": "bold", "text": ["21 февраля"]}, blocks[1]["text"])       # 23.12 и ещё 60 дней
        self.assertIn("С Новым годом", str(blocks))
        self.assertEqual(blocks[-1]["buttons"][0]["callback_data"], "my_key")

    def test_answer_leads_to_the_subscription_only_with_autopay(self):
        cases = ((1, "1 мес.", 1), (2, "12 мес.", 1), (3, "1 мес.", None), (4, "1 мес.", 0))      # 3 и 4 — разовые оплаты
        for uid, title, auto in cases:
            self.promised(uid), self.paid(uid, title=title, auto=auto)
        self.sender(FakeDays(left=60)).tick()
        got = {p["chat_id"]: p["rich_message"]["blocks"][-1]["buttons"] for p in self.answers()}
        for uid, _, auto in cases:
            self.assertEqual([b.get("url") for b in got[uid]], [None] + ([vg.BOT_URL + vg.START_RENEW] if auto else []))

    def test_only_a_paid_term_after_a_letter_that_could_arrive(self):
        self.promised(1), self.paid(1, ago(2))                                           # платил до письма
        self.promised(2, ok=0), self.paid(2)                                             # письмо не дошло
        self.paid(3)                                                                     # письма не было
        self.promised(4), self.paid(4, title="+1 device")                                # доплата за устройство
        self.promised(5, sent=ago(70)), self.paid(5)                                     # срока в письме нет: обещание в силе
        self.promised(6), self.paid(6, at(-1))                                           # только что: бот ещё продлевает сам
        self.promised(7)                                                                 # не платил
        self.written(8, vg.BACK, days=1), self.paid(8)                                   # другое письмо
        self.promised(9, ok=None), self.paid(9)                                          # Telegram не ответил: могло дойти
        self.promised(10), self.paid(10, title="6 мес.")
        self.db.commit()
        self.assertEqual(set(vm.due(self.db, NOW)), {5, 9, 10})
        self.assertEqual(set(vm.due(self.db, at(5))), {5, 6, 9, 10})

    def test_promise_holds_at_night_and_with_mailing_off(self):
        self.db.execute("UPDATE meta SET value='off' WHERE key='wb_send'")
        self.db.execute("UPDATE wb_variants SET status='off' WHERE grp=?", (vg.MONTH,))
        self.promised(), self.paid(ts="2026-12-24 02:50:00")
        self.assertEqual(self.sender(FakeDays(left=60), now=NIGHT).tick(), 1)

    def test_late_credit_at_night_is_told_in_the_morning(self):
        self.promised()
        self.db.execute("INSERT INTO vpn_days(user_id,label,days,state,at,until) VALUES(1,?,30,?,?,?)", (vm.LABEL, vd.GIVEN, "2026-12-24 00:30:00", ago(-60)))
        self.db.commit()
        mine = self.sender(FakeDays(), now=NIGHT)
        self.assertEqual(mine.tick(), 0)
        self.now = "2026-12-24 10:00:00"
        self.assertEqual(mine.tick(), 1)

    def test_failure_waits_shows_and_then_gives(self):
        for fail in (ApiError(0, "нет связи"), ApiError(500, "сбой"), ApiError(429, "предел"), ApiError(400, "нельзя")):
            for table in ("winback", "vpn_days", "vpn_pays", "live_payments"):
                self.db.execute("DELETE FROM " + table)
            self.promised(), self.paid()
            api = FakeDays(fail, left=60)
            mine = self.sender(api)
            self.assertEqual((mine.tick(), mine.tick()), (0, 0))
            self.assertEqual((len(api.calls), self.answers()), (1, []))
            self.assertIn("оплатил и ждёт", mine.bot_status[vg.BOT]["error"])            # и после следующей пачки писем
            api.fail, mine._months_after, self.now = None, 0, at(11)
            self.assertEqual(mine.tick(), 1)
            self.assertEqual({label for _, _, label in api.calls}, {vm.LABEL})           # та же метка: лишнего не начислится
            self.assertIsNone(mine._months_error)

    def test_one_refusal_does_not_hold_the_others(self):
        for uid in (1, 2):
            self.promised(uid), self.paid(uid, at(-60 + uid))
        api = FakeDays(left=60)
        real = api.grant
        def grant(uid, days, label):
            if uid == 1:
                raise ApiError(404, "нет такого")
            return real(uid, days, label)
        api.grant = grant
        self.assertEqual(self.sender(api).tick(), 1)
        self.assertEqual(self.answers()[0]["chat_id"], 2)

    def test_wrong_key_stops_and_says_that_people_wait(self):
        self.promised(), self.paid()
        api = FakeDays(AuthError(401, "ключ"))
        mine = self.sender(api)
        mine.tick()
        mine._months_after, self.now = 0, at(30)
        mine.tick()
        self.assertEqual(len(api.calls), 1)
        self.assertIn("оплатили", mine.bot_status[vg.BOT]["error"])
        self.assertEqual(self.sender(FakeDays(left=60), now=at(30)).tick(), 1)           # новый ключ — долг отдан

    def test_answer_is_not_repeated_but_waits_for_the_connection(self):
        for code, text, again in ((403, "Forbidden: bot was blocked by the user", False), (sender.TIMEOUT, "долго", False),
                                  (400, "Bad Request: wrong button", True), (502, "Bad Gateway", True), (0, "нет связи", True)):
            self.db.execute("DELETE FROM winback"); self.db.execute("DELETE FROM vpn_days")
            self.promised(), self.paid()
            bot = FakeBot("Анна")
            bot.call = mock.Mock(side_effect=sender.TelegramError(code, text))
            api = FakeDays(left=60)
            mine = self.sender(api, bot)
            mine.tick()
            self.assertEqual(bool(vm.untold(self.db, NOW, True)), again, code)
            self.assertEqual(len(api.calls), 1)
            self.assertEqual("ответ людям" in str(mine.bot_status[vg.BOT]["error"]), code in (400, 502))   # видно на странице
            bot.call = FakeBot("Анна").call
            mine._tell_after = 0
            self.assertEqual((mine.tick(), len(api.calls)), (int(again), 1))
            self.assertIsNone(mine._tell_error)

    def test_refused_answer_is_not_sent_to_everyone_blindly(self):
        for uid in range(1, 8):
            self.promised(uid), self.paid(uid)
        bot = FakeBot("Анна")
        bot.call = mock.Mock(side_effect=sender.TelegramError(400, "Bad Request: wrong button"))
        mine = self.sender(FakeDays(left=60), bot)
        mine.tick(), mine.tick()
        self.assertEqual(bot.call.call_count, sender.MAX_TRIES)
        self.assertEqual(len(vm.untold(self.db, NOW, True)), 7)

    def test_one_broken_person_does_not_hold_the_queue(self):
        for uid in (1, 2, 3):
            self.promised(uid), self.paid(uid, at(-60 + uid))
        api = FakeDays(left=60)
        real = api.grant
        def grant(uid, days, label):
            if uid == 1:
                raise ApiError(500, "сбой")
            return real(uid, days, label)
        api.grant = grant
        mine = self.sender(api)
        self.assertEqual(mine.tick(), 2)
        self.assertEqual({p["chat_id"] for p in self.answers()}, {2, 3})
        self.assertFalse(mine._months_down)
        for uid in (4, 5):
            self.promised(uid), self.paid(uid, at(-5))
        mine._months_after, self.now = 0, at(11)
        self.assertEqual(mine.tick(), 2)                                                 # новые — раньше того, на ком сбой
        self.assertEqual(vm.due(self.db, at(22)), [1])

    def test_when_nothing_works_we_stop_and_go_round_the_queue(self):
        for uid in range(1, 5):
            self.promised(uid), self.paid(uid, at(-60 + uid))
        api = FakeDays(ApiError(500, "сбой"))
        mine = self.sender(api)
        for step in range(3):
            mine._months_after, self.now = 0, at(11 * step)
            mine.tick()
        self.assertEqual([uid for uid, *_ in api.calls], [1, 2, 3, 4, 1, 2])

    def test_no_new_promises_while_months_cannot_be_given(self):
        vid = self.db.execute("SELECT id FROM wb_variants WHERE grp=? AND product='month_paid'", (vg.MONTH,)).fetchone()[0]
        def queue(uid):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,?,?,0,?,?,?,'10')",
                            (NOW[:10], uid, vg.MONTH, ago(0, 5), vid, '{"имя": "Аня", "товар": "month_paid"}'))
            self.db.commit()
        letters = lambda: [p["chat_id"] for p in self.answers()]   # noqa: E731
        queue(20)
        self.sender(None).tick()                                                         # ключа нет
        self.assertEqual(letters(), [])
        for uid in (1, 2):
            self.promised(uid), self.paid(uid)
        api = FakeDays(ApiError(500, "сбой"), left=60)
        mine = self.sender(api)
        mine._months(NOW, True)
        mine.tick()                                                                      # не начисляется — новым не обещаем
        self.assertEqual(letters(), [])
        api.fail, mine._months_after, self.now = None, 0, at(11)
        mine.tick(), mine.tick()
        self.assertEqual(sorted(letters()), [1, 2, 20])                                   # заработало: и ответ, и письмо

    def test_someone_with_earlier_gift_days_is_not_given_a_month_on_top(self):
        self.gave(1), self.promised(), self.paid()
        api = FakeDays()
        mine = self.sender(api)
        for _ in range(2):
            mine.tick()
            self.assertEqual(mine.bot_status[vg.BOT]["error"], sender.OVER)
        self.assertEqual((api.calls, self.answers()), ([], []))


class TextTest(MonthBase):
    def test_no_new_year_wish_after_the_holidays(self):
        self.assertIn("Новым годом", vm.letter("2027-01-10 12:00:00")["text"])
        self.assertNotIn("Новым годом", vm.letter("2027-01-11 12:00:00")["text"])

    def test_letters_open_prices_and_do_not_promise_a_month_without_payment(self):
        """Tribute спишет следующий месяц в свой срок: «второй месяц бесплатно» было бы неправдой."""
        for product, text in (("month_paid", vg.TEXTS[vg.MONTH]), ("month_tried", vg.PRODUCT_TEXTS[(vg.MONTH, "month_tried")][0])):
            self.assertIn("**ещё 30 дней**", text)
            for bad in ("бесплатно", "второй", "списан"):
                self.assertNotIn(bad, (text + vg.MONTH_BUTTON).lower())
            button = campaign.rich_message(text.replace("{имя}", "Аня"), vg.MONTH, vg.MONTH_BUTTON, product=product)["blocks"][-1]["buttons"][0]
            self.assertEqual(button["url"], vg.BOT_URL + vg.START_RENEW)

    def test_both_wait_for_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Store(os.path.join(folder, "t.db")).db
            campaign.seed(db, winback.GROUPS, NOW)
            self.assertEqual(db.execute("SELECT product, status FROM wb_variants WHERE grp=? ORDER BY 1", (vg.MONTH,)).fetchall(),
                             [("month_paid", "pending"), ("month_tried", "pending")])
            db.close()


class UpgradeTest(unittest.TestCase):
    def test_old_base_gets_the_told_column_and_keeps_gifts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "old.db")
            Store(path).db.close()
            db = sqlite3.connect(path)
            db.execute("INSERT INTO vpn_days(user_id,label,days,state,at) VALUES(1,'a',7,'given','2026-12-29 10:00:00')")
            db.execute("ALTER TABLE vpn_days DROP COLUMN told")
            db.commit(), db.close()
            store = Store(path)
            self.assertEqual(store.db.execute("SELECT user_id, told FROM vpn_days").fetchall(), [(1, None)])
            store.db.close()


if __name__ == "__main__":
    unittest.main()
