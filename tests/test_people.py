"""Ники, имена и аватарки покупателей: кого спрашиваем у ботов, что храним и что видит страница.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dashboard import people as P  # noqa: E402
from dashboard import queries  # noqa: E402
from dashboard.client import ApiError, AuthError  # noqa: E402
from test_web import WebTest  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100


class FakeClient:
    """Боты: у звёзд — 1 и 2, у Gram — 3, у Steam никого. fail — что бросить при запросе в раздел."""

    def __init__(self, fail=None):
        self.base = {"": {1: ("alex_one", "Алексей"), 2: ("", "Мария")}, "/gram": {3: ("gram_user", "Олег")}, "/steam": {}}
        self.calls = []
        self.fail = fail or {}

    def get(self, path, params=None, guard=True):
        section = path[: -len("/people")]
        ids = [int(i) for i in params["ids"].split(",")]
        self.calls.append((section, ids, guard))
        if section in self.fail:
            raise self.fail[section]
        return [{"user_id": i, "username": u, "name": n} for i in ids for u, n in [self.base[section].get(i, (None, None))]
                if n is not None]


class PeopleTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "p.db")
        self.fetched = []
        self.book = P.People(self.path, fetch=self.fake_fetch)

    def tearDown(self):
        self.book.close()
        self.dir.cleanup()

    def fake_fetch(self, username):
        self.fetched.append(username)
        return JPEG if username == "alex_one" else None

    def test_page_asks_for_unknown_and_sync_fetches_them_in_order_of_bots(self):
        self.assertIsNone(self.book.who(1))                       # пока не знаем — спросим при обновлении
        rows = self.book.attach([{"user_id": "2"}, {"user_id": "3"}, {"user_id": "9"}])
        self.assertEqual(rows, [{"user_id": "2"}, {"user_id": "3"}, {"user_id": "9"}])
        client = FakeClient()
        self.assertEqual(self.book.refresh(client, now=1000), 3)
        self.assertEqual([c[0] for c in client.calls], ["", "/gram", "/steam"])   # ненайденных — у следующего бота
        self.assertEqual(client.calls[0][2], True)
        self.assertEqual(client.calls[1][2], False)               # отказ раздела другого бота ключ не блокирует
        self.assertEqual(self.book.who(1, now=1000), {"name": "Алексей", "username": "alex_one"})
        self.assertEqual(self.book.who(3, now=1000), {"name": "Олег", "username": "gram_user"})
        self.assertIsNone(self.book.who(9, now=1000))             # нигде нет — запомнили пустым
        client.calls.clear()
        self.assertEqual(self.book.refresh(client, now=1001), 0)
        self.assertEqual(client.calls, [])                        # повторно не спрашиваем
        named = self.book.attach([{"user_id": "2", "rub": 5}], now=1001)
        self.assertEqual(named, [{"user_id": "2", "rub": 5, "who": {"name": "Мария", "username": ""}}])

    def test_names_survive_restart_and_are_asked_again_after_a_day(self):
        self.book.who(1)
        self.book.refresh(FakeClient(), now=1000)
        self.book.close()
        self.book = P.People(self.path, fetch=self.fake_fetch)
        self.assertEqual(self.book.who(1, now=1000 + 60)["name"], "Алексей")
        self.assertEqual(self.book.take(), [])
        self.book.who(1, now=1000 + P.STALE)                      # ник мог смениться
        self.assertEqual(self.book.take(), [1])

    def test_big_requests_are_split_and_limited(self):
        for uid in range(1, 1001):
            self.book.who(uid)
        client = FakeClient()
        client.base["/gram"] = {uid: ("", "x") for uid in range(1, 1001)}
        self.book.refresh(client, now=5)
        stars = [c for c in client.calls if c[0] == ""]
        self.assertEqual([len(c[1]) for c in stars], [P.BATCH, P.BATCH, P.BATCH])   # 600 за обновление, по 200
        self.assertEqual(len(self.book.take()), 1000 - P.PER_CYCLE)

    def test_stars_failure_requeues_and_wrong_key_is_raised(self):
        self.book.who(1)
        self.assertEqual(self.book.refresh(FakeClient(fail={"": ApiError(503, "занят")}), now=5), 0)
        self.assertEqual(self.book.take(), [1])
        self.book.who(1)
        with self.assertRaises(AuthError):
            self.book.refresh(FakeClient(fail={"": AuthError(401, "ключ")}), now=5)
        self.assertEqual(self.book.take(), [1])

    def test_other_bot_failure_does_not_stop_the_rest(self):
        self.book.who(2)
        self.book.who(3)
        client = FakeClient(fail={"/gram": AuthError(403, "раздел закрыт")})
        self.book.refresh(client, now=5)
        self.assertEqual(self.book.who(2, now=5)["name"], "Мария")
        self.assertIsNone(self.book.who(3, now=5))

    def test_strange_rows_are_cleaned(self):
        self.assertIsNone(P.clean({"user_id": "x"}))
        self.assertIsNone(P.clean({"user_id": True}))
        self.assertIsNone(P.clean("строка"))
        self.assertEqual(P.clean({"user_id": "7", "username": "bad nick!", "name": "  Имя\n\tФамилия  "}), (7, "", "Имя Фамилия"))
        self.assertEqual(P.clean({"user_id": 7, "username": "ok_nick", "name": "x" * 200})[2], "x" * P.NAME_MAX)

    def test_avatar_is_fetched_once_and_only_for_known_username(self):
        self.assertIsNone(self.book.avatar(1, now=10))           # ник ещё не знаем — в Telegram не ходим
        self.assertEqual(self.fetched, [])
        self.book.who(1)
        self.book.who(2)
        self.book.refresh(FakeClient(), now=10)
        self.assertEqual(self.book.avatar(1, now=10), JPEG)
        self.assertEqual(self.book.avatar(1, now=20), JPEG)
        self.assertEqual(self.fetched, ["alex_one"])              # второй раз — из базы
        self.assertIsNone(self.book.avatar(2, now=20))            # без ника фото не ищем
        self.book.avatar(1, now=10 + P.AVATAR_STALE)
        self.assertEqual(self.fetched, ["alex_one", "alex_one"])  # через несколько дней — заново

    def test_avatar_keeps_old_picture_when_telegram_is_down(self):
        self.book.who(1)
        self.book.refresh(FakeClient(), now=10)
        self.book.avatar(1, now=10)
        self.book._fetch = lambda username: (_ for _ in ()).throw(OSError("нет связи"))
        self.assertEqual(self.book.avatar(1, now=10 + P.AVATAR_STALE), JPEG)


class FetchAvatarTest(unittest.TestCase):
    class Resp:
        def __init__(self, body, ctype):
            self.body, self.headers = body, {"Content-Type": ctype}

        def read(self, n):
            return self.body[:n]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def __init__(self, resp):
            self.resp, self.urls = resp, []

        def open(self, req, timeout):
            self.urls.append(req.full_url)
            return self.resp

    def test_only_real_small_jpeg_is_accepted(self):
        ok = self.Opener(self.Resp(JPEG, "image/jpeg"))
        self.assertEqual(P.fetch_avatar("alex_one", ok), JPEG)
        self.assertEqual(ok.urls, ["https://t.me/i/userpic/160/alex_one.jpg"])
        self.assertIsNone(P.fetch_avatar("alex_one", self.Opener(self.Resp(b"<svg/>", "image/svg+xml"))))
        self.assertIsNone(P.fetch_avatar("alex_one", self.Opener(self.Resp(b"\xff\xd8" + b"0" * P.AVATAR_MAX, "image/jpeg"))))
        for bad in ("", "a/b", "../x", "ab", "x" * 40, "имя"):
            self.assertIsNone(P.fetch_avatar(bad, ok), bad)
        self.assertEqual(len(ok.urls), 1)

    def test_redirects_only_to_telegram_over_https(self):
        handler = P._SafeRedirect()
        req = urllib.request.Request("https://t.me/i/userpic/160/alex_one.jpg")
        allowed = handler.redirect_request(req, None, 302, "Found", {}, "https://cdn4.telesco.pe/file/x.jpg")
        self.assertIsNotNone(allowed)
        for bad in ("http://cdn4.telesco.pe/x.jpg", "https://evil.example/x.jpg", "https://telesco.pe.evil.example/x",
                    "https://127.0.0.1/x", "file:///etc/passwd"):
            self.assertIsNone(handler.redirect_request(req, None, 302, "Found", {}, bad), bad)


class PeopleWebTest(WebTest):
    def test_avatar_needs_login(self):
        self.assertEqual(self.call("GET", "/api/avatar?id=1")[0], 401)


class PeopleServedTest(WebTest):
    """Сервер с включёнными именами: ответы страницы несут who, аватарка отдаётся картинкой."""

    def start_with_people(self):
        from dashboard import web
        self.server.shutdown()
        self.server.server_close()
        book = P.People(self.store.db_path, fetch=lambda username: JPEG if username == "alex_one" else None)
        self.addCleanup(book.close)
        syncer = type("S", (), {"status": self.syncer.status, "people": book})()
        from test_web import Config
        import threading
        self.server = web.serve(Config(self.password), self.store, syncer)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return book

    def test_avatar_and_names_in_answers(self):
        book = self.start_with_people()
        cookie = self.login()[3]
        self.assertEqual(self.call("GET", "/api/avatar?id=1", headers={"Cookie": cookie})[0], 404)   # ещё не знаем
        book.who(1)
        book.who(2)
        book.refresh(FakeClient())
        status, resp, body = self.call("GET", "/api/avatar?id=1", headers={"Cookie": cookie})
        self.assertEqual((status, resp.getheader("Content-Type"), body), (200, "image/jpeg", JPEG))
        self.assertEqual(resp.getheader("Cache-Control"), "private, max-age=86400")
        self.assertEqual(self.call("GET", "/api/avatar?id=2", headers={"Cookie": cookie})[0], 404)   # нет ника
        for bad in ("x", "", "-1", "1" * 30, "%D9%A1"):          # последнее — арабская цифра
            self.assertEqual(self.call("GET", "/api/avatar?id=" + bad, headers={"Cookie": cookie})[0], 404, bad)


class BuyerSearchTest(unittest.TestCase):
    def test_search_by_name_or_nick_uses_known_people(self):
        import sqlite3
        con = sqlite3.connect(":memory:")
        con.executescript("CREATE TABLE orders(user_id INTEGER, ts TEXT, state INTEGER, rub REAL, profit REAL, label TEXT,"
                          " product TEXT, channel TEXT, method TEXT, bot TEXT);"
                          "CREATE TABLE buyers(user_id INTEGER, first_ts TEXT, n INTEGER, rub REAL, profit REAL);" + P.SCHEMA)
        for uid in (111, 222, 333):
            con.execute("INSERT INTO orders VALUES(?, '2026-12-01 10:00:00', 1, 100, 10, '', 'stars', 'bot', 'TON', 'stars')", (uid,))
        con.execute("INSERT INTO people VALUES(222, 'Masha_Star', 'Мария', 'мария masha_star', 1)")
        con.execute("INSERT INTO people VALUES(333, '', 'Олег 100%', 'олег 100%', 1)")
        find = lambda q: [r["user_id"] for r in queries.buyers(con, "2026-12-01", "2026-12-02", q=q)["rows"]]
        self.assertEqual(find("мар"), ["222"])
        self.assertEqual(find("МАРИЯ"), ["222"])
        self.assertEqual(find("@masha"), ["222"])
        self.assertEqual(find("22"), ["222"])                     # цифры — начало ID
        self.assertEqual(find("100%"), ["333"])                   # % и _ — обычные знаки, не шаблон
        self.assertEqual(find("_"), ["222"])
        self.assertEqual(find("никого"), [])


if __name__ == "__main__":
    unittest.main()
