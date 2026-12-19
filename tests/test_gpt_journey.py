"""Путь людей GPT-бота, заказы, генерации, письма бота и сводки со входа GPT (gptjourney) и что из этого берёт рассылка.

Запуск: python3 -m unittest discover -s tests
"""
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, gptjourney, gptwinback, sender, winback  # noqa: E402
from dashboard.client import ApiError  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-16 17:30:00"
TODAY = dt.date(2026, 12, 16)
SHIFT = 3 * 3600

PERSON = {"inviter_id": "77", "telegram_id": "11", "source": "redirect", "registered_at": "2026-11-16T20:50:23.891Z",
          "new_user": True, "last_seen_at": "2026-12-15T05:37:42.739Z", "blocked_at": None, "current_plan": "plus",
          "plan_until": "2027-01-17T13:03:07.064Z", "actions": 261, "active_days": 6,
          "first_action": "2026-11-16T20:50:23.898Z", "last_action": "2026-12-15T05:38:48.541Z", "messages": 38,
          "first_message": "2026-11-20T14:22:06.661Z", "first_start": "2026-11-16T20:50:23.898Z",
          "menu_click": "2026-11-29T05:39:56.841Z", "gift_click": None, "checkout_click": "2026-11-20T14:22:57.899Z",
          "first_wall": "2026-11-20T14:22:34.389Z", "refusals": 8, "requests": 50, "completed": 48, "failed": 2,
          "cancelled": 0, "first_request": "2026-11-16T20:54:33.758Z", "last_request": "2026-12-15T05:38:49.390Z",
          "first_success": "2026-11-16T20:54:33.758Z", "last_success": "2026-12-15T05:38:49.390Z", "chats": 15,
          "images": 34, "videos": 1, "voices": 0, "music": 0, "charged_tokens": 624, "known_usd": 1.23,
          "recorded_orders": 12, "pending": 2, "purchases": 1, "first_paid": "2026-12-14T13:03:07.086Z",
          "last_paid": "2026-12-14T13:03:07.086Z", "paid_rub": 690, "paid_xtr": 0, "username": "nick", "first_name": "Аня"}
ORDER = {"telegram_id": "11", "source": "(direct)", "opened": "2026-12-16T06:17:12.825Z", "paid": None, "refunded": None,
         "method": "crypto", "product": "x15", "status": "PENDING", "confirmed": False, "quoted_rub": 29,
         "paid_amount": None, "currency": None, "credits": 15, "recurring": False, "first_recurring": False,
         "payment_seconds": None}
GEN = {"telegram_id": "11", "started": "2026-12-15T10:00:00.120Z", "task": "image", "model": "flux-2-pro",
       "status": "failed", "failure": "service", "funding": "tokens", "billing": "refunded", "cost_tokens": 20,
       "charged_tokens": 0, "known_usd": None, "uploads": 1, "fallback": False, "telegram": True,
       "dispatched": "2026-12-15T10:00:01Z", "delivered": None, "attempts": 1, "queue_ms": 30, "delivery_ms": None}


class FakeApi:
    """Вход GPT: разделы из словаря, страницами по две строки; генерации — по дню, тяжёлый день — только по задачам."""

    def __init__(self, sections, heavy=()):
        self.sections, self.heavy, self.calls = sections, set(heavy), []

    def read(self, product, section, **params):
        self.calls.append((section, params))
        if section == "generations" and params.get("from") in self.heavy and not params.get("task"):
            raise ApiError(400, "вход проектов ответил 400")
        rows = self.sections.get(section)
        if callable(rows):
            rows = rows(params)
        if rows is None:
            raise ApiError(400, "вход проектов ответил 400")
        offset = params.get("offset") or 0
        nxt = offset + 2 if offset + 2 < len(rows) else None
        return {"total": len(rows), "rows": rows[offset:offset + 2], "next_offset": nxt}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db
        self.pause, gptjourney.PAUSE = gptjourney.PAUSE, 0

    def tearDown(self):
        gptjourney.PAUSE = self.pause
        self.db.close()
        self.dir.cleanup()


