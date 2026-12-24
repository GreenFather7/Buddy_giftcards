"""Умные рассылки возврата: варианты, сроки, обучение на итогах, отправка и еженедельный разбор.

Запуск: python3 -m unittest discover -s tests
"""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import gptgroups, campaign, review, sender, vpngroups, winback  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-16 17:30:00"
T = datetime(2026, 12, 16, 17, 30)


def ago(days, hours=0):
    return (T - timedelta(days=days, hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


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

    def buy(self, user, ts, product="stars", qty=100, rub=175.0):
        self.db.execute(
            "INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
            "VALUES(0,?,?,?,?,?,'bot','SBP','',?,10,?,'',1,1,'stars')", (self.next_id, user, ts, ts, product, rub, qty))
        self.next_id += 1

    def variant(self, group, text="Текст", button="Кнопка", status="active"):
        vid = campaign.propose(self.db, group, text, button, "тест", "manual", ago(50))
        if status != "pending":
            self.db.execute("UPDATE wb_variants SET status=? WHERE id=?", (status, vid))
        return vid

    def picked(self, user, at, variant=None, control=0, sent=True, bought=False, arm=None, reason="rhythm", fresh=1):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,arm,sent,ok,fresh) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (at[:10], user, reason, control, at, variant, arm, at if sent and not control else None,
                         1 if sent and not control else None, fresh))
        if bought:
            self.buy(user, (datetime.strptime(at, "%Y-%m-%d %H:%M:%S") + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"))


class PiecesTest(unittest.TestCase):
    def test_placeholders_are_filled_or_the_text_is_not_for_this_person(self):
        self.assertEqual(campaign.fill("Повторить {звёзды} ⭐?", {"звёзды": "500"}), "Повторить 500 ⭐?")
        self.assertIsNone(campaign.fill("Повторить {звёзды} ⭐?", {}))
        self.assertEqual(campaign.fill("Без подстановок", None), "Без подстановок")

    def test_variant_rules(self):
        self.assertIsNone(campaign.check_variant("rhythm", "Привет, {звёзды}", "Купить"))
        self.assertIn("непонятные", campaign.check_variant("rhythm", "Привет, {ник}", "Купить"))
        self.assertIn("Premium", campaign.check_variant("rhythm", "До {дата}", "Купить"))
        self.assertIn("кнопки", campaign.check_variant("rhythm", "Привет", "К" * 41))
        self.assertIn("кнопке", campaign.check_variant("rhythm", "Привет", "**Купить**"))
        self.assertIsNone(campaign.check_variant("dormant", "{имя}, привет", "Открыть"))

    def test_rich_text_is_plain_except_bold_and_bot_emoji(self):
        star = campaign._emoji(campaign.TEXT_EMOJI["⭐"], "⭐")
        self.assertEqual(campaign.rich_text("A <i>x</i> & **500 ⭐**"),
                         ["A <i>x</i> & ", {"type": "bold", "text": ["500 ", star]}])   # разметку не добавить
        self.assertEqual(campaign.rich_text("⭐️ звёзды"), [star, " звёзды"])
        self.assertEqual(campaign.rich_text("Подарки 🎁 и повтор 🔄 😉"),
                         ["Подарки ", campaign._emoji(campaign.TEXT_EMOJI["🎁"], "🎁"), " и повтор ",
                          campaign._emoji(campaign.TEXT_EMOJI["🔄"], "🔄"), " 😉"])  # 😉 у бота нет — остаётся обычным

    def test_greeting_line_becomes_a_heading_above_the_text(self):
        msg = campaign.rich_message("Привет, Аня!\n\nЗвёзды ещё остались?\nВторой абзац", "lapsing", "Открыть")
        self.assertEqual([b["type"] for b in msg["blocks"]], ["heading", "paragraph", "paragraph", "buttons"])
        self.assertEqual(msg["blocks"][0]["text"], ["Привет, Аня!"])
        self.assertEqual(msg["blocks"][0]["size"], 1)                       # самый крупный заголовок Telegram
        long_name = campaign.rich_message("Привет, Александра-Виктория!\nТекст.", "rhythm", "Купить")
        self.assertEqual(long_name["blocks"][0]["size"], 2)                 # длинное имя — мельче, зато в одну строку
        one = campaign.rich_message("Одна строка", "lapsing", "Открыть")     # одна строка — без заголовка
        self.assertEqual([b["type"] for b in one["blocks"]], ["paragraph", "buttons"])
        self.assertEqual(campaign.fill("Привет, {имя}!\nТекст", {}), "Привет!\nТекст")   # без имени строки не слипаются
        self.assertEqual(campaign.fill("{имя}, давно!\nТекст", {}), "Давно!\nТекст")

    def test_premium_heading_starts_with_the_owners_star_and_one_icon_per_message(self):
        star = campaign._emoji(*campaign.HEAD_EMOJI["premium"])
        msg = campaign.rich_message("Привет, Грин!\nВаш Premium скоро кончится", "premium", "Продлить", 12)
        self.assertEqual(msg["blocks"][0]["type"], "heading")
        self.assertEqual(msg["blocks"][0]["text"], [star, " ", "Привет, Грин!"])     # звезда — в начале заголовка
        self.assertEqual(star["custom_emoji_id"], "6136464120779638846")
        btn = msg["blocks"][-1]["buttons"][0]
        self.assertEqual(btn["text"], "Продлить")                                  # значок уже есть — кнопка без него
        self.assertEqual((btn["callback_data"], btn["style"]), ("MENU_BUY_PREMIUM", "success"))
        self.assertEqual(campaign.emoji_ids(msg), ["6136464120779638846"])         # в сообщении один значок
        self.assertNotIn("👑", campaign._NOW["premium"])
        rhythm = campaign.rich_message("Привет!\nПовторить 🔄 **500 ⭐**", "rhythm", "Повторить заказ")
        self.assertEqual(rhythm["blocks"][-1]["buttons"][0]["text"], "Повторить заказ")    # эмодзи в тексте — без значка
        plain_text = campaign.rich_message("Привет!\nДавно не виделись", "lapsing", "Открыть магазин")
        self.assertEqual(plain_text["blocks"][-1]["buttons"][0]["text"][0]["custom_emoji_id"], campaign.MENU_ICON)
        self.assertEqual(campaign.premium_icon("6"), campaign.PREMIUM_BY_MONTHS[6])
        self.assertEqual(campaign.premium_icon(None), campaign.PREMIUM_EMOJI)      # срок неизвестен — общий значок
        shop = campaign.rich_message("Звёзды ⭐, Premium 👑", "lapsing", "Открыть")
        self.assertIn(campaign._emoji(campaign.PREMIUM_EMOJI, "👑"), shop["blocks"][0]["text"])

    def test_star_broadcasts_use_the_owners_star_in_heading_and_text(self):
        star = campaign._emoji("6005661956931850799", "⭐")
        for group in ("rhythm", "second"):
            msg = campaign.rich_message("Привет, Грин!\nЕщё **500 ⭐**? ⭐️", group, "Повторить заказ")
            self.assertEqual(msg["blocks"][0]["text"][:2], [star, " "])                  # в начале заголовка
            self.assertEqual(msg["blocks"][1]["text"], ["Ещё ", {"type": "bold", "text": ["500"]}, "?"])   # из текста — убрана
            self.assertEqual(campaign.emoji_ids(msg), [star["custom_emoji_id"]])        # один значок на сообщение
        other = campaign.rich_message("Привет!\nЗвёзды ⭐", "lapsing", "Открыть магазин")
        self.assertIn(campaign._emoji(campaign.TEXT_EMOJI["⭐"], "⭐"), other["blocks"][1]["text"])   # другим — как было
        self.assertNotIn(star, other["blocks"][0]["text"])

    def test_button_icons_are_the_bots_own(self):
        icon = lambda group, label: campaign.button(group, label)["text"][0]["custom_emoji_id"]
        self.assertEqual(icon("rhythm", "Повторить заказ"), campaign.TEXT_EMOJI["🔄"])
        self.assertEqual(icon("second", "Купить звёзды"), campaign.STAR_ICON)
        self.assertEqual(icon("dormant", "Открыть магазин"), campaign.MENU_ICON)


    def test_button_is_the_bots_own_menu_button(self):
        self.assertEqual(campaign.button("premium", "Продлить")["callback_data"], "MENU_BUY_PREMIUM")
        self.assertEqual(campaign.button("rhythm", "Купить")["callback_data"], "MENU_BUY_SELF")
        self.assertEqual(campaign.button("dormant", "Открыть")["callback_data"], "BACK")
        self.assertEqual(campaign.button("second", "Купить")["style"], "success")

    def test_name_from_profile_or_greeting_without_it(self):
        self.assertEqual(campaign.fill("Привет, {имя}! Как дела?", {"имя": "Аня"}), "Привет, Аня! Как дела?")
        self.assertEqual(campaign.fill("Привет, {имя}! Как дела?", {}), "Привет! Как дела?")
        self.assertEqual(campaign.fill("{имя}, спасибо!", {}), "Спасибо!")
        self.assertEqual(campaign.clean_name("🔥Макс🔥"), "Макс")
        self.assertIsNone(campaign.clean_name("🔥🔥 ✨"))
        self.assertEqual(campaign.clean_name("Александр Сергеевич Пушкин-Великий"), "Александр")
        self.assertEqual(campaign.clean_name("Дмитрий Мартынов"), "Дмитрий")
        self.assertEqual(campaign.clean_name("✨ 22 Аня-Мария"), "Аня-Мария")
        self.assertIn("группы", campaign.check_variant("vip", "Привет", "Купить"))

    def test_weights_split_people_by_share_and_stay_stable(self):
        counts = {"a": 0, "b": 0}
        for uid in range(4000):
            counts[campaign.by_weight(campaign.unit(uid, "s"), {"a": 0.8, "b": 0.2})] += 1
        self.assertTrue(3000 < counts["a"] < 3400, counts)
        self.assertEqual(campaign.unit(7, "x"), campaign.unit(7, "x"))

    def test_shares_keep_a_floor_for_everyone(self):
        got = campaign.shares({"a": 1.0, "b": 0.0, "c": 0.0}, 0.1)
        self.assertAlmostEqual(sum(got.values()), 1, places=3)
        self.assertEqual(got["b"], 0.1)
        self.assertEqual(campaign.shares({"a": 1.0, "b": 0.0}, 0.6), {"a": 0.5, "b": 0.5})


class VariantsTest(Base):
    def test_old_first_texts_are_upgraded_until_sent(self):
        old = "{имя}, ваш Telegram Premium закончится **{дата}**. Продлить можно за минуту, как в прошлый раз."
        self.db.execute("INSERT INTO wb_variants(grp,text,button,status,source,created) VALUES('premium',?,'Продлить',"
                        "'active','base','2026-12-01 10:00:00')", (old,))
        campaign.seed(self.db, winback.GROUPS, NOW)
        texts = [t for (t,) in self.db.execute("SELECT text FROM wb_variants WHERE grp='premium'")]
        self.assertEqual(set(texts), {campaign._NOW["premium"]})                # старый текст обновлён
        self.assertEqual(campaign._NOW["premium"], "Привет, {имя}!\nВаш Premium закончится **{дата}**. Продлим?")
        short = [t for g, t in campaign._NOW.items() if not g.endswith("_friend")]        # «Посоветуйте другу» — теплее и длиннее
        for text in short + [g[0] for g in campaign.GENERIC.values()]:
            self.assertNotIn("—", text)                                  # обычными предложениями, без тире
            self.assertNotIn("касани", text)                             # и без «в пару касаний»
            head, body = text.split("\n")
            self.assertEqual(head, "Привет, {имя}!")                     # заголовок — только короткое приветствие
            self.assertLessEqual(len(body), 120)                          # ниже — одна-две короткие фразы
        for bot in campaign.BOTS:                                         # у одного бота тексты групп разные
            mine = [t for g, t in campaign._NOW.items() if campaign.bot_of(g) == bot]
            self.assertEqual(len({t.split("\n")[1][:12] for t in mine}), len(mine), bot)
        self.db.execute("UPDATE wb_variants SET button='Открыть магазин' WHERE grp='lapsing'")
        campaign.seed(self.db, winback.GROUPS, NOW)
        self.assertEqual(self.db.execute("SELECT button FROM wb_variants WHERE grp='lapsing'").fetchone()[0], "Открыть Buddy")
        self.assertEqual({g["text"] for g in winback.GROUPS if g["bot"] not in ("gpt", "vpn")}, set(campaign._NOW.values()))
        self.assertEqual({g["text"] for g in winback.GROUPS if g["bot"] == "gpt"}, set(gptgroups.TEXTS.values()))
        self.assertEqual({g["text"] for g in winback.GROUPS if g["bot"] == "vpn"}, set(vpngroups.TEXTS.values()))

    def test_first_variants_are_group_texts_and_new_ones_wait_for_approval(self):
        active = campaign.variants(self.db)
        new = {g["key"] for g in winback.GROUPS if g.get("new")}
        self.assertEqual(sorted(v["grp"] for v in active), sorted(k for k in winback.KEYS if k not in new))
        waiting = [v["grp"] for v in campaign.variants(self.db, ("pending",))]
        for key in new:                                                 # новая группа — её тексты ждут одобрения
            self.assertIn(key, waiting)
        vid = self.variant("rhythm", status="pending")
        self.assertNotIn(vid, [v["id"] for v in campaign.variants(self.db)])
        campaign.decide(self.db, vid, "approve", NOW)
        self.assertIn(vid, [v["id"] for v in campaign.variants(self.db)])
        self.assertIn("одобрен", campaign.journal(self.db)[0]["text"])

    def test_last_active_variant_stays_and_pending_queue_is_short(self):
        base = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "lapsing")
        with self.assertRaises(ValueError):
            campaign.decide(self.db, base, "off", NOW)
        for _ in range(campaign.PENDING_MAX):
            self.variant("lapsing", status="pending")
        with self.assertRaises(ValueError):
            self.variant("lapsing", status="pending")
        with self.assertRaises(ValueError):
            campaign.decide(self.db, base, "approve", NOW)          # уже идёт — одобрять нечего

    def test_person_gets_only_variants_whose_placeholders_he_has(self):
        stars = self.variant("rhythm", "Повторить {звёзды} ⭐", "Повторить")
        plain = self.variant("rhythm", "Загляните к нам", "Открыть")
        pool = [v for v in campaign.variants(self.db) if v["id"] in (stars, plain)]
        self.assertEqual(campaign.variant_for(1, "2026-12-16", "rhythm", {}, pool, None), plain)
        got = {campaign.variant_for(u, "2026-12-16", "rhythm", {"звёзды": "50"}, pool, None) for u in range(40)}
        self.assertEqual(got, {stars, plain})


class LearnTest(Base):
    def test_better_variant_gets_more_people_and_clear_loser_is_switched_off(self):
        base = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "rhythm")
        good = self.variant("rhythm", "Хороший текст", "Купить")
        uid = 1
        for vid, rate in ((base, 0.02), (good, 0.12)):
            for i in range(400):
                self.picked(uid, ago(20 + i % 20), variant=vid, bought=i < rate * 400)
                uid += 1
        for i in range(150):                                  # контроль тех же дней
            self.picked(uid, ago(20 + i % 20), control=1, bought=i < 3)
            uid += 1
        got = campaign.learn(self.db, NOW, winback.GROUPS)
        self.assertNotIn(str(base), got["variants"]["rhythm"])      # выключен
        self.assertEqual(got["variants"]["rhythm"][str(good)], 1.0)
        status = self.db.execute("SELECT status FROM wb_variants WHERE id=?", (base,)).fetchone()[0]
        self.assertEqual(status, "off")
        self.assertIn("Выключил вариант №%d" % base, campaign.journal(self.db)[0]["text"])

    def test_timing_is_judged_by_lift_over_control_not_by_raw_returns(self):
        uid = 1
        # ранний срок: без сообщения и так возвращаются 20%, с сообщением 21% — пользы почти нет
        # поздний: без сообщения 2%, с сообщением 8% — рассылка реально возвращает
        for arm, sent_rate, control_rate in (("1.25", 0.21, 0.20), ("1.5", 0.12, 0.09), ("2", 0.08, 0.02)):
            for i in range(600):
                self.picked(uid, ago(20 + i % 20), arm=arm, bought=i < sent_rate * 600)
                uid += 1
            for i in range(300):
                self.picked(uid, ago(20 + i % 20), arm=arm, control=1, bought=i < control_rate * 300)
                uid += 1
        arms = campaign.learn(self.db, NOW, winback.GROUPS)["arms"]["rhythm"]
        self.assertEqual(max(arms, key=arms.get), "2")
        self.assertEqual(min(arms, key=arms.get), "1.25")
        self.assertGreaterEqual(min(arms.values()), campaign.ARM_FLOOR)

    def test_timing_ignores_people_who_waited_past_their_day(self):
        uid = 1
        for i in range(600):                                   # «хвост»: ждали с прошлых дней — не в счёт
            self.picked(uid, ago(20 + i % 20), arm="1.25", bought=i < 300, fresh=0)
            uid += 1
        for i in range(300):
            self.picked(uid, ago(20 + i % 20), arm="1.25", control=1, bought=False, fresh=0)
            uid += 1
        arms = campaign.learn(self.db, NOW, winback.GROUPS)["arms"]["rhythm"]
        self.assertLess(arms["1.25"], 0.5)

    def test_small_gap_does_not_switch_a_variant_off(self):
        base = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "lapsing")
        close = self.variant("lapsing", "Почти так же", "Купить")
        uid = 1
        for vid, rate in ((base, 0.100), (close, 0.097)):
            for i in range(3000):
                self.picked(uid, ago(20 + i % 20), variant=vid, reason="lapsing", bought=i < rate * 3000)
                uid += 1
        campaign.learn(self.db, NOW, winback.GROUPS)
        self.assertEqual({v["id"] for v in campaign.variants(self.db) if v["grp"] == "lapsing"}, {base, close})

    def test_no_data_means_even_shares(self):
        got = campaign.learn(self.db, NOW, winback.GROUPS)
        self.assertEqual(set(got["arms"]["second"]), {"10", "14", "21"})
        self.assertTrue(all(abs(v - 1 / 3) < 0.2 for v in got["arms"]["second"].values()))


