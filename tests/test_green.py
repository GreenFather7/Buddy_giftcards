"""Статистика smartAIbot: разбор отчёта, клиент входа MCP, обновление в синхронизации и выдача странице."""
import copy
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import green  # noqa: E402
from dashboard.client import ApiError, AuthError  # noqa: E402

KEY = "test-green-key"

REPORT = {
    "as_of": "2026-12-14T16:48:02.56018+00:00",
    "daily": [{"day": "2026-12-%02d" % d, "active": 1000 + d, "writers": 900 + d, "requests": 5000 + d, "completed": 4990 + d}
              for d in range(7, 14)],
    "today": {"day": "2026-12-14", "active": 1207, "writers": 1098, "requests": 5684, "completed": 5603},
    "time_zone": "Europe/Moscow",
    "inactivity": {"inactive_7d": 11054, "observed_30d": 16993},
    "inactive_steps": [{"step": "other_action", "people": 4078}, {"step": "message", "people": 3680},
                       {"step": "payment_screen", "people": 100}],
    "end_date_exclusive": "2026-12-14",
}


class CleanTest(unittest.TestCase):
    def test_report_is_kept_as_is_when_it_is_valid(self):
        out = green.clean(copy.deepcopy(REPORT))

        self.assertEqual(len(out["daily"]), 7)
        self.assertEqual(out["daily"][0], {"day": "2026-12-07", "active": 1007, "writers": 907, "requests": 5007, "completed": 4997})
        self.assertEqual(out["today"]["active"], 1207)
        self.assertEqual(out["inactivity"], {"inactive_7d": 11054, "observed_30d": 16993})
        self.assertEqual(out["inactive_steps"][0], {"step": "other_action", "people": 4078})
        self.assertEqual((out["as_of"], out["time_zone"]), (REPORT["as_of"], "Europe/Moscow"))

    def test_report_without_today_or_steps_is_still_shown(self):
        raw = copy.deepcopy(REPORT)
        del raw["today"], raw["inactive_steps"]

        out = green.clean(raw)

        self.assertIsNone(out["today"])
        self.assertEqual(out["inactive_steps"], [])

    def test_broken_numbers_dates_and_names_are_refused(self):
        for broken in (
            {"daily": [{"day": "2026-12-07", "active": -1, "writers": 0, "requests": 0, "completed": 0}]},
            {"daily": [{"day": "07.12.2026", "active": 1, "writers": 0, "requests": 0, "completed": 0}]},
            {"daily": [{"day": "2026-12-07", "active": "много", "writers": 0, "requests": 0, "completed": 0}]},
            {"daily": [{"day": "2026-12-07", "active": True, "writers": 0, "requests": 0, "completed": 0}]},
            {"inactive_steps": [{"step": "<script>", "people": 1}]},
            {"daily": "не список"},
        ):
            raw = copy.deepcopy(REPORT)
            raw.update(broken)
            with self.assertRaises(ValueError, msg=str(broken)):
                green.clean(raw)

    def test_long_lists_are_cut(self):
        raw = copy.deepcopy(REPORT)
        raw["inactive_steps"] = [{"step": "step_" + letter, "people": i} for i, letter in enumerate("abcdefghijklmnopqrstuvwxyz")]
        self.assertEqual(len(green.clean(raw)["inactive_steps"]), green.MAX_STEPS)


