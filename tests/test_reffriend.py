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
        got = self.picked()
        self.assertEqual({u: p["товар"] for u, (_, p) in got.items()}, {1: "inviter", 2: "came", 3: "fresh", 4: "regular"})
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

    def test_texts_wait_for_approval_and_promise_only_what_is_true(self):
        campaign.seed(self.db, winback.GROUPS, NOW)
        rows = self.db.execute("SELECT product, text, button, status FROM wb_variants WHERE grp=? ORDER BY id",
                               (reffriend.GROUP,)).fetchall()
        self.assertEqual({r[0] for r in rows}, set(reffriend.PRODUCTS))
        self.assertEqual({r[3] for r in rows}, {"pending"})
        for product, text, button, _ in rows:
            self.assertIsNone(campaign.check_variant(reffriend.GROUP, text, button), product)
            self.assertIn("40% нашей прибыли", text)
            self.assertNotRegex(text.lower(), "мишк|медвед|подар")      # бот дарит его только каждому второму новому
            self.assertNotIn("  ", campaign.fill(text, {}))            # без имени текст остаётся целым
            msg = campaign.rich_message(campaign.fill(text, {"имя": "Аня"}), reffriend.GROUP, button, product=product)
            self.assertEqual(msg["blocks"][0]["type"], "heading")
            head, body = text.split("\n")
            self.assertEqual(head, "Привет, {имя}!")
            self.assertLessEqual(len(body), 140)
            self.assertEqual(msg["blocks"][0]["text"][0], campaign._emoji(*campaign.BUY_STAR))
            self.assertEqual(msg["blocks"][-1]["buttons"][0]["callback_data"], "MENU_REFERRAL")   # кому — не сказано


class ButtonTest(Base):
    def test_button_opens_the_choice_of_a_friend_with_a_ready_message(self):
        msg = campaign.rich_message("Привет!\nПосоветуйте Buddy другу.", reffriend.GROUP, reffriend.BUTTON, product="regular", uid=777)
        button = msg["blocks"][-1]["buttons"][0]
        self.assertEqual(button["text"], "Отправить другу")
        url = urllib.parse.urlsplit(button["url"])
        self.assertEqual((url.netloc, url.path), ("t.me", "/share/url"))
        query = urllib.parse.parse_qs(url.query)
        self.assertEqual(query["url"], ["https://t.me/stars1?start=777"])       # его личная ссылка
        self.assertEqual(query["text"], [reffriend.SHARE_TEXT])
        self.assertNotIn("+", url.query)                                        # пробелы — %20: «+» Telegram покажет как есть

    def test_everyone_gets_his_own_link(self):
        variant = {"grp": reffriend.GROUP, "text": reffriend.TEXTS["regular"], "button": reffriend.BUTTON, "product": "regular"}
        links = [sender.message(variant, {"имя": "Аня"}, uid)["rich_message"]["blocks"][-1]["buttons"][0]["url"] for uid in (5, 6)]
        self.assertIn("start%3D5&", links[0])
        self.assertIn("start%3D6&", links[1])


if __name__ == "__main__":
    unittest.main()