class AssignTest(Base):
    def test_each_person_outside_control_gets_a_variant_and_cap_limits_the_day(self):
        for u in range(1, 301):
            self.buy(u, ago(25))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_cap','100')")
        n = winback.assign(self.db, NOW)
        rows = self.db.execute("SELECT control, variant, arm FROM winback").fetchall()
        self.assertEqual(n, len(rows))
        treated = [r for r in rows if not r[0]]
        self.assertEqual(len(treated), 100)
        self.assertTrue(all(r[1] is not None for r in treated))
        self.assertTrue(all(r[1] is None for r in rows if r[0]))
        self.assertTrue(all(r[2] in ("10", "14", "21") for r in rows))

    def test_people_never_messaged_can_be_picked_again_once_sending_is_on(self):
        self.buy(1, ago(25))
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at) VALUES('2026-12-14',1,'second',0,?)", (ago(2),))
        self.assertEqual(winback.pick(self.db, NOW), [])                        # пока выключена — это замер, ждём
        self.assertEqual([p[0] for p in winback.pick(self.db, NOW, sending_on=True)], [1])   # включили — ему ещё не писали

    def test_without_sending_only_measurement_no_variants(self):
        for u in range(1, 21):
            self.buy(u, ago(25))
        winback.assign(self.db, NOW)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM winback WHERE variant IS NOT NULL").fetchone()[0], 0)

    def test_warm_groups_go_first_when_the_cap_is_tight(self):
        dormant = next(v["id"] for v in campaign.variants(self.db, ("pending",)) if v["grp"] == "dormant")
        campaign.decide(self.db, dormant, "approve", NOW)
        for u in range(1, 101):
            self.buy(u, ago(200))                                     # «давно ушли»
        for u in range(101, 131):
            self.buy(u, ago(25))                                      # «вторая покупка»
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_cap','30')")
        winback.assign(self.db, NOW)
        got = dict(self.db.execute("SELECT reason, COUNT(*) FROM winback WHERE control=0 GROUP BY reason").fetchall())
        self.assertGreaterEqual(got.get("second", 0), 24)                # почти весь лимит — тёплым
        self.assertLessEqual(got.get("dormant", 0), 6)

    def test_stars_amount_goes_into_params(self):
        self.buy(1, ago(25), qty=1500)
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        winback.assign(self.db, NOW)
        params = json.loads(self.db.execute("SELECT params FROM winback WHERE user_id=1").fetchone()[0])
        self.assertEqual(params, {"звёзды": "1\u00a0500\u00a0звёзд", "товар": "stars"})   # со словом; брал звёзды


