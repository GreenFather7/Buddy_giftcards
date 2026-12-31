"""Новогоднее письмо VPN-бота всем (dashboard/vpnnewyear.py): кому какое, что один раз, и что обещанный месяц начислится.

Запуск: python3 -m unittest tests.test_vpnnewyear
"""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, oneoff, sender, vpndays as vd, vpngroups as vg, vpnmonth, vpnnewyear as ny, vpnpeople as vp, winback  # noqa: E402
from dashboard.gptjourney import save_meta  # noqa: E402
from tests import test_oneoff  # noqa: E402
from tests.test_vpndays import FakeDays  # noqa: E402

T = datetime(2026, 12, 31, 14, 30)
NOW, LATER = "2026-12-31 14:30:00", "2026-12-31 14:33:00"
FakeBot = test_oneoff.FakeBot


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def human(uid, came=30, seen=None, online=None, blocked=None, trial=None, until=None, pays=0):
    when = lambda d: None if d is None else ago(d)   # noqa: E731
    return (uid, when(came), when(seen), when(online), when(blocked), when(trial), when(until), pays)


CROWD = (human(1, 200, online=40, trial=197, until=35, pays=2),       # платил и ушёл
         human(2, 60, online=58, trial=57),                           # пробовал, не купил
         human(3, 30, trial=27), human(4, 120, trial=117), human(5, 400, trial=397),      # ни разу не подключался
         human(6, 300),                                               # бесплатные дни не брал
         human(7, 200, online=1, trial=197, until=-9, pays=3),        # платит сейчас
         human(8, 2, online=1, trial=-1), human(9, 1, trial=-2))      # бесплатные дни идут
WAVES = {1: ny.PAID, 2: ny.TRIED, 3: ny.RECENT, 4: ny.OLDER, 5: ny.LONG_AGO, 6: ny.LONG_AGO, 7: ny.FRIEND, 8: ny.TRIED, 9: ny.RECENT}


class Base(test_oneoff.Base):
    def setUp(self):
        super().setUp()
        campaign.seed(self.db, winback.GROUPS, ago(9))
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp IN (?,?)", vg.MONTHS)
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('time_offset','10800')")
        self.db.execute("INSERT INTO vpn_actions(event_id,at,day,telegram_id,channel,kind,action) VALUES('e','2026-12-31 11:20:00','2026-12-31','777','bot','sent','start')")
        vd.set_open(self.db, True)
        self.db.commit()

    def crowd(self, *rows):
        self.db.executemany("INSERT OR REPLACE INTO vpn_people(%s) VALUES(?,?,?,?,?,?,?,?)" % ",".join(vp.COLS), rows or CROWD)
        save_meta(self.db, vp.META, {"as_of": NOW})
        self.db.commit()

    def make(self, bot, now=LATER, flights=1):
        self.clock = [now]
        made = ny.VpnNewYear(self.store.db_path, bot, lambda: self.clock[0], flights)
        self.addCleanup(made.close)
        return made

    def decide(self, action="start", now=NOW):
        ny.decide(self.db, action, now)
        self.db.commit()

    def chosen(self, uid, reason=vg.MONTH, sent=None, ok=None, control=0, day=ny.DAY):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        (day, uid, reason, control, day + " 13:37:00", sent, ok))
        self.db.commit()

    def paid(self, uid, ts, title="VPN · 1 мес. · устройств 1"):
        self.db.execute("INSERT INTO vpn_pays(id,user_id,ts,rub,title,no) VALUES(?,?,?,100,?,1)", ("p%d%s" % (uid, ts), uid, ts, title))
        self.db.commit()

    @staticmethod
    def text(letter):
        return str(letter["rich_message"]["blocks"])


