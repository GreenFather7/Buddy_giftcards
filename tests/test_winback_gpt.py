"""Рассылки GPT-бота: профиль людей со входа GPT, кто в какую группу попадает, итоги по оплатам GPT, отправка.

Запуск: python3 -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, gptgroups, gptpeople, gptwinback, sender, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-16 17:30:00"          # среда
T = datetime(2026, 12, 16, 17, 30)
NOT_FRIEND = {"allow": lambda uid, group, params: not group.endswith("_friend")}   # «Посоветуйте другу» — своя проверка (test_reffriend.py)


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


class FakeLive:
    """Вход GPT: раздел limits страницами по две строки."""

    def __init__(self, rows, page=2):
        self.rows, self.page, self.calls = rows, page, []

    def read(self, product, section, **params):
        self.calls.append((product, section, params))
        offset = params.get("offset") or 0
        chunk = self.rows[offset:offset + self.page]
        nxt = offset + self.page if offset + self.page < len(self.rows) else None
        return {"total": len(self.rows), "weekly_free": {"text": 50, "photo": 1}, "week_start": "2026-12-14",
                "rows": chunk, "next_offset": nxt}


class FakeBot:
    def __init__(self):
        self.sent = []

    def call(self, method, payload=None):
        if method == "getChat":
            raise sender.TelegramError(400, "Bad Request: chat not found")
        self.sent.append(payload)
        return {"message_id": len(self.sent), "rich_message": payload.get("rich_message")}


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

    def person(self, uid, **kw):
        row = dict(user_id=uid, name="Аня", registered=ago(40), seen=ago(0, 2), hit=0, refusals=0, chat=0, image=0,
                   video=0, music=0, voice=0, last_hit=None, balance=0, plan=None, plan_until=None, photo_units=0,
                   video_units=0, music_units=0, payer=0, payments=0, updated=NOW)
        row.update(kw)
        cols = ",".join(row)
        self.db.execute("INSERT OR REPLACE INTO gpt_people(%s) VALUES(%s)" % (cols, ",".join("?" * len(row))),
                        tuple(row.values()))

    def gpt_pay(self, uid, ts, title="200 ток.", rub=199):
        self.db.execute("INSERT INTO gpt_pays(id,user_id,ts,rub,title) VALUES(?,?,?,?,?)",
                        ("p%d" % self.next_id, uid, ts, rub, title))
        self.next_id += 1

    def buy(self, user, ts, product="stars", qty=100, bot="stars"):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','SBP','',500,10,?,'',1,1,?)", (self.next_id, user, ts, ts, product, qty, bot))
        self.next_id += 1

    def picked(self, now=NOW, **kw):
        return {uid: (reason, params) for uid, reason, _, _, params, _ in winback.pick(self.db, now, **dict(NOT_FRIEND, **kw))}


class PeopleTest(Base):
    def raw(self, tg, **kw):
        row = {"telegram_id": str(tg), "username": "nick", "first_name": "Аня", "hit_limit": True, "refusals": 3,
               "by_task": {"chat": 0, "image": 2, "video": 1, "music": 0, "voice": 0},
               "first_hit_at": "2026-12-10T08:00:00.5+00:00", "last_hit_at": "2026-12-15T08:00:00Z",
               "paid_after_first_hit": False, "registered_at": "2026-12-01T10:00:00+00:00",
               "last_seen_at": "2026-12-15T09:30:00.123456+00:00", "free_text_left": 12, "free_photo_left": 0,
               "free_text_exhausted": False, "free_photo_exhausted": True, "balance_tokens": 5, "start_answers_left": 3,
               "plan": None, "plan_until": None, "plan_tokens_left": None, "plan_daily_left": None, "photo_units": 0,
               "video_units": 2, "music_units": 0, "payer": False, "payments_count": 0, "last_paid_at": None}
        row.update(kw)
        return row

    def test_fetch_reads_every_page_and_shifts_time_to_bot_clock(self):
        client = FakeLive([self.raw(1), self.raw(2), self.raw(1), self.raw(3), {"telegram_id": "x"}])
        rows, total, free = gptpeople.fetch(client, datetime(2026, 12, 16).date(), 3 * 3600, pause=0)
        self.assertEqual([r[0] for r in rows], [1, 2, 3])                  # повтор и мусор — мимо
        self.assertEqual((total, free["text"], free["photo"]), (5, 50, 1))
        self.assertEqual(len(client.calls), 3)
        first = client.calls[0][2]
        self.assertEqual((first["from"], first["to"], first["limit"]), ("2026-09-18", "2026-12-16", 200))
        p = dict(zip(gptpeople.COLS, rows[0]))
        self.assertEqual((p["registered"], p["seen"], p["last_hit"]),
                         ("2026-12-01 13:00:00", "2026-12-15 12:30:00", "2026-12-15 11:00:00"))
        self.assertEqual((p["image"], p["video"], p["photo_out"], p["text_out"], p["balance"], p["video_units"]),
                         (2, 1, 1, 0, 5, 2))
        self.assertNotIn("nick", rows[0])                                   # ник не храним

    def test_save_keeps_people_who_left_the_window_and_card_profile(self):
        gptpeople.save(self.db, [gptpeople.clean(self.raw(7), 0)], ago(1), 1, {"text": 50})
        gptpeople.save(self.db, [gptpeople.clean(self.raw(8, balance_tokens=0), 0)], NOW, 1, {"text": 50})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM gpt_people").fetchone()[0], 2)
        card = gptpeople.profile(self.db, 7)
        self.assertEqual(card["tasks"]["image"], 2)
        self.assertNotIn("name", card)
        self.assertEqual(gptpeople.status(self.db)["at"], NOW)
        self.assertIsNone(gptpeople.profile(self.db, 99))

    def test_pays_skip_refunds_and_count_stars_in_roubles(self):
        from dashboard import live
        self.db.executescript(live.SCHEMA)
        rows = [("ai", "a", "2026-12-10 07:00:00", "2026-12-10", 0, "10 ток.", 15, "XTR", "stars", 1, "5", None, None),
                ("ai", "b", "2026-12-11 07:00:00", "2026-12-11", 1, "200 ток.", 199, "RUB", "SBP", 2, "5", None, None),
                ("ai", "c", "2026-12-12 07:00:00", "2026-12-12", 0, "Plus · 30 дней", 690, "RUB", "SBP", 3, "5", None, None),
                ("vpn", "d", "2026-12-12 07:00:00", "2026-12-12", 0, "VPN", 100, "RUB", "SBP", 1, "5", None, None)]
        self.db.executemany("INSERT INTO live_payments(product,id,paid_at,day,refunded,title,amount,currency,method,"
                            "purchase_no,telegram_id,username,first_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        gptpeople.sync_pays(self.db, 3 * 3600, 1.5)
        got = self.db.execute("SELECT id, user_id, ts, rub FROM gpt_pays ORDER BY id").fetchall()
        self.assertEqual(got, [("a", 5, "2026-12-10 10:00:00", 22.5), ("c", 5, "2026-12-12 10:00:00", 690)])

    def test_words_for_texts(self):
        self.assertEqual(gptwinback.buy_text("10 ток."), "10 токенов")
        self.assertEqual(gptwinback.buy_text("21 ток."), "21 токен")
        self.assertEqual(gptwinback.buy_text("1212 ток."), "1 212 токенов")
        self.assertEqual(gptwinback.buy_text("Plus · 30 дней"), "Plus на 30 дней")
        self.assertEqual(gptwinback.buy_text("5 видео"), "5 видео")
        self.assertEqual(gptwinback.left_text(120, 0, 3, 0), "120 токенов и 3 видео")
        self.assertEqual(gptwinback.left_text(0, 2, 0, 1), "2 картинки и 1 трек")
        self.assertIsNone(gptwinback.left_text(0, 0, 0, None))


class PickTest(Base):
    def test_limit_is_about_what_the_bot_refused(self):
        self.person(1, hit=1, image=3, video=1, last_hit=ago(1, 2), photo_out=1)   # картинка этой недели кончилась
        self.person(2, hit=1, image=1, video=2, last_hit=ago(1, 2), photo_out=1)   # видео — чаще
        self.person(3, hit=1, chat=5, last_hit=ago(6), text_out=1)                 # чат прошлой недели: бесплатное уже есть
        self.person(4, hit=1, chat=5, music=1, last_hit=ago(6))                    # …но музыка — за токены
        self.person(5, hit=1, image=2, last_hit=ago(1, 2), photo_out=1)
        self.gpt_pay(5, ago(1))                                                     # купил после отказа
        self.person(6, hit=1, image=2, last_hit=ago(0, 5), photo_out=1)             # ещё рано
        self.person(7, hit=1, chat=20, video=1, last_hit=ago(1, 2), text_out=0)    # старые отказы в чате, вчера — видео
        self.person(8, hit=1, chat=20, video=1, last_hit=ago(1, 2), text_out=1)    # сообщения кончились сейчас
        got = self.picked()
        self.assertEqual(got[1], ("gpt_limit", {"товар": "image", "имя": "Аня"}))
        self.assertEqual(got[2][1]["товар"], "video")
        self.assertNotEqual(got.get(3, ("",))[0], "gpt_limit")
        self.assertEqual(got[4][1]["товар"], "music")
        self.assertNotIn(5, got)
        self.assertNotIn(6, got)
        self.assertEqual(got[7][1]["товар"], "video")
        self.assertEqual(got[8][1]["товар"], "chat")

    def test_admins_of_our_bots_get_nothing(self):
        self.person(1, hit=1, video=2, last_hit=ago(1, 2))
        self.db.execute("INSERT INTO users(user_id, is_admin) VALUES(1, 1)")
        self.assertNotIn(1, self.picked())

    def test_plan_reminder_and_silence_while_plan_lasts(self):
        self.person(1, plan="plus", plan_until=ago(-2), hit=1, image=2, last_hit=ago(1, 2))
        self.person(2, plan="pro", plan_until=ago(-20), hit=1, image=2, last_hit=ago(1, 2))
        got = self.picked()
        self.assertEqual(got[1][0], "gpt_plan")
        self.assertEqual((got[1][1]["тариф"], got[1][1]["дата"]), ("Plus", "18 декабря"))
        self.assertNotIn(2, got)

    def test_tokens_left_and_buyers(self):
        self.person(1, balance=120, video_units=3, seen=ago(10))
        self.person(2, balance=120, seen=ago(2))                                    # пользуется остатком сам
        self.person(3, seen=ago(10))
        self.gpt_pay(3, ago(15), "200 ток.")                                       # одна покупка — «вторая покупка»
        for d in (40, 30, 20):
            self.gpt_pay(4, ago(d), "10 ток.")                                      # раз в 10 дней, молчит 20
        self.gpt_pay(5, ago(70), "Plus · 30 дней")
        got = self.picked()
        self.assertEqual(got[1], ("gpt_balance", {"остаток": "120 токенов и 3 видео", "имя": "Аня"}))
        self.assertNotIn(2, got)
        self.assertEqual(got[3], ("gpt_second", {"покупка": "200 токенов", "имя": "Аня"}))
        self.assertEqual(got[4], ("gpt_rhythm", {"покупка": "10 токенов"}))      # профиля нет — без имени
        self.assertEqual(got[5][0], "gpt_away")

    def test_quiet_and_newbies(self):
        self.person(1, hit=1, image=1, last_hit=ago(12), registered=ago(30), seen=ago(10))
        self.person(2, registered=ago(30), seen=ago(9))
        self.person(3, registered=ago(30), seen=ago(29, 23))                        # только заглянул — не «затих»
        self.person(4, registered=ago(2), seen=ago(2))                               # зашёл и ничего не спросил
        self.person(5, registered=ago(2), seen=ago(1))
        self.person(6, registered=ago(0, 3), seen=ago(0, 3))                         # ещё рано
        got = self.picked()
        self.assertEqual(got[1], ("gpt_quiet", {"товар": "hit", "имя": "Аня"}))
        self.assertEqual(got[2][1]["товар"], "plain")
        self.assertNotIn(3, got)
        self.assertEqual(got[4][1]["товар"], "idle")
        self.assertEqual(got[5][1]["товар"], "used")
        self.assertNotIn(6, got)

    def gens(self, uid, days, status="completed"):
        """Запросы человека в каждый из дней назад days."""
        for n in days:
            at = ago(n)
            self.db.execute("INSERT INTO gpt_gens(user_id,started_raw,task,model,day,at,status) VALUES(?,?,?,?,?,?,?)",
                            (uid, at + status, "chat", "m", at[:10], at, status))

    def test_regulars_are_offered_plus_from_the_start_day(self):
        soon = "2026-12-29 17:30:00"
        week = range(-13, -6)                                                      # 22–29 декабря: семь дней подряд
        self.person(1, hit=1, image=2, chat=3, last_hit=ago(-12), seen=ago(-12))  # не хватило и фото, и вопросов
        self.person(2, hit=1, chat=1, last_hit=ago(-12), seen=ago(-12))
        self.person(3, hit=1, image=1, last_hit=ago(-12), seen=ago(-12))          # четыре дня — ещё не постоянный
        self.person(4, seen=ago(-12))                                             # бесплатного хватает
        self.person(5, hit=1, image=1, last_hit=ago(-12), seen=ago(-12))          # платил
        self.person(6, hit=1, image=1, last_hit=ago(-12), seen=ago(-12), payer=1)
        self.person(7, hit=1, image=1, last_hit=ago(-12), seen=ago(-12))          # запросы сорвались
        self.person(8, hit=1, image=1, last_hit=ago(-12), seen=ago(-12), plan="plus", plan_until=ago(-30))
        for uid in (1, 2, 4, 5, 6, 8):
            self.gens(uid, week)
        self.gens(3, range(-12, -8))
        self.gens(7, week, "failed")
        self.gpt_pay(5, ago(20))
        got = {u: (r, p.get("товар")) for u, (r, p) in self.picked(soon).items() if r == gptgroups.REGULAR}
        self.assertEqual(got, {1: (gptgroups.REGULAR, "regular_photo"), 2: (gptgroups.REGULAR, "regular_ask")})
        early = self.picked("2026-12-28 17:30:00")
        self.assertNotIn(gptgroups.REGULAR, {r for r, _ in early.values()})        # раньше срока — никому
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent) VALUES('2026-12-19',1,?,0,?,?)",
                        (gptgroups.REGULAR, ago(-3), ago(-3)))
        again = {u for u, (r, _) in self.picked(soon).items() if r == gptgroups.REGULAR}
        self.assertEqual(again, {2})                                               # уже писали — два месяца не повторяем

    def test_regulars_stay_in_other_groups_until_their_text_is_approved(self):
        soon = "2026-12-29 17:30:00"
        self.person(1, hit=1, video=2, chat=1, last_hit=ago(-10.9), seen=ago(-12))  # вчера-позавчера отказ в видео
        self.gens(1, range(-13, -6))
        other = lambda uid, group, params: group in ("gpt_limit",)                 # noqa: E731
        self.assertEqual(self.picked(soon, allow=other)[1][0], "gpt_limit")
        both = lambda uid, group, params: group in ("gpt_limit", gptgroups.REGULAR)   # noqa: E731
        self.assertEqual(self.picked(soon, allow=both)[1][0], gptgroups.REGULAR)

    def test_common_rules_across_bots(self):
        self.person(1, hit=1, image=2, last_hit=ago(1, 2), photo_out=1)
        self.buy(1, ago(1))                                                          # только что купил звёзды
        self.person(2, hit=1, image=2, last_hit=ago(1, 2), photo_out=1)
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        (ago(3)[:10], 2, "rhythm", 0, ago(3), ago(3), 1))           # писали 3 дня назад
        self.person(3, hit=1, image=2, last_hit=ago(1, 2), photo_out=1)
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        (ago(30)[:10], 3, "gpt_quiet", 0, ago(30), ago(30), 0))     # заблокировал GPT-бот
        self.person(4, registered=ago(2), seen=ago(1))
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                        (ago(20)[:10], 4, "gpt_first", 0, ago(20), ago(20), 1))     # новичку — один раз
        self.person(5, hit=1, image=2, last_hit=ago(1, 2), photo_out=1)                          # и покупатель бота звёзд
        for d in (40, 30, 20):
            self.buy(5, ago(d))
        self.person(6, registered=ago(2), seen=ago(1))
        for d in (40, 30, 20):
            self.buy(6, ago(d))
        got = self.picked()
        for uid in (1, 2, 3, 4):
            self.assertNotIn(uid, got)
        self.assertEqual(got[5][0], "gpt_limit")                                    # «теплее», чем «пора пополнить»
        self.assertEqual(got[6][0], "rhythm")                                       # новичок GPT — ниже покупателя


class FlowTest(Base):
    def approve(self, group):
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp=? AND status='pending'", (group,))
        self.db.commit()

    def test_texts_wait_for_approval_with_own_text_per_task(self):
        rows = self.db.execute("SELECT grp, product, status FROM wb_variants WHERE grp LIKE 'gpt%'").fetchall()
        self.assertEqual({r[2] for r in rows}, {"pending"})
        self.assertEqual({r[1] for r in rows if r[0] == "gpt_limit"}, set(gptgroups.TASKS))
        self.assertEqual({r[1] for r in rows if r[0] == "gpt_quiet"}, {"hit", "plain"})
        self.assertEqual({r[1] for r in rows if r[0] == "gpt_plan"}, {None})
        texts = [(g, t, b) for (g, _), (t, b) in gptgroups.base_texts().items()] + \
            [(g, t, b) for g, _, t, b, _ in gptgroups.EXTRA]
        for key, text, button in texts:
            self.assertIsNone(campaign.check_variant(key, text, button), key)
            head, body = text.split("\n", 1)
            if key == gptgroups.REGULAR:
                self.assertEqual(head, "Привет, {имя}!")                               # значок — анимированный, из HEAD
                self.assertNotIn("₽", text)
            else:
                self.assertRegex(head, r"^\S+ Привет, \{имя\}!$")                      # значок — перед заголовком
            self.assertFalse([c for c in body if ord(c) >= 0x1F300 or c in "✨⏳"], text)   # в самом тексте значков нет
            self.assertNotIn("—", text)
            self.assertNotIn("токен", text.lower())                                   # про то, что сделать, а не про токены
            self.assertNotIn("Buddy GPT", text)                                       # пишет сам бот — без названия
            self.assertNotIn("10 фото", text)                                          # 19 ₽ — одно фото, не десять
            self.assertNotIn("Buddy GPT", button)

    def test_gpt_message_icon_before_greeting_and_plain(self):
        text, label = gptgroups.PRODUCT_TEXTS[("gpt_limit", "video")]
        msg = campaign.rich_message(campaign.fill(text, {"имя": "Аня", "товар": "video"}), "gpt_limit", label, product="video")
        self.assertEqual(msg["blocks"][0]["type"], "heading")
        self.assertEqual(msg["blocks"][0]["text"], ["🎬 Привет, Аня!"])               # значок обычный, в начале заголовка
        self.assertNotIn("custom_emoji", json.dumps(msg))                             # не значки бота звёзд
        bare = campaign.rich_message(campaign.fill(gptgroups.TEXTS["gpt_balance"], {"остаток": "5 токенов"}), "gpt_balance", "x")
        self.assertEqual("".join(bare["blocks"][0]["text"]), "🎁 Привет!")              # без имени — «🎁 Привет!»
        self.assertNotIn("custom_emoji", json.dumps(bare))

    def test_regulars_letter_has_own_icon_and_opens_plus(self):
        self.approve(gptgroups.REGULAR)
        found = {v["product"]: v for v in campaign.variants(self.db) if v["grp"] == gptgroups.REGULAR}
        self.assertEqual(set(found), set(gptgroups.REGULARS))
        for product, v in found.items():
            blocks = sender.message(v, {"имя": "Аня", "товар": product})["rich_message"]["blocks"]
            self.assertEqual([b["type"] for b in blocks], ["heading", "paragraph", "buttons"])
            self.assertEqual(blocks[0]["text"][0]["custom_emoji_id"], gptgroups.HEAD[product][0])
            self.assertEqual("".join(blocks[0]["text"][1:]), " Привет, Аня!")
            press = blocks[-1]["buttons"][0]
            self.assertEqual((press["text"], press["callback_data"]), ("Подключить Plus", "tr:plus"))
            self.assertNotIn("url", press)
            icon = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "icons", "gpt-%s.webp" % product)
            self.assertTrue(os.path.exists(icon), icon)                               # картинка для вкладки

    def test_service_start_refreshes_texts(self):
        from dashboard.__main__ import seed_texts
        self.db.execute("UPDATE wb_variants SET text='старый' WHERE grp='gpt_limit' AND product='video'")
        self.db.commit()
        seed_texts(self.store)                                                       # при запуске службы, не в 10:00
        self.assertEqual(self.db.execute("SELECT text FROM wb_variants WHERE grp='gpt_limit' AND product='video'").fetchone()[0],
                         gptgroups.PRODUCT_TEXTS[("gpt_limit", "video")][0])

    def test_unsent_texts_follow_the_code_and_wait_for_approval_again(self):
        db = self.db
        db.execute("UPDATE wb_variants SET text='старый', button='Открыть Buddy GPT' WHERE grp='gpt_limit' AND product='video'")
        db.execute("UPDATE wb_variants SET text='старый одобренный', status='active' WHERE grp='gpt_second'")
        db.execute("UPDATE wb_variants SET text='уже ушёл' WHERE grp='gpt_away' AND why NOT LIKE 'второй%'")
        away = db.execute("SELECT id FROM wb_variants WHERE grp='gpt_away' AND text='уже ушёл'").fetchone()[0]
        db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,sent) VALUES('2026-12-15',5,'gpt_away',0,?,?,?)",
                   (ago(1), away, ago(1)))
        extra_music = next(why for g, p, *_, why in gptgroups.EXTRA if (g, p) == ("gpt_limit", "music"))
        db.execute("UPDATE wb_variants SET status='rejected' WHERE grp='gpt_limit' AND product='music' AND why=?", (extra_music,))
        campaign.seed(db, winback.GROUPS, NOW)
        campaign.seed(db, winback.GROUPS, NOW)                                        # второй раз — без дублей
        get = lambda sql, *a: db.execute(sql, a).fetchall()                         # noqa: E731
        video = gptgroups.PRODUCT_TEXTS[("gpt_limit", "video")]
        self.assertEqual(get("SELECT text, button, status FROM wb_variants WHERE grp='gpt_limit' AND product='video'"),
                         [(video[0], video[1], "pending")])
        self.assertEqual(get("SELECT text, button, status FROM wb_variants WHERE grp='gpt_second'"),
                         [(gptgroups.TEXTS["gpt_second"], "Попробовать", "pending")])   # одобренный старый — снова на проверку
        self.assertIn(("уже ушёл",), get("SELECT text FROM wb_variants WHERE grp='gpt_away'"))   # ушедший не трогаем
        self.assertEqual(get("SELECT status FROM wb_variants WHERE grp='gpt_limit' AND product='music' AND why=?", extra_music),
                         [("rejected",)])                                              # отклонённый — не возвращаем
        for grp, product, text, button, why in gptgroups.EXTRA:
            self.assertEqual(get("SELECT text, button FROM wb_variants WHERE grp=? AND product IS ? AND why=?", grp, product, why),
                             [(text, button)], why)
        plan = get("SELECT status FROM wb_variants WHERE grp='gpt_plan'")
        self.assertEqual(plan, [("pending",)])                                        # тексты «Кончается тариф» не менялись

    def test_old_texts_are_upgraded_until_sent(self):
        old_away = gptgroups.EARLIER[gptgroups.TEXTS["gpt_away"]][0]
        old_plain = gptgroups.PRODUCT_EARLIER[("gpt_quiet", "plain")][0]
        self.db.execute("UPDATE wb_variants SET text=? WHERE grp='gpt_away'", (old_away,))
        self.db.execute("UPDATE wb_variants SET text=? WHERE grp='gpt_quiet' AND product='plain'", (old_plain,))
        campaign.seed(self.db, winback.GROUPS, NOW)
        self.assertEqual(self.db.execute("SELECT text FROM wb_variants WHERE grp='gpt_away'").fetchone()[0],
                         gptgroups.TEXTS["gpt_away"])
        self.assertEqual(self.db.execute("SELECT text FROM wb_variants WHERE grp='gpt_quiet' AND product='plain'").fetchone()[0],
                         gptgroups.PRODUCT_TEXTS[("gpt_quiet", "plain")][0])

    def test_assign_only_when_gpt_bot_has_a_token(self):
        self.person(1, hit=1, video=2, last_hit=ago(2, 2), seen=ago(2, 1))       # оба срока (1 и 2 дня) уже прошли
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.approve("gpt_limit")
        self.assertEqual(winback.assign(self.db, NOW, bots=("stars",)), 0)
        self.db.execute("DELETE FROM meta WHERE key='winback_day'")
        winback.assign(self.db, NOW, bots=("stars", "gpt"))
        row = self.db.execute("SELECT reason, variant, params, hour FROM winback WHERE user_id=1").fetchone()
        self.assertEqual(row[0], "gpt_limit")
        variant = self.db.execute("SELECT product FROM wb_variants WHERE id=?", (row[1],)).fetchone()
        self.assertEqual(variant[0], "video")                                       # текст — про видео
        self.assertEqual(json.loads(row[2])["товар"], "video")
        self.assertEqual(row[3], "16")                                              # заходил в 16:30 — пишем в его час

    def test_message_button_opens_the_gpt_bot_and_purchase_holds_it(self):
        self.approve("gpt_balance")
        v = [x for x in campaign.variants(self.db) if x["grp"] == "gpt_balance"][0]
        msg = sender.message(v, {"остаток": "120 токенов", "имя": "Аня"})
        blocks = msg["rich_message"]["blocks"]
        self.assertIn("120 токенов", json.dumps(blocks, ensure_ascii=False))
        self.assertEqual(blocks[-1]["buttons"][0]["url"], gptgroups.BOT_URL)
        self.gpt_pay(9, ago(0, 1))
        self.db.commit()
        s = sender.Sender(self.store.db_path, {"gpt": FakeBot()}, lambda: NOW)
        self.assertEqual(s._hold(9, ago(0, 2), NOW, "gpt_balance"), "bought")
        self.assertIsNone(s._hold(9, ago(0, 2), NOW, "rhythm"))                    # у бота звёзд — по его заказам
        s.db.close()

    def test_test_send_fills_gpt_placeholders(self):
        self.approve("gpt_rhythm")
        vid = [x for x in campaign.variants(self.db) if x["grp"] == "gpt_rhythm"][0]["id"]
        bot = FakeBot()
        self.db.commit()
        s = sender.Sender(self.store.db_path, {"gpt": bot}, lambda: NOW)
        problem, _ = s.test(5, vid)
        self.assertIsNone(problem)
        self.assertIn("200 токенов", json.dumps(bot.sent[-1], ensure_ascii=False))
        s.db.close()

    def test_gpt_payment_after_message_counts_as_return(self):
        for uid, control in ((1, 0), (2, 1)):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,?,?,?,?,?)",
                            (ago(10)[:10], uid, "gpt_limit", control, ago(10), None if control else ago(10), 1, 1))
        self.gpt_pay(1, ago(8), rub=199)
        rows = campaign.outcomes(self.db, NOW)
        got = {r[1]: (r[5], r[6]) for r in rows if r[0] == "gpt_limit"}
        self.assertEqual(got, {0: (1, 199), 1: (0, 0)})
        self.assertEqual(winback.person_messages(self.db, 1, NOW)[0]["bought"], 1)

    def test_ready_counts_show_in_the_tab(self):
        self.person(1, hit=1, image=2, last_hit=ago(1, 2), photo_out=1)
        self.person(2, registered=ago(2), seen=ago(2))
        out = winback.ready_now(self.db, NOW)
        self.assertEqual(out["groups"], {"gpt_limit": 1, "gpt_first": 1})
        rep = {g["key"]: g for g in winback.report(self.db, NOW)["groups"]}
        self.assertEqual((rep["gpt_limit"]["ready"], rep["gpt_quiet"]["ready"]), (1, 0))
        self.assertNotIn("ready", rep["rhythm"])

    def test_new_gpt_payment_reaches_mailing_checks_at_once(self):
        from dashboard import live
        self.db.commit()
        lv = live.Live(self.store.db_path, None)
        lv.save_payments("ai", [{"id": "x1", "paid_at": "2026-12-16T10:00:00Z", "day": "2026-12-16", "refunded": False,
                                 "title": "10 ток.", "amount": "19", "currency": "RUB", "telegram_id": "42"}])
        self.assertEqual(self.db.execute("SELECT user_id, ts, rub FROM gpt_pays").fetchall(), [(42, "2026-12-16 10:00:00", 19)])
        lv.db.close()

    def test_live_people_tick_saves_profiles_pays_and_ready(self):
        from dashboard import live
        self.db.commit()
        lv = live.Live(self.store.db_path, FakeLive([PeopleTest.raw(None, 11, last_hit_at="2026-12-15T08:00:00Z")]))
        lv.stop_event = threading.Event()
        self.assertEqual(lv.people_tick(), 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM gpt_people").fetchone()[0], 1)
        self.assertIsNotNone(self.db.execute("SELECT value FROM meta WHERE key='gpt_ready'").fetchone())
        self.assertFalse(lv._people_due(gptpeople.EVERY))
        lv.db.close()


if __name__ == "__main__":
    unittest.main()
