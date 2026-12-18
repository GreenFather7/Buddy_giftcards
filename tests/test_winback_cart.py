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

    def bonus(self, user, detail, hours_ago=200):
        """Отметка бота в журнале действий: first_gift:sent — медведя подарили, first_gift:holdout — его контрольная группа."""
        self.db.execute("INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars',?,?,?,'bonus',?)",
                        ("b%d" % self.next_id, user, ago(hours_ago), detail))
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
            self.buy(uid, 500)
            self.bonus(uid, "first_gift:sent", 499)                    # медведя уже подарили — обычное напоминание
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

    def test_bear_is_promised_to_everyone_who_has_not_got_it_yet(self):
        import zlib
        gets = [u for u in range(1, 400) if zlib.crc32(str(u).encode()) % 100 >= 50][:8]
        holdout = next(u for u in range(1, 400) if zlib.crc32(str(u).encode()) % 100 < 50)
        self.screen(gets[0], 3, stars=500)                              # первая покупка, 500 звёзд — медведь будет
        self.screen(gets[1], 3, product="premium", stars=None, months=3)
        self.screen(gets[2], 3, stars=100)                              # маленький заказ — маржи может не хватить
        self.screen(gets[3], 3, stars=500); self.buy(gets[3], 100)      # покупал, но медведя не получал — будет
        self.screen(gets[4], 3, stars=500); self.buy(gets[4], 100)
        self.bonus(gets[4], "first_gift:sent", 99)                      # медведя уже подарили — второго не будет
        self.screen(gets[5], 3, stars=500); self.buy(gets[5], 4)        # купил позже, чем дошёл наш журнал, — не знаем
        self.screen(gets[6], 3, stars=500)
        self.bonus(gets[6], "first_gift:holdout")                       # бот сам отметил его контрольную группу
        self.screen(holdout, 3, stars=500)                              # контрольная группа бота — медведя нет
        self.bonus(999, "first_gift:low_margin", 10)                    # журнал бота звёзд — по 10 часов назад
        winback.assign_carts(self.db, NOW)
        got = self.rows()
        self.assertEqual(got[gets[0]][1], {"что": "500\u00a0звёзд", "товар": "bear", "карта": "stars"})
        self.assertEqual(got[gets[1]][1]["товар"], "bear")
        self.assertEqual(got[gets[3]][1]["товар"], "bear")
        for uid in (gets[2], gets[4], gets[5], gets[6], holdout):
            self.assertEqual(got[uid][1]["товар"], "stars_regular")    # обычное напоминание, без обещания
        msg = campaign.rich_message("Привет!\nОплатите — и медведь ваш.", "cart", "Купить и получить медведя",
                                    product="bear", card="premium")
        self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*campaign.BEAR_HEAD))
        self.assertEqual(campaign.BEAR_HEAD[0], "5271557457980730243")  # анимация подарка «Мишка», а не значок меню
        self.assertEqual(campaign.head_icon("gift", 10), campaign._emoji(*campaign.BEAR_HEAD))   # тот же подарок
        self.assertEqual(msg["blocks"][-1]["buttons"][0]["callback_data"], "MENU_BUY_PREMIUM")

    def test_bear_text_does_not_say_first_purchase(self):
        old = campaign.PRODUCT_EARLIER[("cart", "bear")][0]
        self.db.execute("UPDATE wb_variants SET text=?, status='pending' WHERE grp='cart' AND product='bear'", (old,))
        campaign.seed(self.db, winback.GROUPS, NOW)                    # текст ещё не уходил — меняется сам
        text, status, why = self.db.execute("SELECT text, status, why FROM wb_variants WHERE grp='cart' "
                                            "AND product='bear'").fetchone()
        self.assertNotIn("первую покупку", text)
        self.assertEqual(status, "pending")                             # одобрять — всё равно вам
        self.assertIn("ещё не дарили", why)

    def test_bear_marks_outlive_the_event_cleanup(self):
        self.bonus(1, "first_gift:sent", 24 * 200)
        self.bonus(2, "first_gift:holdout", 24 * 200)
        self.bonus(3, "raffle_tickets:2", 24 * 200)
        events.Events.cleanup(type("E", (), {"store": self.store})(), NOW)
        left = {u for (u,) in self.db.execute("SELECT user_id FROM events")}
        self.assertEqual(left, {1, 2})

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
