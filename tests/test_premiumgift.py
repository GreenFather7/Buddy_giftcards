"""«Подарить Premium» через 10 минут после покупки Premium себе (dashboard/premiumgift.py).

Запуск: python3 -m unittest discover -s tests
"""
import unittest
from datetime import timedelta
from unittest import mock

from test_friendtest import NOW, T, TestBase, at

from dashboard import campaign, friendtest, premiumgift, sender, winback

GIFT = premiumgift.GROUP


class GiftTest(TestBase):
    def setUp(self):
        super().setUp()
        self.db.execute("UPDATE wb_variants SET status='active', decided=? WHERE grp=?", (at(days=2), GIFT))
        no_control = mock.patch.object(winback, "in_control", lambda day, uid: False)
        no_control.start()
        self.addCleanup(no_control.stop)

    def premium(self, user, ts, own=1, months=3):
        self.paid(user, ts, product="premium")
        self.db.execute("UPDATE orders SET self=?, qty=? WHERE id=?", (own, months, self.next_id - 1))

    def go(self, now=NOW):
        return winback.assign_gift(self.db, now, ("stars",))

    def test_ten_minutes_after_his_own_premium(self):
        self.premium(1, at(12))
        self.premium(2, at(5))                                              # ещё не прошло 10 минут
        self.premium(3, at(12), own=0)                                      # купил не себе — уже дарит
        self.premium(4, at(30)); self.premium(4, at(15), own=0)             # подарил сам, письмо не нужно
        self.paid(5, at(12))                                                # звёзды
        self.assertEqual(self.go(), 1)
        self.assertEqual(self.rows(), {1: (GIFT, 0, premiumgift.ARM, True)})
        self.assertEqual(self.go(), 0)                                      # второй раз — никому

    def test_stars_bought_along_with_premium_do_not_cancel_the_letter(self):
        self.premium(1, at(16)); self.paid(1, at(14))                       # взял Premium, потом звёзды
        self.premium(2, at(16)); self.paid(2, at(4))                        # ещё докупает — ждём
        self.go()
        winback.assign_after(self.db, NOW, ("stars",))                      # и про друга в тот же раз не просим
        self.assertEqual({u: r[0] for u, r in self.rows().items()}, {1: GIFT})
        self.assertEqual(self.enrolled(), {})

    def test_he_is_not_asked_about_a_friend_as_well(self):
        self.premium(1, at(12)); self.premium(2, at(12), own=0)
        winback.assign_after(self.db, NOW, ("stars",))
        self.assertEqual(set(self.enrolled()), {2})
        self.premium(3, at(30))                                             # уже в проверке «когда просить»
        self.db.execute("INSERT INTO friend_test(user_id,at,arm,added) VALUES(3,?,'day',?)", (at(30), at(20)))
        self.go()
        self.assertIn(1, self.rows())
        self.assertNotIn(3, self.rows())

    def test_bought_at_night_gets_it_in_the_morning(self):
        self.premium(1, "2026-12-24 01:30:00")
        self.assertEqual(self.go("2026-12-24 01:45:00"), 0)
        self.assertEqual(self.go("2026-12-24 10:00:30"), 1)

    def test_weekly_rule_holds(self):
        for user in (1, 2, 3):
            self.premium(user, at(12))
        put = "INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,0,?,?,1,1)"
        self.db.execute(put, (at(days=3)[:10], 1, "rhythm", at(days=3), at(days=3)))
        self.db.execute(put, (at(days=12)[:10], 2, "ref_friend", at(days=12), at(days=12)))   # просьба о друге — не помеха
        self.go()
        self.assertEqual(set(self.rows()) - {1}, {2, 3})
        self.assertEqual(self.rows()[1][0], "rhythm")

    def test_missed_ones_are_found_by_the_list_in_three_days(self):
        self.premium(1, "2026-12-20 15:00:00")
        got = {p[0]: p for p in winback.pick(self.db, NOW)}
        self.assertEqual((got[1][1], got[1][3]), (GIFT, "3"))
        self.go("2026-12-20 15:12:00")
        self.db.execute("UPDATE winback SET sent=at, ok=1")
        self.assertNotIn(GIFT, {p[1] for p in winback.pick(self.db, "2026-12-29 10:00:30")})  # раз за покупку

    def test_the_letter_leaves_even_when_the_daily_limit_is_used_up(self):
        self.premium(1, at(12))
        self.db.execute("INSERT INTO people(user_id,name,fetched) VALUES(1,'Анна',?)", (NOW,))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_cap','1') ON CONFLICT(key) DO UPDATE SET value='1'")
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,99,'rhythm',0,?,?,1,1)",
                        (NOW[:10], at(200), at(200)))
        self.go()
        self.db.commit()
        client, later = mock.Mock(), (T + timedelta(minutes=1)).strftime(friendtest.FMT)
        self.assertEqual(sender.Sender(self.store.db_path, {"stars": client}, lambda: later).tick(later), 1)

    def test_the_page_shows_both_moments(self):
        arms = winback.report(self.db, NOW)["lab"]["groups"][GIFT]["arms"]
        self.assertEqual([(a["title"], a["share"]) for a in arms],
                         [("через 10 минут после покупки", None), ("через 3 дня, если раньше было нельзя", None)])
        self.assertEqual(campaign.arm_for(1, GIFT, None), ("3", 3))


if __name__ == "__main__":
    unittest.main()
