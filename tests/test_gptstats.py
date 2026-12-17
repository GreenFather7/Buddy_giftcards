"""GPT: лимиты (кто упёрся) и модели со входа Green Live — проверка, чтение, хранение, страница."""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dashboard import gptstats, live  # noqa: E402
from dashboard.client import ApiError, AuthError  # noqa: E402

TODAY = dt.date(2026, 12, 17)


def person(tg, hit=True, **extra):
    row = {"telegram_id": str(tg), "username": "user%s" % tg, "first_name": "Аня", "hit_limit": hit, "refusals": 2,
           "by_task": {"chat": 0, "image": 2, "video": 1, "music": 0, "voice": 0},
           "first_hit_at": "2026-12-17T09:00:00.1Z", "last_hit_at": "2026-12-17T12:29:09.428Z",
           "paid_after_first_hit": False, "payer": False, "payments_count": 0, "plan": None,
           "free_text_left": 50, "free_photo_left": 0, "balance_tokens": 0}
    row.update(extra)
    return row


def limits_page(day_from, day_to, hit=3, rows=None):
    return {"from": day_from, "to": day_to, "week_start": "2026-12-14", "weekly_free": {"text": 50, "photo": 1},
            "summary": {"registered": 1000, "hit": hit, "not_hit": 1000 - hit, "refusals": 7,
                        "hit_by_task": {"chat": 1, "image": 2, "video": 1, "music": 0, "voice": 0},
                        "paid_after_first_hit": 1},
            "rows": rows if rows is not None else [person(1), person(2, paid_after_first_hit=True), person(3, hit=False)],
            "next_offset": 3}


def model(day, model_name, status, requests, users=1, credits=0, cost=None, kind="chat"):
    return {"day": day, "type": kind, "model": model_name, "status": status, "requests": requests, "users": users,
            "credits": credits, "known_cost_usd": cost}


class FakeClient:
    def __init__(self, models=None, reject=()):
        self.calls, self.models, self.reject = [], models or [], set(reject)

    def read(self, product, section, **params):
        self.calls.append((section, params))
        if section == "limits":
            if params["from"] in self.reject:
                raise ApiError(400, "вход проектов ответил 400")
            return limits_page(params["from"], params["to"])
        offset = params.get("offset") or 0
        rows = self.models[offset:offset + 2]
        return {"rows": rows, "next_offset": offset + 2 if offset + 2 < len(self.models) else None}


class CleanTest(unittest.TestCase):
    def test_only_people_who_hit_a_limit_and_with_a_real_id(self):
        out = gptstats.clean_limits(limits_page("2026-12-17", "2026-12-17", rows=[
            person(1), person(2, hit=False), person("abc"), {"hit_limit": True}, "мусор"]))
        self.assertEqual([p["telegram_id"] for p in out["people"]], ["1"])
        p = out["people"][0]
        self.assertEqual(p["by_task"]["image"], 2)
        self.assertEqual(p["last_hit"], "2026-12-17 12:29:09")
        self.assertEqual(out["summary"]["hit"], 3)
        self.assertEqual(out["summary"]["by_task"]["video"], 1)
        self.assertEqual(out["weekly_free"], {"text": 50, "photo": 1})
        self.assertIsNone(gptstats.clean_limits({"rows": []}))

    def test_model_rows_are_checked(self):
        self.assertEqual(gptstats.clean_model(model("2026-12-17", "gpt-luna", "completed", 10, 4, 2, 0.5)),
                         ("2026-12-17", "chat", "gpt-luna", "completed", 10, 4, 2, 0.5))
        self.assertIsNone(gptstats.clean_model(model("вчера", "gpt-luna", "completed", 10)))
        self.assertIsNone(gptstats.clean_model(dict(model("2026-12-17", "gpt-luna", "completed", 10), requests=-1)))

    def test_period_bounds_match_the_project_page(self):
        self.assertEqual(gptstats.bounds("today", TODAY), (TODAY, TODAY))
        self.assertEqual(gptstats.bounds("yesterday", TODAY), (dt.date(2026, 12, 16), dt.date(2026, 12, 16)))
        self.assertEqual(gptstats.bounds("7d", TODAY), (dt.date(2026, 12, 11), TODAY))


