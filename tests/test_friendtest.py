"""Проверка «когда просить»: через 10 минут после покупки, или на следующий день (dashboard/friendtest.py).

Запуск: python3 -m unittest discover -s tests
"""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from test_reffriend import Base

from dashboard import campaign, friendtest, reffriend, sender, winback

NOW = "2026-12-24 15:00:00"
T = datetime(2026, 12, 24, 15, 0, 0)


def at(minutes=0, days=0):
    return (T - timedelta(minutes=minutes, days=days)).strftime(friendtest.FMT)


class TestBase(Base):
    def setUp(self):
        super().setUp()
        campaign.seed(self.db, winback.GROUPS, at(days=3))
        self.db.execute("UPDATE wb_variants SET status='active', decided=? WHERE grp='ref_friend'", (at(days=2),))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on') ON CONFLICT(key) DO UPDATE SET value='on'")

    def paid(self, user, ts, product="stars", bot="stars"):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','SBP','',300,10,100,'',1,1,?)", (self.next_id, user, ts, ts, product, bot))
        self.next_id += 1

    def arms(self, **by_user):
        """Кого в какую группу — вместо случайного выбора."""
        return mock.patch.object(friendtest, "arm_of", lambda uid: by_user["u%d" % uid])

    def rows(self):
        return {u: (r, c, a, v is not None) for u, r, c, a, v in
                self.db.execute("SELECT user_id, reason, control, arm, variant FROM winback")}

    def enrolled(self):
        return dict(self.db.execute("SELECT user_id, arm FROM friend_test"))


class EnrolTest(TestBase):
    def test_ten_minutes_after_the_purchase_everyone_gets_a_group(self):
        for user in (1, 2):
            self.paid(user, at(12))
        with self.arms(u1="now", u2="day"):
            self.assertEqual(winback.assign_after(self.db, NOW, ("stars",)), 1)
        self.assertEqual(self.enrolled(), {1: "now", 2: "day"})
        self.assertEqual(self.rows(), {1: ("ref_friend", 0, "now", True)})          # письмо сейчас — только первому
        self.assertEqual(winback.assign_after(self.db, NOW, ("stars",)), 0)          # второй раз никого не берём

    def test_people_who_are_still_buying_are_left_alone(self):
        self.paid(1, at(4))                                                          # купил только что
        self.paid(2, at(15)); self.paid(2, at(3))                                    # докупает
        self.paid(3, at(15)); self.paid(3, at(2), bot="steam", product="steam")      # пошёл покупать в другой бот
        self.paid(4, at(90))                                                         # узнали слишком поздно
        winback.assign_after(self.db, NOW, ("stars",))
        self.assertEqual(self.enrolled(), {})

    def test_nobody_is_written_twice_a_week_or_after_blocking_the_bot(self):
        for user in (1, 2, 3, 4):
            self.paid(user, at(12))
        put = ("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,0,?,?,?,1)")
        self.db.execute(put, (at(days=5)[:10], 1, "rhythm", at(days=5), at(days=5), 1))        # писали на этой неделе
        self.db.execute(put, (at(days=20)[:10], 2, "ref_friend", at(days=20), at(days=20), 1))  # про друзей уже просили
        self.db.execute(put, (at(days=60)[:10], 3, "rhythm", at(days=60), at(days=60), 0))      # заблокировал бота
        self.db.execute(put, (at(days=60)[:10], 4, "rhythm", at(days=60), at(days=60), 1))      # давно — можно
        winback.assign_after(self.db, NOW, ("stars",))
        self.assertEqual(set(self.enrolled()), {4})

    def test_mass_inviters_and_unsuitable_moments_are_skipped(self):
        self.paid(1, at(12))
        for n in range(reffriend.MASS_FROM):
            self.friend(1, 1000 + n, 100)
        winback.assign_after(self.db, NOW, ("stars",))
        self.assertEqual(self.enrolled(), {})
        self.paid(2, at(12))
        for now in ("2026-12-22 15:00:00", "2026-12-24 09:59:00", "2026-12-24 22:50:00", "2027-01-11 15:00:00"):   # рано, утро, поздно, проверка кончилась
            self.assertEqual(winback.assign_after(self.db, now, ("stars",)), 0)
        self.assertEqual(winback.assign_after(self.db, NOW, ("steam",)), 0)                     # у бота звёзд нет токена
        self.db.execute("UPDATE meta SET value='off' WHERE key='wb_send'")
        self.assertEqual(winback.assign_after(self.db, NOW, ("stars",)), 0)                     # рассылка выключена
        self.assertEqual(self.enrolled(), {})

    def test_the_letter_is_about_what_he_has_just_bought(self):
        self.paid(1, at(12), product="gift")
        with self.arms(u1="now"):
            winback.assign_after(self.db, NOW, ("stars",))
        text = self.db.execute("SELECT params FROM winback").fetchone()[0]
        self.assertIn("где купить подарок в Telegram", text)
        self.assertIn('"fresh"', text)

    def test_the_letter_leaves_at_once(self):
        self.paid(1, at(12))
        with self.arms(u1="now"):
            winback.assign_after(self.db, NOW, ("stars",))
        self.db.execute("INSERT INTO people(user_id,name,fetched) VALUES(1,'Анна',?)", (NOW,))
        client = mock.Mock()
        self.db.commit()
        later = (T + timedelta(minutes=1)).strftime(friendtest.FMT)
        s = sender.Sender(self.store.db_path, {"stars": client}, lambda: later)
        self.assertEqual(s.tick(later), 1)
        self.assertEqual(client.call.call_count, 1)


