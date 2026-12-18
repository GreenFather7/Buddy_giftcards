"""Бросил оплату: открыл экран оплаты и не оплатил — через свой срок, про то, что выбирал; обычная цена — канал скидки.

Запуск: python3 -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, events, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-18 15:00:00"
T = datetime(2026, 12, 18, 15, 0)


def ago(hours):
    return (T - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


class CartTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.db.executescript(events.SCHEMA)
        campaign.seed(self.db, winback.GROUPS, ago(1000))
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp='cart'")
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_weights',?)",
                        (json.dumps({"arms": {"cart": {"2": 1.0}}}),))      # всем — через 2 часа
        self.next_id = 1
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def screen(self, user, hours_ago, product="stars", stars=500, months=None, price="regular", paid=0, reminded=1):
        self.db.execute("INSERT INTO pay_screens(id,user_id,ts,product,stars,months,gift_id,price_kind,paid,reminded,closed) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (self.next_id, user, ago(hours_ago), product, stars, months, None,
                                                         price, paid, reminded, ago(hours_ago - 0.5)))
        self.next_id += 1
        self.db.commit()

    def buy(self, user, hours_ago):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,'stars','bot','SBP','',300,10,100,'',1,1,'stars')",
            (1000 + self.next_id, user, ago(hours_ago), ago(hours_ago)))
        self.next_id += 1
        self.db.commit()

    def rows(self):
        return {uid: (reason, json.loads(params) if params else None) for uid, reason, params in
                self.db.execute("SELECT user_id, reason, params FROM winback")}

    def test_who_is_caught_up_and_with_what(self):
        self.screen(1, 3)                                              # обычная цена, бросил 3 часа назад
        self.screen(2, 3, price="sub")                                 # цена подписчика
        self.screen(3, 3, product="premium", stars=None, months=3)
        self.screen(4, 1)                                              # бросил только что — рано
        self.screen(5, 3); self.buy(5, 2)                              # потом купил — не пишем
        self.screen(6, 4); self.screen(6, 3, paid=1)                   # следом оплатил другой экран
        self.screen(7, 60)                                             # давно — не догоняем
        for uid in (1, 2, 3):
            self.buy(uid, 500)                                         # уже покупали — медведь не за эту покупку
        winback.assign_carts(self.db, NOW)
        got = self.rows()
        self.assertEqual(got[1], ("cart", {"что": "500 звёзд", "товар": "stars_regular"}))
        self.assertEqual(got[2][1]["товар"], "stars")
        self.assertEqual(got[3][1], {"что": "Premium на 3 месяца", "товар": "premium"})
        for uid in (4, 5, 6, 7):
            self.assertNotIn(uid, got)

    def test_once_per_screen_and_not_at_night(self):
        self.screen(1, 3)
        self.assertEqual(winback.assign_carts(self.db, "2026-12-18 23:10:00"), 0)   # ночью не пишем
        self.assertEqual(winback.assign_carts(self.db, NOW), 1)
        self.assertEqual(winback.assign_carts(self.db, "2026-12-18 16:00:00"), 0)   # уже догоняли этот экран

    def test_fifteen_minutes_instead_of_the_bots_own_reminder(self):
        self.db.execute("UPDATE meta SET value=? WHERE key='wb_weights'", (json.dumps({"arms": {"cart": {"0.25": 1.0}}}),))
        self.db.commit()
        self.screen(1, 0.3, reminded=0)                                 # бот не напоминал — пишем через 15 минут
        self.screen(2, 0.3, reminded=1)                                 # бот уже напомнил — ждём 2 часа, не дважды
        self.screen(3, 0.1, reminded=0)                                 # 6 минут — ещё может платить
        winback.assign_carts(self.db, NOW)
        got = self.rows()
        self.assertIn(1, got)
        self.assertNotIn(2, got)
        self.assertNotIn(3, got)
        arm = self.db.execute("SELECT arm FROM winback WHERE user_id=1").fetchone()[0]
        self.assertEqual(arm, "0.25")
        self.assertEqual(campaign.ARM_NAMES[("cart", "0.25")], "через 15 мин после брошенной оплаты")

    def test_first_purchase_with_a_sure_bear_hears_about_the_bear(self):
        import zlib
        gets = [u for u in range(1, 400) if zlib.crc32(str(u).encode()) % 100 >= 50][:4]
        holdout = next(u for u in range(1, 400) if zlib.crc32(str(u).encode()) % 100 < 50)
        self.screen(gets[0], 3, stars=500)                              # первая покупка, 500 звёзд — медведь будет
        self.screen(gets[1], 3, product="premium", stars=None, months=3)
        self.screen(gets[2], 3, stars=100)                              # маленький заказ — маржи может не хватить
        self.screen(gets[3], 3, stars=500); self.buy(gets[3], 100)      # уже покупал — медведя не будет
        self.screen(holdout, 3, stars=500)                              # контрольная группа бота — медведя нет
        winback.assign_carts(self.db, NOW)
        got = self.rows()
        self.assertEqual(got[gets[0]][1], {"что": "500\u00a0звёзд", "товар": "bear", "карта": "stars"})
        self.assertEqual(got[gets[1]][1]["товар"], "bear")
        for uid in (gets[2], gets[3], holdout):
            self.assertEqual(got[uid][1]["товар"], "stars_regular")    # обычное напоминание, без обещания
        msg = campaign.rich_message("Привет!\nЗа первую покупку — медведь.", "cart", "Купить и получить медведя",
                                    product="bear", card="premium")
        self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*campaign.BEAR_HEAD))
        self.assertEqual(msg["blocks"][-1]["buttons"][0]["callback_data"], "MENU_BUY_PREMIUM")

    def test_regular_price_message_offers_the_discount_channel_first(self):
        msg = campaign.rich_message("Привет!\nВы выбирали 500 звёзд, но не оплатили.", "cart", "Купить звёзды",
                                    product="stars_regular")
        buttons = msg["blocks"][-1]["buttons"]
        self.assertEqual(buttons[0], {"text": "Подписаться на канал", "style": "primary", "url": campaign.CHANNEL_URL})
        self.assertEqual(buttons[1]["callback_data"], "MENU_BUY_SELF")
        premium = campaign.rich_message("Привет!\nВы выбирали Premium.", "cart", "Оформить Premium", product="premium")
        self.assertEqual(premium["blocks"][-1]["buttons"][0]["callback_data"], "MENU_BUY_PREMIUM")
        self.assertEqual(premium["blocks"][0]["text"][0], campaign._emoji(*campaign.PREMIUM_STAR))
        self.assertEqual(len(premium["blocks"][-1]["buttons"]), 1)
        text = campaign._NOW["cart"]
        self.assertIn("канал", text)
        self.assertIn("{что}", text)


if __name__ == "__main__":
    unittest.main()
