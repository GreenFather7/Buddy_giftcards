"""Действия людей в ботах: забираем журналы трёх ботов и экраны оплаты, показываем словами в карточке.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import events  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-18 12:00:00"
LABELS = {"click": {"MENU_BUY_PREMIUM": "«Premium»"}, "start": {"new": "/start (новый)"},
          "notice": {"pending_limit": "лимит неоплаченных счетов"}, "game_steps": {"section": "открыл раздел"}}


class FakeClient:
    """Отдаёт страницы как API: /data/<таблица> с after и from."""

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, path, params=None, guard=True):
        self.calls.append((path, dict(params or {})))
        if path.endswith("/schema"):
            return {"labels": LABELS}
        pages = self.pages.get(path, [])
        after = (params or {}).get("after")
        i = 0 if after is None else next((n + 1 for n, p in enumerate(pages) if str(p.get("next_after")) == str(after)), len(pages))
        return pages[i] if i < len(pages) else {"columns": [], "rows": [], "next_after": None}


STARS_COLS = ["id", "user_id", "event", "detail", "ts"]
STEAM_COLS = ["id", "ts", "user_id", "step", "channel", "product", "region", "amount", "source", "at", "forced"]
PAY_COLS = ["id", "user_id", "invoice_ids", "product_type", "amount_in_stars", "premium_months", "gift_id", "price_kind",
            "created_at", "reminded_at", "closed_at", "paid_by_close", "reminder_sent", "recipient_hash"]


class EventsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.store.time_offset = 3 * 3600                    # часы бота звёзд — Москва
        self.store.db.execute("INSERT INTO steam_users(id,user_id,label,lang,reg,is_admin) VALUES(1,99,'','ru','2026-01-01',1)")
        self.client = FakeClient({
            "/data/bot_events": [
                {"columns": STARS_COLS, "rows": [[1, 7, "start", "new", "2026-12-17 20:00:00"],
                                                 [2, 7, "click", "MENU_BUY_PREMIUM", "2026-12-17 20:01:00"]],
                 "next_after": 2},
                {"columns": STARS_COLS, "rows": [[3, 7, "notice", "pending_limit", "2026-12-17 20:02:00"]],
                 "next_after": None}],
            "/steam/data/funnel_events": [
                {"columns": STEAM_COLS, "rows": [
                    ["a1", "2026-12-17T17:00:00", 7, "item", "bot", "appstore", "TR", 1500, None, None, None],
                    ["a2", "2026-12-17T17:01:00", 99, "section", "bot", "steam", None, None, None, None, None]],
                 "next_after": None}],
            "/data/pay_nudges": [
                {"columns": PAY_COLS, "rows": [
                    [10, 7, "1,2", "stars", 500, None, None, "regular", "2026-12-17 20:05:00", None,
                     "2026-12-17 20:35:00", 0, 1, "h"]],
                 "next_after": None}],
        })
        self.ev = events.Events(self.store, self.client)

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def test_pull_keeps_every_bots_actions_in_bot_time_without_admins(self):
        self.assertEqual(self.ev.pull(NOW), 4)                       # 3 бота звёзд + 1 Steam (админ Steam-бота — нет)
        rows = self.store.db.execute("SELECT bot, id, ts FROM events ORDER BY ts").fetchall()
        self.assertIn(("steam", "a1", "2026-12-17 20:00:00"), rows)    # журнал Steam-бота в UTC → часы бота звёзд
        self.assertEqual(self.store.get_meta("ev_after_stars"), "3")
        self.assertEqual(self.ev.pull(NOW), 0)                       # второй проход — только новое

    def test_card_shows_actions_and_payment_screens_in_words(self):
        self.ev.pull(NOW)
        card = events.person(self.store.db, 7, NOW)
        texts = [a["text"] for a in card["actions"]]
        self.assertIn("нажал «Premium»", texts)
        self.assertIn("бот отказал: лимит неоплаченных счетов", texts)
        self.assertIn("выбрал товар: App Store, TR, 1 500 ₽", texts)
        self.assertEqual(card["screens"], [{"ts": "2026-12-17 20:05:00", "what": "500 звёзд", "price": "regular",
                                            "paid": 0}])

    def test_screen_the_bot_left_open_is_settled_by_the_payment_itself(self):
        """С 18.12.2026 бот не отмечает, чем закончился экран: узнаём по заказу, который он создал вместе с экраном."""
        db = self.store.db
        for i, (uid, ts) in enumerate(((5, "2026-12-24 22:18:59"), (5, "2026-12-24 22:28:48"), (6, "2026-12-24 22:28:48"))):
            db.execute("INSERT INTO pay_screens(id,user_id,ts,product,gift_id,reminded) VALUES(?,?,?,'gift',24,0)", (900 + i, uid, ts))
        db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,rub,qty,state,self,bot) VALUES(0,1,5,"
                   "'2026-12-24 22:28:47','2026-12-24 22:30:05','gift',82,24,1,1,'stars')")
        paid = lambda uid, now: [s["paid"] for s in events.person(db, uid, now)["screens"]]   # noqa: E731
        self.assertEqual(paid(5, "2026-12-24 22:33:00"), [1, None])            # первый экран — ещё не прошло 15 минут
        self.assertEqual(paid(5, "2026-12-24 22:40:00"), [1, 0])
        self.assertEqual(paid(6, "2026-12-24 22:33:00"), [None])
        self.assertEqual(paid(6, "2026-12-24 23:30:00"), [0])

    def test_our_messages_are_in_the_timeline(self):
        self.ev.pull(NOW)
        self.store.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                              ("2026-12-17", 7, "cart", 0, "2026-12-17 20:10:00", "2026-12-17 20:10:30", 1))
        acts = events.person(self.store.db, 7, NOW)["actions"]
        ours = [a for a in acts if a.get("ours")]
        self.assertEqual(ours[0]["text"], "получил нашу рассылку «Бросил оплату»")
        self.assertEqual(acts[0]["ts"], "2026-12-17 20:10:30")             # по времени — вместе с действиями

    def test_payments_are_in_the_timeline_at_the_moment_of_payment(self):
        self.ev.pull(NOW)
        db = self.store.db
        db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                   ("2026-12-17", 7, "cart", 0, "2026-12-17 20:10:00", "2026-12-17 20:10:30", 1))
        order = ("INSERT INTO orders(kind,id,user_id,ts,seen,product,rub,qty,title,state,self,bot) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)")
        db.execute(order, (0, 5, 7, "2026-12-17 20:20:00", "2026-12-17 20:21:00", "stars", 650, 500, None, 1, 1, "stars"))
        db.execute(order, (3, 12, 7, "2026-12-17 20:30:00", "2026-12-17 20:32:00", "appstore", 1500, None,
                           "App Store (TR)", 1, None, "steam"))
        db.execute("INSERT INTO steam_games(id,user_id,created,paid_at,status,product,rub,paid) VALUES(?,?,?,?,?,?,?,?)",
                   (12, 7, "2026-12-17 20:30:00", "2026-12-17 20:31:10", "Success", "appstore", 1500, 1))
        db.execute(order, (0, 6, 7, "2026-12-17 20:40:00", "2026-12-17 20:41:00", "premium", 1200, 3, None, 2, 0, "stars"))
        db.execute(order, (0, 8, 8, "2026-12-17 20:45:00", "2026-12-17 20:46:00", "stars", 65, 50, None, 1, 1, "stars"))
        db.execute("INSERT INTO gpt_pays(id,user_id,ts,rub,title) VALUES(?,?,?,?,?)",
                   ("p1", 7, "2026-12-17 20:50:00", 299, "Plus · 30 дней"))
        acts = events.person(db, 7, NOW)["actions"]
        pays = [(a["ts"], a["bot"], a["text"], a.get("paid")) for a in acts if "оплатил" in a["text"]]
        self.assertEqual(pays, [
            ("2026-12-17 20:50:00", "GPT-бот", "оплатил в GPT: Plus · 30 дней · 299 ₽", True),
            ("2026-12-17 20:41:00", "бот звёзд", "оплатил, но деньги вернули или заказ не выдан: "
                                                 "Premium на 3 мес. · другу · 1 200 ₽", False),
            ("2026-12-17 20:31:10", "Steam-бот", "оплатил: App Store (TR) · 1 500 ₽", True),   # время оплаты, не счёта
            ("2026-12-17 20:21:00", "бот звёзд", "оплатил: 500 звёзд · 650 ₽", True)])          # когда заметили оплату
        self.assertEqual(acts[4]["text"], "получил нашу рассылку «Бросил оплату»")      # а перед оплатами — наше сообщение

    def test_purchase_after_username_gif_is_marked(self):
        db = self.store.db
        notice = "INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars',?,?,?,'notice','no_own_username')"
        order = ("INSERT INTO orders(kind,id,user_id,ts,seen,product,rub,qty,state,self,bot) "
                 "VALUES(0,?,?,?,?,'stars',650,500,?,?,'stars')")
        db.execute(notice, ("n0", 7, "2026-12-19 10:00:00"))                     # до гифки — без пометки
        db.execute(order, (1, 7, "2026-12-19 10:05:00", "2026-12-19 10:06:00", 1, 1))
        db.execute(notice, ("n1", 7, "2026-12-20 10:00:00"))                     # с гифкой: отказ, ещё отказ —
        db.execute(notice, ("n2", 7, "2026-12-20 10:01:00"))
        db.execute(order, (2, 7, "2026-12-20 10:02:00", "2026-12-20 10:02:30", 2, 1))   # деньги вернули — не «купил»
        db.execute(order, (3, 7, "2026-12-20 10:05:00", "2026-12-20 10:06:00", 1, 1))   # — и купил себе
        db.execute(order, (4, 7, "2026-12-20 11:00:00", "2026-12-20 11:01:00", 1, 1))   # следующая покупка — уже обычная
        db.execute(notice, ("n3", 8, "2026-12-20 12:00:00"))
        db.execute(order, (5, 8, "2026-12-20 12:05:00", "2026-12-20 12:06:00", 1, 0))   # после гифки купил другу
        acts = events.person(db, 7, NOW)["actions"]
        marks = {a["ts"]: a.get("mark") for a in acts if "оплатил" in a["text"]}
        self.assertEqual(marks, {"2026-12-19 10:06:00": None, "2026-12-20 10:02:30": None,
                                 "2026-12-20 10:06:00": "поставил username после гифки", "2026-12-20 11:01:00": None})
        refusals = [a["text"] for a in acts if a["text"].startswith("бот отказал")]
        self.assertEqual(refusals, ["бот отказал: нет своего username · показал гифку, как поставить"] * 2
                         + ["бот отказал: нет своего username"])
        friend = [a for a in events.person(db, 8, NOW)["actions"] if a.get("mark")]
        self.assertEqual([a["mark"] for a in friend], ["после гифки про username"])

    def test_gift_after_pick_friend_button_is_marked(self):
        db = self.store.db
        pick = "INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars',?,?,?,'app','friend/picked')"
        prepare = "INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars',?,?,?,'app','friend/prepare')"
        order = ("INSERT INTO orders(kind,id,user_id,ts,seen,product,rub,qty,state,self,bot) "
                 "VALUES(0,?,?,?,?,'stars',650,500,?,?,'stars')")
        db.execute(prepare, ("r1", 9, "2026-12-20 19:14:30"))
        db.execute(pick, ("p1", 9, "2026-12-20 19:14:36"))
        db.execute(order, (11, 9, "2026-12-20 19:14:50", "2026-12-20 19:15:00", 1, 1))   # себе — без пометки
        db.execute(order, (12, 9, "2026-12-20 19:15:10", "2026-12-20 19:15:20", 2, 0))   # не выдан — не «подарил»
        db.execute(order, (13, 9, "2026-12-20 19:16:00", "2026-12-20 19:16:30", 1, 0))   # подарил через кнопку
        db.execute(order, (14, 9, "2026-12-20 19:30:00", "2026-12-20 19:30:30", 1, 0))   # следующий подарок — обычный
        db.execute(pick, ("p2", 10, "2026-12-20 10:00:00"))
        db.execute(order, (15, 10, "2026-12-20 11:00:01", "2026-12-20 11:00:30", 1, 0))  # через час — уже не кнопка
        db.execute(prepare, ("r2", 12, "2026-12-20 19:00:00"))                            # кнопку только приготовил
        db.execute(order, (17, 12, "2026-12-20 19:01:00", "2026-12-20 19:01:30", 1, 0))  # и вписал друга сам
        db.execute("INSERT INTO events(bot,id,user_id,ts,kind,detail) "
                   "VALUES('stars','n9',11,'2026-12-20 20:00:00','notice','no_own_username')")
        db.execute(pick, ("p3", 11, "2026-12-20 20:01:00"))
        db.execute(order, (16, 11, "2026-12-20 20:03:00", "2026-12-20 20:03:30", 1, 0))  # и гифка, и кнопка
        acts = events.person(db, 9, NOW)["actions"]
        marks = {a["ts"]: a.get("mark") for a in acts if "оплатил" in a["text"]}
        self.assertEqual(marks, {"2026-12-20 19:15:00": None, "2026-12-20 19:15:20": None,
                                 "2026-12-20 19:16:30": "подарил через «Выбрать друга»", "2026-12-20 19:30:30": None})
        texts = [a["text"] for a in acts]
        self.assertIn("мини-приложение: выбрал друга кнопкой", texts)
        self.assertIn("мини-приложение: приготовил кнопку «Выбрать друга»", texts)
        self.assertEqual([a for a in events.person(db, 10, NOW)["actions"] if a.get("mark")], [])
        self.assertEqual([a for a in events.person(db, 12, NOW)["actions"] if a.get("mark")], [])
        both = [a["mark"] for a in events.person(db, 11, NOW)["actions"] if a.get("mark")]
        self.assertEqual(both, ["после гифки про username · подарил через «Выбрать друга»"])

    def test_gift_after_pick_friend_button_in_bot_is_marked(self):
        db = self.store.db
        event = "INSERT INTO events(bot,id,user_id,ts,kind,detail) VALUES('stars',?,?,?,?,?)"
        order = ("INSERT INTO orders(kind,id,user_id,ts,seen,product,rub,qty,state,self,bot) "
                 "VALUES(0,?,?,?,?,?,650,500,1,0,'stars')")
        db.execute(event, ("b1", 20, "2026-12-21 10:00:00", "input", "friend_picked:premium"))   # кнопка в самом боте
        db.execute(event, ("b2", 20, "2026-12-21 10:00:05", "notice", "friend_no_username"))
        db.execute(order, (21, 20, "2026-12-21 10:02:00", "2026-12-21 10:02:30", "premium"))
        db.execute(event, ("b3", 21, "2026-12-21 10:00:00", "input", "buy_to_friend"))           # друга вписал сам
        db.execute(order, (22, 21, "2026-12-21 10:01:00", "2026-12-21 10:01:30", "stars"))
        acts = events.person(db, 20, NOW)["actions"]
        self.assertEqual([a["mark"] for a in acts if a.get("mark")], ["подарил через «Выбрать друга»"])
        texts = [a["text"] for a in acts]
        self.assertIn("выбрал друга кнопкой «Выбрать друга»: Premium", texts)
        self.assertIn("бот отказал: у друга нет username", texts)
        self.assertEqual([a for a in events.person(db, 21, NOW)["actions"] if a.get("mark")], [])

    def test_payment_text_in_words(self):
        self.assertEqual(events.order_text("stars", "stars", 1, None, 0), "1 звезда · другу")
        self.assertEqual(events.order_text("stars", "stars", 22, None, 1), "22 звезды")
        self.assertEqual(events.order_text("gram", "topup", 40, None, None), "40 Gram")
        self.assertEqual(events.order_text("stars", "topup", 3, None, None), "Gram · 3 TON")
        self.assertEqual(events.order_text("stars", "gift", 5, None, 1), "подарок")
        self.assertEqual(events.order_text("steam", "xbox", None, None, None), "Xbox")

    def test_mini_app_codes_in_words_even_without_bot_labels(self):
        say = lambda kind, detail, product=None: events.describe(("stars", kind, detail, product, None, None), LABELS)  # noqa: E731
        cases = {
            ("ui", "section:stars"): "открыл раздел «звёзды»",
            ("ui", "open:main"): "открыл главную",
            ("ui", "choice:gifts"): "выбрал покупку: подарки",
            ("ui", "service:ps"): "выбрал карты PlayStation",
            ("ui", "method:premium:ton"): "выбрал способ оплаты: TON (Premium)",
            ("ui", "pay:stars:sbp"): "нажал «Оплатить»: СБП (звёзды)",
            ("ui", "status:stars:wait"): "статус заказа: ждёт оплату (звёзды)",
            ("ui", "status:stars:paid"): "статус заказа: оплачен (звёзды)",
            ("ui", "status:cards:done"): "статус заказа: выдан (гифт-карты)",
            ("ui", "refusal:stars:no_amount"): "отказ: не указана сумма (звёзды)",
            ("ui", "refusal:premium:http_409"): "отказ: ошибка сервера 409 (Premium)",
            ("ui", "refusal:cards:list_network"): "отказ: список не загрузился, нет сети (гифт-карты)",
            ("ui", "raffle:rules"): "розыгрыш: открыл правила",
            ("ui", "nav:new_order"): "нажал «Новая покупка»",
            ("ui", "nav:copy_code"): "скопировал код карты",
            ("ui", "zoom:stars:x1"): "zoom: звёзды, x1",
            ("pay_shown", "stars:SBP+CARD+USDT"): "открыл экран оплаты: звёзды (СБП, карта, USDT)",
            ("pay_shown", "gift:SBP+USDT"): "открыл экран оплаты: подарок (СБП, USDT)",
            ("msg", "ContentType.PHOTO"): "прислал фото",
            ("msg", "ContentType.VOICE"): "прислал голосовое",
            ("msg", "ContentType.LOCATION"): "прислал сообщение",
            ("contact", None): "поделился номером",
            ("cmd", "/ticket"): "команда /ticket",
            ("cmd", None): "команда",
            ("section", "appstore"): "игры: открыл раздел: App Store",
            ("region", "roblox:RU"): "игры: выбрал регион: Roblox, RU",
            ("item", "steam:500"): "игры: выбрал товар: Steam, 500 ₽",
            ("invoice", "steam:535.0"): "игры: счёт создан: Steam, 535 ₽",
            ("item", "roblox:RU:97"): "игры: выбрал товар: Roblox, RU",
            ("back", "SteamForm:AppWaitingRegion"): "игры: «← Назад» в игре",
            ("item_empty", None): "игры: товаров нет",
            ("notice", "payments_off"): "бот отказал: оплата выключена",
            ("click", "BUY"): "нажал кнопку",
        }
        for (kind, detail), text in cases.items():
            self.assertEqual(say(kind, detail), text, (kind, detail))
        self.assertEqual(events.describe(("steam", "item_empty", None, "appstore", "US", 428), LABELS),
                         "номинала нет в наличии: App Store, US, 428 ₽")
        bot_says = dict(LABELS, ui_parts={"stars": "Звёзды Telegram"}, click={"BUY": "сумма звёзд"})
        self.assertEqual(events.describe(("stars", "ui", "section:stars", None, None, None), bot_says),
                         "открыл раздел «Звёзды Telegram»")                       # подписи бота важнее своих
        self.assertEqual(events.describe(("stars", "click", "BUY", None, None, None), bot_says), "нажал: сумма звёзд")

    def test_old_actions_are_dropped(self):
        self.ev.pull(NOW)
        self.ev.cleanup("2027-07-01 00:00:00")
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
