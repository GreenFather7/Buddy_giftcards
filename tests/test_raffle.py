"""Письмо за час до розыгрыша NFT: кому не хватает билета, половине не пишем, никому дважды, отказы Telegram и API.

Запуск: python3 -m unittest discover -s tests
"""
import gzip
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, newyear, prizeicon, raffle, sender, web, winback  # noqa: E402
from dashboard.client import ApiError  # noqa: E402
from tests import test_web  # noqa: E402
from tests.test_oneoff import Base, FakeBot  # noqa: E402

DAY, NOW = "2026-12-28", "2026-12-28 19:00:05"
URL, ICON = "https://t.me/nft/LightSword-72187", "5449868651681317077"
COLS = ["id", "user_id", "tickets_purchase", "tickets_referral", "raffle_date", "tickets_games"]
ERR = sender.TelegramError


def rules(day=DAY, **changes):
    return {"raffle": dict({"gift": {"url": URL}, "draw_at": day + " 20:00:00", "min_tickets": 3, "stars_per_ticket": 50},
                           **changes)}


class FakeApi:
    """Вместо API бота: tickets — {человек: билетов за покупки}."""

    def __init__(self, tickets, day=DAY, settings=None):
        self.tickets, self.day, self.settings, self.fail = tickets, day, settings, None

    def get(self, path):
        if self.fail:
            raise self.fail
        return self.settings or rules(self.day)

    def rows(self, table, after=None, limit=None, patient=True):
        if self.fail:
            raise self.fail
        return COLS, [[i, uid, n, 0, self.day, 0] for i, (uid, n) in enumerate(self.tickets.items())], None


def letter_side(uid):
    return campaign.unit(uid, raffle.SALT) >= raffle.HOLD


class RaffleBase(Base):
    def setUp(self):
        super().setUp()
        self.db.executescript(winback.SCHEMA + newyear.SCHEMA)
        self.write = [u for u in range(1, 400) if letter_side(u)][:30]      # им письмо уходит
        self.hold = [u for u in range(1, 400) if not letter_side(u)][:30]   # а этим — нет, для сравнения

    def make(self, bot, api, now=NOW, find=lambda client, url: ICON):
        self.clock = [now]
        made = raffle.Raffle(self.store.db_path, bot, api, lambda: self.clock[0], find)
        made.stop_event.wait = lambda seconds: False
        self.addCleanup(made.db.close)
        return made

    def users(self, *ids):
        for uid in ids:
            self.user(uid)

    def run_all(self, letter, times=6):
        for _ in range(times):
            letter.tick()


class Who(RaffleBase):
    def test_writes_to_half_of_those_short_of_tickets(self):
        a, b, full, none = self.write[:4]
        c = self.hold[0]
        self.users(a, b, full, none, c)
        bot = FakeBot()
        self.run_all(self.make(bot, FakeApi({a: 1, b: 2, full: 3, none: 0, c: 2})))
        self.assertEqual(bot.ids(), sorted([a, b]))
        self.assertEqual(self.db.execute("SELECT control, sent FROM raffle_letters WHERE user_id=?", (c,)).fetchone(), (1, None))
        texts = {chat: json.dumps(p, ensure_ascii=False) for chat, p in bot.sent}
        self.assertIn("100 звёзд", texts[a])
        self.assertIn("50 звёзд", texts[b])
        self.assertTrue(all(URL in t and ICON in t and "MENU_BUY_SELF" in t for t in texts.values()))

    def test_ticket_kinds_add_up_and_old_draws_do_not_count(self):
        rows = [[1, 10, 1, 1, DAY, 0], [2, 11, 1, 1, DAY, 1], [3, 12, 1, 0, "2026-05-14", 0], [4, 13, 1, None, DAY, 0]]
        self.assertEqual(raffle.short(COLS, rows, DAY), {10: 2, 13: 1})

    def test_who_must_not_get_it(self):
        ok, english, admin, fresh, quiet, vpn, waits, blocked = self.write[:8]
        self.users(ok, fresh, quiet, vpn, waits, blocked)
        self.user(english, lang="en")
        self.user(admin, admin=1)
        self.buy(fresh, "2026-12-28 18:55:00")                                  # купил только что
        self.buy(ok, "2026-12-28 12:00:00")
        add = "INSERT INTO winback(day,user_id,reason,control,at,sent,ok,variant) VALUES(?,?,?,0,?,?,?,1)"
        self.db.execute(add, (DAY, quiet, "cart", "2026-12-28 10:00:00", "2026-12-28 17:00:00", 1))
        self.db.execute(add, ("2026-12-27", vpn, "vpn_soon", "2026-12-27 10:00:00", "2026-12-27 21:00:00", 1))
        self.db.execute(add, (DAY, waits, "vpn_soon", "2026-12-28 10:00:00", None, None))
        self.db.execute(add, ("2026-12-01", blocked, "rhythm", "2026-12-01 10:00:00", "2026-12-01 12:00:00", 0))
        self.db.commit()
        bot = FakeBot()
        self.run_all(self.make(bot, FakeApi({u: 2 for u in self.write[:8]})))
        self.assertEqual(bot.ids(), [ok])

    def test_once_a_week_and_the_control_stays_control(self):
        a, c = self.write[0], self.hold[0]
        self.users(a, c)
        bot, api = FakeBot(), FakeApi({a: 2, c: 2})
        letter = self.make(bot, api)
        self.run_all(letter)
        api.day, self.clock[0] = "2026-12-29", "2026-12-29 19:00:05"
        self.run_all(letter)
        self.assertEqual(bot.ids(), [a])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM raffle_letters").fetchone()[0], 2)