class CollectTest(Base):
    def test_person_journey_in_bot_clock_without_names(self):
        row = gptjourney.clean_journey(PERSON, SHIFT)
        got = dict(zip(("user_id",) + tuple(c for c, _, _ in gptjourney.JOURNEY), row))
        self.assertEqual((got["user_id"], got["source"], got["inviter"], got["new_user"]), (11, "redirect", 77, 1))
        self.assertEqual(got["first_wall"], "2026-11-20 17:22:34")              # UTC → часы бота
        self.assertEqual((got["requests"], got["failed"], got["images"], got["usd"]), (50, 2, 34, 1.23))
        self.assertNotIn("Аня", row)
        self.assertNotIn("nick", row)
        self.assertIsNone(gptjourney.clean_journey(dict(PERSON, telegram_id="x"), SHIFT))

    def test_fetch_reads_all_pages_and_saves_profile_for_card(self):
        api = FakeApi({"people": [PERSON, dict(PERSON, telegram_id="12"), dict(PERSON, telegram_id="11"),
                                  dict(PERSON, telegram_id="13", blocked_at="2026-12-10T10:00:00Z")]})
        rows, total = gptjourney.fetch_people(api, TODAY, SHIFT)
        self.assertEqual(([r[0] for r in rows], total), ([11, 12, 13], 4))      # повтор — один раз
        self.assertEqual(api.calls[0][1]["from"], "2026-11-02")                  # не раньше начала событий
        gptjourney.save_people(self.db, rows, NOW, total)
        gptjourney.save_orders(self.db, gptjourney.fetch_orders(api_orders(), TODAY, TODAY, SHIFT))
        self.db.commit()
        self.assertEqual(gptjourney.blocked(self.db), {13})
        card = gptjourney.profile(self.db, 11)
        self.assertEqual((card["source"], card["invited"], card["pending"]), ("redirect", True, 2))
        self.assertNotIn("inviter", card)
        got = [(o["status"], o["opened"]) for o in card["orders_list"]]           # повтор заказа — один раз
        self.assertEqual(got, [("SUCCESS", "2026-12-16 09:17:40"), ("PENDING", "2026-12-16 09:17:12")])
        self.assertIsNone(gptjourney.profile(self.db, 99))

    def test_generations_day_by_day_heavy_day_by_task(self):
        def gens(params):
            day, task = params["from"], params.get("task")
            if task:
                return [dict(GEN, task=task, started="%sT0%d:00:00Z" % (day, len(task)))] if task in ("chat", "image") else []
            return [dict(GEN, started=day + "T10:00:00Z"), dict(GEN, started=day + "T11:00:00Z")]
        api = FakeApi({"generations": gens}, heavy={"2026-12-15"})
        light = gptjourney.fetch_gens_day(api, dt.date(2026, 12, 14), SHIFT)
        heavy = gptjourney.fetch_gens_day(api, dt.date(2026, 12, 15), SHIFT)
        self.assertEqual(len(light), 2)
        self.assertEqual(sorted(r[2] for r in heavy), ["chat", "image"])         # разбили по задачам
        gptjourney.save_gens(self.db, light + heavy, dt.date(2026, 12, 15))      # старше — удаляем
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM gpt_gens").fetchone()[0], 2)
        g = gptjourney.profile(self.db, 11)["gens"][0]
        self.assertEqual((g["status"], g["failure"], g["model"]), ("failed", "service", "flux-2-pro"))

    def test_stats_keep_history_by_day_and_skip_missing_sections(self):
        letter = {"bucket": "2026-12-15", "letter": "d1-all", "free": False, "sent": 10, "recipients": 10, "pressed": 2,
                  "pressed_24h": 2, "mature_24h": 10, "succeeded_24h": 3, "purchased_24h": 1}
        shadow = [{"day": "2026-12-16", "mode": "shadow", "share": 0, "kind": "summary", "eligible": 46},
                  {"day": "2026-12-16", "kind": "preview", "segment": "photo.free.cold", "variant": "A", "hour": 12,
                   "people": 2, "example": "Портрет как в кино", "telegram_id": "5"},
                  {"day": "2026-12-16", "kind": "preview", "segment": "photo.free.cold", "variant": "A", "hour": 19,
                   "people": 1, "example": "Портрет как в кино"}]
        api = FakeApi({"reminders": [letter, dict(letter, bucket="2026-12-16", sent=5, letter="d4-photo", free=True)],
                       "retention": shadow, "funnel": [{"source": "redirect", "registered": 9}]})
        stats = gptjourney.fetch_stats(api, TODAY)
        self.assertEqual(sorted(stats), ["funnel", "reminders", "retention"])    # остальных вход не отдал — пропуск
        self.assertNotIn("telegram_id", stats["retention"][1])
        for section, rows in stats.items():
            gptjourney.save_stats(self.db, section, rows)
        gptjourney.save_stats(self.db, "reminders", [dict(letter, bucket="2026-12-16", sent=7, letter="d4-photo")])
        mail = gptjourney.bot_mail(self.db, TODAY)
        got = {x["letter"]: (x["sent"], x["pressed"], x["purchased"]) for x in mail["letters"]}
        self.assertEqual(got, {"d1-all": (10, 2, 1), "d4-photo": (7, 2, 1)})    # 15-е осталось, 16-е — заменили
        r = mail["retention"]
        self.assertEqual((r["mode"], r["eligible"]), ("shadow", 46))
        self.assertEqual(r["segments"], [{"segment": "photo.free.cold", "variant": "A", "people": 3,
                                          "example": "Портрет как в кино"}])


