"""Возвраты: кого выбираем для напоминания и как считаем, сработало ли.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-16 17:30:00"
T = datetime(2026, 12, 16, 17, 30)
NOT_FRIEND = {"allow": lambda uid, group, params: not group.endswith("_friend")}   # «Посоветуйте другу» — своя проверка (test_reffriend.py)


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.next_id = 1

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def buy(self, user, ts, product="stars", qty=100, rub=175.0, self_=1, bot="stars", state=1):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','ANTILOPAY','',?,10,?,'',?,?,?)",
            (self.next_id, user, ts, ts, product, rub, qty, state, self_, bot))
        self.next_id += 1

    def picked(self, now=NOW):
        return {uid: (reason, qty) for uid, reason, qty, *_ in winback.pick(self.db, now, **NOT_FRIEND)}


class PickTest(Base):
    def test_regular_buyer_is_reminded_only_when_late_for_his_own_rhythm(self):
        for d in (40, 30, 20):                 # раз в 10 дней
            self.buy(1, ago(d))
        self.buy(2, ago(40)); self.buy(2, ago(30)); self.buy(2, ago(12))   # обычно 10–18 дней, прошло 12
        self.assertEqual(self.picked().get(1), ("rhythm", 100))
        self.assertNotEqual(self.picked().get(2, (None,))[0], "rhythm")   # рано (рефералке — можно)

    def test_short_rhythm_still_waits_a_week(self):
        for d in (9, 8, 7, 5):                  # покупает почти каждый день, молчит 5 дней
            self.buy(1, ago(d))
        self.assertNotEqual(self.picked().get(1, (None,))[0], "rhythm")   # пауза меньше недели (рефералке — можно)
        self.buy(2, ago(9)); self.buy(2, ago(8)); self.buy(2, ago(7, 1))
        self.assertEqual(self.picked().get(2), ("rhythm", 100))

    def test_purchases_within_a_day_are_one_visit(self):
        self.buy(1, ago(20, 5)); self.buy(1, ago(20, 1))   # два заказа подряд — одна покупка
        self.assertEqual(self.picked().get(1), ("second", 100))

    def test_one_time_buyer_after_two_weeks_and_lapsing_after_two_months(self):
        self.buy(1, ago(13))
        self.buy(2, ago(15))
        self.buy(3, ago(65)); self.buy(3, ago(70))
        self.buy(4, ago(95))
        got = self.picked()
        self.assertNotIn(1, got)
        self.assertEqual(got.get(2), ("second", 100))
        self.assertEqual(got.get(3), ("lapsing", 100))
        self.assertEqual(got.get(4), ("dormant", 100))   # больше 90 дней — «давно ушли»

    def test_own_premium_ending_soon_comes_first(self):
        self.buy(1, ago(89), product="premium", qty=3, rub=1200)      # 3 месяца ≈ 91 день: кончится через 2 дня
        self.buy(2, ago(89), product="premium", qty=3, rub=1200, self_=0)   # дарил другу
        self.buy(3, ago(80), product="premium", qty=3, rub=1200)      # ещё 11 дней
        self.buy(4, ago(83), product="premium", qty=3, rub=1200)      # ещё 8 дней: скоро «Продлим?» — подарить не зовём
        got = self.picked()
        self.assertEqual(got.get(1), ("premium", 3))
        self.assertEqual(got.get(2), ("lapsing", None))
        self.assertEqual(got.get(3), ("premium_gift", 3))              # Premium ещё долго — предлагаем подарить другу
        self.assertNotIn(4, got)

    def test_long_gone_are_tried_again_after_a_while_but_not_after_three_years(self):
        self.buy(1, ago(200))
        self.buy(2, ago(4 * 365))
        self.assertEqual(self.picked().get(1), ("dormant", 100))
        self.assertNotIn(2, self.picked())
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        ("2026-11-26", 1, "dormant", 0, ago(20), ago(20), 1))
        self.assertNotIn(1, self.picked())                              # писали 20 дней назад — рано
        later = (T + timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(self.picked(later).get(1), ("dormant", 100))   # прошло больше 60 дней — пробуем снова

    def test_qty_is_last_stars_pack(self):
        self.buy(1, ago(40), qty=50); self.buy(1, ago(30), qty=500); self.buy(1, ago(20), product="gift", qty=1)
        self.assertEqual(self.picked().get(1), ("rhythm", 500))

    def test_admins_guests_and_unpaid_are_skipped(self):
        self.db.execute("INSERT INTO users(id,user_id,label,lang,reg,is_admin) VALUES(1,5,'','ru','2026-01-01',1)")
        self.db.execute("INSERT INTO steam_users(id,user_id,label,lang,reg,is_admin) VALUES(1,8,'','ru','2026-01-01',1)")
        self.buy(5, ago(20))
        self.buy(winback.GUEST_ID_BASE + 7, ago(20))
        self.buy(7, ago(20), state=2)
        self.buy(8, ago(20), bot="steam")                       # админ Steam-бота
        self.assertEqual(self.picked(), {})

    def test_not_picked_twice_for_same_pause_and_rests_a_week(self):
        self.buy(1, ago(25))                                    # позже самого позднего срока «второй покупки»
        self.assertEqual(winback.assign(self.db, NOW), 1)
        later = (T + timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(self.picked(later), {})               # «вторая покупка» уже была в эту паузу
        self.buy(2, ago(20))
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at) VALUES(?,?,?,?,?)",
                        ("2026-12-12", 2, "rhythm", 0, ago(4)))
        self.assertNotIn(2, self.picked())                    # выбирали 4 дня назад — отдыхает

    def test_blocked_bot_means_no_more_messages(self):
        self.buy(1, ago(70)); self.buy(1, ago(80))
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        ("2026-11-01", 1, "rhythm", 0, ago(45), ago(45), 0))
        self.assertEqual(self.picked(), {})


class AssignTest(Base):
    def test_picks_once_a_day_after_pick_hour(self):
        for u in range(1, 201):
            self.buy(u, ago(25))
        self.assertEqual(winback.assign(self.db, "2026-12-16 09:59:00"), 0)
        self.assertEqual(winback.assign(self.db, NOW), 200)
        self.assertEqual(winback.assign(self.db, "2026-12-16 23:00:00"), 0)
        control = self.db.execute("SELECT SUM(control) FROM winback").fetchone()[0]
        self.assertTrue(15 <= control <= 50, control)          # около 15%

    def test_control_is_stable(self):
        self.assertEqual(winback.in_control("2026-12-16", 42), winback.in_control("2026-12-16", 42))


class ReportTest(Base):
    def group(self, rep, key):
        return next(g for g in rep["groups"] if g["key"] == key)

    def add(self, user, control, at, sent=True, bought=False):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        (at[:10], user, "rhythm", control, at, at if sent and not control else None,
                         1 if sent and not control else None))
        if bought:
            self.buy(user, (datetime.strptime(at, "%Y-%m-%d %H:%M:%S") + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
                     rub=300)

    def test_uplift_against_control(self):
        at = ago(10)
        for u in range(100):                     # получили: купили 30 из 100
            self.add(u, 0, at, bought=u < 30)
        for u in range(100, 120):                # контроль: купили 4 из 20 (20%)
            self.add(u, 1, at, bought=u < 104)
        r = self.group(winback.report(self.db, NOW), "rhythm")["result"]
        self.assertEqual((r["send"], r["bought"], r["control"], r["control_bought"]), (100, 30, 20, 4))
        self.assertEqual(r["extra"], 10)            # (30% − 20%) × 100
        self.assertEqual(r["anyway"], 20)
        self.assertEqual(r["idle"], 70)
        self.assertEqual(r["extra_rub"], 3000)
        self.assertTrue(r["few"])                  # в контроле меньше 30 человек

    def test_purchase_after_the_week_does_not_count_and_open_week_waits(self):
        at = ago(20)
        self.add(1, 0, at)
        self.buy(1, (datetime.strptime(at, "%Y-%m-%d %H:%M:%S") + timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S"))
        self.add(2, 0, ago(3), bought=False)
        g = self.group(winback.report(self.db, NOW), "rhythm")
        self.assertEqual(g["result"]["bought"], 0)
        self.assertEqual(g["waiting"], 1)

    def test_days_bot_did_not_send_are_a_baseline(self):
        at = ago(10)
        for u in range(10):
            self.add(u, u % 5 == 0, at, sent=False, bought=u < 3)
        rep = winback.report(self.db, NOW)
        g = self.group(rep, "rhythm")
        self.assertFalse(rep["sending"])
        self.assertIsNone(g["result"])
        self.assertEqual(g["baseline"], {"n": 10, "bought": 3})

    def test_last_pick_is_shown(self):
        self.add(1, 0, ago(0, 1), sent=False)
        self.add(2, 1, ago(0, 1), sent=False)
        rep = winback.report(self.db, NOW)
        self.assertEqual(rep["last_day"], "2026-12-16")
        self.assertEqual(self.group(rep, "rhythm")["last"], {"send": 1, "control": 1})


if __name__ == "__main__":
    unittest.main()