class When(RaffleBase):
    def test_only_in_its_window_and_only_this_week(self):
        a = self.write[0]
        self.users(a)
        for now in ("2026-12-28 18:59:50", "2026-12-28 19:20:00", "2026-12-27 19:00:05", "2027-01-04 19:00:05"):
            bot = FakeBot()
            self.run_all(self.make(bot, FakeApi({a: 2}, now[:10]), now))
            self.assertEqual(bot.sent, [], now)

    def test_pause_stops_it_and_start_continues(self):
        a = self.write[0]
        self.users(a)
        bot = FakeBot()
        letter = self.make(bot, FakeApi({a: 2}))
        raffle.decide(self.db, "pause", NOW)
        self.db.commit()
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "paused"))
        raffle.decide(self.db, "start", NOW)
        self.db.commit()
        self.run_all(letter)
        self.assertEqual(bot.ids(), [a])
        with self.assertRaises(ValueError):
            raffle.decide(self.db, "x", NOW)

    def test_no_prize_or_new_rules_mean_no_letter(self):
        a = self.write[0]
        self.users(a)
        for bad in ({"gift": None}, {"min_tickets": 5}, {"stars_per_ticket": 100}, {"draw_at": "2026-12-29 20:00:00"}):
            self.db.executescript("DROP TABLE IF EXISTS raffle_days; DROP TABLE IF EXISTS raffle_letters;")
            bot = FakeBot()
            letter = self.make(bot, FakeApi({a: 2}, settings=rules(**bad)))
            self.run_all(letter)
            self.assertEqual((bot.sent, letter.status["state"]), ([], "error"), bad)
            self.assertFalse(self.db.execute("SELECT 1 FROM raffle_days").fetchone())     # ещё спрашиваем
            self.clock[0] = "2026-12-28 19:15:00"
            self.run_all(letter)
        notes = [n["text"] for n in campaign.journal(self.db)]
        self.assertEqual(len(notes), 4)                                          # по одной записи в день, не на каждом шаге

    def test_prize_chosen_a_bit_late_still_counts(self):
        a = self.write[0]
        self.users(a)
        bot, api = FakeBot(), FakeApi({a: 2}, settings=rules(gift=None))
        letter = self.make(bot, api)
        self.run_all(letter)
        api.settings = None
        self.run_all(letter)
        self.assertEqual(bot.ids(), [a])

    def test_api_down_is_asked_again(self):
        a = self.write[0]
        self.users(a)
        bot, api = FakeBot(), FakeApi({a: 2})
        api.fail = ApiError(502, "x")
        letter = self.make(bot, api)
        self.run_all(letter)
        self.assertEqual((bot.sent, letter.status["state"]), ([], "error"))
        api.fail = None
        self.run_all(letter)
        self.assertEqual((bot.ids(), letter.status["state"]), ([a], "done"))

    def test_icon_is_found_before_seven_and_a_changed_prize_is_noticed(self):
        a, asked = self.write[0], []
        self.users(a)
        bot, api = FakeBot(), FakeApi({a: 2})
        letter = self.make(bot, api, "2026-12-28 15:00:00", lambda client, url: asked.append(url) or ICON)
        self.run_all(letter)
        self.assertEqual(asked, [URL])
        other = "https://t.me/nft/PlushPepe-1"
        api.settings, self.clock[0] = rules(gift={"url": other}), NOW
        self.run_all(letter)
        self.assertEqual(asked, [URL, other])
        self.assertIn(other, json.dumps(bot.sent[0][1]))

    def test_without_icon_there_is_a_plain_gift(self):
        a = self.write[0]
        self.users(a)

        def broken(client, url):
            raise OSError("нет связи")
        bot = FakeBot()
        self.run_all(self.make(bot, FakeApi({a: 2}), find=broken))
        self.assertIn("🎁", json.dumps(bot.sent[0][1], ensure_ascii=False))