def api_orders():
    return FakeApi({"orders": [ORDER, dict(ORDER, status="SUCCESS", confirmed=True, paid="2026-12-16T06:18:00Z",
                                           opened="2026-12-16T06:17:40Z", method="SBP", paid_amount="29"), ORDER]})


class MailingTest(Base):
    def setUp(self):
        super().setUp()
        campaign.seed(self.db, winback.GROUPS, "2026-09-01 10:00:00")

    def pick(self, uid, control=0, reason="gpt_quiet"):
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,hour) VALUES(?,?,?,?,?,?,?)",
                        (NOW[:10], uid, reason, control, "2026-12-16 08:00:00", None if control else 1, "10"))

    def test_letters_read_only_for_todays_gpt_picks(self):
        self.pick(1)
        self.pick(2, control=1)
        self.pick(3, reason="rhythm")
        self.db.commit()
        self.assertEqual(gptjourney.unchecked(self.db, NOW[:10]), [1, 2])
        gptjourney.save_letters(self.db, 1, [("2026-12-12", "d4-photo", 1, 0)], NOW)
        self.assertEqual(gptjourney.unchecked(self.db, NOW[:10]), [2])
        self.assertEqual(gptjourney.bot_letter(self.db, 1, NOW[:10]), ("2026-12-12", "d4-photo"))
        self.assertIsNone(gptjourney.bot_letter(self.db, 1, "2026-12-19"))     # неделя прошла

    def test_sender_waits_for_letters_and_skips_when_bot_wrote(self):
        self.pick(1)
        self.pick(2)
        self.db.commit()
        s = sender.Sender(self.store.db_path, {"gpt": object()}, lambda: NOW)
        self.assertEqual(s._hold(1, "2026-12-16 08:00:00", NOW, "gpt_quiet"), "wait")
        self.assertIsNone(s._hold(1, "2026-12-16 08:00:00", NOW, "rhythm"))     # у других ботов — без проверки
        gptjourney.save_letters(self.db, 1, [("2026-12-15", "d1-all", 1, 0)], NOW)
        gptjourney.save_letters(self.db, 2, [("2026-12-01", "d10-alive", 1, 0)], NOW)
        self.db.commit()
        self.assertEqual(s._hold(1, "2026-12-16 08:00:00", NOW, "gpt_quiet"), "bot")
        self.assertIsNone(s._hold(2, "2026-12-16 08:00:00", NOW, "gpt_quiet"))  # бот писал давно — можно
        rows = [(1, "gpt_quiet", 1, None, "Аня", "2026-12-16 08:00:00")]
        self.assertEqual(s._send_rows("gpt", None, rows, NOW[:10], NOW, {}, [], {}), 0)
        row = s.db.execute("SELECT skipped, error, sent FROM winback WHERE user_id=1").fetchone()
        self.assertEqual(row, (1, "GPT-бот сам писал ему на этой неделе", None))
        s.db.close()

    def test_unchecked_people_do_not_hold_the_batch(self):
        for uid in (1, 2, 3):
            self.pick(uid)
        self.db.commit()
        s = sender.Sender(self.store.db_path, {"gpt": object()}, lambda: NOW)
        self.assertEqual(s._due(NOW[:10], NOW, ["gpt_quiet"], 1), [])          # никого не проверили — некого
        gptjourney.save_letters(self.db, 3, [], NOW)
        self.db.commit()
        self.assertEqual([r[0] for r in s._due(NOW[:10], NOW, ["gpt_quiet"], 1)], [3])   # 1 и 2 не мешают
        s.db.close()

    def test_one_failing_person_does_not_stop_letter_checks(self):
        from dashboard import live

        def letters(params):
            if params.get("user") == 1:
                raise ApiError(500, "вход проектов ответил 500")
            return []
        self.db.commit()
        lv = live.Live(self.store.db_path, FakeApi({"reminders": letters}))
        lv.stop_event = threading.Event()
        today = lv._bot_now().strftime("%Y-%m-%d")
        for uid in (1, 2):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,variant,hour) VALUES(?,?,?,0,?,1,'10')",
                            (today, uid, "gpt_quiet", today + " 08:00:00"))
        self.db.commit()
        self.assertEqual(lv.letters_tick(), 1)
        self.assertEqual(gptjourney.unchecked(self.db, today), [1])             # он подождёт, остальные — нет
        lv.db.close()

    def test_control_waits_for_letters_then_drops_if_bot_wrote(self):
        self.pick(1, control=1)
        self.pick(2, control=1)
        self.db.commit()
        s = sender.Sender(self.store.db_path, {"gpt": object()}, lambda: NOW)
        s._settle_control(NOW)
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM winback WHERE skipped IS NULL").fetchone()[0], 2)
        gptjourney.save_letters(self.db, 1, [("2026-12-14", "d1-all", 1, 0)], NOW)
        gptjourney.save_letters(self.db, 2, [], NOW)
        self.db.commit()
        s._settle_control(NOW)
        got = dict(s.db.execute("SELECT user_id, skipped FROM winback").fetchall())
        self.assertEqual(got, {1: 1, 2: 0})
        s.db.close()

    def test_blocked_by_gpt_entry_are_not_picked(self):
        cols = "user_id,name,registered,seen,hit,refusals,chat,image,video,music,voice,balance,payer,payments,updated"
        for uid in (1, 2):
            self.db.execute("INSERT INTO gpt_people(%s) VALUES(?,?,?,?,1,1,0,1,0,0,0,0,0,0,?)" % cols,
                            (uid, "Аня", "2026-10-01 10:00:00", "2026-11-30 10:00:00", NOW))
        self.db.execute("INSERT INTO gpt_journey(user_id, blocked, updated) VALUES(2, '2026-12-07 10:00:00', ?)", (NOW,))
        got = gptwinback.picks(self.db, dt.datetime(2026, 12, 16, 17, 30), {}, set(), last_any={})
        self.assertEqual([(p[0], p[1]) for p in got], [(1, "gpt_quiet")])

    def test_live_journey_tick_and_letters(self):
        from dashboard import live
        self.pick(11)
        self.db.commit()
        api = FakeApi({"people": [PERSON], "orders": [ORDER], "generations": [GEN], "reminders": lambda p: (
            [{"bucket": "2026-12-15", "letter": "d1-all", "sent": 1, "pressed": 0}] if p.get("user") else [])})
        lv = live.Live(self.store.db_path, api)
        lv.stop_event = threading.Event()
        self.assertEqual(lv.journey_tick(), 1)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM gpt_orders").fetchone()[0], 1)
        self.assertGreater(self.db.execute("SELECT COUNT(*) FROM gpt_gens").fetchone()[0], 0)
        until = json.loads(self.db.execute("SELECT value FROM meta WHERE key='gpt_gens'").fetchone()[0])["until"]
        self.assertEqual(until, dt.datetime.now(live.MOSCOW).date().isoformat())
        self.assertFalse(lv._people_due(gptjourney.EVERY, "gpt_journey"))
        self.assertEqual(lv.orders_tick(), 1)
        today = lv._bot_now().strftime("%Y-%m-%d")
        self.db.execute("UPDATE winback SET day=?", (today,))
        self.db.commit()
        self.assertEqual(lv.letters_tick(), 1)
        self.assertEqual(lv.letters_tick(), 0)                                   # сегодня уже проверили
        self.assertEqual(self.db.execute("SELECT letter FROM gpt_letters WHERE user_id=11").fetchone(), ("d1-all",))
        lv.db.close()


if __name__ == "__main__":
    unittest.main()
