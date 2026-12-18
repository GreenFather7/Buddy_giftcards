"""Что работает: связи с оплатой по экранам и пути возврата бросивших.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import events, insights  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-18 12:00:00"
T = datetime(2026, 12, 18, 12, 0)


def ago(hours):
    return (T - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


class InsightsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.db.executescript(events.SCHEMA)
        self.sid = self.oid = 1
        insights.MIN_N = 5

    def tearDown(self):
        insights.MIN_N = 50
        self.db.close()
        self.dir.cleanup()

    def screen(self, uid, hours_ago, paid, price="regular", stars=100, reminded=0):
        self.db.execute("INSERT INTO pay_screens(id,user_id,ts,product,stars,price_kind,paid,reminded) VALUES(?,?,?,?,?,?,?,?)",
                        (self.sid, uid, ago(hours_ago), "stars", stars, price, paid, reminded))
        self.sid += 1

    def buy(self, uid, hours_ago):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,'stars','bot','SBP','',300,10,100,'',1,1,'stars')", (self.oid, uid, ago(hours_ago), ago(hours_ago)))
        self.oid += 1

    def test_newcomers_and_returning_are_compared_separately(self):
        for u in range(1, 21):                     # новички: 2 из 20 оплатили
            self.screen(u, 50, 1 if u <= 2 else 0)
        for u in range(101, 121):                  # покупавшие раньше: 14 из 20
            self.buy(u, 500)
            self.screen(u, 50, 1 if u <= 114 else 0, price="sub")
        dr = insights.drivers(self.db, NOW)
        self.assertEqual(dr["screens"], 40)
        self.assertEqual(dr["strata"], {"впервые": 10.0, "уже покупал": 70.0})
        price = next(d for d in dr["dims"] if d["key"] == "price")
        sub = next(v for v in price["values"] if v["value"] == "цена подписчика")
        self.assertEqual(sub["rate"], 70.0)
        self.assertEqual(sub["within"]["уже покупал"]["diff"], 0.0)   # внутри покупавших подписка ничего не добавляет

    def test_comeback_paths(self):
        self.screen(1, 30, 0); self.buy(1, 10)                       # вернулся сам на следующий день
        self.screen(2, 30, 0, reminded=1); self.buy(2, 29.6)          # купил через 20 минут после напоминания бота
        self.screen(3, 30, 0); self.screen(3, 20, 1, price="sub"); self.buy(3, 20)   # подписался и купил дешевле
        self.screen(4, 30, 0)
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        (ago(28)[:10], 4, "cart", 0, ago(28), ago(28), 1))
        self.buy(4, 27)                                               # после нашего сообщения
        self.screen(5, 30, 0)                                         # не вернулся
        cb = insights.comebacks(self.db, NOW)
        paths = {p["path"]: p["n"] for p in cb["paths"]}
        self.assertEqual(paths, {"вернулся сам": 1, "после напоминания бота (в течение часа)": 1,
                                 "подписался на канал и купил дешевле": 1, "после нашего сообщения": 1})
        self.assertEqual((cb["abandoned"], cb["returned"]), (5, 4))
        case = next(c for c in cb["cases"] if c["user_id"] == 4)
        self.assertEqual(case["message"], "cart")

    def test_hypotheses_name_the_first_purchase_barrier(self):
        for u in range(1, 21):
            self.screen(u, 50, 1 if u <= 2 else 0)
        for u in range(101, 121):
            self.buy(u, 500)
            self.screen(u, 50, 1 if u <= 114 else 0)
        hyp = insights.hypotheses(insights.drivers(self.db, NOW))
        self.assertTrue(any("первая покупка" in h for h in hyp))


if __name__ == "__main__":
    unittest.main()