class FakeMcp(http.server.BaseHTTPRequestHandler):
    """Вход MCP в памяти: отвечает как настоящий, запоминает, что прислали."""
    seen = []
    mode = "json"           # json | sse | refuse | tool_error | redirect

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeMcp.seen.append({"path": self.path, "auth": self.headers.get("Authorization"),
                             "session": self.headers.get("Mcp-Session-Id"), "body": body})
        if FakeMcp.mode == "refuse":
            self._send(401, "application/json", b'{"error":"bad key"}')
            return
        if FakeMcp.mode == "redirect" and self.path != "/elsewhere":
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        method = body.get("method")
        if method == "notifications/initialized":
            self._send(202, "application/json", b"")
            return
        if method == "initialize":
            result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}
        elif FakeMcp.mode == "tool_error":
            result = {"content": [{"type": "text", "text": "нет данных"}], "isError": True}
        else:
            result = {"content": [{"type": "text", "text": json.dumps(REPORT)}]}
        reply = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}).encode()
        if FakeMcp.mode == "sse":
            self._send(200, "text/event-stream", b"event: message\ndata: " + reply + b"\n\n", session="s-1")
        else:
            self._send(200, "application/json", reply, session="s-1")

    def _send(self, code, kind, body, session=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if session:
            self.send_header("Mcp-Session-Id", session)
        self.end_headers()
        self.wfile.write(body)


class ClientTest(unittest.TestCase):
    def setUp(self):
        FakeMcp.seen, FakeMcp.mode = [], "json"
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeMcp)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = green.GreenClient("http://127.0.0.1:%d/api/green-metrics/mcp" % self.server.server_address[1], KEY)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_report_is_read_in_three_steps_with_the_key_only_in_the_header(self):
        out = self.client.report()

        self.assertEqual(out["today"]["active"], 1207)
        self.assertEqual([s["body"].get("method") for s in FakeMcp.seen], ["initialize", "notifications/initialized", "tools/call"])
        self.assertEqual(FakeMcp.seen[2]["body"]["params"], {"name": "smartAIbot_metrics", "arguments": {}})
        self.assertTrue(all(s["auth"] == "Bearer " + KEY for s in FakeMcp.seen))
        self.assertTrue(all(KEY not in s["path"] and KEY not in json.dumps(s["body"]) for s in FakeMcp.seen))
        self.assertEqual([s["session"] for s in FakeMcp.seen], [None, "s-1", "s-1"])   # номер сеанса возвращаем серверу

    def test_answer_as_event_stream_is_understood(self):
        FakeMcp.mode = "sse"
        self.assertEqual(self.client.report()["inactivity"]["inactive_7d"], 11054)

    def test_refused_key_is_an_auth_error(self):
        FakeMcp.mode = "refuse"
        with self.assertRaises(AuthError):
            self.client.report()
        self.assertEqual(len(FakeMcp.seen), 1)                 # после отказа ничего не повторяем

    def test_redirect_is_not_followed_so_the_key_stays_put(self):
        FakeMcp.mode = "redirect"
        with self.assertRaises(ApiError):
            self.client.report()
        self.assertEqual([s["path"] for s in FakeMcp.seen], ["/api/green-metrics/mcp"])

    def test_tool_error_is_an_api_error(self):
        FakeMcp.mode = "tool_error"
        with self.assertRaises(ApiError):
            self.client.report()


class FakeGreen:
    def __init__(self):
        self.calls = 0
        self.fail = None

    def report(self):
        self.calls += 1
        if self.fail:
            raise self.fail
        return green.clean(copy.deepcopy(REPORT))


class SyncTest(unittest.TestCase):
    def setUp(self):
        from dashboard.store import Store
        from dashboard.sync import Syncer
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.green = FakeGreen()

        class NoApi:
            def get(self, *a, **k):
                raise ApiError(0, "нет связи")
        self.syncer = Syncer(self.store, NoApi(), green=self.green)

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def test_report_is_kept_and_asked_again_only_after_a_pause(self):
        self.syncer.cycle()
        self.syncer.cycle()

        self.assertEqual(self.green.calls, 1)
        self.assertEqual(self.store.green["report"]["today"]["writers"], 1098)
        self.assertEqual(self.syncer.status["green"]["state"], "live")
        from dashboard.store import Store
        reopened = Store(self.store.db_path)                   # отчёт переживает перезапуск
        self.assertEqual(reopened.green["report"]["today"]["writers"], 1098)
        reopened.db.close()

    def test_failure_of_smartaibot_does_not_touch_the_main_status(self):
        self.green.fail = ApiError(503, "занято")

        self.syncer.cycle()

        self.assertEqual(self.syncer.status["green"]["state"], "error")
        self.assertNotIn("занято", self.syncer.status["green"]["error"])   # текст ответа — только в журнал
        self.assertIn("API недоступен", self.syncer.status["error"])       # общий статус — о боте звёзд, как и был

    def test_refused_key_waits_an_hour(self):
        self.green.fail = AuthError(401, "bad key")
        self.syncer.cycle()
        self.syncer._green_next -= green.RETRY_SOON + 1
        self.syncer.cycle()
        self.assertEqual(self.green.calls, 1)
        self.syncer._green_next = time.time() - 1
        self.syncer.cycle()
        self.assertEqual(self.green.calls, 2)


if __name__ == "__main__":
    unittest.main()
