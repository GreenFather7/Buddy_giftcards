"""Рассылки без глупостей: своё время каждого, никаких повторов, тот же текст — не тому же человеку.

Запуск: python3 -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, sender, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

DAY = "2026-12-16"
PICKED = DAY + " 10:00:30"
T = datetime(2026, 12, 16, 10, 0, 30)


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


class FakeBot:
    def __init__(self, fail=None):
        self.sent, self.fail = [], fail or {}

    def call(self, method, payload=None):
        chat = payload["chat_id"]
        if chat in self.fail:
            raise self.fail[chat]
        self.sent.append(payload)
        return {"message_id": len(self.sent)}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.next_id = 1
        campaign.seed(self.db, winback.GROUPS, ago(100))
        self.vid = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "second")
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def buy(self, user, ts, bot="stars", product="stars"):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','SBP','',300,10,100,'',1,1,?)", (self.next_id, user, ts, ts, product, bot))
        self.next_id += 1
        self.db.commit()

    def queue(self, user, hour="17", control=0, day=DAY, at=PICKED):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour,hour_arm) "
                        "VALUES(?,?,?,?,?,?,?,?,?)", (day, user, "second", control, at, None if control else self.vid,
                                                      json.dumps({"звёзды": "500"}), hour, "own"))
        self.db.commit()

    def sender(self, bot, now):
        s = sender.Sender(self.store.db_path, bot, lambda: now)
        s.stop_event.wait = lambda seconds: None
        return s

    def row(self, user, day=DAY):
        return self.db.execute("SELECT sent, ok, skipped, error FROM winback WHERE day=? AND user_id=?", (day, user)).fetchone()


class OwnTimeTest(Base):
    def test_his_usual_hour_and_never_at_night(self):
        self.assertEqual(campaign.send_hour({21: 3, 13: 1}), 21)                   # чаще всего платит в 21
        self.assertEqual(campaign.send_hour({20: 1, 21: 1, 13: 1}, last_hour=21), 21)   # 20 и 21 — одна привычка
        self.assertEqual(campaign.send_hour({14: 1}), 14)                          # одна покупка — её час
        self.assertEqual(campaign.send_hour({23: 2}), 22)                          # поздно вечером — в 22
        self.assertEqual(campaign.send_hour({0: 1, 1: 1}), 22)                     # после полуночи — накануне в 22
        self.assertEqual(campaign.send_hour({4: 2}), 10)                           # под утро — в 10
        self.assertEqual(campaign.send_hour({}), 17)

    def test_usual_hour_counts_purchases_in_every_bot(self):
        self.buy(1, ago(40)[:11] + "21:10:00")
        self.buy(1, ago(30)[:11] + "21:40:00", bot="steam", product="steam")
        self.buy(1, ago(20)[:11] + "12:00:00", bot="gram", product="topup")
        self.assertEqual(winback.usual_hours(self.db, [1]), {1: 21})

    def test_pick_at_ten_gives_everyone_an_hour_mostly_his_own(self):
        for u in range(1, 201):
            self.buy(u, ago(25)[:11] + "19:30:00")
        self.assertEqual(winback.assign(self.db, DAY + " 09:59:00"), 0)            # выбор — с 10:00
        self.assertGreater(winback.assign(self.db, PICKED), 150)
        rows = self.db.execute("SELECT hour_arm, hour, COUNT(*) FROM winback GROUP BY 1, 2").fetchall()
        by = {(arm, hour): n for arm, hour, n in rows}
        self.assertGreater(by.get(("own", "19"), 0), by.get(("17", "17"), 0))     # почти всем — своё время
        self.assertGreater(by.get(("17", "17"), 0), 0)                             # части — 17:00, для сравнения
        self.assertEqual(set(by), {("own", "19"), ("17", "17")})
        control = self.db.execute("SELECT COUNT(*) FROM winback WHERE control=1 AND hour IS NOT NULL").fetchone()[0]
        self.assertGreater(control, 0)                                             # у контроля тоже свой час


class SendTest(Base):
    def test_each_one_gets_it_at_his_hour(self):
        self.queue(1, hour="20")
        self.queue(2, hour="11")
        bot = FakeBot()
        self.assertEqual(self.sender(bot, DAY + " 12:00:00").tick(), 1)            # 11-му — уже, 20-му — ещё рано
        self.assertEqual([m["chat_id"] for m in bot.sent], [2])
        self.assertEqual(self.sender(bot, DAY + " 20:05:00").tick(), 1)
        self.assertEqual([m["chat_id"] for m in bot.sent], [2, 1])

    def test_bought_before_his_hour_is_not_written_and_not_counted(self):
        self.queue(1, hour="20")
        self.queue(2, hour="20", control=1)
        self.queue(3, hour="20", control=1)
        self.buy(1, DAY + " 15:00:00")                                             # купил сам до своего часа
        self.buy(2, DAY + " 16:00:00")
        bot = FakeBot()
        self.assertEqual(self.sender(bot, DAY + " 20:01:00").tick(), 0)
        self.assertEqual(bot.sent, [])
        self.assertEqual(self.row(1)[2], 1)                                        # не писали и не считаем
        self.assertEqual((self.row(2)[2], self.row(3)[2]), (1, 0))                 # с контролем — так же

    def test_never_twice_in_a_week_even_if_something_went_wrong(self):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,sent,ok) VALUES(?,?,?,?,?,?,?,?)",
                        ("2026-12-13", 1, "rhythm", 0, ago(3), self.vid, ago(3), 1))
        self.queue(1)                                                              # как будто выбрали снова
        bot = FakeBot()
        self.sender(bot, DAY + " 18:00:00").tick()
        self.assertEqual(bot.sent, [])
        self.assertIn("не повторяем", self.row(1)[3])

    def test_letter_a_week_ago_later_in_the_day_makes_the_new_one_wait(self):
        """24.12 писали в 18:30, 31.12 выбрали на 17: письмо ждёт 18:30, а не пропадает — и других не держит."""
        old = "2026-12-09"
        busy = range(1, sender.BATCH + 6)
        self.db.executemany("INSERT INTO winback(day,user_id,reason,control,at,variant,sent,ok) VALUES(?,?,'rhythm',0,?,?,?,1)",
                            [(old, uid, old + " 10:00:00", self.vid, old + " 18:30:00") for uid in busy])
        for uid in (*busy, 500):
            self.queue(uid)
        self.db.execute("UPDATE winback SET at=? WHERE day=?", (PICKED, DAY)); self.db.commit()
        bot = FakeBot()
        s = self.sender(bot, DAY + " 18:00:00")
        s.tick()
        self.assertEqual([p["chat_id"] for p in bot.sent], [500])
        self.assertEqual(self.row(1), (None, None, None, None))                    # не отменено
        for _ in range(3):
            s.tick(DAY + " 18:31:00")
        self.assertEqual({p["chat_id"] for p in bot.sent}, {*busy, 500})
        self.assertTrue(campaign.safety(self.db, DAY + " 19:00:00")["ok"])         # чаще раза в неделю никому не написали

    def test_no_answer_from_telegram_counts_as_sent(self):
        self.queue(1)
        bot = FakeBot({1: sender.TelegramError(sender.TIMEOUT, "Telegram не ответил вовремя")})
        s = self.sender(bot, DAY + " 18:00:00")
        self.assertEqual(s.tick(), 1)
        sent, ok, _, _ = self.row(1)
        self.assertIsNotNone(sent)                                                 # могло дойти — второй раз не шлём
        self.assertIsNone(ok)
        bot.fail = {}
        self.assertEqual(s.tick(DAY + " 18:01:00"), 0)
        self.assertEqual(bot.sent, [])


class SameTextTest(Base):
    def test_same_person_gets_another_text_while_there_is_one(self):
        other = campaign.propose(self.db, "second", "Привет, {имя}!\nДругой текст про **{звёзды}**.", "Купить звёзды",
                                 "тест", "manual", PICKED)
        campaign.decide(self.db, other, "approve", PICKED)
        fit = [v for v in campaign.variants(self.db) if v["grp"] == "second" and v.get("product") in (None, "stars")]
        params = {"звёзды": "500", "товар": "stars"}
        for uid in range(1, 30):
            first = campaign.variant_for(uid, DAY, "second", params, fit, {})
            again = campaign.variant_for(uid, DAY, "second", params, fit, {}, seen={first})
            self.assertNotEqual(first, again)
        only = [fit[0]]
        self.assertEqual(campaign.variant_for(1, DAY, "second", params, only, {}, seen={fit[0]["id"]}), fit[0]["id"])


class SafetyTest(Base):
    def test_safety_check_sees_repeats(self):
        self.assertTrue(campaign.safety(self.db, PICKED)["ok"])
        for day, at in (("2026-12-10", ago(6)), ("2026-12-14", ago(2))):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,sent,ok) VALUES(?,?,?,?,?,?,?,?)",
                            (day, 7, "second", 0, at, self.vid, at, 1))
        s = campaign.safety(self.db, PICKED)
        self.assertFalse(s["ok"])
        self.assertEqual((s["repeats_week"], s["same_text"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
