"""«Посоветуйте другу»: кого просим, в каком порядке, что пишем и куда ведёт кнопка (dashboard/reffriend.py).

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dashboard import campaign, events, reffriend, sender, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402
from test_winback_ref import NOW, ago  # noqa: E402


STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.db.executescript(events.SCHEMA)
        self.next_id = 1

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def buy(self, user, days_ago, qty=100, product="stars", state=1, bot="stars", self_=1):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','SBP','',300,10,?,'',?,?,?)",
            (self.next_id, user, ago(days_ago), ago(days_ago), product, qty, state, self_, bot))
        self.next_id += 1

    def friend(self, owner, ref, days_ago):
        self.db.execute("INSERT INTO ref_pairs(owner, ref) VALUES(?, ?)", (owner, ref))
        self.db.execute("INSERT INTO users(id,user_id,label,lang,reg,is_admin) VALUES(?,?,?,'ru',?,0)",
                        (ref, ref, str(owner), ago(days_ago)))

    def letter(self, owner, days_ago, ok=1, control=0, reason=reffriend.GROUP):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,?,?,?,?,1)",
                        (ago(days_ago)[:10], owner, reason, control, ago(days_ago), None if control else ago(days_ago),
                         None if control else ok))


class WhoTest(Base):
    def picked(self, allow=None):
        return {uid: (reason, params) for uid, reason, _, _, params, _ in winback.pick(self.db, NOW, allow=allow)
                if reason in campaign.REF_GROUPS}

    def test_every_recent_buyer_is_asked_with_the_text_for_him(self):
        self.buy(1, 40); self.buy(1, 5); self.friend(1, 101, 200)       # уже приводил друга
        self.buy(2, 5); self.friend(9, 2, 30)                           # сам пришёл от друга
        self.buy(3, 1.5)                                                # только что купил впервые
        self.buy(4, 40); self.buy(4, 5)                                 # просто покупатель
        self.buy(5, 0.2)                                                # купил только что — подождём хотя бы день
        self.buy(6, 8)                                                  # купил один раз на прошлой неделе — тоже просим
        self.buy(7, 40)                                                 # один раз и больше месяца назад — уже не просим
        got = self.picked()
        same = {"где": "где взять звёзды", "брал": "stars"}
        self.assertEqual({u: p for u, (_, p) in got.items()},
                         {1: dict(same, товар="inviter", друзья="друга"), 2: dict(same, товар="came"), 3: dict(same, товар="fresh"), 6: dict(same, товар="fresh"),
                          4: dict(same, товар="regular", раз="2 раза")})
        self.assertEqual({r for r, _ in got.values()}, {reffriend.GROUP})

    def test_mass_inviters_are_not_asked(self):
        self.buy(1, 40); self.buy(1, 5)
        for n in range(reffriend.MASS_FROM):
            self.friend(1, 1000 + n, 100)
        self.assertNotIn(1, self.picked())
        self.assertNotIn(1000, self.picked())
        self.buy(1000, 1.5)                                             # пришёл по массовой ссылке — обычный новый покупатель
        self.assertEqual(self.picked()[1000][1]["товар"], "fresh")

    def test_until_the_text_is_approved_the_old_mailing_goes_on(self):
        self.buy(4, 40); self.buy(4, 2)
        self.assertEqual(self.picked(lambda uid, group, params: group != reffriend.GROUP)[4][0], "ref_invite")

    def test_when_the_new_mailing_starts_the_weakest_old_group_stops(self):
        self.buy(4, 40); self.buy(4, 2)                                 # постоянный: приводит хуже всех
        self.buy(5, 40); self.buy(5, 2)
        self.db.execute("INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars','e1',5,?,'click','MENU_REFERRAL')",
                        (ago(4),))                                      # сам смотрел реферальный раздел
        only_best = lambda uid, group, params: group != reffriend.GROUP or params["товар"] != "regular"   # noqa: E731
        got = self.picked(only_best)
        self.assertNotIn(4, got)
        self.assertEqual(got[5], ("ref_invite", {"товар": "opened"}))

    def test_asked_about_friends_once_a_month(self):
        self.buy(4, 40); self.buy(4, 5)
        self.letter(4, 20, reason="ref_invite")
        self.assertNotIn(4, self.picked())

    def test_the_best_groups_go_first_when_the_day_is_limited(self):
        self.buy(4, 40); self.buy(4, 5)
        self.buy(3, 1.5)
        self.buy(1, 40); self.buy(1, 5); self.friend(1, 101, 200)
        items = winback.pick(self.db, NOW)
        items.sort(key=lambda p: winback.queue_key(p, "2026-12-18"))
        self.assertEqual([p[0] for p in items if p[1] == reffriend.GROUP], [1, 3, 4])

    def test_premium_and_gift_buyers_go_before_star_buyers(self):
        for uid, product in ((1, "stars"), (2, "premium"), (3, "stars"), (4, "gift"), (5, "stars")):
            self.buy(uid, 40, product=product, qty=1); self.buy(uid, 5, product=product, qty=1)
        items = sorted(winback.pick(self.db, NOW), key=lambda p: winback.queue_key(p, "2026-12-18"))
        self.assertEqual({p[0] for p in items[:2]}, {2, 4})

    def test_numbers_are_in_plain_russian(self):
        self.assertEqual([reffriend.friends_text(n) for n in (1, 2, 5, 12, 21)],
                         ["друга", "двух друзей", "пять друзей", "12 друзей", "21 друга"])
        self.assertEqual([reffriend.times_text(n) for n in (2, 5, 12, 21, 23)], ["2 раза", "5 раз", "12 раз", "21 раз", "23 раза"])

    def test_letters_wait_for_approval_and_sound_like_people(self):
        campaign.seed(self.db, winback.GROUPS, NOW)
        rows = self.db.execute("SELECT product, text, button, status FROM wb_variants WHERE grp=? ORDER BY id",
                               (reffriend.GROUP,)).fetchall()
        self.assertEqual({r[0] for r in rows}, set(reffriend.PRODUCTS))
        self.assertEqual({r[3] for r in rows}, {"pending"})
        facts = {"друзья": "двух друзей", "раз": "5 раз", "где": "где взять звёзды"}
        for product, text, button, _ in rows:
            self.assertIsNone(campaign.check_variant(reffriend.GROUP, text, button), product)
            self.assertNotRegex(text.lower(), "мишк|медвед|подар|—")       # мишку бот дарит только каждому второму новому
            self.assertEqual("40%" in text, product == "inviter")          # про деньги — только кто уже знает про баланс
            self.assertEqual(text.split("\n")[0], "Привет, {имя}!")
            self.assertLessEqual(len(text), 260)
            self.assertNotIn("  ", campaign.fill(text, facts))              # без имени текст остаётся целым
            msg = campaign.rich_message(campaign.fill(text, dict(facts, имя="Аня")), reffriend.GROUP, button, product=product)
            self.assertEqual([b["type"] for b in msg["blocks"]], ["heading", "paragraph", "paragraph", "buttons"])
            self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*reffriend.ICONS[product]))   # анимированный значок
            self.assertTrue(os.path.isfile(os.path.join(STATIC, "icons", "friend-%s.webp" % product)))   # и его картинка для страницы
            self.assertEqual(msg["blocks"][-1]["buttons"][0]["callback_data"], "MENU_REFERRAL")   # кому — не сказано

    def test_the_first_weak_texts_are_replaced_while_nobody_got_them(self):
        campaign.seed(self.db, winback.GROUPS, NOW)
        for version in (0, 1):
            for product, olds in reffriend.EARLIER.items():
                self.assertNotIn(reffriend.TEXTS[product], olds)
                self.db.execute("UPDATE wb_variants SET text=? WHERE grp=? AND product=?", (olds[version], reffriend.GROUP, product))
            campaign.seed(self.db, winback.GROUPS, NOW)
            self.assertEqual(dict(self.db.execute("SELECT product, text FROM wb_variants WHERE grp=?", (reffriend.GROUP,))),
                             reffriend.TEXTS)


class OtherProductsTest(Base):
    picked = WhoTest.picked

    def test_the_letter_is_about_what_he_buys(self):
        for uid, product, bot, where in ((1, "premium", "stars", "где купить Premium"), (2, "gift", "stars", "где купить подарок в Telegram"),
                                         (3, "topup", "stars", reffriend.ANY[0]), (4, "roblox", "stars", "где пополнить Roblox"),
                                         (5, "steam", "steam", "где пополнить Steam"), (6, "gplay", "steam", "где купить гифт-карту"),
                                         (7, "topup", "gram", "где купить Gram")):
            self.buy(uid, 40, product=product, bot=bot, qty=1); self.buy(uid, 5, product=product, bot=bot, qty=1, self_=0)   # Premium себе — письмо про подарок
            reason, params = self.picked()[uid]
            self.assertEqual((params["где"], params["товар"]), (where, "regular"), product)
            self.assertEqual(reffriend.GROUPS[reason], bot)

    def test_first_purchase_and_count_are_true_across_all_bots(self):
        self.buy(1, 40); self.buy(1, 1.5, product="topup", bot="gram")            # в Gram-боте первый раз, но не у нас
        self.assertEqual(self.picked(lambda u, g, p: g != reffriend.GROUP)[1][1], {"товар": "regular", "раз": "2 раза",
                                                                                  "где": "где купить Gram", "брал": "gram"})
        self.assertEqual(self.picked()[1][0], reffriend.GROUP)                    # подходит двум ботам — пишет бот звёзд
        self.assertEqual(len([p for p in winback.pick(self.db, NOW) if p[0] == 1]), 1)

    def test_steam_and_gram_letters_do_not_promise_money(self):
        campaign.seed(self.db, winback.GROUPS, NOW)
        rows = self.db.execute("SELECT grp, product, text, status FROM wb_variants WHERE grp IN ('steam_friend','gram_friend')").fetchall()
        self.assertEqual({(g, p) for g, p, _, _ in rows}, {(g, p) for g in ("steam_friend", "gram_friend") for p in reffriend.BOT_PRODUCTS})
        self.assertTrue(all("40%" not in t and st == "pending" for _, _, t, st in rows))

    def test_friends_from_other_bots_are_counted_by_the_label(self):
        self.db.execute("INSERT INTO steam_users(id,user_id,label,lang,reg,is_admin) VALUES(1,50,'friend','ru',?,0)", (ago(1),))
        groups = {g["key"]: g for g in winback.report(self.db, NOW)["groups"]}
        self.assertEqual((groups["steam_friend"]["arrived"], groups["gram_friend"]["arrived"]), (1, 0))
        self.assertNotIn("arrived", groups[reffriend.GROUP])


class ButtonTest(Base):
    def share(self, group, uid, item):
        variant = {"grp": group, "text": reffriend.TEXTS["regular"], "button": reffriend.BUTTON, "product": "regular"}
        msg = sender.message(variant, {"имя": "Аня", "раз": "5 раз", "где": "где взять звёзды", "брал": item}, uid)
        button = msg["rich_message"]["blocks"][-1]["buttons"][0]
        url = urllib.parse.urlsplit(button["url"])
        self.assertEqual((button["text"], url.netloc, url.path), ("Отправить другу", "t.me", "/share/url"))
        self.assertNotIn("+", url.query)                                        # пробелы — %20: «+» Telegram покажет как есть
        query = urllib.parse.parse_qs(url.query)
        return query["url"][0], query["text"][0]

    def test_button_opens_the_choice_of_a_friend_with_a_ready_message(self):
        self.assertEqual(self.share("ref_friend", 777, "stars"), ("https://t.me/stars1?start=777", reffriend.WHAT["stars"][1]))
        self.assertEqual(self.share("ref_friend", 778, "premium"), ("https://t.me/stars1?start=778", reffriend.WHAT["premium"][1]))
        self.assertEqual(self.share("ref_friend", 779, None)[1], reffriend.ANY[1])
        self.assertEqual(self.share("steam_friend", 5, "steam"), ("https://t.me/Buddy_steambot?start=friend", reffriend.WHAT["steam"][1]))
        self.assertEqual(self.share("gram_friend", 5, "gram")[0], "https://t.me/Gram_buddy_bot?start=friend")


if __name__ == "__main__":
    unittest.main()