class FrequentBuyerTest(TestBase):
    """Кто покупает часто, не должен получать письмо про друга после каждой покупки."""

    def letters(self, half, every_days, until):
        self.db.execute("INSERT INTO people(user_id,name,fetched) VALUES(1,'Анна',?)", (at(days=3),))
        self.db.commit()
        client, t, last = mock.Mock(), datetime(2026, 12, 23, 10, 0), datetime(*until)
        box = sender.Sender(self.store.db_path, {"stars": client}, lambda: "")
        with mock.patch.object(friendtest, "arm_of", lambda uid: half), \
                mock.patch.object(campaign, "SAMPLES", 20), \
                mock.patch.object(winback, "in_control", lambda day, uid: False):
            while t < last:
                now = t.strftime(friendtest.FMT)
                if (t.hour, t.minute) == (15, 0) and (t.date() - datetime(2026, 12, 23).date()).days % every_days == 0:
                    self.paid(1, now)
                    self.db.commit()
                winback.assign(self.db, now, ("stars",))
                winback.assign_after(self.db, now, ("stars",))
                box.tick(now)
                t += timedelta(minutes=10) if t.hour == 15 else timedelta(hours=12) if t.hour >= 22 else timedelta(hours=1)
        self.db.commit()
        return [datetime.strptime(s, friendtest.FMT) for s, in self.db.execute(
            "SELECT sent FROM winback WHERE reason='ref_friend' AND sent IS NOT NULL ORDER BY sent")]

    def test_daily_buyer_gets_one_letter_a_month_at_most(self):
        got = self.letters("now", 1, (2027, 1, 12))
        self.assertEqual([d.strftime("%d.%m %H:%M") for d in got], ["23.12 15:10"])

    def test_next_day_letter_arrives_even_if_he_buys_again(self):
        got = self.letters("day", 1, (2027, 1, 4))
        self.assertEqual([d.strftime("%d.%m") for d in got], ["24.12"])
        self.assertNotIn(got[0].strftime("%H:%M"), ("15:00", "15:05"))               # только что купил — подождали

    def test_letters_are_at_least_a_month_apart(self):
        got = self.letters("now", 4, (2027, 2, 10))
        self.assertEqual(len(got), 2)
        self.assertTrue(all((b - a).days >= winback.REF_EVERY_DAYS - 1 for a, b in zip(got, got[1:])), got)


