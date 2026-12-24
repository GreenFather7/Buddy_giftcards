"""Разовое письмо всем: кто в очереди, без «Одобрить» не уходит, никому дважды, отказы Telegram.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, events, oneoff, sender, web  # noqa: E402
from dashboard.store import Store  # noqa: E402
from tests import test_web  # noqa: E402

NOW = "2026-12-24 12:00:00"
ERR = sender.TelegramError


class FakeBot:
    """Вместо Telegram: запоминает, кому ушло; fail — кому чем отказать (один раз или всегда)."""

    def __init__(self, fail=None):
        self.sent, self.fail = [], dict(fail or {})

    def call(self, method, payload=None):
        chat = payload["chat_id"]
        if method == "getChat":
            return {"first_name": "Дима"}
        if chat in self.fail:
            raise self.fail[chat]
        self.sent.append((chat, payload))
        return {"message_id": len(self.sent), "rich_message": payload["rich_message"]}

    def ids(self):
        return sorted(chat for chat, _ in self.sent)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.db.executescript(events.SCHEMA)
        self.order_id = 0

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def user(self, uid, lang="ru", admin=0, reg="2026-04-02 01:36:24"):
        self.db.execute("INSERT INTO users(user_id,label,lang,reg,is_admin) VALUES(?,'',?,?,?)", (uid, lang, reg, admin))
        self.db.commit()

    def buy(self, uid, ts="2026-11-01 10:00:00", bot="stars", product="stars", rub=300):
        self.order_id += 1
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','SBP','',?,10,100,'',1,1,?)", (self.order_id, uid, ts, ts, product, rub, bot))
        self.db.commit()

    def visit(self, uid):
        self.db.execute("INSERT INTO events(bot,id,user_id,ts,kind) VALUES('stars',?,?,'2026-12-01 10:00:00','x')",
                        ("e%d" % uid, uid))
        self.db.commit()

    def look(self, uid):
        self.db.execute("INSERT INTO lookers(day,bot,product,channel,user_id,n,paid) "
                        "VALUES('2026-09-01','stars','premium','bot',?,1,0)", (uid,))
        self.db.commit()

    def people(self):
        """1 купил, 2 заходил, 3 открывал оплату, 4 молчит."""
        for uid in (1, 2, 3, 4):
            self.user(uid)
        self.buy(1)
        self.visit(2)
        self.look(3)

    def make(self, bot, now=NOW, flights=1):
        """flights=1 — ответа каждой пачки ждём сразу: проверка не зависит от скорости потоков."""
        self.clock = [now]
        made = oneoff.Oneoff(self.store.db_path, bot, lambda: self.clock[0], flights)
        self.addCleanup(made.close)
        return made

    def decide(self, action, now=NOW):
        oneoff.decide(self.db, action, now)
        self.db.commit()

    def run_all(self, letter, times=5):
        for _ in range(times):
            letter.tick()


class Audience(Base):
    def test_counts_people_but_sends_nothing_before_approval(self):
        self.people()
        bot = FakeBot()
        letter = self.make(bot)
        self.run_all(letter)
        self.assertEqual(bot.sent, [])
        out = oneoff.report(self.db, NOW)
        self.assertEqual((out["state"], out["main"]["total"], out["rest"]["total"]), ("pending", 3, 1))
        self.assertEqual([w["total"] for w in out["waves"]], [1, 1, 1])

    def test_skips_admins_english_strange_ids_and_those_who_blocked_this_bot(self):
        self.people()
        self.user(5, admin=1)
        self.user(6, lang="en")
        self.user(1234567890123456)
        self.user(7)
        self.user(8)
        for uid in (5, 6, 7, 8, 1234567890123456):
            self.buy(uid)
        for uid, reason in ((7, "second"), (8, "steam_first")):     # 7 закрыл бота звёзд, 8 — только Steam-бота
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES('2026-12-20',?,?,0,?,?,0)",
                            (uid, reason, NOW, NOW))
        self.db.commit()
        letter = self.make(FakeBot())
        letter.tick()
        queued = [r[0] for r in self.db.execute("SELECT user_id FROM oneoff ORDER BY user_id")]
        self.assertEqual(queued, [1, 2, 3, 8])

    def test_waits_a_day_after_a_letter_of_another_project(self):
        """GPT и VPN — другие проекты: их письмо и это в один день не приходят. Письма самого бота звёзд не мешают."""
        self.people()
        for uid, reason, sent, ok in ((1, "vpn_back", "2026-12-24 09:00:00", 1), (2, "gpt_limit", "2026-12-23 11:00:00", 1),
                                      (3, "vpn_past", "2026-12-24 09:00:00", 0), (4, "second", "2026-12-24 09:00:00", 1)):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,0,?,?,?)",
                            (sent[:10], uid, reason, sent, sent, ok))
        self.db.commit()
        self.decide("start")
        self.decide("rest")
        bot = FakeBot()
        letter = self.make(bot)
        self.run_all(letter)
        self.assertEqual(bot.ids(), [2, 3, 4])
        self.clock[0] = "2026-12-25 10:00:00"                    # сутки прошли — пришло и ему
        self.run_all(letter)
        self.assertEqual(bot.ids(), [1, 2, 3, 4])

    def test_repeated_record_of_the_same_person_counts_once(self):
        self.people()
        self.user(1)
        self.user(4)
        letter = self.make(FakeBot())
        letter.tick()
        out = oneoff.report(self.db, NOW)
        self.assertEqual((out["main"]["total"], out["rest"]["total"]), (3, 1))


class Sending(Base):
    def test_after_approval_buyers_go_first_and_silent_wait_for_their_own_button(self):
        self.people()
        bot = FakeBot()
        letter = self.make(bot)
        letter.tick()
        self.decide("start")
        with mock.patch.object(oneoff, "BATCH", 1):              # по одному: внутри пачки письма уходят одновременно
            self.run_all(letter)
        self.assertEqual([chat for chat, _ in bot.sent], [1, 2, 3])
        out = oneoff.report(self.db, NOW)
        self.assertEqual((out["state"], out["main"]["sent"], out["main"]["ok"]), ("done", 3, 3))
        self.decide("rest")
        self.run_all(letter)
        self.assertEqual(bot.ids(), [1, 2, 3, 4])
        self.run_all(letter)
        self.assertEqual(len(bot.sent), 4)                       # никому дважды

    def test_same_day_as_a_regular_letter_is_fine(self):
        self.people()
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES('2026-12-24',1,'second',0,?,?,1)",
                        (NOW, NOW))
        self.db.commit()
        bot = FakeBot()
        letter = self.make(bot)
        self.decide("start")
        self.run_all(letter)
        self.assertIn(1, bot.ids())

    def test_people_who_came_before_approval_are_added(self):
        self.people()
        letter = self.make(FakeBot())
        letter.tick()
        self.user(9)
        self.buy(9)
        self.decide("start")
        self.run_all(letter)
        self.assertEqual(oneoff.report(self.db, NOW)["main"]["total"], 4)

    def test_pause_night_and_new_year_stop_it(self):
        self.people()
        bot = FakeBot()
        letter = self.make(bot)
        letter.tick()
        self.decide("start")
        self.clock[0] = "2026-12-24 23:10:00"
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "hours"))
        self.decide("pause")
        self.clock[0] = NOW
        self.run_all(letter)
        self.assertEqual((bot.sent, oneoff.report(self.db, NOW)["state"]), ([], "paused"))
        self.decide("start")
        self.clock[0] = "2027-01-02 12:00:00"
        self.run_all(letter)
        self.assertEqual((bot.sent, oneoff.report(self.db, "2027-01-02 12:00:00")["state"]), ([], "over"))
        with self.assertRaises(ValueError):
            oneoff.decide(self.db, "start", "2027-01-02 12:00:00")

    def test_silent_need_a_started_letter_and_unknown_action_is_refused(self):
        self.people()
        for action in ("rest", "delete", None):
            with self.assertRaises(ValueError):
                oneoff.decide(self.db, action, NOW)


class Refusals(Base):
    def started(self, fail, extra=()):
        self.people()
        for uid in extra:
            self.user(uid)
            self.buy(uid)
        bot = FakeBot(fail)
        letter = self.make(bot)
        self.decide("start")
        return bot, letter

    def row(self, uid):
        return self.db.execute("SELECT sent IS NOT NULL, ok FROM oneoff WHERE user_id=?", (uid,)).fetchone()

    def test_blocked_is_marked_and_others_get_the_letter(self):
        bot, letter = self.started({1: ERR(403, "Forbidden: bot was blocked by the user")})
        self.run_all(letter)
        self.assertEqual((bot.ids(), self.row(1)), ([2, 3], (1, 0)))
        main = oneoff.report(self.db, NOW)["main"]
        self.assertEqual((main["sent"], main["ok"], main["gone"]), (3, 2, 1))

    def test_no_answer_in_time_is_never_sent_again(self):
        bot, letter = self.started({1: ERR(sender.TIMEOUT, "Telegram не ответил вовремя")})
        self.run_all(letter)
        bot.fail.clear()
        self.run_all(letter)
        self.assertNotIn(1, bot.ids())
        self.assertEqual(self.row(1), (1, None))

    def test_one_lost_connection_does_not_hold_the_others(self):
        bot, letter = self.started({2: ERR(0, "нет связи с Telegram")})
        self.assertTrue(letter.tick())
        self.assertEqual((letter.status["state"], self.row(2), bot.ids()), ("sending", (0, None), [1, 3]))
        self.assertLess(letter.paused_until, time.time())
        bot.fail.clear()
        self.run_all(letter)
        self.assertEqual(bot.ids(), [1, 2, 3])

    def test_telegram_down_pauses_instead_of_burning_the_queue(self):
        down = ERR(502, "Bad Gateway")
        bot, letter = self.started({uid: down for uid in (1, 2, 3)})
        letter.tick()
        self.assertEqual((letter.status["state"], [self.row(uid) for uid in (1, 2, 3)]), ("error", [(1, None)] * 3))
        self.assertGreater(letter.paused_until - time.time(), 30)

    def test_unexpected_failure_keeps_the_answers_of_the_rest(self):
        bot, letter = self.started({1: RuntimeError("что угодно")})
        self.run_all(letter)
        self.assertEqual((bot.ids(), self.row(1), self.row(2)), ([2, 3], (1, None), (1, 1)))

    def test_several_batches_in_flight_lose_nobody_even_on_pause(self):
        """Много медленных писем, часть отказов, пауза посреди отправки: каждому ровно одно, счёт сходится."""
        for uid in range(1, 301):
            self.user(uid)
            self.buy(uid)
        bot = FakeBot({uid: ERR(403, "blocked") for uid in range(10, 301, 10)})
        plain, busy, gate = bot.call, [], threading.Event()

        def slow(method, payload=None):
            gate.wait(10)                                        # пока не открыли — все письма «в пути»
            time.sleep(payload["chat_id"] % 5 / 500)
            if payload["chat_id"] == 177 and not busy:
                busy.append(1)
                raise ERR(429, "Too Many Requests", 0)
            return plain(method, payload)

        bot.call = slow
        letter = self.make(bot, flights=4)
        self.decide("start")
        for _ in range(3):
            letter.tick()
        self.assertEqual((len(letter._flight), bot.sent), (3, []))
        self.decide("pause")
        gate.set()
        while letter.tick():
            time.sleep(0.01)
        self.assertEqual(letter._flight, [])
        letter.tick()
        self.assertEqual(len(bot.sent), 54)                      # три пачки без закрывших бота; на паузе новых нет
        self.decide("start")
        for _ in range(400):
            letter.paused_until = 0
            letter.tick()
            time.sleep(0.002)
        main = oneoff.report(self.db, NOW)["main"]
        self.assertEqual((main["total"], main["sent"], main["ok"], main["gone"]), (300, 300, 270, 30))
        self.assertEqual((len(bot.sent), len(set(bot.ids()))), (270, 270))
        self.assertEqual(letter.status["state"], "done")

    def test_crash_between_sending_and_saving_does_not_repeat(self):
        self.people()
        bot = FakeBot()
        letter = self.make(bot)
        letter.tick()
        self.decide("start")
        letter._claim(NOW)                                       # пачку взяли — и процесс упал
        again = self.make(bot)
        self.run_all(again)
        self.assertEqual(bot.sent, [])

    def test_too_many_requests_waits_slows_down_and_returns_people(self):
        bot, letter = self.started({1: ERR(429, "Too Many Requests", 30)})
        pace = letter.period
        letter.tick()
        self.assertEqual(self.row(1), (0, None))
        self.assertGreater(letter.period, pace)
        self.assertGreater(letter.paused_until - time.time(), 20)
        bot.fail.clear()
        letter.paused_until = 0
        self.run_all(letter)
        self.assertEqual(bot.ids(), [1, 2, 3])

    def test_no_connection_and_bad_token_return_people(self):
        for exc in (ERR(0, "нет связи с Telegram"), ERR(401, "Unauthorized")):
            with self.subTest(exc.code):
                self.tearDown()
                self.setUp()
                bot, letter = self.started({uid: exc for uid in (1, 2, 3)})
                letter.tick()
                self.assertEqual([self.row(uid) for uid in (1, 2, 3)], [(0, None)] * 3)
                self.assertEqual((letter.status["state"], bot.sent), ("error", []))
                self.assertEqual(oneoff.report(self.db, NOW)["main"]["sent"], 0)

    def test_rejected_message_stops_everything_but_one_odd_chat_does_not(self):
        bad = ERR(400, "Bad Request: wrong file identifier")
        bot, letter = self.started({uid: bad for uid in (1, 2, 3)})
        letter.tick()
        self.assertEqual([self.row(uid) for uid in (1, 2, 3)], [(0, None)] * 3)
        self.assertEqual(letter.status["state"], "error")
        self.tearDown()
        self.setUp()
        bot, letter = self.started({2: bad})
        self.run_all(letter)
        self.assertEqual((bot.ids(), self.row(2)), ([1, 3], (1, 0)))


class Letter(Base):
    def test_letter_is_the_approved_one(self):
        rich = oneoff.message("Аня")["rich_message"]
        self.assertEqual([b["type"] for b in rich["blocks"]], ["animation", "heading", "paragraph", "buttons"])
        (button,) = rich["blocks"][-1]["buttons"]
        self.assertEqual((button["callback_data"], button["style"]), ("MENU_BUY_PREMIUM", "success"))
        self.assertIn(campaign.PREMIUM_EMOJI, campaign.emoji_ids(button))
        self.assertIn("Привет, Аня!", str(rich["blocks"][1]["text"]))
        self.assertIn("Привет!", str(oneoff.message(None)["rich_message"]["blocks"][1]["text"]))
        self.assertNotIn("{имя}", str(oneoff.message(None)))

    def test_name_from_profile_is_used(self):
        self.people()
        self.db.execute("INSERT INTO people(user_id,username,name,search,fetched) VALUES(1,'','Аня Петрова','',0)")
        self.db.commit()
        bot = FakeBot()
        letter = self.make(bot)
        self.decide("start")
        self.run_all(letter)
        texts = {chat: str(p["rich_message"]["blocks"][1]["text"]) for chat, p in bot.sent}
        self.assertIn("Привет, Аня!", texts[1])
        self.assertIn("Привет!", texts[2])

    def test_sample_goes_to_the_owner_and_marks_nobody(self):
        self.people()
        bot = FakeBot()
        letter = self.make(bot)
        letter.tick()
        problem, note = letter.test(777)
        self.assertIsNone(problem)
        self.assertIn("пример", note)
        self.assertEqual(bot.ids(), [777])
        self.assertEqual(oneoff.report(self.db, NOW)["main"]["sent"], 0)
        problem, _ = self.make(FakeBot({777: ERR(403, "x")})).test(777)
        self.assertIn("Старт", problem)


class Result(Base):
    def test_counts_premium_bought_after_the_letter(self):
        self.people()
        for i in range(14):                                      # до письма: 14 за неделю, и ещё одна утром
            self.buy(100 + i, "2026-12-20 10:00:00", product="premium")
        letter = self.make(FakeBot())
        self.decide("start")
        self.run_all(letter)
        self.buy(2, "2026-12-24 13:00:00", product="premium", rub=1500)
        self.buy(3, "2026-12-24 13:00:00", product="stars")
        self.buy(1, "2026-12-24 11:00:00", product="premium")    # до письма — не считаем
        out = oneoff.report(self.db, "2026-12-24 18:00:00")
        self.assertEqual((out["bought"]["people"], out["bought"]["rub"], out["bought"]["usual_day"]), (1, 1500, 2.1))

    def test_no_table_yet_means_no_card(self):
        self.assertIsNone(oneoff.report(self.db, NOW))


class Page(test_web.WebTest):
    """Решения о письме принимает только вошедший владелец; без токена бота письма нет."""

    def setUp(self):
        super().setUp()
        self.letter = oneoff.Oneoff(self.store.db_path, FakeBot(), lambda: NOW)
        self.addCleanup(self.letter.close)

    def attach(self):
        self.syncer.oneoff = self.letter
        self.server.RequestHandlerClass = web.make_handler(test_web.Config(self.password), self.store, self.syncer)

    def state(self):
        row = self.store.db.execute("SELECT value FROM meta WHERE key='oneoff_state'").fetchone()
        return row and row[0]

    def test_only_the_owner_starts_it(self):
        self.attach()
        status, _, _ = self.call("POST", "/api/winback/oneoff", {"action": "start"})
        self.assertEqual((status, self.state()), (401, None))
        cookie = {"Cookie": self.login()[3]}
        status, _, _ = self.call("POST", "/api/winback/oneoff", {"action": "nonsense"}, cookie)
        self.assertEqual((status, self.state()), (400, None))
        self.store.now = lambda: NOW
        self.attach()
        status, _, _ = self.call("POST", "/api/winback/oneoff", {"action": "start"}, cookie)
        self.assertEqual((status, self.state()), (200, "on"))
        status, _, body = self.call("POST", "/api/winback/test", {"oneoff": True, "chat_id": "777"}, cookie)
        self.assertIn(status, (200, 400))                        # обычной рассылки в этой проверке нет

    def test_without_token_there_is_nothing_to_start(self):
        cookie = {"Cookie": self.login()[3]}
        status, _, _ = self.call("POST", "/api/winback/oneoff", {"action": "start"}, cookie)
        self.assertEqual((status, self.state()), (400, None))


if __name__ == "__main__":
    unittest.main()
