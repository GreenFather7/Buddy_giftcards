"""Рассылки VPN-бота: когда кончается подписка, кто в какую группу попадает, тексты, отправка и итог по оплатам VPN.

Запуск: python3 -m unittest discover -s tests
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, live, oneoff, sender, vpngroups as vg, vpnwinback as vw, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-23 17:30:00"          # среда, часы бота = Москва
T = datetime(2026, 12, 23, 17, 30)


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def utc_ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours + 3)).strftime("%Y-%m-%d %H:%M:%S")


class FakeBot:
    def __init__(self, name=None):
        self.sent, self.name = [], name

    def call(self, method, payload=None):
        if method == "getChat":
            if not self.name:
                raise sender.TelegramError(400, "Bad Request: chat not found")
            return {"first_name": self.name}
        self.sent.append(payload)
        return {"message_id": len(self.sent), "rich_message": payload.get("rich_message")}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.n = 0
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('time_offset','10800')")
        campaign.seed(self.db, winback.GROUPS, ago(100))

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def pay(self, uid, ts, title="1 мес.", units=None, no=1, rub=100, name="Аня", auto=None):
        self.n += 1
        self.db.execute("INSERT INTO vpn_pays(id,user_id,ts,rub,title,units,no,name) VALUES(?,?,?,?,?,?,?,?)",
                        ("p%d" % self.n, uid, ts, rub, title, units, no, name))
        self.db.execute("INSERT INTO live_payments(product,id,paid_at,day,refunded,telegram_id,recurring) VALUES('vpn',?,?,?,0,?,?)",
                        ("p%d" % self.n, ts, ts[:10], str(uid), auto))

    def act(self, uid, action, days=0, hours=0, channel="bot", kind="sent"):
        self.n += 1
        at = utc_ago(days, hours)
        self.db.execute("INSERT INTO vpn_actions(event_id,at,day,telegram_id,channel,kind,action) VALUES(?,?,?,?,?,?,?)",
                        ("e%d" % self.n, at, at[:10], str(uid), channel, kind, action))

    def picked(self, **kw):
        return {uid: (group, params) for uid, group, _, _, params, _ in winback.pick(self.db, NOW, **kw)}


class TermTest(unittest.TestCase):
    def test_months_come_from_title_or_old_units(self):
        for title, units, want in (("1 мес.", None, 1), ("12 мес. · 2 устройства", None, 12), ("+1 device", 130, 0),
                                   ("basic / monthly", 70, 1), ("basic / monthly", 210, 1), ("basic", 420, None), ("basic / quarterly", 210, None), (None, None, None)):
            self.assertEqual(vw.months_of(title, units), want, (title, units))

    def test_early_renewal_adds_up_and_break_starts_again(self):
        day = lambda d: datetime(2026, 1, 1) + timedelta(days=d)  # noqa: E731
        self.assertEqual(vw.term_end([(day(0), 1)]), day(30))
        self.assertEqual(vw.term_end([(day(0), 1), (day(20), 1)]), day(60))          # продлил заранее
        self.assertEqual(vw.term_end([(day(0), 1), (day(50), 1)]), day(80))          # был перерыв
        self.assertEqual(vw.term_end([(day(0), 1), (day(5), 0)]), day(30))           # ещё одно устройство срока не даёт

    def test_unknown_term_waits_for_the_bot_to_say_it_ended(self):
        start, told = datetime(2026, 10, 1), datetime(2026, 12, 10)
        self.assertIsNone(vw.term_end([(start, None)]))
        self.assertEqual(vw.term_end([(start, None)], told), told)
        self.assertIsNone(vw.term_end([(told, None)], start))                         # показал до этой покупки

    def test_outage_days(self):
        self.assertTrue(vw.in_outage(datetime(2026, 12, 7)))
        self.assertTrue(vw.in_outage(datetime(2026, 12, 18, 23, 59)))
        self.assertFalse(vw.in_outage(datetime(2026, 12, 19, 12)))


class GroupsTest(Base):
    def test_ended_subscription_by_reason(self):
        self.pay(1, ago(38))                                                          # кончилась 15.12 — оплата лежала
        self.pay(2, ago(70), no=1), self.pay(2, ago(55), no=2)                        # продлил заранее, кончилась 13.12
        self.pay(3, ago(60), no=5)                                                    # кончилась 23.11, пятая покупка
        self.pay(4, ago(60), no=1)
        got = self.picked()
        self.assertEqual(got[1], (vg.BACK, {"товар": "outage", "имя": "Аня"}))
        self.assertEqual(got[2], (vg.BACK, {"товар": "outage", "раз": "2 раза", "имя": "Аня"}))
        self.assertEqual(got[3][1], {"товар": "many", "раз": "5 раз", "имя": "Аня"})
        self.assertEqual(got[4][1]["товар"], "once")

    def test_active_just_ended_and_long_gone_are_left_alone(self):
        self.pay(1, ago(1))                                                           # только что заплатил
        self.pay(2, ago(32))                                                          # кончилась 2 дня назад — рано
        self.pay(3, ago(130))                                                         # кончилась больше 3 месяцев назад
        self.pay(4, ago(100), title="basic", units=420)                               # срока не знаем
        self.pay(5, ago(5), title="+1 device", units=130)                             # только устройство
        self.pay(6, ago(60)), self.act(6, "payment_success", 1)                        # заплатил, оплата ещё не дошла
        self.pay(7, ago(60)), self.act(7, "tribute_active", 2)                         # автопродление работает
        self.assertEqual(self.picked(), {})

    def test_cart_needs_an_unpaid_invoice_and_no_live_term(self):
        self.act(1, "tribute_checkout", 1, 2, "api", "success")
        self.act(2, "tribute_checkout", 1, 2, "api", "success"), self.act(2, "payment_success", 1, 1)
        self.act(3, "payment_methods", 1, 2), self.pay(3, ago(10))                     # впереди ещё 20 дней
        self.act(4, "payment_methods", 1, 2), self.pay(4, ago(29))                     # кончается завтра
        self.act(5, "payment_methods", 0, 3)                                           # сегодня — рано
        got = self.picked()
        self.assertEqual({u: g for u, (g, _) in got.items() if g != vg.INVITE}, {1: vg.CART, 4: vg.CART})
        self.assertEqual((got[1][1]["товар"], got[4][1]["товар"]), ("cart_first", "cart_again"))   # подарок — за первую покупку

    def test_gift_is_promised_only_to_those_who_never_paid(self):
        """Подарок бот дарит за первую покупку: платившему его обещать нельзя, даже если он снова бросил оплату."""
        gifts = [dict(v, status="active") for v in campaign.variants(self.db, ("pending",)) if v["button"] == vg.GIFT_BUTTON]
        self.assertEqual({(v["grp"], v["product"]) for v in gifts},
                         {(vg.CART, "cart_first"), (vg.TRIAL, None), (vg.PAST, None), (vg.LOST, "lost_price")})
        self.assertLessEqual({v["grp"] for v in gifts} - {vg.CART}, set(vg.UNPAID))
        fits = lambda product: campaign.variant_for(1, "2026-12-25", vg.CART, {"товар": product}, gifts, None)   # noqa: E731
        self.assertIsNotNone(fits("cart_first"))
        self.assertIsNone(fits("cart_again"))

    def soon(self, **kw):
        return {u: p for u, (g, p) in self.picked(**kw).items() if g == vg.SOON}

    def test_reminder_before_the_end_goes_once_and_not_to_autorenewed(self):
        arms = {vg.SOON: {"3": 1.0}}
        left = lambda days: ago(30 - days)  # noqa: E731
        self.pay(1, left(2.5), no=4)                                                   # кончится 26.12
        self.pay(2, left(2.5), no=1)
        self.pay(3, left(4), no=2)                                                     # рано
        self.pay(4, left(0.6), no=2)                                                   # последний день — напомнит сам бот
        self.pay(5, left(2.5), no=2, auto=1)                                           # продлится само
        self.pay(6, left(2.5), no=2, auto=1), self.act(6, "tribute_cancelled", 5)      # автопродление отключил
        self.pay(7, left(2.5), no=2, auto=1), self.act(7, "tribute_cancelled", 5), self.act(7, "tribute_active", 4)
        self.pay(8, left(2.5), no=2), self.act(8, "payment_success", 0, 3)             # заплатил, оплата ещё не дошла
        self.pay(9, left(2.5), no=2)
        self.pay(10, left(2.5), no=2), self.act(10, "payment_methods", 1, 2)           # и цены смотрел — письмо про срок
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,0,?,?,1)",
                        (ago(10)[:10], 9, vg.SOON, ago(10), ago(10)))                  # про этот срок уже писали
        self.assertEqual(self.soon(arm_weights=arms), {
            1: {"товар": "soon_many", "дата": "26 декабря", "раз": "4 раза", "имя": "Аня"},
            2: {"товар": "soon_once", "дата": "26 декабря", "имя": "Аня"},
            6: {"товар": "soon_many", "дата": "26 декабря", "раз": "2 раза", "имя": "Аня"},
            10: {"товар": "soon_many", "дата": "26 декабря", "раз": "2 раза", "имя": "Аня"}})

    def test_reminder_term_may_be_five_days_and_new_payment_opens_a_new_one(self):
        self.pay(1, ago(25.5), no=2), self.pay(2, ago(85.5), no=1), self.pay(2, ago(27.5), no=2)
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,0,?,?,1)",
                        (ago(58)[:10], 2, vg.SOON, ago(58), ago(58)))                  # писали про прошлый срок
        self.assertEqual(set(self.soon(arm_weights={vg.SOON: {"5": 1.0}})), {1, 2})
        self.assertEqual(set(self.soon(arm_weights={vg.SOON: {"3": 1.0}})), {2})

    def test_term_ending_in_new_year_holidays_has_its_own_text(self):
        for end, want in ((datetime(2026, 12, 30, 23), False), (datetime(2026, 12, 31), True), (datetime(2027, 1, 10, 22), True),
                          (datetime(2027, 1, 11, 1), False), (datetime(2027, 5, 5), False)):
            self.assertEqual(vw.in_holidays(end), want, end)
        self.pay(1, "2026-12-02 12:00:00", no=6)                                       # кончится 1 января
        got = {uid: (g, p) for uid, g, _, _, p, _ in winback.pick(self.db, "2026-12-29 17:30:00")}
        self.assertEqual(got[1][0], vg.SOON)
        self.assertEqual((got[1][1]["товар"], got[1][1]["дата"]), ("soon_holiday", "1 января"))

    def invited(self, **kw):
        return {u for u, (g, _) in self.picked(**kw).items() if g == vg.INVITE}

    def test_invite_goes_to_happy_payers_and_never_blocks_the_reminder(self):
        arms = {vg.INVITE: {"3": 1.0}}
        self.pay(1, ago(4))                                                            # пользуется 4-й день, впереди 26
        self.pay(2, ago(2.5))                                                          # рано
        self.pay(3, ago(20))                                                           # осталось 10 дней: скоро писать про срок
        self.pay(4, ago(25), auto=1)                                                   # продлится само — напоминания не будет
        self.pay(5, ago(60))                                                           # кончилась — ему другое письмо
        self.pay(6, ago(8)), self.act(6, "invite", 5, kind="tap")                      # приглашение уже открывал сам
        self.pay(7, ago(8)), self.act(7, "expired", 1)                                 # бот говорит, что подписки уже нет
        self.act(8, "ready", 8)                                                        # не платил
        self.pay(9, ago(8), title="basic", units=420)                                  # срока не знаем
        self.assertEqual(self.invited(arm_weights=arms), {1, 4})
        self.assertEqual(self.invited(arm_weights={vg.INVITE: {"7": 1.0}}), {4})

    def test_invite_is_rare_and_gives_way_to_other_letters(self):
        for uid in (1, 2, 3, 4):
            self.pay(uid, ago(8))
        add = "INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,0,?,?,1)"
        self.db.execute(add, (ago(50)[:10], 1, vg.INVITE, ago(50), ago(50)))           # звали 50 дней назад
        self.db.execute(add, (ago(61)[:10], 2, vg.INVITE, ago(61), ago(61)))           # два месяца прошло
        self.db.execute(add, (ago(20)[:10], 3, "ref_friend", ago(20), ago(20)))        # про друга просил бот звёзд
        self.db.execute("INSERT INTO friend_test(user_id,at,arm,added) VALUES(4,?,'day',?)", (ago(2), ago(2)))   # в проверке «когда просить»
        self.assertEqual(self.invited(), {2})
        self.assertEqual(max(winback.TIER.values()), winback.TIER[vg.INVITE])

    def test_people_without_payments(self):
        self.act(1, "app_question", 5), self.act(1, "ready", 5)                        # получил ключ; подключался ли — без списка не знаем
        self.act(2, "app_question", 2)                                                 # не ответил
        self.act(3, "app_question", 2), self.act(3, "app_no", 2, kind="tap")           # нет приложения
        self.act(4, "app_question", 5), self.act(4, "ready", 5), self.act(4, "paid", 5, channel="ledger", kind="receipt")
        self.act(5, "app_question", 0, 5)                                              # сегодня
        self.act(6, "expired", 4)                                                      # бот показал: закончилась
        got = self.picked()
        self.assertEqual({u: (g, p.get("товар")) for u, (g, p) in got.items()},
                         {2: (vg.SETUP, "silent"), 3: (vg.SETUP, "noapp"), 6: (vg.BACK, "once")})

    def test_own_mail_of_the_bot_silences_letters_to_non_payers(self):
        self.act(2, "app_question", 2)
        self.pay(3, ago(60))
        self.db.execute("INSERT INTO live_meta(key,value) VALUES('extra_vpn',?)",
                        (json.dumps({"retention": {"mode": "shadow", "share": 0}}),))
        self.assertEqual(set(self.picked()), {2, 3})                                   # «в тени» — бот не пишет
        self.db.execute("UPDATE live_meta SET value=? WHERE key='extra_vpn'",
                        (json.dumps({"retention": {"mode": "live", "share": 0.5}}),))
        self.assertEqual(set(self.picked()), {3})

    def test_common_rules_hold(self):
        for uid in (1, 2, 3, 4, 5):
            self.pay(uid, ago(60))
        add = "INSERT INTO winback(day,user_id,reason,control,at,sent,ok,error) VALUES(?,?,?,0,?,?,?,?)"
        self.db.execute(add, (ago(3)[:10], 1, "rhythm", ago(3), ago(3), 1, None))      # другой бот писал на этой неделе
        self.db.execute(add, (ago(20)[:10], 2, vg.BACK, ago(20), ago(20), 1, None))    # про это уже писали в этом месяце
        self.db.execute(add, (ago(40)[:10], 3, vg.BACK, ago(40), ago(40), 0, "заблокировал бота"))
        self.db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
                        "VALUES(0,1,4,?,?,'stars','bot','SBP','',500,10,100,'',1,1,'stars')", (ago(1), ago(1)))
        self.assertEqual({u for u, (group, _) in self.picked().items() if group == vg.BACK}, {5})

    def test_hour_is_when_a_person_pays_or_comes(self):
        self.pay(1, "2026-11-01 20:10:00"), self.act(2, "app_question", 2, 5)
        self.assertEqual(vw.hours(self.db, [1, 2]), {1: campaign.send_hour({20: 1}, 20), 2: campaign.send_hour({12: 1})})

    def test_hour_joins_payments_visits_and_purchases_in_other_bots(self):
        self.pay(1, "2026-11-01 20:10:00")
        for day in (1, 2, 3):                                                          # заходит три дня подряд в 14 часов
            self.act(1, "home", day, 3, "app", "view"), self.act(1, "connect", day, 3.1, "app", "tap")
        self.pay(2, "2026-11-01 20:10:00")
        for i in range(9):                                                             # один долгий заход — это один раз
            self.act(2, "home", 1, 3, "app", "view")
        self.db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
                        "VALUES(0,1,3,?,?,'stars','bot','SBP','',500,10,100,'',1,1,'stars')", ("2026-11-05 13:00:00",) * 2)
        self.act(3, "app_question", 40, 0)
        self.db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
                        "VALUES(0,2,3,?,?,'stars','bot','SBP','',500,10,100,'',1,1,'stars')", ("2026-12-05 13:00:00",) * 2)
        self.assertEqual(vw.hours(self.db, [1, 2, 3]), {1: 14, 2: 20, 3: 13})

    def test_hour_ignores_the_minutes_when_the_bot_answered_the_queue(self):
        add = ("INSERT INTO vpn_actions(event_id,at,day,telegram_id,channel,kind,action) VALUES(?,?,'2026-12-23',?,?,'sent','ready')")
        self.db.execute(add, ("q1", "2026-12-23 12:10:30", "1", "bot"))                # бот ожил и ответил всем сразу
        self.db.execute(add, ("q2", "2026-12-22 17:20:00", "2", "bot"))
        self.db.execute(add, ("q3", "2026-12-23 12:11:00", "2", "bot"))
        self.assertEqual(vw.hours(self.db, [1, 2]), {2: 20})


class TextsTest(Base):
    def test_every_text_waits_for_approval_and_reads_well(self):
        rows = [v for v in campaign.variants(self.db, ("pending", "active", "off")) if v["grp"].startswith("vpn_")]
        self.assertEqual({(v["grp"], v["product"]) for v in rows}, set(vg.base_texts()) | {(vg.CART, "cart_first")})
        for v in rows:
            self.assertEqual(v["status"], "pending")
            self.assertIsNone(campaign.check_variant(v["grp"], v["text"], v["button"]))
            head, body = v["text"].split("\n", 1)
            self.assertEqual(head, "Привет, {имя}!")
            for bad in ("—", "магазин", "блокиров", "Buddy", "пробный") + (() if v["grp"] in (vg.INVITE, vg.JOIN, vg.HELP, vg.FREE, vg.LOST, vg.SETUP, vg.MONTH) else ("бесплатн",)):
                self.assertNotIn(bad, body.lower() if bad != "Buddy" else body)
            self.assertLessEqual(len(body), 185 if v["grp"] == vg.MONTH else 170)      # у подарка — ещё честно про автопродление
        self.assertEqual(len({v["text"] for v in rows}), len(rows))
        self.assertEqual({v["product"] for v in rows if v["note"] and v["button"] != vg.GIFT_BUTTON}, {None, "month_paid", "month_tried"})   # только подарки, которые начисляем сами
        self.assertEqual({v["note"] for v in rows if v["button"] == vg.GIFT_BUTTON}, {vg.GIFT_NOTE})

    def test_gift_letter_has_the_gift_icon_and_opens_prices(self):
        for group, product, text, label, why in vg.EXTRA:
            if why != vg.GIFT:
                continue
            blocks = campaign.rich_message(text.replace("{имя}", "Аня"), group, label, product=product)["blocks"]
            self.assertEqual(blocks[0]["text"][0], campaign._emoji(*vg.HEAD[vg.INVITE]), group)
            self.assertEqual(blocks[-1]["buttons"][0]["url"], vg.BOT_URL + vg.START_RENEW)
            self.assertIn("**Telegram-подарок**", text)       # какой именно — не пишем: Telegram меняет каталог
            self.assertIn("перв", text)

    def test_every_letter_has_its_own_emoji_and_preview_picture(self):
        icons = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "icons")
        own = {key: icon for key, icon in vg.HEAD.items() if key not in vg.LIKE}
        self.assertEqual(len({emoji for emoji, _ in own.values()}), len(own))
        self.assertEqual({key: vg.HEAD[like] for key, like in vg.LIKE.items()}, {key: vg.HEAD[key] for key in vg.LIKE})
        letters = {product or grp for grp, product in [*((g["key"], vg.BASE_PRODUCT.get(g["key"])) for g in vg.GROUPS), *vg.PRODUCT_TEXTS]}
        self.assertEqual(letters, set(vg.HEAD))
        for key in own:
            self.assertTrue(os.path.isfile(os.path.join(icons, "vpn-%s.webp" % key.replace("vpn_", ""))), key)

    def test_free_days_button_opens_the_bot_question(self):
        """app_yes из письма включает дни, но бот молчит (24.12.2026): кнопка — ссылка, вопрос бот задаёт сам."""
        for group, product in ((vg.FREE, None), (vg.SETUP, "silent")):
            buttons = campaign.rich_message("Привет!\nТекст", group, "Включить 3 дня", product=product)["blocks"][-1]["buttons"]
            self.assertEqual([b.get("url") for b in buttons], [vg.BOT_URL + vg.START_MENU])

    def test_button_says_what_it_opens(self):
        prices = {b for g, p, _, b, _ in vg.EXTRA if vg.button_target(g, p) == {"url": vg.BOT_URL + vg.START_RENEW}}
        self.assertEqual(prices | {vg.PRODUCT_TEXTS[(vg.LOST, "lost_price")][1]}, {"Выбрать тариф", vg.GIFT_BUTTON})

    def test_new_letters_start_with_something_good(self):
        fresh = [text for _, _, text, *_ in vg.EXTRA] + [vg.TEXTS[vg.LOST], vg.PRODUCT_TEXTS[(vg.LOST, "lost_price")][0]]
        for text in fresh:
            for sad in ("законч", "выключил", "не успели", "перестал", "не подключ", "не оплат", "остановились"):
                self.assertNotIn(sad, text.lower())
        self.assertEqual({(g, p) for g, p, *_ in vg.EXTRA} - set(vg.base_texts()), {(vg.CART, "cart_first")})   # остальные — для тех же людей, что и первые

    def test_letters_speak_of_apps_and_not_of_sites(self):
        for key, (text, _) in vg.base_texts().items():
            self.assertNotIn("сайт", text.lower(), key)

    def test_reminder_does_not_repeat_the_return_letter(self):
        self.assertNotIn("{раз}", vg.TEXTS[vg.SOON])             # «вы оплачивали уже …» — только в письме о возврате
        self.assertIn("{раз}", vg.PRODUCT_TEXTS[(vg.BACK, "many")][0])

    def test_sample_letter_shows_a_date_that_fits_its_text(self):
        for product, date in (("soon_holiday", "3 января"), ("soon_many", "15 февраля"), ("soon_once", "15 февраля")):
            self.assertEqual(sender.example_for({"grp": vg.SOON, "product": product})["дата"], date)

    def test_letter_has_own_icon_and_opens_renewal(self):
        icons = set()
        for (group, product), (text, label) in vg.base_texts().items():
            blocks = campaign.rich_message(text.replace("{имя}", "Аня").replace("{раз}", "5 раз").replace("{дата}", "в марте"), group, label, product=product)["blocks"]
            self.assertEqual(blocks[0]["text"][0]["type"], "custom_emoji")
            icons.add(blocks[0]["text"][0]["custom_emoji_id"])
            button = {k: v for k, v in blocks[-1]["buttons"][0].items() if k not in ("text", "style")}
            menu = {"url": "https://t.me/Buddy_vpnbot?start=buddy_return"}
            own = {"noapp": {"callback_data": "app_no"}, "silent": menu, vg.JOIN: menu, vg.HELP: {"callback_data": "my_key"}, vg.FREE: menu, vg.WEEK: menu, vg.INVITE: {"callback_data": "invite"},
                   "lost_friend": {"callback_data": "invite"}}
            self.assertEqual(button, own.get(product or group, {"url": "https://t.me/Buddy_vpnbot?start=renew"}), group)
        self.assertEqual(len(icons), len(vg.base_texts()) - len(vg.LIKE))


class UpgradeTest(unittest.TestCase):
    def test_old_base_gets_the_autorenewal_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "old.db")
            Store(path).db.close()
            db = sqlite3.connect(path)
            db.execute("ALTER TABLE live_payments DROP COLUMN recurring")
            db.execute("INSERT INTO live_payments(product,id,paid_at,day,refunded) VALUES('vpn','a','2026-12-01 10:00:00','2026-12-01',0)")
            db.commit(), db.close()
            store = Store(path)
            self.assertEqual(store.db.execute("SELECT id, recurring FROM live_payments").fetchall(), [("a", None)])
            store.db.close()


class FlowTest(Base):
    def approve(self, group, product=None):
        vid = next(v["id"] for v in campaign.variants(self.db, ("pending",)) if v["grp"] == group and v["product"] == product)
        campaign.decide(self.db, vid, "approve", ago(1))
        return vid

    def test_only_approved_letters_go_and_payment_cancels_them(self):
        self.approve(vg.BACK, "outage")
        for uid in range(1, 41):
            self.pay(uid, ago(38), name=None if uid == 1 else "Аня")
        self.pay(90, ago(60))                                                           # его текст не одобрен
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('wb_send','on')")
        winback.assign(self.db, NOW, bots=("vpn",))
        rows = self.db.execute("SELECT user_id, control FROM winback WHERE reason=?", (vg.BACK,)).fetchall()
        self.assertEqual({u for u, _ in rows}, set(range(1, 41)))
        treated = [u for u, control in rows if not control]
        self.assertTrue(0 < len(treated) < 40)                                          # часть — без письма, для сравнения
        self.db.execute("UPDATE winback SET hour='17'")
        paid = max(treated)
        self.pay(paid, "2026-12-23 17:35:00")                                           # заплатил сам до письма
        self.db.commit()
        bot, now = FakeBot("Олег"), "2026-12-23 17:40:00"
        s = sender.Sender(self.store.db_path, {"vpn": bot}, lambda: now)
        s.stop_event.wait = lambda *_: False                                            # без пауз между сообщениями
        s.tick(now)
        self.assertEqual(bot.sent, [])                                                  # VPN-бот молчит — письма ждут
        self.act(99, "ready", -1 / 1440), self.db.commit()                              # ожил
        for _ in range(5):                                                               # уходят пачками
            s.tick(now)
        s.db.close()
        self.assertEqual(len(bot.sent), len({p["chat_id"] for p in bot.sent}))           # каждому — одно письмо
        self.assertEqual({p["chat_id"] for p in bot.sent}, set(treated) - {paid})
        heads = {p["chat_id"]: json.dumps(p["rich_message"]["blocks"][0], ensure_ascii=False) for p in bot.sent}
        self.assertTrue(all("Аня" in h for uid, h in heads.items() if uid != 1))
        if 1 in heads:
            self.assertIn("Олег", heads[1])                                             # имени нет среди оплат — из Telegram

    def test_invite_button_opens_contacts_with_a_personal_link(self):
        variant = {"grp": vg.INVITE, "product": None, "text": vg.TEXTS[vg.INVITE], "button": vg.BUTTONS[vg.INVITE]}
        for uid in (777, 778):
            button = sender.message(variant, {"имя": "Аня"}, uid)["rich_message"]["blocks"][-1]["buttons"][0]
            url = urllib.parse.urlsplit(button["url"])
            self.assertNotIn("callback_data", button)
            self.assertEqual((button["text"], url.netloc, url.path), ("Пригласить друга", "t.me", "/share/url"))
            self.assertNotIn("+", url.query)                                            # пробелы — %20: «+» Telegram покажет как есть
            query = urllib.parse.parse_qs(url.query)
            self.assertEqual(query["url"], ["https://t.me/Buddy_vpnbot?start=ref_%d" % uid])
            self.assertIn("3 дня бесплатно", query["text"][0])
        other = sender.message({"grp": vg.BACK, "product": "once", "text": "Привет, {имя}!\nТекст", "button": "Включить VPN"}, {"имя": "Аня"}, 777)
        self.assertNotIn("777", json.dumps(other))                                      # личная ссылка — только в письме про друга

    def test_invite_letter_is_judged_by_friends_per_day_and_not_by_payments(self):
        day = lambda n: ago(n)[:10]   # noqa: E731
        for n in range(1, 30):
            self.db.execute("INSERT INTO live_daily(product,day,data) VALUES('vpn',?,?)", (day(n), json.dumps({"invited": 9 if n < 5 else 6})))
        self.db.execute("INSERT INTO live_daily(product,day,data) VALUES('ai',?,?)", (day(1), json.dumps({"invited": 500})))
        group = lambda: next(g for g in winback.report(self.db, NOW)["groups"] if g["key"] == vg.INVITE)   # noqa: E731
        self.assertEqual(group()["friends"], {"before": 6.9, "now": None, "days": 0})    # писем не было: последние две недели
        add = "INSERT INTO winback(day,user_id,reason,control,at,sent,ok,arm,fresh,skipped) VALUES(?,?,?,?,?,?,?,'3',1,0)"
        for uid, control, days in ((1, 0, 9), (2, 1, 9), (3, 0, 5)):
            self.db.execute(add, (day(days), uid, vg.INVITE, control, ago(days), None if control else ago(days), None if control else 1))
        self.pay(1, ago(8)), self.pay(2, ago(8))                                       # оплаты тут ни при чём
        self.assertEqual(group()["friends"], {"before": 6, "now": 7.5, "days": 8})      # дни 8…5 — по 6, 4…1 — по 9
        self.assertIsNone(group()["result"])
        self.assertIsNone(winback.report(self.db, NOW)["total"])                        # в общий итог по покупкам не входит
        arm = winback.report(self.db, NOW)["lab"]["groups"][vg.INVITE]["arms"][0]
        self.assertEqual((arm["sent"], arm["rate"], arm["lift"]), (1, None, None))      # по людям не видно — не выдумываем 0%

    def test_tab_says_when_the_bot_writes_to_non_payers_itself(self):
        quiet = lambda: {g["key"] for g in winback.report(self.db, NOW)["groups"] if g.get("own_mail")}   # noqa: E731
        self.assertEqual(quiet(), set())
        self.db.execute("INSERT INTO live_meta(key,value) VALUES('extra_vpn',?)", (json.dumps({"retention": {"mode": "live", "share": 20}}),))
        self.assertEqual(quiet(), set(vg.UNPAID))

    def test_vpn_letter_waits_a_day_after_the_stars_bot_wrote_to_everyone(self):
        """Звёзды и VPN — разные проекты: два письма от наших ботов в один день человек не получает."""
        self.db.executescript(oneoff.SCHEMA)
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp=?", (vg.BACK,))
        vid = self.db.execute("SELECT id FROM wb_variants WHERE grp=? LIMIT 1", (vg.BACK,)).fetchone()[0]
        for uid, control in ((1, 0), (2, 0), (3, 0), (4, 0), (5, 1), (6, 1)):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params,hour) VALUES(?,?,?,?,?,?,?,'17')",
                            (NOW[:10], uid, vg.BACK, control, ago(0, 1), None if control else vid, json.dumps({"имя": "Аня"})))
        for uid, sent, ok in ((1, ago(0, 3), 1), (2, ago(0, 25), 1), (3, ago(0, 3), 0), (5, ago(0, 3), 1)):
            self.db.execute("INSERT INTO oneoff(user_id,wave,sent,ok) VALUES(?,1,?,?)", (uid, sent, ok))
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('wb_send','on')")
        self.act(99, "ready")
        self.db.commit()
        bot, now = FakeBot(), "2026-12-23 17:40:00"
        s = sender.Sender(self.store.db_path, {"vpn": bot}, lambda: now)
        s.stop_event.wait = lambda *_: False
        s.tick(now)
        s.db.close()
        self.assertEqual(sorted(p["chat_id"] for p in bot.sent), [2, 3, 4])      # 1 — письмо было сегодня; 3 — до него не дошло
        self.assertEqual(dict(self.db.execute("SELECT user_id, skipped FROM winback WHERE control=1")), {5: 1, 6: 0})

    def test_silent_bot_is_seen_by_the_journal(self):
        self.assertTrue(vw.bot_silent(self.db, NOW))                                    # журнала нет — не пишем
        self.act(1, "home", channel="app", kind="view")
        self.assertTrue(vw.bot_silent(self.db, NOW))                                    # приложение живо, а бот — нет
        self.act(1, "ready", hours=1.1)
        self.assertTrue(vw.bot_silent(self.db, NOW))
        self.act(1, "ready", hours=0.8)
        self.assertFalse(vw.bot_silent(self.db, NOW))

    def test_name_from_telegram_only_for_the_vpn_bot(self):
        self.db.commit()
        s = sender.Sender(self.store.db_path, {"vpn": FakeBot()}, lambda: NOW)
        self.assertEqual(s._vpn_name("vpn", FakeBot("Олег"), 7), "Олег")
        self.assertIsNone(s._vpn_name("vpn", FakeBot(), 7))                              # Telegram не ответил — без имени
        self.assertIsNone(s._vpn_name("gpt", FakeBot("Олег"), 7))
        s.db.close()

    def test_vpn_payment_after_letter_counts_as_return(self):
        for uid, control in ((1, 0), (2, 1)):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,?,?,?,?,?)",
                            (ago(10)[:10], uid, vg.BACK, control, ago(10), None if control else ago(10), 1, 1))
        self.pay(1, ago(8), rub=100)
        got = {r[1]: (r[5], r[6]) for r in campaign.outcomes(self.db, NOW) if r[0] == vg.BACK}
        self.assertEqual(got, {0: (1, 100), 1: (0, 0)})
        self.assertEqual(winback.person_messages(self.db, 1, NOW)[0]["bought"], 1)

    def test_purchase_in_the_stars_bot_is_not_a_result_of_the_vpn_letter(self):
        """Другой проект: подарок, купленный в боте звёзд через полчаса после письма VPN, — не его заслуга."""
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant,hour_arm) VALUES(?,?,?,?,?,?,?,?,?)",
                        (ago(10)[:10], 1, vg.BACK, 0, ago(10), ago(10), 1, 1, "own"))
        bought = ago(9, 23)
        self.db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,rub,state,self,bot) "
                        "VALUES(0,1,1,?,?,'gift',82,1,1,'stars')", (bought, bought))
        self.assertEqual([(r[5], r[6]) for r in campaign.outcomes(self.db, NOW)], [(0, 0)])       # итоги и обучение
        self.assertEqual(campaign.hour_outcomes(self.db, NOW)["own"], [1, 0, 0, 0])
        group = next(g for g in winback.report(self.db, NOW)["groups"] if g["key"] == vg.BACK)
        self.assertEqual((group["result"]["bought"], group["result"]["rub"]), (0, 0))              # вкладка «Возвраты»
        card = winback.person_messages(self.db, 1, NOW)[0]
        self.assertEqual((card["bought"], card["rub"], card["project"]), (0, 0, "VPN"))            # карточка
        row = {"user_id": "1", "ts": bought}
        self.assertNotIn("wb", winback.mark_returns(self.db, [row])[0])                             # пометка в ленте
        self.pay(1, ago(9), rub=100)                                                                # а оплата VPN — его
        card = winback.person_messages(self.db, 1, NOW)[0]
        self.assertEqual((card["bought"], card["rub"]), (1, 100))
        self.assertEqual(campaign.hour_outcomes(self.db, NOW)["own"], [1, 1, 0, 0])

    def test_payments_from_the_feed_reach_checks_and_counts(self):
        self.db.commit()
        lv = live.Live(self.store.db_path, None)
        row = {"id": "x1", "paid_at": "2026-11-15T10:00:00Z", "day": "2026-11-15", "refunded": False, "title": "1 мес.",
               "amount": "100", "currency": "RUB", "telegram_id": "42", "first_name": "Аня", "purchase_no": 3}
        lv.save_payments("vpn", [row, dict(row, id="x2", refunded=True, telegram_id="43")])
        self.assertIsNone(vw._pays(self.db)[42][0]["auto"])
        lv.save_payments("vpn", [dict(row, recurring=True)])                            # автопродление стало известно позже
        self.assertEqual(vw._pays(self.db)[42][0]["auto"], 1)
        self.assertEqual(self.db.execute("SELECT user_id, ts, rub, title, no, name FROM vpn_pays").fetchall(),
                         [(42, "2026-11-15 13:00:00", 100, "1 мес.", 3, "Аня")])
        lv.save_aggregates("vpn", [], {}, [], [{"kind": "summary", "mode": "shadow", "share": 0, "eligible": 413, "day": "2026-12-23"}])
        self.assertFalse(vw.own_mail(self.db))
        lv.save_aggregates("vpn", [], {}, [], None)                                     # раздел не ответил — прошлое состояние
        lv.save_aggregates("vpn", [], {}, [], [{"kind": "preview"}])                    # и без строки со сводкой — тоже
        self.assertIn('"eligible": 413', self.db.execute("SELECT value FROM live_meta WHERE key='extra_vpn'").fetchone()[0])
        lv.db.close()
        out = winback.ready_now(self.db, NOW, "vpn")
        self.assertEqual(out["groups"], {vg.BACK: 1})
        rep = {g["key"]: g for g in winback.report(self.db, NOW)["groups"]}
        self.assertEqual((rep[vg.BACK]["ready"], rep[vg.CART]["ready"]), (1, 0))
        self.assertNotIn("ready", rep["rhythm"])


if __name__ == "__main__":
    unittest.main()