class SilentTest(TestBase):
    """Попросили два раза, а друга нет — дальше просим раз в три месяца, а не каждый месяц."""

    def asked(self, user, *days, ok=1, reason="ref_friend"):
        for d in days:
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,0,?,?,?,1)",
                            (at(days=d)[:10], user, reason, at(days=d), at(days=d), ok))

    def came(self, owner, days):
        self.friend(owner, 5000 + owner, 0)
        self.db.execute("UPDATE users SET reg=? WHERE user_id=?", (at(days=days), 5000 + owner))

    def by_list(self):
        """Кого позовёт список завтра утром (подарки — чтобы не ждать проверку времени)."""
        return {p[0] for p in winback.pick(self.db, "2026-12-25 10:00:30") if p[1] in campaign.REF_GROUPS}

    def test_the_list_asks_silent_people_once_in_three_months(self):
        for user in (1, 2, 3, 4):
            self.paid(user, at(days=60)); self.paid(user, at(days=5), product="gift")
        self.asked(1, 40)                                   # просили один раз — через месяц можно ещё
        self.asked(2, 80, 40)                               # два раза и никого — ждём три месяца от последнего
        self.asked(3, 80, 40); self.came(3, 30)             # после писем привёл друга — снова раз в месяц
        self.asked(4, 150, 95)                              # три месяца прошли
        self.assertEqual(self.by_list(), {1, 3, 4})

    def test_the_same_rule_after_a_purchase(self):
        for user in (1, 2, 3):
            self.paid(user, at(12))
        self.asked(1, 40); self.asked(2, 80, 40); self.asked(3, 150, 95)
        winback.assign_after(self.db, NOW, ("stars",))
        self.assertEqual(set(self.enrolled()), {1, 3})

    def test_old_friends_and_letters_that_did_not_arrive_do_not_matter(self):
        for user in (1, 2, 3):
            self.paid(user, at(days=60)); self.paid(user, at(days=5), product="gift")
        self.asked(1, 80, 40); self.came(1, 200)            # друг был задолго до писем — письма не сработали
        self.asked(2, 40)
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at) VALUES(?,?,?,1,?)",
                        (at(days=80)[:10], 2, "ref_friend", at(days=80)))      # был в контроле — письма не получал
        self.asked(3, 80, reason="rhythm"); self.asked(3, 40)                  # другое письмо — не про друга
        self.assertEqual(self.by_list(), {2, 3})


class NextDayTest(TestBase):
    def test_next_day_group_goes_first_and_the_others_wait(self):
        for user in (1, 2):
            self.paid(user, at(12))
        self.friend(9, 501, 200); self.paid(9, at(days=5))                           # обычная очередь: уже приводил друга
        with self.arms(u1="now", u2="day"):
            winback.assign_after(self.db, NOW, ("stars",))
        self.db.execute("DELETE FROM winback")                                       # письмо «сейчас» не ушло
        tomorrow = "2026-12-25 10:00:30"
        picks = {p[0]: p for p in winback.pick(self.db, tomorrow) if p[1] == "ref_friend"}
        self.assertEqual(set(picks), {2, 9})                                         # первый — вне очереди до конца проверки
        self.assertEqual(picks[2][3], "day")
        order = sorted(picks.values(), key=lambda p: winback.queue_key(p, tomorrow[:10]))
        self.assertEqual([p[0] for p in order], [2, 9])
        with mock.patch.object(winback, "in_control", lambda day, uid: True):        # контроль у проверки свой
            winback.assign(self.db, tomorrow, ("stars",))
        self.assertEqual(self.rows()[2], ("ref_friend", 0, "day", True))
        self.assertEqual(self.rows()[9][1], 1)

    def test_regular_star_buyers_wait_for_their_next_purchase(self):
        self.paid(1, at(days=60)); self.paid(1, at(days=5))                          # постоянный, звёзды — ждёт покупки
        self.paid(2, at(days=60)); self.paid(2, at(days=5), product="gift")           # подарки — по списку, как раньше
        self.paid(3, at(days=8))                                                     # купил впервые — тоже по списку
        ask = lambda now: {p[0] for p in winback.pick(self.db, now) if p[1] == "ref_friend"}   # noqa: E731
        self.assertEqual(ask("2026-12-25 10:00:30"), {2, 3})
        self.paid(1, at(12))
        with self.arms(u1="day"):
            winback.assign_after(self.db, NOW, ("stars",))
        self.assertIn(1, ask("2026-12-25 10:00:30"))                                 # купил — попросим на следующий день

    def test_after_the_test_regular_buyers_are_back_in_the_list(self):
        self.paid(1, at(days=60)); self.paid(1, at(days=5))
        self.assertEqual({p[0] for p in winback.pick(self.db, "2027-01-11 10:00:30") if p[1] == "ref_friend"}, {1})

    def test_after_the_test_everybody_is_back_in_the_queue(self):
        self.paid(3, at(12))
        with self.arms(u3="now"):
            winback.assign_after(self.db, NOW, ("stars",))
        self.db.execute("DELETE FROM winback")                                       # письмо не ушло
        ask = lambda now: {p[0] for p in winback.pick(self.db, now) if p[1] in campaign.REF_GROUPS}   # noqa: E731
        self.assertEqual(ask("2026-12-30 10:00:30"), set())
        self.assertEqual(ask("2027-01-02 10:00:30"), {3})