def plain(payload):
    """Текст Rich Message без оформления — чтобы сверять слова."""
    def flat(rt):
        if isinstance(rt, str):
            return rt
        if isinstance(rt, list):
            return "".join(flat(x) for x in rt)
        return rt.get("alternative_text") or flat(rt.get("text", ""))
    return "\n".join(flat(b["text"]) for b in payload["rich_message"]["blocks"] if b["type"] in ("heading", "paragraph"))


def button_of(payload):
    return payload["rich_message"]["blocks"][-1]["buttons"][0]


class FakeBot:
    def __init__(self, fail=None, names=None):
        self.sent, self.fail, self.names, self.methods = [], fail or {}, names or {}, []

    def call(self, method, payload=None):
        chat = payload["chat_id"]
        if method == "getChat":
            if chat not in self.names:
                raise sender.TelegramError(400, "Bad Request: chat not found")
            return {"id": chat, "type": "private", "first_name": self.names[chat]}
        if chat in self.fail:
            raise self.fail[chat]
        self.methods.append(method)
        self.sent.append(payload)
        return {"message_id": len(self.sent), "rich_message": payload.get("rich_message")}   # как Telegram: само сообщение


class SenderTest(Base):
    def make(self, bot):
        s = sender.Sender(self.store.db_path, bot, lambda: "2026-12-16 18:00:00")
        s.stop_event.wait = lambda seconds: None
        return s

    def queue(self, users, variant=None):
        variant = variant or next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "rhythm")
        for u in users:
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,params) VALUES(?,?,?,?,?,?,?)",
                            ("2026-12-16", u, "rhythm", 0, "2026-12-16 17:05:00", variant, json.dumps({"звёзды": "500"})))
        self.db.commit()
        return variant

    def test_sends_only_when_on_and_in_hours(self):
        self.queue([1, 2])
        bot = FakeBot()
        s = self.make(bot)
        self.assertEqual(s.tick(), 0)                                    # выключена
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()
        self.assertEqual(s.tick("2026-12-16 23:00:00"), 0)                # ночью не пишем
        self.assertEqual(s.tick(), 2)
        self.assertEqual(s.tick(), 0)                                    # второй раз не шлём
        msg = bot.sent[0]
        self.assertEqual(bot.methods[0], "sendRichMessage")              # Rich Message, а не обычное
        self.assertNotIn("reply_markup", msg)                            # кнопка — внутри сообщения
        self.assertEqual(plain(msg), "⭐ Привет!\nВ прошлый раз вы брали 500. Повторим?")             # звезда — в заголовке
        blocks = msg["rich_message"]["blocks"]
        self.assertEqual(blocks[0]["type"], "heading")                  # «Привет!» — заголовком, ниже текст
        self.assertIn({"type": "bold", "text": ["500"]}, blocks[1]["text"])          # жирным, без звезды в тексте
        self.assertEqual(blocks[0]["text"][0], campaign._emoji(*campaign.BUY_STAR))   # и перед заголовком
        btn = button_of(msg)
        self.assertEqual((btn["callback_data"], btn["style"]), ("MENU_BUY_SELF", "success"))   # кнопка меню бота

    def test_blocked_bot_is_marked_and_bad_token_pauses(self):
        self.queue([1, 2, 3])
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()
        bot = FakeBot({2: sender.TelegramError(403, "Forbidden: bot was blocked by the user")})
        s = self.make(bot)
        s.tick()
        rows = dict(self.db.execute("SELECT user_id, ok FROM winback").fetchall())
        self.assertEqual(rows, {1: 1, 2: 0, 3: 1})
        self.queue([4])
        s2 = self.make(FakeBot({4: sender.TelegramError(401, "Unauthorized")}))
        self.assertEqual(s2.tick(), 0)
        self.assertEqual(s2.status["state"], "error")
        self.assertEqual(s2.tick(), 0)                                    # пауза на час — не стучимся

    def test_people_with_a_known_name_go_first_and_others_wait_for_it(self):
        vid = self.variant("rhythm", "Привет, {имя}! Звёзды?", "Купить")
        self.queue([1, 2], variant=vid)
        self.db.execute("INSERT INTO people(user_id, username, name, search, fetched) VALUES(1, 'anya', 'Аня', 'аня', 0)")
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()
        bot = FakeBot()
        s = sender.Sender(self.store.db_path, bot, lambda: "2026-12-16 17:10:00")    # 5 минут после выбора
        self.assertEqual(s.tick(), 1)
        self.assertEqual(plain(bot.sent[0]), "⭐ Привет, Аня! Звёзды?")             # звезда перед заголовком
        s.now = lambda: "2026-12-16 17:20:00"                                         # имя так и не пришло
        self.assertEqual(s.tick(), 1)
        self.assertEqual(plain(bot.sent[1]), "⭐ Привет! Звёзды?")

    def test_daily_cap_holds_even_if_switched_on_after_the_pick(self):
        self.queue(range(1, 31))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on'),('wb_cap','25')")
        self.db.commit()
        bot = FakeBot()
        s = self.make(bot)
        while s.tick():
            pass
        self.assertEqual(len(bot.sent), 25)
        self.assertEqual(s.status["state"], "cap")

    def test_other_rejections_do_not_mark_people_as_blocked(self):
        self.queue([1, 2, 3])
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()
        bot = FakeBot({1: sender.TelegramError(400, "Bad Request: message is too long")})
        s = self.make(bot)
        self.assertEqual(s.tick(), 0)
        self.assertEqual(s.status["state"], "error")
        rows = self.db.execute("SELECT ok, error FROM winback WHERE user_id=1").fetchone()
        self.assertEqual(rows[0], None)                                    # не «заблокировал»
        self.assertEqual(s.tick(), 0)                                      # пауза — не шлём дальше вслепую
        gone = FakeBot({2: sender.TelegramError(400, "Bad Request: chat not found")})
        s2 = self.make(gone)
        s2._paused_until = {}
        s2.tick()
        self.assertEqual(self.db.execute("SELECT ok FROM winback WHERE user_id=2").fetchone()[0], 0)

    def test_each_message_is_saved_before_the_next_one(self):
        self.queue([1, 2, 3])
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()

        class Crash(FakeBot):
            def call(self, method, payload=None):
                if payload and payload.get("chat_id") == 3:
                    raise RuntimeError("сервер остановили посреди пачки")
                return super().call(method, payload)
        with self.assertRaises(RuntimeError):
            self.make(Crash()).tick()
        fresh = Store(self.store.db_path).db                            # как после перезапуска
        self.assertEqual(fresh.execute("SELECT COUNT(*) FROM winback WHERE sent IS NOT NULL").fetchone()[0], 2)
        fresh.close()

    def test_switched_off_variant_is_replaced_by_an_active_one(self):
        old = self.variant("rhythm", "Старый", "Купить")
        self.queue([1], variant=old)
        self.db.execute("UPDATE wb_variants SET status='off' WHERE id=?", (old,))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.db.commit()
        bot = FakeBot()
        self.assertEqual(self.make(bot).tick(), 1)
        self.assertNotEqual(plain(bot.sent[0]), "Старый")

    def test_example_to_yourself_uses_your_real_name(self):
        vid = self.variant("premium", "{имя}, Premium 👑 до {дата}", "Продлить")
        self.db.commit()                                                 # у отправки своё соединение с базой
        bot = FakeBot(names={777: "Дима 🚀 Мартынов"})
        problem, note = self.make(bot).test(777, vid)
        self.assertIsNone(problem)
        self.assertEqual(plain(bot.sent[0]), "⭐ Дима, Premium 👑 до 20 декабря")   # имя — из профиля Telegram
        self.assertEqual(button_of(bot.sent[0])["callback_data"], "MENU_BUY_PREMIUM")
        self.assertIn(campaign.PREMIUM_BY_MONTHS[12], campaign.emoji_ids(bot.sent[0]))   # проба — Premium на 12 месяцев
        self.assertIn("Telegram их оставил", note)                       # FakeBot возвращает то, что получил
        self.db.execute("INSERT INTO people(user_id, username, name, search, fetched) VALUES(555, '', 'Оля', 'оля', 0)")
        self.db.commit()
        bot = FakeBot()                                                  # профиль не прочитать — имя из базы
        self.assertIsNone(self.make(bot).test(555, vid)[0])
        self.assertEqual(plain(bot.sent[0]), "⭐ Оля, Premium 👑 до 20 декабря")
        bot = FakeBot()                                                  # имени нигде нет — без обращения
        self.assertIsNone(self.make(bot).test(888, vid)[0])
        self.assertEqual(plain(bot.sent[0]), "⭐ Premium 👑 до 20 декабря")
        problem, _ = self.make(FakeBot({777: sender.TelegramError(403, "x")}, {777: "Дима"})).test(777, vid)
        self.assertIn("Старт", problem)

    def test_example_fills_every_placeholder_the_texts_use(self):
        """Проба текста «Бросил оплату» падала: в примере не было {что}. Теперь у примера есть всё из KNOWN."""
        for name in campaign.KNOWN:
            if name != "имя":
                self.assertTrue(sender.example_for({"grp": "cart", "product": "premium"}).get(name), name)
        cart = self.variant("cart", "{имя}, вы выбирали **{что}**, но не оплатили.", "Купить звёзды")
        premium = self.variant("cart", "Вы выбирали {что}.", "Оформить Premium")
        self.db.execute("UPDATE wb_variants SET product='premium' WHERE id=?", (premium,))
        ref = self.variant("ref_active", "На балансе {баланс}.", "Мои рефералы")
        self.db.commit()
        bot = FakeBot(names={777: "Дима"})
        for vid in (cart, premium, ref):
            self.assertIsNone(self.make(bot).test(777, vid)[0])
        self.assertIn("Дима, вы выбирали 500 звёзд", plain(bot.sent[0]))
        self.assertIn("Premium на 3 месяца", plain(bot.sent[1]))
        self.assertIn("12,50 USDT", plain(bot.sent[2]))
        odd = self.db.execute("INSERT INTO wb_variants(grp,text,button,status,source,created) "   # мимо проверки propose
                              "VALUES('rhythm','Осталось {чего-то}.','Купить','active','manual',?)", (ago(50),)).lastrowid
        self.db.commit()
        problem, _ = self.make(FakeBot()).test(777, odd)
        self.assertIn("{чего-то}", problem)                             # понятная причина, а не сбой страницы

    def test_example_says_when_telegram_dropped_animated_emoji(self):
        self.assertIsNone(sender.emoji_note(0, {}))
        self.assertIn("оставил 0 из 2", sender.emoji_note(2, {"rich_message": {"blocks": [{"text": "⭐ 👑"}]}}))
        self.assertIn("их оставил", sender.emoji_note(1, {"rich_message": {"blocks": [
            {"text": [{"type": "custom_emoji", "custom_emoji_id": "1", "alternative_text": "⭐"}]}]}}))


