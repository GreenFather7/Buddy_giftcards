"""Новогоднее письмо GPT-бота: кому, когда, какой текст, что без «Одобрить» не уходит и как считаем пользу.

Запуск: python3 -m unittest tests.test_newyear
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, gptjourney, gptpeople, newyear, oneoff, sender, web  # noqa: E402
from tests import test_oneoff, test_web  # noqa: E402

EVE = "2026-12-30 23:30:00"
MORNING, NOON, EVENING = "2026-12-31 11:00:00", "2026-12-31 12:00:00", "2026-12-31 16:00:00"
FakeBot, ERR = test_oneoff.FakeBot, sender.TelegramError
PEOPLE = range(1, 41)


class Base(test_oneoff.Base):
    def setUp(self):
        super().setUp()
        self.db.executescript(gptjourney.SCHEMA + gptpeople.SCHEMA)

    def person(self, uid, requests=0, blocked=None, name=None):
        self.db.execute("INSERT INTO gpt_journey(user_id,requests,blocked,updated) VALUES(?,?,?,'x')", (uid, requests, blocked))
        self.db.execute("INSERT INTO gpt_people(user_id,name,updated) VALUES(?,?,'x')", (uid, name))
        self.db.commit()

    def crowd(self):
        for uid in PEOPLE:
            self.person(uid)

    def make(self, bot, now=EVE, flights=1):
        self.clock = [now]
        made = newyear.NewYear(self.store.db_path, bot, lambda: self.clock[0], flights)
        self.addCleanup(made.close)
        return made

    def decide(self, action, now=EVE):
        newyear.decide(self.db, action, now)
        self.db.commit()

    def half(self, wave):
        return sorted(uid for uid in PEOPLE if (campaign.unit(uid, newyear.SALT) < 0.5) == (wave == 1))

    def letter_to(self, winback_at, uid=1, reason="second"):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,0,?,?,1)",
                        (winback_at[:10], uid, reason, winback_at, winback_at))
        self.db.commit()


class Audience(Base):
    def test_nothing_goes_without_approval(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot, NOON)
        self.run_all(letter)
        out = newyear.report(self.db, NOON, letter.status)
        self.assertEqual((bot.sent, out["state"], out["main"]["total"]), ([], "pending", len(PEOPLE)))
        self.assertEqual([w["total"] for w in out["waves"]], [len(self.half(1)), len(self.half(2))])

    def test_skips_blocked_admins_and_english(self):
        for uid in (1, 2, 3, 4):
            self.person(uid, blocked="2026-12-01 10:00:00" if uid == 1 else None)
        self.user(2, admin=1)
        self.user(3, lang="en")
        letter = self.make(FakeBot())
        letter.tick()
        self.assertEqual(self.db.execute("SELECT user_id FROM newyear").fetchall(), [(4,)])

    def test_no_gpt_data_yet_is_not_an_error(self):
        self.db.execute("DROP TABLE gpt_journey")
        letter = self.make(FakeBot())
        letter.tick()
        self.assertEqual((letter.status["state"], newyear.report(self.db, EVE)["state"]), ("pending", "counting"))
        self.assertIsNone(letter.test(777)[0])

    def test_newcomers_before_approval_are_added_once(self):
        self.crowd()
        letter = self.make(FakeBot())
        letter.tick()
        self.person(100)
        self.decide("start")
        letter.tick()
        self.assertEqual(newyear.report(self.db, EVE)["main"]["total"], len(PEOPLE) + 1)
        self.person(101)
        letter.tick()
        self.assertEqual(newyear.report(self.db, EVE)["main"]["total"], len(PEOPLE) + 1)


class Schedule(Base):
    def test_halves_go_at_eleven_and_at_four_each_person_once(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot)
        self.decide("start")
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "hours"))
        self.clock[0] = "2026-12-31 10:59:59"
        self.run_all(letter)
        self.assertEqual(bot.sent, [])
        self.clock[0] = MORNING
        self.run_all(letter)
        self.assertEqual((bot.ids(), letter.status["state"]), (self.half(1), "soon"))
        self.assertEqual(newyear.report(self.db, NOON, letter.status)["state"], "on")
        self.clock[0] = EVENING
        self.run_all(letter)
        self.assertEqual((bot.ids(), letter.status["state"]), (sorted(PEOPLE), "done"))
        self.run_all(letter)
        self.assertEqual(len(bot.sent), len(PEOPLE))

    def test_late_approval_sends_both_halves_and_after_eleven_nothing(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot, "2026-12-31 18:00:00")
        self.decide("start", "2026-12-31 18:00:00")
        self.run_all(letter)
        self.assertEqual(bot.ids(), sorted(PEOPLE))
        with self.assertRaises(ValueError):
            self.decide("start", "2026-12-31 23:00:00")

    def test_stops_at_eleven_in_the_evening(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot, "2026-12-31 23:00:00")
        self.decide("start")
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "over"))
        self.assertEqual(newyear.report(self.db, "2026-12-31 23:00:00")["state"], "over")

    def test_pause_holds_and_continue_finishes(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot, NOON)
        with self.assertRaises(ValueError):
            self.decide("pause")
        self.decide("start")
        self.decide("pause")
        self.run_all(letter)
        self.assertEqual((bot.sent, newyear.report(self.db, NOON)["state"]), ([], "paused"))
        self.decide("start")
        self.run_all(letter)
        self.assertEqual(bot.ids(), self.half(1))

    def test_waits_a_day_after_a_letter_of_another_bot(self):
        uid = self.half(1)[0]
        self.crowd()
        self.letter_to("2026-12-30 15:00:00", uid)
        bot = FakeBot()
        letter = self.make(bot, MORNING)
        self.decide("start")
        self.run_all(letter)
        self.assertNotIn(uid, bot.ids())
        self.clock[0] = "2026-12-31 15:00:01"
        self.run_all(letter)
        self.assertEqual(bot.ids(), self.half(1))

    def test_waits_a_day_after_premium_and_raffle_letters(self):
        self.crowd()
        a, b = self.half(1)[:2]
        bot = FakeBot()
        letter = self.make(bot, MORNING)
        self.db.execute("INSERT INTO oneoff(user_id,wave,sent,ok) VALUES(?,1,'2026-12-30 19:00:00',1)", (a,))
        self.db.execute("INSERT INTO raffle_letters(user_id,day,tickets,control,at,sent,ok) "
                        "VALUES(?,'2026-12-30',2,0,'2026-12-30 19:00:00','2026-12-30 19:00:00',1)", (b,))
        self.db.commit()
        self.decide("start")
        self.run_all(letter)
        self.assertEqual(bot.ids(), self.half(1)[2:])
        self.clock[0] = "2026-12-31 19:00:01"
        self.run_all(letter)
        self.assertEqual(bot.ids(), sorted(PEOPLE))

    def test_blocked_is_marked_and_queue_is_its_own(self):
        self.crowd()
        uid = self.half(1)[0]
        bot = FakeBot({uid: ERR(403, "Forbidden: bot was blocked by the user")})
        letter = self.make(bot, NOON)
        self.decide("start")
        self.run_all(letter)
        main = newyear.report(self.db, NOON)["main"]
        self.assertEqual((main["gone"], main["ok"]), (1, len(self.half(1)) - 1))
        self.assertIsNone(self.db.execute("SELECT value FROM meta WHERE key='oneoff_state'").fetchone())

    def test_too_many_requests_returns_people_to_the_queue(self):
        self.crowd()
        uid = self.half(1)[0]
        bot = FakeBot({uid: ERR(429, "Too Many Requests", 5)})
        letter = self.make(bot, NOON)
        self.decide("start")
        letter.tick()
        bot.fail.clear()
        letter.paused_until = 0
        self.run_all(letter)
        self.assertEqual(bot.ids(), self.half(1))


class Letter(Base):
    def text(self, name, requests):
        return [b["text"] for b in newyear.message(name, requests)["rich_message"]["blocks"] if "text" in b]

    def test_first_line_is_about_the_person(self):
        head, thanks, offer = self.text("Аня", 22)
        self.assertEqual(head[1], " С наступающим, Аня!")
        self.assertEqual([p["text"] for p in offer if isinstance(p, dict)], [["Дед Мороз, Снегурочка или Санта-Клаус"]])
        self.assertIn("22 раза", str(thanks))
        self.assertIn("заглядывали", str(self.text("Аня", 4)[1]))
        self.assertIn("ещё толком не поговорили", str(self.text(None, None)[1]))
        self.assertEqual(self.text(None, 0)[0][1], " С наступающим!")

    def test_plural(self):
        self.assertEqual([newyear.times(n) for n in (5, 11, 12, 21, 22, 112, 264, 1003)],
                         ["5 раз", "11 раз", "12 раз", "21 раз", "22 раза", "112 раз", "264 раза", "1\u00a0003 раза"])

    def test_blocks_button_and_no_prices(self):
        blocks = newyear.message("Аня", 22)["rich_message"]["blocks"]
        self.assertEqual([b["type"] for b in blocks], ["animation", "heading", "paragraph", "paragraph", "buttons"])
        (button,) = blocks[-1]["buttons"]
        self.assertEqual(button["callback_data"], "sh:greeting")
        self.assertNotIn("₽", str(blocks))
        self.assertNotIn("**", str(blocks))

    def test_card_shows_the_offer_without_markup(self):
        self.crowd()
        self.make(FakeBot(), EVE).tick()
        card = newyear.report(self.db, EVE)
        self.assertEqual(card["text"], newyear.TEXT.replace("**", ""))
        self.assertNotIn("**", card["text"] + card["thanks"])

    def test_names_and_counts_come_from_the_bot_data(self):
        uid = self.half(1)[0]
        self.person(uid, 37, name="Оля Иванова")
        bot = FakeBot()
        letter = self.make(bot, NOON)
        self.decide("start")
        self.run_all(letter)
        sent = str(bot.sent[0][1])
        self.assertIn("С наступающим, Оля!", sent)
        self.assertIn("37 раз", sent)

    def test_sample_to_the_owner_marks_nobody(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot)
        letter.tick()
        self.assertIsNone(letter.test(777)[0])
        self.assertIn("С наступающим, Дима!", str(bot.sent[0][1]))
        self.assertEqual(newyear.report(self.db, EVE)["main"]["sent"], 0)


class Result(Base):
    def test_compares_the_half_with_the_letter_to_the_half_without(self):
        self.crowd()
        letter = self.make(FakeBot(), MORNING)
        self.decide("start")
        self.run_all(letter)
        self.assertIsNone(newyear.report(self.db, "2026-12-31 11:30:00")["effect"])
        first, second = self.half(1), self.half(2)
        for i, (uid, at) in enumerate([(first[0], "11:30"), (first[1], "12:00"), (second[0], "12:10"), (second[1], "17:00")]):
            self.db.execute("INSERT INTO gpt_gens(user_id,started_raw,task,model,day,at) VALUES(?,?,'chat','m','2026-12-31',?)",
                            (uid, str(i), "2026-12-31 %s:00" % at))
        self.db.execute("INSERT INTO gpt_pays VALUES('a',?,'2026-12-31 13:00:00',299,'Plus')", (first[0],))
        self.db.execute("INSERT INTO gpt_pays VALUES('b',?,'2026-12-29 13:00:00',19,'x')", (second[0],))
        self.db.commit()
        self.clock[0] = EVENING
        self.run_all(letter)
        out = newyear.report(self.db, "2026-12-31 20:00:00")
        self.assertEqual((out["effect"]["from"], out["effect"]["to"]), ("11:00", "16:00"))
        self.assertEqual([(h["did"], h["paid"]) for h in out["effect"]["halves"]], [(2, 1), (1, 0)])
        self.assertEqual((out["bought"]["people"], out["bought"]["rub"], out["bought"]["usual_day"]), (1, 299, 0.1))


class OtherLetters(Base):
    def test_vpn_letter_waits_a_day_after_ours(self):
        sender.Sender(self.store.db_path, {}, lambda: NOON).db.close()
        sql = "SELECT %s FROM winback w WHERE w.user_id=1" % sender.ONEOFF_SQL
        self.letter_to("2026-12-31 12:00:00", 1, "vpn_back")
        since = sender.apart_since(NOON)
        self.assertEqual(self.db.execute(sql, (since, since)).fetchone(), (0,))
        self.db.execute("INSERT INTO newyear(user_id,wave,sent,ok) VALUES(1,1,?,1)", (MORNING,))
        self.db.commit()
        self.assertEqual(self.db.execute(sql, (since, since)).fetchone(), (1,))


class Page(test_web.WebTest):
    def test_only_the_owner_decides(self):
        letter = newyear.NewYear(self.store.db_path, FakeBot(), lambda: EVE)
        self.addCleanup(letter.close)
        self.store.now = lambda: EVE
        state = lambda: oneoff._meta(self.store.db, "newyear_state")  # noqa: E731
        cookie = {"Cookie": self.login()[3]}
        status, _, _ = self.call("POST", "/api/winback/newyear", {"action": "start"}, cookie)
        self.assertEqual((status, state()), (400, None))                 # нет токена GPT-бота
        self.syncer.newyear = letter
        self.server.RequestHandlerClass = web.make_handler(test_web.Config(self.password), self.store, self.syncer)
        self.assertEqual((self.call("POST", "/api/winback/newyear", {"action": "start"})[0], state()), (401, None))
        cookie = {"Cookie": self.login()[3]}
        self.assertEqual((self.call("POST", "/api/winback/newyear", {"action": "rest"}, cookie)[0], state()), (400, None))
        self.assertEqual((self.call("POST", "/api/winback/newyear", {"action": "start"}, cookie)[0], state()), (200, "on"))


if __name__ == "__main__":
    unittest.main()