class FetchTest(unittest.TestCase):
    def test_every_period_and_all_model_pages(self):
        models = [model("2026-12-17", "m%d" % i, "completed", i + 1) for i in range(5)]
        client = FakeClient(models, reject={"2026-09-19"})          # 90 дней вход не принял — пропускаем
        limits, rows = gptstats.fetch(client, "ai", TODAY, first_time=False)
        self.assertEqual(set(limits), {"today", "yesterday", "7d", "30d"})
        self.assertEqual(limits["7d"]["from"], "2026-12-11")
        self.assertEqual(len(rows), 5)                                 # три страницы моделей
        model_calls = [p for s, p in client.calls if s == "models"]
        self.assertEqual(model_calls[0]["from"], "2026-12-11")         # обычно — последние 7 дней
        _, _ = gptstats.fetch(FakeClient(), "ai", TODAY, first_time=True)

    def test_key_errors_are_not_swallowed(self):
        class Bad(FakeClient):
            def read(self, product, section, **params):
                raise AuthError(401, "ключ не принят")
        with self.assertRaises(AuthError):
            gptstats.fetch(Bad(), "ai", TODAY)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.live = live.Live(self.path, client=None)
        self.con = sqlite3.connect(self.path)

    def tearDown(self):
        self.con.close()
        self.live.db.close()
        self.dir.cleanup()

    def test_page_gets_limits_for_its_period_and_models_summed_over_days(self):
        limits = {"today": gptstats.clean_limits(limits_page("2026-12-17", "2026-12-17")),
                  "7d": gptstats.clean_limits(limits_page("2026-12-11", "2026-12-17", hit=40))}
        self.live.save_gpt("ai", limits, [gptstats.clean_model(m) for m in (
            model("2026-12-16", "gpt-luna", "completed", 90, 30, 5, 1.0),
            model("2026-12-17", "gpt-luna", "completed", 100, 40, 5, 1.5),
            model("2026-12-17", "gpt-luna", "failed", 10, 5),
            model("2026-12-17", "or:anthropic/claude-haiku-5.5", "completed", 3, 1, 0, 0.01),
            model("2026-12-17", "flux", "completed", 50, 20, 100, 2.0, kind="image"))], TODAY)
        today = gptstats.report(self.con, "ai", "today", "2026-12-17", "2026-12-17")
        self.assertEqual(today["limits"]["summary"]["hit"], 3)
        self.assertTrue(today["one_day"])
        luna = today["models"][0]
        self.assertEqual((luna["model"], luna["requests"], luna["completed"], luna["failed"], luna["users"]),
                         ("gpt-luna", 110, 100, 10, 40))
        self.assertEqual([m["model"] for m in today["models"]], ["gpt-luna", "flux", "or:anthropic/claude-haiku-5.5"])
        week = gptstats.report(self.con, "ai", "7d", "2026-12-11", "2026-12-17")
        self.assertEqual(week["limits"]["summary"]["hit"], 40)
        self.assertEqual(week["models"][0]["requests"], 200)
        self.assertEqual(week["models"][0]["cost"], 2.5)
        self.assertEqual(week["models_since"], "2026-12-16")
        self.assertIsNone(gptstats.report(self.con, "ai", "30d", "2026-11-18", "2026-12-17")["limits"])

    def test_a_reread_day_replaces_its_rows(self):
        self.live.save_gpt("ai", {}, [gptstats.clean_model(model("2026-12-17", "gpt-luna", "running", 1))], TODAY)
        self.live.save_gpt("ai", {}, [gptstats.clean_model(model("2026-12-17", "gpt-luna", "completed", 5))], TODAY)
        statuses = [s for (s,) in self.con.execute("SELECT status FROM live_models")]
        self.assertEqual(statuses, ["completed"])                     # «выполняется» не застревает навсегда

    def test_limits_failure_does_not_stop_payments(self):
        class Flaky:
            def read(self, product, section, **params):
                if section in ("limits", "models"):
                    raise ApiError(502, "вход проектов ответил 502")
                return {"rows": []}
        self.live.client = Flaky()
        self.live._aggregates("ai")                                   # не бросает: оплаты идут дальше
        class NoKey(Flaky):
            def read(self, product, section, **params):
                if section == "limits":
                    raise AuthError(401, "ключ не принят")
                return {"rows": []}
        self.live.client = NoKey()
        with self.assertRaises(AuthError):
            self.live._aggregates("ai")

    def test_daily_failed_generations_are_kept(self):
        self.assertEqual(live.clean_daily({"day": "2026-12-17", "failed": 7})[1]["failed"], 7)


if __name__ == "__main__":
    unittest.main()
