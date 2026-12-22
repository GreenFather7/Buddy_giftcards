"""Рефералка: кого звать приглашать друзей, кому показать баланс, и успех — новый приглашённый, а не покупка.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, events, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-18 10:00:30"
T = datetime(2026, 12, 18, 10, 0, 30)
NOT_FRIEND = {"allow": lambda uid, group, params: not group.endswith("_friend")}   # «Посоветуйте другу» — своя проверка (test_reffriend.py)


def ago(days):
    return (T - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


class RefTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.db.executescript(events.SCHEMA)
        self.next_id = 1

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def buy(self, user, days_ago, self_=1):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,'stars','bot','SBP','',300,10,100,'',1,?,'stars')",
            (self.next_id, user, ago(days_ago), ago(days_ago), self_))
        self.next_id += 1

    def test_game_prize_is_a_bear_or_an_nft_gift(self):
        campaign.seed(self.db, winback.GROUPS, NOW)
        old = campaign.PRODUCT_EARLIER[("ref_invite", "opened")][0]
        self.db.execute("UPDATE wb_variants SET text=? WHERE grp='ref_invite' AND product='opened'", (old,))
        campaign.seed(self.db, winback.GROUPS, NOW)                    # текст ещё не уходил — меняется сам
        text, status = self.db.execute("SELECT text, status FROM wb_variants WHERE grp='ref_invite' "
                                       "AND product='opened'").fetchone()
        self.assertTrue(text.endswith("шанс выиграть медведя или NFT-подарок."))
        self.assertEqual(status, "pending")

    def picked(self):
        return {uid: (reason, params) for uid, reason, _, _, params, _ in winback.pick(self.db, NOW, **NOT_FRIEND)
                if reason in campaign.REF_GROUPS}

    def test_who_is_asked_to_invite_friends(self):
        self.buy(1, 30); self.buy(1, 2)                         # постоянный, купил 2 дня назад
        self.buy(2, 30); self.buy(2, 2)
        self.db.execute("INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars','e1',2,?, 'click','MENU_REFERRAL')",
                        (ago(5),))                              # смотрел реферальный раздел
        self.buy(3, 2, self_=0)                                 # дарит другу (одна покупка)
        self.buy(4, 30); self.buy(4, 20)                        # покупка давно — не к месту
        self.buy(5, 2)                                          # одна покупка себе — пока рано
        got = self.picked()
        self.assertEqual(got[1], ("ref_invite", {"товар": "loyal"}))
        self.assertEqual(got[2], ("ref_invite", {"товар": "opened"}))
        self.assertEqual(got[3], ("ref_invite", {"товар": "gifter"}))
        self.assertNotIn(4, got)
        self.assertNotIn(5, got)

    def test_those_who_already_invite_hear_their_balance_once_a_month(self):
        for uid in (1, 2):
            self.buy(uid, 30); self.buy(uid, 2)                 # недавно покупал — возврат не нужен
            self.db.execute("INSERT INTO ref_pairs(owner, ref) VALUES(?, ?)", (uid, 100 + uid))
        self.db.execute("INSERT INTO ref_balance(user_id, balance, total, status) VALUES(1, 5, 8, 'on_hold'), (2, 0.3, 0.3, 'on_hold')")
        got = self.picked()
        self.assertEqual(got[1], ("ref_active", {"баланс": "5,00 USDT"}))
        self.assertNotIn(2, got)                                # меньше 1 USDT — показывать нечего
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        ("2026-12-08", 1, "ref_active", 0, ago(10), ago(10), 1))
        self.assertNotIn(1, self.picked())                      # писали 10 дней назад — рано

    def test_success_is_a_new_invited_friend_not_a_purchase(self):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,?,?,?,?,?)",
                        ("2026-12-01", 1, "ref_invite", 0, ago(17), ago(17), 1, 1))
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at) VALUES(?,?,?,?,?)",
                        ("2026-12-01", 2, "ref_invite", 1, ago(17)))
        self.db.execute("INSERT INTO ref_pairs(owner, ref) VALUES(1, 500)")
        self.db.execute("INSERT INTO users(id,user_id,label,lang,reg,is_admin) VALUES(1, 500, '1', 'ru', ?, 0)", (ago(15),))
        self.buy(2, 15)                                         # контроль сам купил — для рефералки это не успех
        rows = {r[1]: r for r in campaign.outcomes(self.db, NOW)}
        self.assertEqual(rows and [(r[1], r[5]) for r in campaign.outcomes(self.db, NOW)], [(0, 1), (1, 0)])

    def test_buttons_open_the_referral_sections(self):
        invite = campaign.rich_message("Привет!\nПриглашайте друзей.", "ref_invite", "Пригласить друзей", product="loyal")
        self.assertEqual(invite["blocks"][-1]["buttons"][0]["callback_data"], "MENU_REFERRAL")
        self.assertEqual(invite["blocks"][0]["text"][0], campaign._emoji(campaign.TEXT_EMOJI["🎁"], "🎁"))
        mine = campaign.rich_message("Привет!\nНа балансе 5 USDT.", "ref_active", "Мои рефералы")
        self.assertEqual(mine["blocks"][-1]["buttons"][0]["callback_data"], "MY_REFERRALS")


if __name__ == "__main__":
    unittest.main()