class Audience(Base):
    def test_everyone_gets_his_letter_once_and_payers_wait_for_their_own_yes(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot)
        self.run_all(letter)
        self.assertEqual(bot.sent, [])                                       # без решения — никому
        self.decide()
        self.run_all(letter)
        self.assertEqual(dict(self.db.execute("SELECT user_id, wave FROM vpn_newyear")), WAVES)
        self.assertEqual(bot.ids(), [1, 2, 3, 4, 5, 6, 8, 9])
        texts = {uid: self.text(m) for uid, m in bot.sent}
        self.assertIn("Спасибо, что выбирали", texts[1])
        self.assertIn("уже пробовали", texts[2])
        self.assertTrue(all("поможет подключиться" in texts[uid] and "30 дней" in texts[uid] for uid in (3, 4, 5, 6, 9)))
        self.assertTrue(all("Привет, Дима!" in t for t in texts.values()))   # имени в базе нет — спросили у Telegram
        self.decide("friend")
        self.run_all(letter)
        self.assertEqual(len(bot.sent), 9)
        self.assertIn("близкого человека", self.text(bot.sent[-1][1]))
        self.assertIn("t.me/share/url", self.text(bot.sent[-1][1]))
        self.assertNotIn("30 дней", self.text(bot.sent[-1][1]))

    def test_last_week_letter_does_not_hold_and_closed_bot_does(self):
        self.crowd(human(1), human(2, blocked=5), human(3, blocked=5, seen=2), human(4, seen=9), human(5))
        self.chosen(1, vg.LOST, sent=ago(2), ok=1, day=ago(2)[:10])          # писали позавчера — всё равно пишем
        self.chosen(4, vg.LOST, sent=ago(6), ok=0, day=ago(6)[:10])          # письмо не дошло, и с тех пор не заходил
        self.user(5, admin=1)
        bot = FakeBot()
        letter = self.make(bot)
        self.decide()
        self.run_all(letter)
        self.assertEqual(bot.ids(), [1, 3])

    def test_month_letters_chosen_today_move_here_and_nobody_gets_two(self):
        self.crowd()
        self.chosen(1, sent=NOW, ok=1)                                       # уже получил это письмо сегодня
        self.chosen(2), self.chosen(3, vg.MONTH_NEW, control=1), self.chosen(4, vg.CART)
        bot = FakeBot()
        letter = self.make(bot, "2026-12-31 14:30:30")
        self.decide()
        self.run_all(letter)
        self.assertEqual((bot.sent, self.db.execute("SELECT COUNT(*) FROM winback").fetchone()), ([], (4,)))   # ждём начатую пачку
        self.clock[0] = LATER
        self.run_all(letter)
        self.assertEqual(bot.ids(), [2, 3, 4, 5, 6, 8, 9])
        self.assertEqual(self.db.execute("SELECT user_id FROM winback ORDER BY 1").fetchall(), [(1,), (4,)])
        self.run_all(letter)
        self.assertEqual(len(bot.sent), 7)

    def test_bought_meanwhile_or_no_way_to_give_days(self):
        self.crowd()
        self.paid(2, "2026-12-31 14:31:00")
        bot = FakeBot()
        letter = self.make(bot)
        self.decide()
        vd.set_open(self.db, False)                                          # начислять нечем — не обещаем
        self.db.commit()
        self.run_all(letter)
        self.assertEqual(bot.sent, [])
        vd.set_open(self.db, True)
        for uid in (91, 92):
            self.db.execute("INSERT INTO vpn_days(user_id,label,days,state,at,error) VALUES(?,?,30,?,?,'нет связи')", (uid, vpnmonth.LABEL, vd.ASKED, NOW))
        self.db.commit()
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "held"))   # начисление встало
        self.db.execute("UPDATE vpn_days SET state=? WHERE user_id=91", (vd.REFUSED,))      # отказы отдельным людям и запрос
        self.db.execute("UPDATE vpn_days SET error=NULL WHERE user_id=92")                  # без ответа рассылку не держат
        self.db.commit()
        self.run_all(letter)
        self.assertNotIn(2, bot.ids())
        self.assertEqual(len(bot.sent), 7)


    def test_nobody_is_promised_more_than_the_ceiling(self):
        self.crowd()
        self.db.execute("INSERT INTO vpn_days(user_id,label,days,state,at) VALUES(3,'week_2026_12',7,?,?)", (vd.GIVEN, ago(3)))
        self.db.execute("INSERT INTO vpn_days(user_id,label,days,state,at) VALUES(7,'week_2026_12',7,?,?)", (vd.GIVEN, ago(3)))
        self.db.commit()
        self.assertEqual({uid for uid in WAVES if uid not in dict(ny.audience(self.db, T))}, {3})      # 7 платит: ему — про друга

    def test_batch_in_flight_keeps_its_letter_when_the_wave_closes(self):
        self.crowd()
        letter = self.make(FakeBot())
        self.decide()
        letter._fill()
        rows = letter._claim(LATER)
        self.db.execute("UPDATE wb_variants SET status='off' WHERE grp IN (?,?)", vg.MONTHS)
        self.db.commit()
        self.assertEqual((letter._claim(LATER), [letter._send(row) for row in rows]), ([], [None] * len(rows)))