class ReviewTest(Base):
    def test_export_has_figures_but_no_people(self):
        self.picked(123456789, ago(20), variant=1, bought=True)
        self.db.commit()
        out = review.export(self.db)
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("123456789", text)
        self.assertEqual({g["group"] for g in out["groups"]}, set(winback.KEYS))
        self.assertIn("variants", out["groups"][0])

    def test_proposals_wait_for_approval_and_respect_limits(self):
        out = review.propose(self.db, {"notes": "Неделя: лучше всего работает короткий текст.", "variants": [
            {"group": "rhythm", "text": "Звёзды кончились? {звёзды} ⭐ в одно касание", "button": "Повторить", "why": "короче"},
            {"group": "rhythm", "text": "Второй", "button": "Открыть", "why": "проще"},
            {"group": "rhythm", "text": "Третий", "button": "Открыть", "why": "лишний"},
            {"group": "second", "text": "До {дата}", "button": "Купить", "why": "ошибка"},
        ]})
        self.assertEqual(len(out["added"]), 2)
        self.assertEqual(len(out["skipped"]), 2)
        statuses = {r[0] for r in self.db.execute("SELECT status FROM wb_variants WHERE source='claude'")}
        self.assertEqual(statuses, {"pending"})
        self.assertEqual(campaign.journal(self.db)[0]["kind"], "review")

    def test_command_line(self):
        sys_stdin, sys_stdout = sys.stdin, sys.stdout
        try:
            sys.stdin, sys.stdout = io.StringIO(json.dumps({"notes": "ок", "variants": []})), io.StringIO()
            self.db.commit()
            review.main(["propose", "--db", self.store.db_path])
            self.assertEqual(json.loads(sys.stdout.getvalue()), {"added": [], "skipped": []})
        finally:
            sys.stdin, sys.stdout = sys_stdin, sys_stdout