class ReportTest(TestBase):
    def put(self, uid, arm, days):
        self.db.execute("INSERT INTO friend_test(user_id,at,arm,added) VALUES(?,?,?,?)", (uid, at(days=days), arm, at(days=days)))

    def test_friends_are_counted_from_the_purchase_for_all_groups(self):
        for uid, arm in ((1, "now"), (2, "now"), (3, "day"), (4, "day")):
            self.put(uid, arm, 10)
        self.put(5, "now", 2)                                                        # срок ещё не вышел
        for owner, ref, days in ((1, 101, 9), (2, 102, 11), (3, 103, 1)):            # вовремя, до покупки, слишком поздно
            self.db.execute("INSERT INTO ref_pairs(owner,ref) VALUES(?,?)", (owner, ref))
            self.db.execute("INSERT INTO users(id,user_id,label,lang,reg,is_admin) VALUES(?,?,'','ru',?,0)", (ref, ref, at(days=days)))
        self.paid(4, at(days=7))
        got = friendtest.report(self.db, NOW)
        by = {a["arm"]: a for a in got["arms"]}
        self.assertEqual((by["now"]["all"], by["now"]["n"], by["now"]["friends"]), (3, 2, 1))
        self.assertEqual((by["day"]["n"], by["day"]["friends"], by["day"]["again"]), (2, 0, 1))
        self.assertEqual((got["state"], got["leader"]), ("early", None))

    def test_states(self):
        self.assertEqual(friendtest.report(self.db, NOW)["state"], "soon")
        self.put(1, "now", 1)
        got = friendtest.report(self.db, NOW)
        self.assertEqual((got["state"], got["first_results"]), ("waiting", at(days=-7)[:10]))

    def test_leader_only_when_it_is_sure(self):
        uid = 10
        for arm, friends in (("now", 40), ("day", 10)):
            for n in range(400):
                uid += 1
                self.put(uid, arm, 10)
                if n < friends:
                    self.db.execute("INSERT INTO ref_pairs(owner,ref) VALUES(?,?)", (uid, uid + 100000))
                    self.db.execute("INSERT INTO users(id,user_id,label,lang,reg,is_admin) VALUES(?,?,'','ru',?,0)",
                                    (uid + 100000, uid + 100000, at(days=9)))
        got = friendtest.report(self.db, NOW)
        self.assertEqual((got["state"], got["leader"]), ("sure", "now"))

    def test_the_test_does_not_distort_the_usual_comparison(self):
        for uid, arm, control in ((1, "now", 0), (2, "day", 0), (3, "1", 0), (4, "1", 1)):
            when = at(days=10)
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant,arm,fresh) VALUES(?,?,?,?,?,?,?,1,?,1)",
                            (when[:10], uid, "ref_friend", control, when, None if control else when, None if control else 1, arm))
        group = next(g for g in winback.report(self.db, NOW)["groups"] if g["key"] == "ref_friend")
        self.assertEqual((group["result"]["send"], group["result"]["control"]), (1, 1))
        self.assertEqual(group["test"]["state"], "soon")
        self.assertIsNone(winback.report(self.db, NOW)["total"])                     # общий итог — только про покупки

    def test_shares_are_as_planned(self):
        got = [friendtest.arm_of(uid) for uid in range(1, 5001)]
        for arm, share in friendtest.SHARES.items():
            self.assertAlmostEqual(got.count(arm) / 5000, share, delta=0.03)


if __name__ == "__main__":
    unittest.main()