class Safety(Base):
    def test_only_on_the_day_until_eleven_and_pause_and_silent_bot(self):
        self.crowd()
        for action, now in (("start", "2026-12-31 23:00:00"), ("start", "2027-01-01 12:00:00"), ("rest", NOW)):
            with self.assertRaises(ValueError):
                ny.decide(self.db, action, now)
        bot = FakeBot()
        letter = self.make(bot, "2026-12-31 14:31:00")
        self.decide()
        self.decide("pause")
        self.clock[0] = LATER
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "paused"))
        self.decide()
        self.db.execute("UPDATE vpn_actions SET at='2026-12-31 09:00:00'")   # бот молчит два с половиной часа
        self.db.commit()
        self.run_all(letter)
        self.assertEqual(bot.sent, [])
        self.db.execute("UPDATE vpn_actions SET at='2026-12-31 11:30:00'")
        self.db.execute("UPDATE meta SET value='off' WHERE key='wb_send'")
        self.db.commit()
        self.run_all(letter)
        self.assertEqual(bot.sent, [])
        self.db.execute("UPDATE meta SET value='on' WHERE key='wb_send'")
        self.db.commit()
        self.clock[0] = "2026-12-31 23:00:00"
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "over"))

    def test_refusals_are_counted_and_not_repeated(self):
        self.crowd()
        bot = FakeBot({1: sender.TelegramError(403, "Forbidden: bot was blocked by the user")})
        letter = self.make(bot)
        self.decide()
        self.run_all(letter)
        got = ny.report(self.db, LATER)
        self.assertEqual((got[ny.PAID]["sent"], got[ny.PAID]["ok"], got[ny.PAID]["gone"]), (1, 0, 1))
        self.assertNotIn(1, bot.ids())

    def test_sample_leaves_the_queue_alone(self):
        self.crowd()
        bot = FakeBot()
        letter = self.make(bot)
        self.assertIsNone(letter.test(777)[0])
        self.assertIn("близкого человека", self.text(bot.sent[0][1]))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM vpn_newyear").fetchone(), (0,))


class After(Base):
    def greeted(self, uid, wave, sent=NOW, ok=1):
        self.db.execute("INSERT INTO vpn_newyear(user_id,wave,sent,ok) VALUES(?,?,?,?)", (uid, wave, sent, ok))
        self.db.commit()

    def test_payment_after_the_letter_brings_thirty_days_but_not_to_payers(self):
        self.greeted(1, ny.LONG_AGO), self.greeted(2, ny.FRIEND), self.greeted(3, ny.PAID, ok=0), self.greeted(4, ny.TRIED, ok=None)
        for uid in (1, 2, 3, 4, 5):
            self.paid(uid, "2026-12-31 15:00:00")
        self.assertEqual(sorted(vpnmonth.due(self.db, "2026-12-31 15:10:00")), [1, 4])
        api, bot = FakeDays(left=60), FakeBot()
        self.clock = "2026-12-31 15:10:00"
        mine = sender.Sender(self.store.db_path, {vg.BOT: bot}, lambda: self.clock, api)
        self.addCleanup(mine.db.close)
        mine.tick()
        self.assertEqual(sorted(call[0] for call in api.calls), [1, 4])
        self.assertEqual(bot.ids(), [1, 4])
        self.assertIn("уже добавлены", self.text(bot.sent[0][1]))
        self.assertEqual(ny.report(self.db, "2026-12-31 16:00:00")[ny.LONG_AGO], {"paid": 1, "rub": 100})

    def test_next_days_no_second_offer_but_reminders_stay(self):
        self.crowd(human(1, 60, trial=57), human(2, 200, online=9, trial=197, until=-3.5, pays=1), human(3, 60, trial=57), human(4, 60, trial=57),
                   human(5, 60, trial=57))
        self.greeted(1, ny.RECENT), self.greeted(2, ny.FRIEND), self.greeted(3, ny.RECENT, ok=0), self.greeted(5, ny.RECENT)
        self.paid(2, ago(26))
        self.db.execute("INSERT INTO vpn_actions(event_id,at,day,telegram_id,channel,kind,action) VALUES('c','2026-12-31 12:00:00','2026-12-31','5','bot','sent','payment_methods')")
        self.db.commit()
        pick = lambda now: {u: g for u, g, *_ in winback.pick(self.db, now)}   # noqa: E731
        tomorrow = pick("2027-01-01 17:00:00")
        self.assertEqual(tomorrow, {2: vg.SOON, 4: vg.MONTH_NEW, 5: vg.CART})  # 4 — письмо к нему не ушло; 5 — открыл оплату и не заплатил
        self.assertEqual(pick("2027-01-08 17:00:00").get(1), vg.LOST)          # месяц — один раз

    def test_regular_month_letters_wait_that_day(self):
        self.crowd()
        vid = self.db.execute("SELECT id FROM wb_variants WHERE product='month_tried'").fetchone()[0]
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,2,?,0,?,?,'{\"имя\": \"Аня\"}','10')",
                        (ny.DAY, vg.MONTH, ago(0, 1), vid))
        self.decide()
        bot = FakeBot()
        mine = sender.Sender(self.store.db_path, {vg.BOT: bot}, lambda: NOW, FakeDays())
        self.addCleanup(mine.db.close)
        mine.tick()
        self.assertEqual(bot.sent, [])
        self.db.execute("DELETE FROM meta WHERE key=?", (ny.KEY + "_started",))
        self.db.commit()
        mine.tick()
        self.assertEqual(bot.ids(), [2])


if __name__ == "__main__":
    unittest.main()
