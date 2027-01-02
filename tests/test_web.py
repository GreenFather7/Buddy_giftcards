"""Проверка входа: страница-оболочка открыта, данные — только после пароля.

Запуск: python3 -m unittest discover -s tests
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dashboard import web  # noqa: E402
from dashboard.store import Store  # noqa: E402

PASSWORD = "пароль-для-проверки"


class Config:
    host, port, poll_seconds = "127.0.0.1", 0, 30
    static_dir = os.path.join(ROOT, "static")

    def __init__(self, password):
        self.password = password


class FakeSyncer:
    status = {"phase": "live", "progress": 1.0, "step": "", "last_ok": time.time(), "error": None}


class WebTest(unittest.TestCase):
    password = PASSWORD

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.syncer = FakeSyncer()
        self.server = web.serve(Config(self.password), self.store, self.syncer)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.db.close()
        self.dir.cleanup()

    def call(self, method, path, body=None, headers=None):
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            data = None if body is None else json.dumps(body).encode("utf-8")
            con.request(method, path, body=data, headers=dict(headers or {}))
            resp = con.getresponse()
            raw = resp.read()
            ctype = resp.getheader("Content-Type") or ""
            parsed = json.loads(raw.decode("utf-8")) if ctype.startswith("application/json") else raw
            return resp.status, resp, parsed
        finally:
            con.close()

    def login(self, password=PASSWORD, headers=None):
        status, resp, body = self.call("POST", "/api/login", {"password": password}, headers)
        cookie = (resp.getheader("Set-Cookie") or "").split(";")[0]
        return status, resp, body, cookie


class VideoTest(WebTest):
    """Айфон играет видео, только если сервер отдаёт его кусками (Range)."""

    def setUp(self):
        super().setUp()
        self.static = tempfile.TemporaryDirectory()
        self.data = bytes(range(256)) * 20
        with open(os.path.join(self.static.name, "clip.mp4"), "wb") as fh:
            fh.write(self.data)
        config = Config(self.password)
        config.static_dir = self.static.name
        self.server.shutdown()
        self.server.server_close()
        self.server = web.serve(config, self.store, self.syncer)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        super().tearDown()
        self.static.cleanup()

    def part(self, asked):
        status, resp, body = self.call("GET", "/clip.mp4", headers={"Range": asked, "Accept-Encoding": "gzip"})
        return status, resp.getheader("Content-Range"), body

    def test_whole_video(self):
        status, resp, body = self.call("GET", "/clip.mp4", headers={"Accept-Encoding": "gzip"})
        self.assertEqual((status, body), (200, self.data))
        self.assertEqual(resp.getheader("Content-Type"), "video/mp4")
        self.assertEqual(resp.getheader("Accept-Ranges"), "bytes")
        self.assertIsNone(resp.getheader("Content-Encoding"))
        self.assertIn("max-age", resp.getheader("Cache-Control"))

    def test_parts(self):
        self.assertEqual(self.part("bytes=0-1"), (206, "bytes 0-1/5120", self.data[:2]))
        self.assertEqual(self.part("bytes=5000-"), (206, "bytes 5000-5119/5120", self.data[5000:]))
        self.assertEqual(self.part("bytes=-20"), (206, "bytes 5100-5119/5120", self.data[-20:]))
        self.assertEqual(self.part("bytes=5000-99999"), (206, "bytes 5000-5119/5120", self.data[5000:]))

    def test_impossible_part(self):
        self.assertEqual(self.part("bytes=9000-"), (416, "bytes */5120", b""))
        self.assertEqual(self.part("bytes=-0"), (416, "bytes */5120", b""))

    def test_strange_range_gives_whole_video(self):
        for asked in ("bytes=", "bytes=5-2", "bytes=0-1,4-5", "строки=1-2".encode("utf-8").decode("latin-1"), "bytes=x-"):
            self.assertEqual(self.part(asked)[::2], (200, self.data), asked)


class LoginTest(WebTest):
    def test_shell_is_public_but_data_needs_login(self):
        status, resp, body = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="loginForm"', body)
        status, resp, _ = self.call("GET", "/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("application/manifest+json"))
        for path in ("/sw.js", "/app.js", "/icons/icon-192.png", "/icons/apple-touch-icon.png"):
            self.assertEqual(self.call("GET", path)[0], 200, path)

        self.assertEqual(self.call("GET", "/icons/friend-came.webp")[1].getheader("Content-Type"), "image/webp")

        for path in ("/api/live", "/api/meta", "/api/buyers?from=2026-01-01&to=2026-02-01", "/api/user?id=1",
                     "/api/replay", "/api/missed?since=2026-01-01", "/api/ai", "/api/weekdays"):
            status, resp, body = self.call("GET", path)
            self.assertEqual(status, 401, path)
            self.assertIsNone(resp.getheader("WWW-Authenticate"))   # без окна браузера
        self.assertEqual(self.call("GET", "/api/session")[2], {"auth": True, "ok": False})

    def test_login_gives_cookie_that_opens_data(self):
        status, resp, body, cookie = self.login("не тот")
        self.assertEqual(status, 401)
        self.assertEqual(cookie, "")

        status, resp, body, cookie = self.login()
        self.assertEqual(status, 200)
        attrs = resp.getheader("Set-Cookie")
        for part in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=%d" % (web.SESSION_DAYS * 86400)):
            self.assertIn(part, attrs)
        self.assertNotIn("Secure", attrs)                            # обычный http: иначе кука не сохранится
        self.assertNotIn(PASSWORD.encode("utf-8").hex(), attrs)

        self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self.call("GET", "/api/session", headers={"Cookie": cookie})[2], {"auth": True, "ok": True})

        status, resp, _ = self.call("POST", "/api/logout", {}, {"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", resp.getheader("Set-Cookie"))

    def test_cookie_is_secure_behind_https_proxy(self):
        _, resp, _, _ = self.login(headers={"X-Forwarded-Proto": "https"})
        self.assertIn("; Secure", resp.getheader("Set-Cookie"))

    def test_cookie_is_limited_to_site_subfolder(self):
        _, resp, _, _ = self.login(headers={"X-Forwarded-Prefix": "/stats"})
        self.assertIn("; Path=/stats/;", resp.getheader("Set-Cookie"))
        for bad in ("stats", "/a; Domain=evil.example", "/a\tb", "/" + "x" * 200):
            _, resp, _, _ = self.login(headers={"X-Forwarded-Prefix": bad})
            self.assertIn("; Path=/;", resp.getheader("Set-Cookie"), bad)

    def test_forged_and_expired_cookies_are_rejected(self):
        _, _, _, cookie = self.login()
        name, token = cookie.split("=", 1)
        exp, sig = token.split(".")
        sessions = web.Sessions(PASSWORD, self.store.secret("session_secret"))
        bad = [
            "%s=%d.%s" % (name, int(exp) + 1, sig),                       # срок подправлен
            "%s=%s.%s" % (name, exp, "0" * len(sig)),                     # подпись выдумана
            "%s=%s" % (name, sessions.issue(now=time.time() - web.SESSION_DAYS * 86400 - 5)),   # истёк
            "%s=%s" % (name, web.Sessions("другой пароль", self.store.secret("session_secret")).issue()),
            "%s=%s" % (name, web.Sessions(PASSWORD, "другой секрет").issue()),
            "%s=мусор" % name, "%s=" % name, "other=1",
        ]
        for value in bad:
            status, _, _ = self.call("GET", "/api/live", headers={"Cookie": value.encode("utf-8").decode("latin-1")})
            self.assertEqual(status, 401, value)
        # старый вход «логин и пароль в заголовке» больше не действует
        self.assertEqual(self.call("GET", "/api/live", headers={"Authorization": "Basic YWRtaW46eA=="})[0], 401)

    def test_session_is_renewed_while_in_use(self):
        sessions = web.Sessions(PASSWORD, self.store.secret("session_secret"))
        old = "%s=%s" % (web.SESSION_COOKIE, sessions.issue(now=time.time() - 3 * 86400))
        status, resp, body = self.call("GET", "/api/session", headers={"Cookie": old})
        self.assertEqual(body, {"auth": True, "ok": True})
        self.assertIn("Max-Age=%d" % (web.SESSION_DAYS * 86400), resp.getheader("Set-Cookie"))
        _, resp, _, cookie = self.login()
        self.assertIsNone(self.call("GET", "/api/session", headers={"Cookie": cookie})[1].getheader("Set-Cookie"))

    def test_password_guessing_is_limited(self):
        for _ in range(web.LOGIN_TRIES):
            self.assertEqual(self.login("перебор")[0], 401)
        status, resp, body, cookie = self.login()                         # даже верный пароль — подождать
        self.assertEqual(status, 429)
        self.assertEqual(cookie, "")
        self.assertGreater(int(resp.getheader("Retry-After")), 0)
        # другой посетитель за тем же прокси входит как обычно
        self.assertEqual(self.login(headers={"X-Forwarded-For": "203.0.113.7"})[0], 200)

    def test_requests_from_other_sites_and_bad_bodies(self):
        status, _, _, cookie = self.login(headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((status, cookie), (403, ""))
        self.assertEqual(self.call("POST", "/api/login", ["не объект"])[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"password": 12345})[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"password": "x" * 10000})[0], 401)
        self.assertEqual(self.call("POST", "/api/overview", {})[0], 404)
        self.assertEqual(self.login()[0], 200)                            # четыре промаха — ещё не блокировка

    def test_files_outside_static_are_not_served(self):
        for path in ("/../dashboard/config.py", "/..%2f.env", "/%2e%2e/README.md", "/icons/../../README.md"):
            self.assertEqual(self.call("GET", path)[0], 404, path)


class CacheVersionTest(unittest.TestCase):
    def test_long_periods_are_recounted_by_time_not_on_every_payment(self):
        month = {"from": "2026-06-01 00:00:00", "to": "2026-06-30 00:00:00"}
        year = {"from": "2025-06-01 00:00:00", "to": "2026-06-01 00:00:00"}
        self.assertEqual(web.cache_version("/api/overview", month, 7), 7)
        self.assertEqual(web.cache_version("/api/overview", year, 7), web.cache_version("/api/overview", year, 8))
        self.assertNotEqual(web.cache_version("/api/overview", year, 7), 7)
        self.assertEqual(web.cache_version("/api/live", year, 7), 7)
        self.assertEqual(web.cache_version("/api/breakdown", {"from": "вчера", "to": "сегодня"}, 7), 7)


class OpenTest(WebTest):
    """Без пароля (доступ только с самого сервера) вход не спрашивается."""
    password = ""

    def test_missed_payments_need_a_valid_mark(self):
        self.store.ready = True

        self.assertEqual(self.call("GET", "/api/missed?since=2026-06-01%2009:00:00")[2]["orders"], [])
        self.assertEqual(self.call("GET", "/api/missed?since=yesterday")[0], 400)
        self.assertEqual(self.call("GET", "/api/missed")[0], 400)

    def test_weekdays_and_the_usual_day_are_served(self):
        self.store.ready = True
        out = self.call("GET", "/api/weekdays?dim=product&val=stars")
        self.assertEqual((out[0], out[2]["days"], out[2]["weeks"]), (200, [], 8))
        self.assertIsNone(self.call("GET", "/api/live")[2]["usual"])              # истории ещё нет

    def test_smartaibot_section_is_off_without_a_key_and_shows_the_saved_report(self):
        # Без ключа раздел выключен
        self.assertEqual(self.call("GET", "/api/ai")[2], {"enabled": False})

        # С ключом: последний отчёт и его возраст; ключ в ответ не попадает
        self.syncer.green = object()
        self.syncer.status = dict(FakeSyncer.status, green={"state": "live", "error": None})
        self.store.green = {"report": {"today": {"active": 5}}, "fetched": time.time() - 30}
        body = self.call("GET", "/api/ai")[2]
        self.assertEqual((body["enabled"], body["state"], body["report"]), (True, "live", {"today": {"active": 5}}))
        self.assertEqual(body["history"], {"days": [], "same_time": None})       # история копится с первого отчёта
        self.assertTrue(28 <= body["age"] <= 40)

    def test_no_password_no_login(self):
        self.assertEqual(self.call("GET", "/api/session")[2], {"auth": False, "ok": True})
        self.assertEqual(self.call("GET", "/api/live")[0], 200)
        self.assertEqual(self.call("POST", "/api/login", {"password": "что угодно"})[0], 200)


class LiveHoldTest(WebTest):
    """Открытая страница держит запрос живого экрана и узнаёт об оплате сразу."""
    password = ""

    def setUp(self):
        super().setUp()
        self.store.ready = True
        self.saved = (web.HOLD_SECONDS, web.HOLD_STEP)
        web.HOLD_SECONDS, web.HOLD_STEP = 1.5, 0.02

    def tearDown(self):
        web.HOLD_SECONDS, web.HOLD_STEP = self.saved
        super().tearDown()

    def live(self, mark=""):
        began = time.time()
        status, _, body = self.call("GET", "/api/live" + ("?mark=" + mark if mark else ""))
        self.assertEqual(status, 200)
        return body, time.time() - began

    def test_answer_comes_with_the_payment_and_not_earlier(self):
        first, took = self.live()
        self.assertLess(took, 1)                       # без отметки ответ нужен сразу
        threading.Timer(0.4, lambda: setattr(self.store, "sales", self.store.sales + 1)).start()

        body, took = self.live(first["mark"])

        self.assertNotEqual(body["mark"], first["mark"])
        self.assertGreater(took, 0.3)
        self.assertLess(took, 1.2)

    def test_quiet_time_gives_fresh_figures_with_the_same_mark(self):
        first, _ = self.live()
        body, took = self.live(first["mark"])
        self.assertEqual(body["mark"], first["mark"])
        self.assertGreater(took, 1.4)

    def test_mark_from_before_a_restart_is_answered_at_once(self):
        _, took = self.live("abc123-5-0-0")
        self.assertLess(took, 1)


class WalletOnPageTest(WebTest):
    """Остаток USDT на кошельках: приходит вместе с живым экраном и только после входа."""

    def test_balance_comes_with_the_live_screen_after_login(self):
        self.assertIsNone(self.live_with_cookie()["wallet"])                      # кошельки не заданы
        saved = {"usdt": 10.5, "age": 5, "rows": [{"name": "…abcd", "usdt": 10.5}]}
        self.syncer.wallet = type("FakeWallet", (), {"state": lambda self: saved})()
        self.server.RequestHandlerClass = web.make_handler(Config(self.password), self.store, self.syncer)
        self.assertEqual(self.live_with_cookie()["wallet"], saved)
        self.assertEqual(self.call("GET", "/api/live")[0], 401)

    def live_with_cookie(self):
        return self.call("GET", "/api/live", headers={"Cookie": self.login()[3]})[2]


class HardeningTest(WebTest):
    """Найдено проверкой безопасности: чужой перебор не запирает владельца, странные запросы не роняют сервер."""

    def test_flood_from_many_addresses_does_not_lock_out_the_owner(self):
        saved = web.LOGIN_TRIES_ALL
        web.LOGIN_TRIES_ALL = 5
        self.addCleanup(setattr, web, "LOGIN_TRIES_ALL", saved)
        for i in range(6):
            self.login("перебор", headers={"X-Forwarded-For": "198.51.100.%d" % i})
        self.assertEqual(self.login("перебор", headers={"X-Forwarded-For": "198.51.100.99"})[0], 429)
        self.assertEqual(self.login(headers={"X-Forwarded-For": "203.0.113.50"})[0], 200)   # верный пароль проходит

    def test_strange_requests_get_an_answer(self):
        import socket
        for raw in (b"GET /index.html\x00 HTTP/1.1\r\nHost: x\r\n\r\n",
                    "GET /api/live HTTP/1.1\r\nHost: x\r\nCookie: buddy_session=1\u00b2.ab\r\n\r\n".encode("latin-1")):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                sock.sendall(raw)
                head = sock.recv(200)
            self.assertRegex(head, rb"^HTTP/1\.[01] (4\d\d|5\d\d)", raw)

    def test_get_with_body_closes_connection(self):
        import socket
        smuggled = b"GET /sw.js HTTP/1.1\r\nHost: x\r\n\r\n"
        req = b"GET /manifest.webmanifest HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % len(smuggled) + smuggled
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(req)
            data = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        self.assertEqual(data.count(b"HTTP/1.1 200"), 1)                  # спрятанный второй запрос не выполнен

    def test_server_header_hides_python_version(self):
        _, resp, _ = self.call("GET", "/")
        self.assertEqual(resp.getheader("Server"), "BuddyDashboard")


class ThrottleTest(unittest.TestCase):
    def test_window_and_total_limit(self):
        throttle = web.Throttle()
        for i in range(web.LOGIN_TRIES):
            self.assertEqual(throttle.wait("a", now=1000 + i), 0)
            throttle.fail("a", now=1000 + i)
        self.assertGreater(throttle.wait("a", now=1010), 0)
        self.assertEqual(throttle.wait("b", now=1010), 0)
        self.assertEqual(throttle.wait("a", now=1000 + web.LOGIN_WINDOW + web.LOGIN_TRIES), 0)   # окно прошло
        # много адресов сразу: общий поток — «подождите» только на неверные попытки, новый адрес не заперт
        for i in range(web.LOGIN_TRIES_ALL):
            throttle.fail("addr%d" % i, now=5000)
        self.assertEqual(throttle.wait("new", now=5001), 0)
        self.assertGreater(throttle.crowded(now=5001), 0)
        self.assertEqual(throttle.crowded(now=5001 + web.LOGIN_WINDOW), 0)
        throttle.fail("c", now=9000)
        throttle.ok("c")
        self.assertEqual(throttle.wait("c", now=9001), 0)


if __name__ == "__main__":
    unittest.main()