if __name__ == "__main__":
    unittest.main()


class ProgressTest(Base):
    def test_extra_returns_per_100_messages_by_week_and_change_since_start(self):
        uid = 1
        # две недели назад: с сообщением 6%, без — 4% (+2 на 100); неделю назад: 9% против 4% (+5 на 100)
        for start, sent_rate in ((ago(27), 0.06), (ago(13), 0.09)):
            t0 = datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
            day = (t0 - timedelta(days=t0.weekday())).strftime("%Y-%m-%d") + " 17:00:00"
            for i in range(200):
                self.picked(uid, day, variant=1, bought=i < sent_rate * 200)
                uid += 1
            for i in range(50):
                self.picked(uid, day, control=1, bought=i < 2)
                uid += 1
        got = campaign.progress(self.db, NOW)
        self.assertEqual([w["per100"] for w in got["weeks"]], [2.0, 5.0])
        self.assertEqual((got["start"], got["now"], got["delta"]), (2.0, 5.0, 3.0))
        self.assertEqual(got["change"], 150)

    def test_no_sending_yet_means_no_progress(self):
        self.assertEqual(campaign.progress(self.db, NOW)["weeks"], [])


class ReturnsTest(Base):
    """Кто купил после нашего сообщения — пометка в ленте и карточке; общий уровень работы рассылок."""

    def test_only_a_purchase_the_letter_most_likely_brought_is_marked(self):
        """Срок метки — где большинство покупок случается из-за письма (замер против контроля): час, у брошенной оплаты — сутки."""
        hours = lambda n: ago(3 - n / 24)   # noqa: E731 — через n часов после письма
        self.picked(1, ago(3), variant=1)                                   # «Пора пополнить»
        self.picked(2, ago(3), control=1)                                   # контроль — не писали
        self.picked(3, ago(3), variant=1, reason="cart")                    # бросил оплату
        self.picked(4, ago(3), variant=1, reason="ref_friend")              # письмо про друга — не про покупку
        rows = [{"user_id": u, "ts": ts} for u, ts in (
            ("1", hours(0.5)), ("1", hours(3)), ("2", hours(0.5)), ("3", hours(20)), ("3", hours(30)), ("4", hours(0.5)),
            ("1", ago(4)), ("x", hours(0.5)))]
        marked = winback.mark_returns(self.db, rows)
        self.assertEqual([(r.get("wb") or {}).get("title") for r in marked],
                         ["Пора пополнить", None, None, "Бросил оплату", None, None, None, None])
        self.db.execute("UPDATE winback SET ok=0 WHERE user_id=1")          # не дошло — заблокировал бота
        self.assertNotIn("wb", winback.mark_returns(self.db, rows[:1])[0])

    def test_person_card_lists_messages_and_what_was_bought_after(self):
        self.picked(1, ago(10), variant=1, bought=True)
        self.picked(1, ago(30), variant=1, reason="second")
        self.db.execute("DELETE FROM winback WHERE user_id=2")
        self.picked(2, ago(1), variant=1)
        got = winback.person_messages(self.db, "1", NOW)
        self.assertEqual([(m["title"], m["bought"], m["delivered"]) for m in got],
                         [("Пора пополнить", 1, True), ("Вторая покупка", 0, True)])
        self.assertEqual((got[0]["rub"], got[0]["project"], got[0]["over"]), (175, None, True))
        self.assertFalse(winback.person_messages(self.db, "2", NOW)[0]["over"])     # неделя ещё идёт — итога нет

    def test_overall_level_and_people_returned_over_control(self):
        self.assertIsNone(campaign.overall(self.db, NOW)["level"])
        uid = 1
        for i in range(200):                                                # с сообщением купили 10%
            self.picked(uid, ago(20), variant=1, bought=i < 20)
            uid += 1
        for i in range(50):                                                 # без сообщения — 4%
            self.picked(uid, ago(20), control=1, bought=i < 2)
            uid += 1
        self.picked(uid, ago(2), variant=1)                                 # неделя ещё не прошла
        got = campaign.overall(self.db, NOW)
        self.assertEqual((got["sent"], got["closed"], got["waiting"]), (201, 200, 1))
        self.assertEqual((got["rate"], got["control_rate"], got["per100"]), (10.0, 4.0, 6.0))
        self.assertEqual(got["returned"], 12)                               # 6 на 100 из 200 сообщений
        self.assertEqual(got["level"], "great")
        self.assertEqual(got["extra_rub"], round(20 * 175 - 2 * 175 / 50 * 200))


