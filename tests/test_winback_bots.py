"""Рассылки трёх ботов: «Подарить Premium» в боте звёзд, группы Steam- и Gram-бота, кто какому боту пишет.

Запуск: python3 -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, sender, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-16 17:30:00"
T = datetime(2026, 12, 16, 17, 30)
NOT_FRIEND = {"allow": lambda uid, group, params: not group.endswith("_friend")}   # «Посоветуйте другу» — своя проверка (test_reffriend.py)


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


class FakeBot:
    def __init__(self, fail=None):
        self.sent, self.fail = [], fail or {}

    def call(self, method, payload=None):
        chat = payload["chat_id"]
        if method == "getChat":
            raise sender.TelegramError(400, "Bad Request: chat not found")
        if chat in self.fail:
            raise self.fail[chat]
        self.sent.append(payload)
        return {"message_id": len(self.sent), "rich_message": payload.get("rich_message")}


def button_of(payload):
    rich = payload.get("rich_message", payload)             # как ушло в Telegram или само InputRichMessage
    return rich["blocks"][-1]["buttons"][0]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.next_id = 1
        campaign.seed(self.db, winback.GROUPS, ago(100))

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def buy(self, user, ts, product="stars", qty=100, bot="stars", self_=1):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','SBP','',500,10,?,'',1,?,?)",
            (self.next_id, user, ts, ts, product, qty, self_, bot))
        self.next_id += 1

    def approve(self, group):
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp=? AND status='pending'", (group,))
        self.db.commit()

    def picked(self, now=NOW, **kw):
        return {uid: (reason, params) for uid, reason, _, _, params, _ in winback.pick(self.db, now, **dict(NOT_FRIEND, **kw))}


class PickTest(Base):
    def test_steam_and_gram_buyers_get_their_bot_groups(self):
        self.buy(1, ago(25), product="appstore", bot="steam")                       # один раз — «вторая покупка»
        for d in (40, 30, 20):
            self.buy(2, ago(d), product="roblox", bot="steam")                        # раз в 10 дней, молчит 20
        self.buy(3, ago(25), product="topup", qty=25, bot="gram")
        self.buy(4, ago(200), product="gplay", bot="steam")                          # давно не покупал
        got = self.picked()
        self.assertEqual(got[1], ("steam_second", {"товар": "appstore", "карта": "appstore"}))
        self.assertEqual(got[2], ("steam_rhythm", {"товар": "roblox", "карта": "roblox"}))
        self.assertEqual(got[3], ("gram_second", {"gram": "25 Gram"}))
        self.assertEqual(got[4], ("steam_away", {"товар": "other", "карта": "gplay"}))   # Google Play — «другие карты»

    def test_one_person_one_message_in_the_warmest_group_that_can_be_sent(self):
        self.buy(1, ago(25))                                                         # в боте звёзд — вторая покупка
        for d in (40, 30, 20):
            self.buy(1, ago(d), product="steam", bot="steam")                         # а в Steam-боте — пора пополнить
        self.assertEqual(self.picked()[1][0], "steam_rhythm")
        no_steam = self.picked(allow=lambda uid, reason, params: campaign.bot_of(reason) != "steam")
        self.assertEqual(no_steam[1][0], "second")                                   # Steam-боту писать нечем — пишет бот звёзд

    def test_long_gone_only_if_gone_from_every_bot(self):
        self.buy(1, ago(200))                                                        # в боте звёзд давно не был
        self.buy(1, ago(30), product="appstore", bot="steam")                        # а в Steam-боте брал месяц назад
        self.buy(2, ago(200))
        self.buy(2, ago(100), product="steam", bot="steam")
        got = self.picked()
        self.assertEqual(got[1][0], "steam_second")                                  # «давно вас не было» ему не пишем
        self.assertEqual(got[2][0], "dormant")                                       # ушёл отовсюду — пробуем вернуть

    def test_nobody_is_bothered_right_after_a_purchase_anywhere(self):
        self.buy(1, ago(25))                                                         # бот звёзд: пора «вторую покупку»
        self.buy(1, ago(1), product="topup", qty=10, bot="gram")                     # но вчера купил Gram
        self.buy(2, ago(89), product="premium", qty=3)                               # Premium кончается — напоминаем
        self.buy(2, ago(1), product="steam", bot="steam")
        got = self.picked()
        self.assertNotIn(1, got)
        self.assertEqual(got[2][0], "premium")

    def test_gram_and_games_from_the_stars_bot_go_where_he_buys_now(self):
        self.buy(1, ago(25), product="topup", qty=10)                                # Gram брал в боте звёзд
        self.buy(2, ago(25), product="topup", qty=10)
        self.buy(2, ago(40), product="topup", qty=10, bot="gram")                    # а теперь покупает в Gram-боте
        self.buy(3, ago(25), product="roblox")                                       # Roblox — в разделе игр бота звёзд
        got = self.picked()
        self.assertEqual(got[1], ("second", {"товар": "topup"}))                    # пишет бот звёзд, кнопка — в Gram-бот
        self.assertEqual(got[2][0], "gram_second")                                   # пишет Gram-бот
        self.assertEqual(got[3], ("second", {"товар": "games", "сервис": "Roblox", "карта": "roblox"}))
        msg = campaign.rich_message("Привет!\nВ прошлый раз вы пополняли Roblox.", "second", "Открыть Buddy",
                                    product="games", card="roblox")
        self.assertEqual(button_of(msg)["callback_data"], "BACK")
        self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*campaign.SERVICE_HEAD["roblox"]))   # значок Roblox, не звезда
        self.assertEqual(button_of(msg)["text"], "Открыть Buddy")                     # один значок на сообщение

    def test_blocking_one_bot_does_not_silence_the_others(self):
        self.buy(1, ago(25))
        self.buy(1, ago(25), product="steam", bot="steam")
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        ("2026-10-01", 1, "rhythm", 0, ago(76), ago(76), 0))          # бота звёзд заблокировал
        self.assertEqual(self.picked()[1][0], "steam_second")


class PremiumGiftTest(Base):
    def test_own_premium_gets_one_gift_offer_and_then_the_renewal(self):
        self.buy(1, ago(20), product="premium", qty=6)                               # 6 месяцев, куплен 20 дней назад
        self.buy(2, ago(2), product="premium", qty=3)                                # купил 2 дня назад — рано
        self.buy(3, ago(20), product="premium", qty=6, self_=0)                      # дарил другу — свой не знаем
        got = self.picked()
        self.assertEqual(got[1], ("premium_gift", {"месяцев": 6, "товар": "premium"}))
        self.assertNotIn(2, got)
        self.assertNotEqual(got.get(3, (None,))[0], "premium_gift")
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        ("2026-12-16", 1, "premium_gift", 0, NOW, NOW, 1))
        later = (T + timedelta(days=60)).strftime("%Y-%m-%d %H:%M:%S")
        self.assertNotIn(1, self.picked(later))                                      # второй раз за ту же покупку не зовём
        end = (T + timedelta(days=6 * winback.MONTH_DAYS - 20 - 2)).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(self.picked(end)[1][0], "premium")                          # а под конец — «Продлим?»

    def test_gift_message_opens_the_gift_flow_with_the_premium_star(self):
        msg = campaign.rich_message("Привет, Аня!\nPremium можно подарить другу.", "premium_gift", "Подарить Premium", 6)
        self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*campaign.PREMIUM_STAR))
        btn = msg["blocks"][-1]["buttons"][0]
        self.assertEqual((btn["callback_data"], btn["text"]), ("PREMIUM_GIFT", "Подарить Premium"))   # один значок
        waiting = [v for v in campaign.variants(self.db, ("pending",)) if v["grp"] == "premium_gift"]
        self.assertEqual(len(waiting), 2)                                            # два текста ждут одобрения


class MessageTest(Base):
    def test_steam_bot_buttons_open_the_section_of_his_last_purchase(self):
        cases = {"appstore": "apple_store", "steam": "steam_topup", "playstation": "ps_store", "roblox": "brc:roblox"}
        for product, callback in cases.items():
            msg = campaign.rich_message("Привет!\nПовторим?", "steam_rhythm", "Пополнить", product=product)
            self.assertEqual(button_of(msg)["callback_data"], callback)
            self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*campaign.STEAM_HEAD[product]))
        menu = campaign.rich_message("Привет!\nКроме App Store, есть Steam.", "steam_second", "Открыть Buddy",
                                     product="appstore")
        self.assertEqual(button_of(menu)["callback_data"], "BACK")                    # «Открыть Buddy» — меню Steam-бота
        other = campaign.rich_message("Привет!\nПовторим?", "steam_rhythm", "Открыть Buddy", product="other", card="gplay")
        self.assertEqual(other["blocks"][0]["text"][0], campaign._emoji(*campaign.SERVICE_HEAD["gplay"]))   # что пополнял
        unknown = campaign.rich_message("Привет!\nПовторим?", "steam_rhythm", "Открыть Buddy", product="other", card="x")
        self.assertEqual(unknown["blocks"][0]["text"][0], "Привет!")                  # незнакомая карта — без значка

    def test_gram_bot_always_opens_gram_purchase(self):
        msg = campaign.rich_message("Привет!\nВ прошлый раз вы брали 25 Gram. Повторим?", "gram_rhythm", "Открыть Buddy")
        self.assertEqual(button_of(msg)["callback_data"], "MENU_BUY_TOPUP")
        self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*campaign.GRAM_HEAD))

    def test_new_bot_texts_are_seeded_for_approval_per_product(self):
        rows = self.db.execute("SELECT grp, product, status FROM wb_variants WHERE grp LIKE 'steam_%' "
                               "OR grp LIKE 'gram_%'").fetchall()
        self.assertTrue(all(status == "pending" for _, _, status in rows))
        steam = {(g, p) for g, p, _ in rows if g == "steam_rhythm"}
        self.assertEqual(steam, {("steam_rhythm", p) for p in campaign.STEAM_PRODUCTS})   # у каждого товара свой
        for (grp, product), (text, label) in campaign.PRODUCT_TEXTS.items():
            if grp in campaign.STEAM_PRODUCT_GROUPS:
                for word in ("звёзд", "Premium", "подар", "—"):
                    self.assertNotIn(word, text)                                       # Steam-бот это не продаёт

    def test_proposals_check_products_and_placeholders(self):
        vid = campaign.propose(self.db, "steam_second", "Привет, {имя}!\nКроме Steam есть App Store.", "Открыть Buddy",
                               "тест", "manual", NOW, product="steam")
        self.assertIsNotNone(vid)
        with self.assertRaises(ValueError):
            campaign.propose(self.db, "steam_second", "Привет!", "Открыть Buddy", "тест", "manual", NOW, product="gift")
        self.assertIn("Gram-бота", campaign.check_variant("rhythm", "Брали {gram}", "Купить"))
        self.assertIsNone(campaign.check_variant("gram_rhythm", "Брали {gram}", "Купить Gram"))
        self.assertIn("бота звёзд", campaign.check_variant("steam_rhythm", "Брали {звёзды}", "Купить"))


class AssignTest(Base):
    def setUp(self):
        super().setUp()
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_cap','3')")
        for group in ("steam_second", "gram_second"):
            self.approve(group)

    def test_bots_without_token_are_not_picked_and_each_bot_has_its_own_cap(self):
        for u in range(1, 11):
            self.buy(u, ago(25), product="steam", bot="steam")
            self.buy(100 + u, ago(25), product="topup", qty=5, bot="gram")
            self.buy(200 + u, ago(25))
        winback.assign(self.db, NOW, bots=("stars", "steam"))
        rows = self.db.execute("SELECT reason, SUM(control=0), COUNT(*) FROM winback GROUP BY reason").fetchall()
        by = {r: n for r, n, _ in rows}
        self.assertNotIn("gram_second", by)                                          # у Gram-бота нет токена
        self.assertEqual(by.get("steam_second"), 3)                                  # у каждого бота свой лимит
        self.assertEqual(by.get("second"), 3)


class SenderTest(Base):
    def test_letters_of_every_group_leave_only_from_their_own_bot_and_open_it(self):
        """Звёзды, GPT и VPN — разные проекты: письмо VPN не может уйти из бота звёзд, и наоборот."""
        self.db.commit()
        s = sender.Sender(self.store.db_path, {bot: FakeBot() for bot in campaign.BOTS}, lambda: "2026-12-16 18:00:00", days=object())   # есть чем начислять дни
        self.addCleanup(s.db.close)
        s._due = lambda day, now, groups, limit: [(group,) for group in groups]           # пора писать всем группам сразу
        taken = []
        s._send_rows = lambda bot, client, rows, *rest: taken.extend((group, client) for group, in rows) or 0
        with mock.patch.object(sender.vpnwinback, "bot_silent", return_value=False), mock.patch.object(sender, "BATCH", 100):
            for bot, client in s.clients.items():
                s._tick_bot(bot, client, "2026-12-16 18:00:00")
        self.assertEqual(sorted(group for group, _ in taken), sorted(campaign.ARMS))       # каждая группа — один раз
        for group, client in taken:
            self.assertIs(client, s.clients[campaign.bot_of(group)])
        links = {"gpt": "https://t.me/Buddy_SIbot", "vpn": "https://t.me/Buddy_vpnbot"}
        self.db.execute("UPDATE wb_variants SET status='active'")
        for v in campaign.variants(self.db):
            target = campaign.button(v["grp"], v["button"] or "Открыть", product=v["product"])
            url, bot = target.get("url") or "", campaign.bot_of(v["grp"])
            if bot in links and url:
                self.assertTrue(url.startswith(links[bot]), (v["grp"], url))
            self.assertFalse(any(url.startswith(link) for other, link in links.items() if other != bot), (v["grp"], url))

    def test_each_message_goes_from_its_bot_and_test_needs_that_bots_token(self):
        self.approve("steam_second")
        vid = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "steam_second" and v["product"] == "appstore")
        stars_vid = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "second")
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params) VALUES(?,?,?,?,?,?,?)",
                        ("2026-12-16", 1, "steam_second", 0, "2026-12-16 17:05:00", vid, json.dumps({"товар": "appstore"})))
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params) VALUES(?,?,?,?,?,?,?)",
                        ("2026-12-16", 2, "second", 0, "2026-12-16 17:05:00", stars_vid, json.dumps({"звёзды": "500"})))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()
        stars_bot, steam_bot = FakeBot(), FakeBot()
        s = sender.Sender(self.store.db_path, {"stars": stars_bot, "steam": steam_bot}, lambda: "2026-12-16 18:00:00")
        s.stop_event.wait = lambda seconds: None
        self.assertEqual(s.tick(), 2)
        self.assertEqual([m["chat_id"] for m in steam_bot.sent], [1])
        self.assertEqual([m["chat_id"] for m in stars_bot.sent], [2])
        self.assertEqual(button_of(steam_bot.sent[0])["callback_data"], "BACK")       # «Открыть Buddy» — меню Steam-бота
        gram_vid = next(v["id"] for v in campaign.variants(self.db, ("pending",)) if v["grp"] == "gram_rhythm")
        problem, _ = s.test(777, gram_vid)
        self.assertIn("Gram-бот", problem)                                            # без токена Gram-бот пробу не шлёт
        self.assertEqual(s.bots, ("stars", "steam"))

    def test_bad_token_pauses_only_that_bot(self):
        self.approve("steam_second")
        vid = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "steam_second" and v["product"] == "steam")
        stars_vid = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "second")
        for uid, reason, variant in ((1, "steam_second", vid), (2, "second", stars_vid)):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params) VALUES(?,?,?,?,?,?,?)",
                            ("2026-12-16", uid, reason, 0, "2026-12-16 17:05:00", variant,
                             json.dumps({"товар": "steam", "звёзды": "500"})))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()
        stars_bot = FakeBot()
        steam_bot = FakeBot({1: sender.TelegramError(401, "Unauthorized")})
        s = sender.Sender(self.store.db_path, {"stars": stars_bot, "steam": steam_bot}, lambda: "2026-12-16 18:00:00")
        s.stop_event.wait = lambda seconds: None
        self.assertEqual(s.tick(), 1)                                                 # бот звёзд пишет дальше
        self.assertEqual(s.bot_status["steam"]["state"], "error")
        self.assertEqual(len(stars_bot.sent), 1)


if __name__ == "__main__":
    unittest.main()