class Trouble(RaffleBase):
    def test_other_threads_writing_do_not_break_the_choice(self):
        a = self.write[0]
        self.users(a)
        bot = FakeBot()
        letter = self.make(bot, FakeApi({a: 2}))
        rows = letter.db

        class Busy:                                                              # чужая запись — сразу после выбора людей
            def __getattr__(me, name):
                return getattr(rows, name)

            def execute(me, sql, *args):
                got = rows.execute(sql, *args)
                if "FROM raffle_now t" in sql:
                    people = got.fetchall()
                    self.user(900)
                    return type("Rows", (), {"fetchall": lambda _: people})()
                return got
        letter.db = Busy()
        letter.tick()
        letter.tick()
        self.assertEqual(bot.ids(), [a])

    def test_pause_in_the_middle_of_a_batch(self):
        self.users(*self.write)
        bot, letter = FakeBot(), None
        letter = self.make(bot, FakeApi({u: 2 for u in self.write}))
        send = bot.call

        def call(method, payload=None):
            if len(bot.sent) == 2:
                raffle.decide(self.db, "pause", NOW)
                self.db.commit()
            return send(method, payload)
        bot.call = call
        self.run_all(letter)
        self.assertEqual(len(bot.sent), 3)
        out = raffle.report(self.db, NOW)["total"]["letter"]
        self.assertEqual((out["people"], out["sent"]), (len(self.write), 3))      # считаем всех распределённых

    def test_nobody_gets_it_twice_after_a_restart(self):
        self.users(*self.write)
        bot, api = FakeBot(), FakeApi({u: 2 for u in self.write})
        self.make(bot, api).tick()
        self.run_all(self.make(bot, api))
        self.assertEqual(bot.ids(), sorted(self.write))

    def test_flood_wait_returns_the_person_to_the_queue(self):
        a, b = self.write[:2]
        self.users(a, b)
        bot = FakeBot({a: ERR(429, "Too Many Requests", 3)})
        letter = self.make(bot, FakeApi({a: 2, b: 2}))
        self.run_all(letter)
        self.assertEqual(bot.sent, [])                                            # пауза: дальше никому
        bot.fail, letter._paused_until = {}, 0
        self.run_all(letter)
        self.assertEqual(bot.ids(), sorted([a, b]))

    def test_blocked_and_lost_answers(self):
        a, b, c = self.write[:3]
        self.users(a, b, c)
        bot = FakeBot({a: ERR(403, "Forbidden"), b: ERR(sender.TIMEOUT, "не ответил")})
        self.run_all(self.make(bot, FakeApi({a: 2, b: 2, c: 2})))
        got = dict(self.db.execute("SELECT user_id, ok FROM raffle_letters"))
        self.assertEqual((got, bot.ids()), ({a: 0, b: None, c: 1}, [c]))          # b мог получить — второй раз не шлём

    def test_rejected_letter_stops_the_sending(self):
        self.users(*self.write)
        bot = FakeBot({u: ERR(400, "Bad Request: can't parse") for u in self.write})
        letter = self.make(bot, FakeApi({u: 2 for u in self.write}))
        self.run_all(letter)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM raffle_letters WHERE sent IS NOT NULL").fetchone()[0],
                         raffle.ODD_MAX)
        self.assertEqual(letter.status["state"], "error")

    def test_letter_without_a_name(self):
        text = json.dumps(raffle.message(None, 1, URL), ensure_ascii=False)
        self.assertIn(" Привет!", text)
        self.assertNotIn("{", raffle.TEXTS[1] + raffle.TEXTS[2])


class Neighbours(RaffleBase):
    def test_vpn_letter_waits_a_day_after_this_one(self):
        a, b = self.write[:2]
        self.run_all(self.make(FakeBot(), FakeApi({})))
        self.db.execute("INSERT INTO raffle_letters(user_id,day,tickets,control,at,sent,ok) VALUES(?,?,2,0,?,?,1)", (a, DAY, NOW, NOW))
        for uid in (a, b):
            for day in ("2026-12-28", "2026-12-29", "2026-12-30"):
                self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant) VALUES(?,?,'vpn_soon',0,?,1)",
                                (day, uid, day + " 10:00:00"))
        self.db.commit()
        found = self.db.execute("SELECT w.day, w.user_id FROM winback w WHERE " + sender.ONEOFF_SQL, ("2026-12-01",) * 2).fetchall()
        self.assertEqual(sorted(found), [("2026-12-28", a), ("2026-12-29", a)])

    def test_no_raffle_letter_within_a_day_after_the_new_year_one(self):
        a, b = self.write[:2]
        self.users(a, b)
        self.db.execute("INSERT INTO newyear(user_id,wave,sent,ok) VALUES(?,1,?,1)", (a, NOW))
        self.db.commit()
        bot = FakeBot()
        self.run_all(self.make(bot, FakeApi({a: 2, b: 2})))
        self.assertEqual(bot.ids(), [b])