class ProductTest(Base):
    """Текст и кнопка — по тому, что человек брал последним: звёзды, подарки или Gram."""

    def test_first_texts_are_for_stars_and_gift_and_gram_texts_wait_for_approval(self):
        rows = self.db.execute("SELECT grp, product, status FROM wb_variants WHERE grp IN ('rhythm','second') "
                               "ORDER BY grp, product, status").fetchall()
        self.assertIn(("rhythm", "gift", "pending"), rows)
        self.assertIn(("second", "topup", "pending"), rows)
        self.assertEqual({p for g, p, s in rows if s == "active"}, {"stars"})
        campaign.seed(self.db, winback.GROUPS, NOW)                         # повтор не плодит копий
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM wb_variants WHERE product='gift' "
                                         "AND grp IN ('rhythm','second')").fetchone()[0], 2)

    def test_last_purchase_decides_which_texts_fit(self):
        self.buy(1, ago(25), product="gift", qty=1)                         # одна покупка — подарок: «вторая покупка»
        self.buy(2, ago(25), product="stars", qty=500)
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        winback.assign(self.db, NOW)                                        # текст для подарков ещё не одобрен —
        self.assertEqual([u for (u,) in self.db.execute("SELECT user_id FROM winback WHERE control=0")], [2])   # дарителю не пишем
        gift = next(v["id"] for v in campaign.variants(self.db, ("pending",)) if v["grp"] == "second" and v["product"] == "gift")
        self.db.execute("UPDATE wb_variants SET status='active' WHERE id=?", (gift,))
        self.db.execute("DELETE FROM winback")
        self.db.execute("DELETE FROM meta WHERE key='winback_day'")
        winback.assign(self.db, NOW)
        got = dict(self.db.execute("SELECT user_id, variant FROM winback WHERE control=0").fetchall())
        self.assertEqual(got.get(1), gift)                                  # дарителю — текст про подарки
        self.assertNotEqual(got.get(2), gift)                               # покупателю звёзд — про звёзды
        params = json.loads(self.db.execute("SELECT params FROM winback WHERE user_id=1").fetchone()[0])
        self.assertEqual(params["товар"], "gift")

    def test_gift_and_gram_messages_open_their_sections(self):
        gift = campaign.rich_message("Привет!\nПодарим ещё один?", "rhythm", "Выбрать подарок", product="gift")
        self.assertEqual(gift["blocks"][0]["text"][0]["custom_emoji_id"], "6032937473162614352")   # 🎁 перед заголовком
        self.assertEqual(gift["blocks"][-1]["buttons"][0], {"text": "Выбрать подарок", "style": "success",
                                                            "callback_data": "GIFTS"})
        gram = campaign.button("second", "Пополнить Gram", product="topup")   # раздел Gram в боте звёзд выключен —
        self.assertEqual((gram.get("url"), gram["text"][0]["custom_emoji_id"]),  # кнопка открывает Gram-бот
                         ("https://t.me/Gram_buddy_bot", "5771755323572359189"))
        self.assertNotIn("callback_data", gram)

    def test_heading_shows_the_gift_he_gave_or_gram(self):
        bear = campaign.rich_message("Привет!\nПодарим ещё один?", "rhythm", "Выбрать подарок", product="gift", gift=1)
        self.assertEqual(bear["blocks"][0]["text"][0], campaign._emoji("5379850840691476775", "🧸"))   # медведь из каталога
        self.assertEqual(bear["blocks"][-1]["buttons"][0]["text"], "Выбрать подарок")              # один значок на сообщение
        rose = campaign.rich_message("Привет!\nПодарим ещё один?", "rhythm", "Выбрать подарок", product="gift", gift=12)
        self.assertEqual(rose["blocks"][0]["text"][:2], ["🌹", " "])                                # подарок Telegram — эмодзи
        self.assertEqual(rose["blocks"][-1]["buttons"][0]["text"], "Выбрать подарок")
        gone = campaign.rich_message("Привет!\nПодарим?", "rhythm", "Выбрать подарок", product="gift", gift=23)
        self.assertEqual(gone["blocks"][0]["text"][0]["custom_emoji_id"], "6032937473162614352")   # нет в каталоге — 🎁 бота
        gram = campaign.rich_message("Привет!\nПовторим?", "rhythm", "Пополнить Gram", product="topup")
        self.assertEqual(gram["blocks"][0]["text"][0]["custom_emoji_id"], "5305367315980781885")   # значок Gram владельца
        self.buy(5, ago(25), product="gift", qty=1)
        params = next(p[4] for p in winback.pick(self.db, NOW) if p[0] == 5)
        self.assertEqual((params["товар"], params["подарок"]), ("gift", 1))

    def test_gift_and_gram_texts_remind_of_everything_and_old_ones_are_upgraded(self):
        for (grp, product), (text, label) in campaign.PRODUCT_TEXTS.items():
            if grp not in campaign.PRODUCT_GROUPS or product not in ("gift", "topup"):   # остальное — отдельные тесты
                continue
            self.assertIn("App Store и Steam", text)                       # не только подарки или Gram
            self.assertNotIn("Спасибо", text)
        self.assertEqual(campaign.button("second", "Открыть Buddy", product="gift")["callback_data"], "BACK")
        old = campaign.PRODUCT_EARLIER[("second", "topup")][0]
        self.db.execute("UPDATE wb_variants SET text=?, button='Пополнить Gram' WHERE grp='second' AND product='topup'", (old,))
        campaign.seed(self.db, winback.GROUPS, NOW)
        text, label = self.db.execute("SELECT text, button FROM wb_variants WHERE grp='second' AND product='topup'").fetchone()
        self.assertEqual((text, label), campaign.PRODUCT_TEXTS[("second", "topup")])

    def test_second_stars_alternative_tells_about_all_products(self):
        text, label = campaign.GENERIC["second"]
        self.assertIn("Gram, Premium, подарки, Steam и гифт-карты", text)
        self.assertEqual(label, "Открыть Buddy")
        self.assertEqual(self.db.execute("SELECT button FROM wb_variants WHERE grp='second' AND text=?", (text,)).fetchone()[0],
                         "Открыть Buddy")

    def test_texts_for_different_products_are_not_compared(self):
        stars = next(v["id"] for v in campaign.variants(self.db) if v["grp"] == "rhythm")
        gift = next(v["id"] for v in campaign.variants(self.db, ("pending",)) if v["grp"] == "rhythm" and v["product"] == "gift")
        self.db.execute("UPDATE wb_variants SET status='active' WHERE id=?", (gift,))
        uid = 1
        for vid, rate in ((stars, 0.15), (gift, 0.02)):                     # дарители покупают реже
            for i in range(400):
                self.picked(uid, ago(20), variant=vid, bought=i < rate * 400)
                uid += 1
        campaign.learn(self.db, NOW, winback.GROUPS)
        self.assertEqual(self.db.execute("SELECT status FROM wb_variants WHERE id=?", (gift,)).fetchone()[0], "active")

    def test_product_is_checked_on_proposal(self):
        vid = campaign.propose(self.db, "second", "Привет, {имя}!\nЕщё подарок?", "Подарки", "тест", "manual", NOW, "gift")
        self.assertEqual(self.db.execute("SELECT product FROM wb_variants WHERE id=?", (vid,)).fetchone()[0], "gift")
        with self.assertRaises(ValueError):
            campaign.propose(self.db, "second", "Текст", "Кнопка", "тест", "manual", NOW, "steam")
        with self.assertRaises(ValueError):
            campaign.propose(self.db, "lapsing", "Текст", "Кнопка", "тест", "manual", NOW, "gift")
