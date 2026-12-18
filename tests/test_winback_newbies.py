"""Новички: запустили бота и ничего не купили — одно сообщение через 1–3 дня, свой лимит, своё время.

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
NOW = DAY + " 10:00:30"
T = datetime(2026, 12, 16, 10, 0, 30)


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


class FakeBot:
    def __init__(self):
        self.sent = []

    def call(self, method, payload=None):
        self.sent.append(payload)
        return {"message_id": len(self.sent)}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.next_id, self.uid_row = 1, 1
        campaign.seed(self.db, winback.GROUPS, ago(100))

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def start(self, user, when, bot="stars", admin=0):
        table = winback.USER_TABLES[bot]
        self.db.execute("INSERT INTO %s(id,user_id,label,lang,reg,is_admin) VALUES(?,?,'','ru',?,?)" % table,
                        (self.uid_row, user, when, admin))
        self.uid_row += 1

    def buy(self, user, ts, bot="stars"):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,'stars','bot','SBP','',300,10,100,'',1,1,?)", (self.next_id, user, ts, ts, bot))
        self.next_id += 1

    def picked(self, now=NOW):
        return {uid: (reason, params) for uid, reason, _, _, params, _ in winback.pick(self.db, now)}


class PickTest(Base):
    def test_who_is_a_newcomer(self):
        self.start(1, ago(2))                                  # запустил 2 дня назад, ничего не купил
        self.start(2, ago(0, 5))                               # только что — ещё рано
        self.start(3, ago(20))                                 # давно — уже не новичок
        self.start(4, ago(2)); self.buy(4, ago(1))             # купил — пишут ему уже как покупателю
        self.start(5, ago(2), admin=1)
        self.start(6, ago(2), bot="steam")
        self.start(7, ago(2), bot="gram")
        self.start(8, ago(2)); self.buy(8, ago(1), bot="steam")   # купил в другом боте — не новичок
        got = self.picked()
        self.assertEqual(got[1], ("first", {}))
        self.assertEqual(got[6], ("steam_first", {"карта": "steam"}))   # значок Steam перед заголовком
        self.assertEqual(got[7], ("gram_first", {}))
        for uid in (2, 3, 5):
            self.assertNotIn(uid, got)
        self.assertNotEqual(got.get(4, (None,))[0], "first")
        self.assertNotEqual(got.get(8, (None,))[0], "first")

    def test_only_once(self):
        self.start(1, ago(2))
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        ("2026-12-15", 1, "first", 0, ago(1), ago(1), 1))
        later = (T + timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
        self.assertNotIn(1, self.picked(later))


class AssignTest(Base):
    def test_newcomers_have_their_own_cap_and_their_start_hour(self):
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_cap','3')")
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp IN ('first','second')")
        for u in range(1, 21):
            self.buy(u, ago(25))                               # покупатели: «вторая покупка»
            self.start(100 + u, ago(2)[:11] + "21:15:00")      # новички, заходили в 21
        winback.assign(self.db, NOW)
        rows = dict(self.db.execute("SELECT reason, SUM(control=0) FROM winback GROUP BY 1").fetchall())
        self.assertEqual(rows.get("second"), 3)                # лимит покупателей — свой
        self.assertGreater(rows.get("first", 0), 3)            # новички — не в очереди за ними
        hours = {h for (h,) in self.db.execute("SELECT DISTINCT hour FROM winback WHERE reason='first' "
                                               "AND hour_arm='own'")}
        self.assertEqual(hours, {"21"})                        # пишем в тот час, когда заходил

    def test_sender_keeps_both_caps(self):
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_cap','2')")
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp IN ('first','second')")
        first = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "first")
        second = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "second")
        for u in range(1, 6):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,?,?,?,?,?,?,?)",
                            (DAY, u, "second", 0, NOW, second, json.dumps({"звёзды": "500"}), "11"))
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,?,?,?,?,?,?,?)",
                            (DAY, 100 + u, "first", 0, NOW, first, None, "11"))
        self.db.commit()
        bot = FakeBot()
        s = sender.Sender(self.store.db_path, bot, lambda: DAY + " 11:30:00")
        s.stop_event.wait = lambda seconds: None
        while s.tick():
            pass
        sent = dict(self.db.execute("SELECT reason, COUNT(*) FROM winback WHERE sent IS NOT NULL GROUP BY 1").fetchall())
        self.assertEqual(sent, {"second": 2, "first": 5})


class MessageTest(unittest.TestCase):
    def test_newcomer_messages(self):
        stars = campaign.rich_message("Привет!\nВы заглядывали в Buddy.", "first", "Купить звёзды")
        self.assertEqual(stars["blocks"][0]["text"][0], campaign._emoji(*campaign.BUY_STAR))
        self.assertEqual(stars["blocks"][-1]["buttons"][0]["callback_data"], "MENU_BUY_SELF")
        menu = campaign.rich_message("Привет!\nВы заглядывали в Buddy.", "first", "Открыть Buddy")
        self.assertEqual(menu["blocks"][-1]["buttons"][0]["callback_data"], "BACK")
        steam = campaign.rich_message("Привет!\nВы заглядывали в Buddy.", "steam_first", "Открыть Buddy", card="steam")
        self.assertEqual(steam["blocks"][0]["text"][0], campaign._emoji(*campaign.SERVICE_HEAD["steam"]))
        gram = campaign.rich_message("Привет!\nВы заглядывали в Buddy.", "gram_first", "Купить Gram")
        self.assertEqual(gram["blocks"][-1]["buttons"][0]["callback_data"], "MENU_BUY_TOPUP")


if __name__ == "__main__":
    unittest.main()
