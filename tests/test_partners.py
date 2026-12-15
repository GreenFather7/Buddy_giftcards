"""Партнёры: вход по личной одноразовой ссылке, только владелец управляет списком.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dashboard import partners as P  # noqa: E402
from dashboard import web  # noqa: E402
from test_web import PASSWORD, WebTest  # noqa: E402


class PartnersStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "p.db")
        self.book = P.Partners(self.path)

    def tearDown(self):
        self.book.close()
        self.dir.cleanup()

    def test_link_opens_once_and_is_stored_only_as_digest(self):
        made = self.book.add("  Иван\tПетров  ")
        self.assertEqual(made["name"], "Иван Петров")
        self.assertTrue(made["code"].startswith(P.CODE_PREFIX))
        with open(self.path, "rb") as fh:
            self.assertNotIn(made["code"].encode("ascii"), fh.read())
        self.assertEqual(self.book.redeem(made["code"]), made["id"])
        self.assertIsNone(self.book.redeem(made["code"]))           # второй раз та же ссылка не пускает
        row = self.book.listing()[0]
        self.assertEqual((row["name"], row["devices"], row["waiting"]), ("Иван Петров", 1, False))

    def test_new_link_replaces_unopened_one_and_old_link_expires(self):
        made = self.book.add("Анна", now=1000)
        fresh = self.book.new_link(made["id"], now=1000)
        self.assertIsNone(self.book.redeem(made["code"], now=1001))  # прежняя неоткрытая — уже не действует
        self.assertIsNone(self.book.redeem(fresh["code"], now=1000 + P.INVITE_DAYS * 86400 + 1))
        self.assertTrue(self.book.listing(now=1000)[0]["waiting"])
        self.assertFalse(self.book.listing(now=1000 + P.INVITE_DAYS * 86400 + 1)[0]["waiting"])
        self.assertIsNone(self.book.new_link(999))

    def test_removed_partner_loses_nonce_and_survives_restart_otherwise(self):
        a = self.book.add("А")
        b = self.book.add("Б")
        self.assertEqual(self.book.remove(a["id"]), "А")
        self.assertIsNone(self.book.remove(a["id"]))
        self.assertIsNone(self.book.nonce(a["id"]))
        nonce = self.book.nonce(b["id"])
        self.book.close()
        self.book = P.Partners(self.path)
        self.assertEqual(self.book.nonce(b["id"]), nonce)
        self.assertEqual(self.book.name(b["id"]), "Б")
        c = self.book.add("В")
        self.assertGreater(c["id"], a["id"])                          # номер удалённого не достаётся новому

    def test_names_and_codes_are_checked(self):
        for bad in ("", "   ", None, 12, "\n\t"):
            with self.assertRaises(ValueError):
                self.book.add(bad)
        self.assertEqual(len(self.book.add("x" * 100)["name"]), P.NAME_MAX)
        for bad in (None, 5, "", "inv-", "abc", "inv-" + "a" * 200, "inv-несуществующий"):
            self.assertIsNone(self.book.redeem(bad), bad)

    def test_partner_count_is_limited(self):
        for i in range(P.MAX_PARTNERS):
            self.book.add("П%d" % i)
        with self.assertRaises(ValueError):
            self.book.add("лишний")

    def test_seen_is_written_at_most_every_few_minutes(self):
        made = self.book.add("Олег")
        self.book.touch(made["id"], now=10_000)
        self.book.touch(made["id"], now=10_000 + P.SEEN_STEP - 1)
        self.assertEqual(self.book.listing()[0]["seen"], 10_000)
        self.book.touch(made["id"], now=10_000 + P.SEEN_STEP)
        self.assertEqual(self.book.listing()[0]["seen"], 10_000 + P.SEEN_STEP)
        self.book.touch(999, now=20_000)                              # нет такого — ничего не ломается


class PartnerWebTest(WebTest):
    def owner(self):
        return self.login()[3]

    def partners(self, cookie, body=None):
        if body is None:
            return self.call("GET", "/api/partners", headers={"Cookie": cookie})
        return self.call("POST", "/api/partners", body, {"Cookie": cookie})

    def invite(self, code, headers=None):
        status, resp, body = self.call("POST", "/api/invite", {"code": code}, headers)
        return status, body, (resp.getheader("Set-Cookie") or "").split(";")[0]

    def test_partner_enters_by_link_and_sees_data_but_not_partner_list(self):
        owner = self.owner()
        status, _, made = self.partners(owner, {"action": "add", "name": "Партнёр Один"})
        self.assertEqual(status, 200)
        code = made["code"]

        status, body, cookie = self.invite(code)
        self.assertEqual(status, 200)
        self.assertTrue(cookie.startswith(web.SESSION_COOKIE + "=p"))
        self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self.call("GET", "/api/session", headers={"Cookie": cookie})[2],
                         {"auth": True, "ok": True, "partner": "Партнёр Один"})
        self.assertEqual(self.partners(cookie)[0], 403)              # список партнёров — только владельцу
        self.assertEqual(self.partners(cookie, {"action": "add", "name": "Ещё"})[0], 403)

        self.assertEqual(self.invite(code)[0], 401)                  # ссылка одноразовая
        listing = self.partners(owner)[2]["partners"]
        self.assertEqual([(p["name"], p["devices"]) for p in listing], [("Партнёр Один", 1)])
        self.assertNotIn("code", listing[0])

    def test_owner_opening_partner_link_keeps_owner_login_and_link(self):
        owner = self.owner()
        made = self.partners(owner, {"action": "add", "name": "Проверка"})[2]
        status, resp, body = self.call("POST", "/api/invite", {"code": made["code"]}, {"Cookie": owner})
        self.assertEqual((status, body.get("already")), (200, True))
        self.assertIsNone(resp.getheader("Set-Cookie"))              # вход владельца не подменён
        self.assertEqual(self.partners(owner)[0], 200)
        self.assertEqual(self.invite(made["code"])[0], 200)          # ссылка осталась партнёру

    def test_removing_partner_ends_their_access_at_once(self):
        owner = self.owner()
        made = self.partners(owner, {"action": "add", "name": "Временный"})[2]
        cookie = self.invite(made["code"])[2]
        self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": cookie})[0], 200)
        status, _, body = self.partners(owner, {"action": "remove", "id": made["id"]})
        self.assertEqual((status, body["ok"]), (200, True))
        self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": cookie})[0], 401)
        self.assertEqual(self.call("GET", "/api/session", headers={"Cookie": cookie})[2], {"auth": True, "ok": False})
        self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": owner})[0], 200)   # владелец — как был

    def test_second_device_needs_a_new_link(self):
        owner = self.owner()
        made = self.partners(owner, {"action": "add", "name": "Два телефона"})[2]
        first = self.invite(made["code"])[2]
        status, _, again = self.partners(owner, {"action": "link", "id": made["id"]})
        self.assertEqual(status, 200)
        second = self.invite(again["code"])[2]
        for cookie in (first, second):
            self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self.partners(owner)[2]["partners"][0]["devices"], 2)

    def test_partner_cookie_cannot_be_forged_or_moved_to_another_partner(self):
        owner = self.owner()
        a = self.partners(owner, {"action": "add", "name": "А"})[2]
        b = self.partners(owner, {"action": "add", "name": "Б"})[2]
        cookie = self.invite(a["code"])[2]
        name, token = cookie.split("=", 1)
        pid, exp, sig = token.split(".")
        bad = [
            "%s=p%d.%s.%s" % (name, b["id"], exp, sig),               # чужой номер с моей подписью
            "%s=%s.%d.%s" % (name, pid, int(exp) + 1, sig),          # срок подправлен
            "%s=%s.%s" % (name, exp, sig),                            # выдаёт себя за владельца
            "%s=p.%s.%s" % (name, exp, sig), "%s=px.%s.%s" % (name, exp, sig),
        ]
        for value in bad:
            self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": value})[0], 401, value)
        self.assertEqual(self.call("GET", "/api/live", headers={"Cookie": cookie})[0], 200)

    def test_partner_session_is_renewed_like_owner_session(self):
        owner = self.owner()
        made = self.partners(owner, {"action": "add", "name": "Давний"})[2]
        self.invite(made["code"])
        book = P.Partners(self.store.db_path)                        # та же база, что у сервера
        self.addCleanup(book.close)
        sessions = web.Sessions(PASSWORD, self.store.secret("session_secret"), book)
        old = "%s=%s" % (web.SESSION_COOKIE, sessions.issue(now=time.time() - 3 * 86400, partner=made["id"]))
        status, resp, body = self.call("GET", "/api/session", headers={"Cookie": old})
        self.assertEqual(body["partner"], "Давний")
        renewed = resp.getheader("Set-Cookie").split(";")[0]
        self.assertTrue(renewed.startswith(web.SESSION_COOKIE + "=p%d." % made["id"]))

    def test_only_owner_manages_and_bad_requests_are_refused(self):
        self.assertEqual(self.partners("")[0], 401)
        self.assertEqual(self.partners("", {"action": "add", "name": "x"})[0], 401)
        owner = self.owner()
        for body in ({"action": "add"}, {"action": "add", "name": "  "}, {"action": "что-то"},
                     {"action": "link", "id": "1; DROP"}, {"action": "remove", "id": None}):
            self.assertEqual(self.partners(owner, body)[0], 400, body)
        self.assertEqual(self.partners(owner, {"action": "link", "id": 12345})[0], 404)
        self.assertEqual(self.partners(owner, {"action": "remove", "id": 12345})[0], 404)
        status, _, _ = self.call("POST", "/api/partners", {"action": "add", "name": "x"},
                                 {"Cookie": owner, "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)

    def test_link_guessing_is_limited(self):
        made = self.partners(self.owner(), {"action": "add", "name": "Опоздал"})[2]
        for _ in range(web.LOGIN_TRIES):
            self.assertEqual(self.invite("inv-" + "a" * 24)[0], 401)
        self.assertEqual(self.invite(made["code"])[0], 429)
        self.assertEqual(self.invite(made["code"], {"X-Forwarded-For": "203.0.113.9"})[0], 200)


class OpenPartnersTest(WebTest):
    """Без пароля (только с самого сервера) партнёров нет: входить и так не нужно."""
    password = ""

    def test_partners_are_off_without_password(self):
        self.assertEqual(self.call("GET", "/api/partners")[0], 404)
        self.assertEqual(self.call("POST", "/api/partners", {"action": "add", "name": "x"})[0], 404)
        self.assertEqual(self.call("POST", "/api/invite", {"code": "inv-" + "a" * 24})[0], 404)


if __name__ == "__main__":
    unittest.main()