class Result(RaffleBase):
    def test_counts_stars_bought_before_the_draw(self):
        a, b, c = self.write[0], self.write[1], self.hold[0]
        self.users(a, b, c)
        self.run_all(self.make(FakeBot(), FakeApi({a: 2, b: 2, c: 2})))
        self.buy(a, "2026-12-28 19:10:00", rub=90)
        self.buy(a, "2026-12-28 19:20:00", rub=90)
        self.buy(b, "2026-12-28 20:30:00")                                       # после розыгрыша
        self.buy(b, "2026-12-28 19:10:00", product="premium")
        self.buy(c, "2026-12-28 18:00:00")                                       # до письма
        out = raffle.report(self.db, "2026-12-28 21:00:00")
        letter, control = out["total"]["letter"], out["total"]["control"]
        self.assertEqual((letter["people"], letter["bought"], letter["rub"]), (2, 1, 180))
        self.assertEqual((control["people"], control["bought"]), (1, 0))
        self.assertEqual((out["state"], out["days"][0]["url"]), ("on", URL))
        self.assertEqual(raffle.report(self.db, "2027-01-04 10:00:00")["state"], "over")

    def test_no_table_yet_means_no_card(self):
        self.assertIsNone(raffle.report(self.db, NOW))


class Icon(unittest.TestCase):
    """Эмодзи приза: тот из набора, чей рисунок совпал с анимацией подарка."""

    def setUp(self):
        draw = lambda color: [{"nm": "a", "shapes": [{"c": color}]}, {"nm": "b", "shapes": [{"c": color + 1}]}]
        self.files = {"f1": gzip.compress(json.dumps({"layers": draw(1)}).encode()), "f2": b"broken",
                      "f3": gzip.compress(json.dumps({"layers": draw(5)}).encode())}
        self.gift = json.dumps({"assets": [{"id": "P", "layers": draw(1)}, {"id": "G", "layers": draw(5)}]}).encode()
        self.asked = []

    def call(self, method, payload):
        self.asked.append((method, payload))
        return {"stickers": [{"file_id": f, "custom_emoji_id": "id-" + f, "is_animated": True} for f in self.files]}

    def file(self, file_id):
        return self.files[file_id]

    def test_finds_the_same_drawing(self):
        urls = []
        self.assertEqual(prizeicon.find(self, URL, lambda url: urls.append(url) or self.gift), "id-f3")
        self.assertEqual(urls, ["https://nft.fragment.com/gift/lightsword-72187.lottie.json"])
        self.assertEqual(self.asked, [("getStickerSet", {"name": "LightSwordSkins"})])

    def test_unknown_drawing_or_strange_link_is_none(self):
        self.files.pop("f3")
        self.assertIsNone(prizeicon.find(self, URL, lambda url: self.gift))
        self.assertIsNone(prizeicon.find(self, URL, lambda url: b"{}"))
        self.assertIsNone(prizeicon.find(self, "https://evil.example/nft/A-1", lambda url: self.gift))


class Page(test_web.WebTest):
    """Пауза — только у вошедшего владельца."""

    def test_only_the_owner_pauses_it(self):
        letter = raffle.Raffle(self.store.db_path, FakeBot(), FakeApi({}), lambda: NOW)
        self.addCleanup(letter.db.close)
        self.syncer.raffle = letter
        self.server.RequestHandlerClass = web.make_handler(test_web.Config(self.password), self.store, self.syncer)
        state = lambda: raffle._meta(self.store.db, "raffle_state")
        self.assertEqual((self.call("POST", "/api/winback/raffle", {"action": "pause"})[0], state()), (401, None))
        cookie = {"Cookie": self.login()[3]}
        self.assertEqual((self.call("POST", "/api/winback/raffle", {"action": "no"}, cookie)[0], state()), (400, None))
        self.assertEqual((self.call("POST", "/api/winback/raffle", {"action": "pause"}, cookie)[0], state()), (200, "paused"))


if __name__ == "__main__":
    unittest.main()
