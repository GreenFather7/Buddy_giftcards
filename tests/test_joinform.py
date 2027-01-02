"""Анкета «Хочу стать партнёром»: подпись Telegram, вход по приглашению, заявка и карточка (dashboard/joinform.py).

Запуск: python3 -m unittest discover -s tests
"""
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dashboard import joinform as J  # noqa: E402
from dashboard.sender import TelegramError  # noqa: E402
from test_web import WebTest  # noqa: E402

TOKEN = "1:проверка"
GOOD = {"send": True, "place": "@my_channel", "size": "m", "how": "пост раз в неделю"}


def signed(uid=7, now=1000, token=TOKEN, user=None, **extra):
    """Строка initData, какой её присылает Telegram."""
    fields = dict({"auth_date": str(now), "query_id": "AAE", "signature": "x-_",
                   "user": json.dumps(user or {"id": uid, "first_name": "Аня", "username": "anya"}, ensure_ascii=False)}, **extra)
    text = "\n".join("%s=%s" % item for item in sorted(fields.items()))
    key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    return urllib.parse.urlencode(dict(fields, hash=hmac.new(key, text.encode("utf-8"), hashlib.sha256).hexdigest()))


class FakeBot:
    def __init__(self):
        self.sent, self.fail = [], None

    def call(self, method, payload):
        if self.fail:
            raise self.fail
        self.sent.append((method, payload))


class SignatureTest(unittest.TestCase):
    def test_only_fresh_telegram_signature_passes(self):
        self.assertEqual(J.visitor(signed(), TOKEN, 1000), {"id": 7, "name": "Аня", "username": "anya"})
        self.assertIsNotNone(J.visitor(signed(), TOKEN, 1000 + J.FRESH))
        self.assertIsNone(J.visitor(signed(), TOKEN, 1001 + J.FRESH))          # открыта больше суток
        self.assertIsNone(J.visitor(signed(now=5000), TOKEN, 1000))            # из будущего
        self.assertIsNone(J.visitor(signed(token="2:другой"), TOKEN, 1000))
        self.assertIsNone(J.visitor(signed().replace("anya", "ivan"), TOKEN, 1000))
        self.assertIsNone(J.visitor(signed() + "&user=%7B%22id%22%3A8%7D", TOKEN, 1000))

    def test_garbage_is_refused_quietly(self):
        for bad in (None, 5, "", "hash", "hash=1", "a=1&hash=ы", "x" * 9000, signed(user={"id": "7"}), signed(user={"id": True}),
                    signed(user=["id"]), signed(auth_date="вчера"), signed().replace("hash=", "hash=%D1%8B")):
            self.assertIsNone(J.visitor(bad, TOKEN, 1000), repr(bad)[:60])


class FormTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.bot = FakeBot()
        self.form = J.JoinForm(os.path.join(self.dir.name, "j.db"), self.bot, TOKEN)

    def tearDown(self):
        self.form.close()
        self.dir.cleanup()

    def refused(self, body, now=1000):
        with self.assertRaises(J.Refused) as caught:
            self.form.handle(body, now)
        return caught.exception.status

    def test_letter_opens_the_form_for_that_person_only(self):
        self.assertEqual(self.refused({"init": signed()}), 403)
        self.form.invite(7, "Аня", boss=99, now=900)
        method, letter = self.bot.sent.pop()
        self.assertEqual((method, letter["chat_id"]), ("sendRichMessage", 7))
        text = json.dumps(letter, ensure_ascii=False)
        self.assertIn("Привет, Аня!", text)
        self.assertIn("50% прибыли", text)
        self.assertEqual(text.count("custom_emoji_id"), 1)
        self.assertIn(J.HEAD[0], text)
        self.assertNotIn("{", J.campaign.fill(J.TEXT, {"имя": "Аня"}))
        button = letter["rich_message"]["blocks"][-1]["buttons"]
        self.assertEqual([b["web_app"]["url"] for b in button], [J.PAGE])
        self.assertEqual(self.form.handle({"init": signed()}, 1000), {"ok": True, "name": "Аня", "sent": False})
        self.assertEqual(self.refused({"init": signed(uid=8)}), 403)
        self.assertEqual(self.refused({"init": "hash=1"}), 401)
        self.assertEqual(self.refused({}), 401)

    def test_letter_not_delivered_keeps_the_form_closed(self):
        self.bot.fail = TelegramError(403, "bot was blocked")
        with self.assertRaises(TelegramError):
            self.form.invite(7, "Аня", boss=99)
        self.assertEqual(self.refused({"init": signed()}), 403)

    def test_answers_come_to_the_one_who_invited(self):
        self.form.invite(7, "", boss=99, now=900)
        self.assertEqual(self.form.handle(dict(GOOD, init=signed()), 1000)["sent"], True)
        method, card = self.bot.sent[-1]
        text = json.dumps(card, ensure_ascii=False)
        self.assertEqual(card["chat_id"], 99)
        for part in ("Аня @anya", "@my_channel", J.SIZES["m"], "пост раз в неделю"):
            self.assertIn(part, text)
        self.assertEqual([b["url"] for b in card["rich_message"]["blocks"][-1]["buttons"]],
                         ["https://t.me/anya", "https://t.me/my_channel"])
        self.assertTrue(self.form.handle({"init": signed()}, 1001)["sent"])

    def test_bad_answers_and_hurry(self):
        self.form.invite(7, "Аня", boss=99, now=900)
        for wrong in ({"place": "  "}, {"place": None}, {"size": ""}, {"size": "xxl"}, {"size": ["m"]}):
            self.assertEqual(self.refused(dict(GOOD, init=signed(), **wrong)), 400, wrong)
        sent = len(self.bot.sent)
        self.form.handle(dict(GOOD, init=signed()), 1000)
        self.assertEqual(self.refused(dict(GOOD, init=signed()), 1001), 429)    # двойное нажатие — одна заявка
        self.assertEqual(len(self.bot.sent), sent + 1)
        for n in range(1, J.TRIES_MAX):
            self.form.handle(dict(GOOD, init=signed()), 1000 + n * J.WAIT)
        self.assertEqual(self.refused(dict(GOOD, init=signed()), 9000), 429)

    def test_answer_is_plain_text_and_saved_even_without_telegram(self):
        self.form.invite(7, "Аня", boss=99, now=900)
        self.bot.fail = TelegramError(0, "нет связи с Telegram")
        long = {"place": "https://evil.example/t.me/x " + "я" * 900, "how": "а\n\nб  в" + "г" * 900}
        self.assertTrue(self.form.handle(dict(GOOD, init=signed(user={"id": 7, "first_name": "Аня"}), **long), 1000)["sent"])
        row = self.form._db.execute("SELECT * FROM join_people").fetchone()
        self.assertEqual((len(row["place"]), len(row["how"]), row["how"][:5]), (J.PLACE_MAX, J.HOW_MAX, "а б в"))
        buttons = J.card(row)["rich_message"]["blocks"][-1]["buttons"]
        self.assertEqual([b["url"] for b in buttons], ["tg://user?id=7"])       # чужая ссылка кнопкой не становится

    def test_channel_links(self):
        for place, url in (("@my_channel", "my_channel"), ("t.me/my_channel", "my_channel"), ("https://t.me/my_channel/", "my_channel")):
            self.assertEqual(J.channel_url(place), "https://t.me/" + url)
        for place in ("друзья", "https://t.me/+AbCd", "https://t.me/a/../b", "javascript:alert(1)", "@абв", "@my_channel и ещё"):
            self.assertIsNone(J.channel_url(place), place)


class PageTest(WebTest):
    def test_page_opens_inside_telegram_and_others_do_not(self):
        status, resp, body = self.call("GET", "/join.html")
        self.assertEqual(status, 200)
        self.assertIn(b'id="form"', body)
        self.assertIsNone(resp.getheader("X-Frame-Options"))
        policy = resp.getheader("Content-Security-Policy")
        self.assertIn("default-src 'self';", policy)
        self.assertIn("frame-ancestors https://web.telegram.org;", policy)
        resp = self.call("GET", "/")[1]
        self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", resp.getheader("Content-Security-Policy"))
        self.assertNotIn("telegram.org", resp.getheader("Content-Security-Policy"))

    def test_requests_go_to_the_form_without_login(self):
        self.assertEqual(self.call("POST", "/api/join", {"init": "x"})[0], 404)      # нет токена бота звёзд — нет и анкеты
        bot = FakeBot()
        self.syncer.join = J.JoinForm(self.store.db_path, bot, TOKEN)
        try:
            now = int(time.time())
            self.assertEqual(self.call("POST", "/api/join", {"init": "x"})[0], 401)
            self.assertEqual(self.call("POST", "/api/join", {"init": signed(now=now)})[0], 403)
            self.syncer.join.invite(7, "Аня", boss=7)
            self.assertEqual(self.call("POST", "/api/join", {"init": signed(now=now)})[2]["sent"], False)
            status, _, body = self.call("POST", "/api/join", dict(GOOD, init=signed(now=now)))
            self.assertEqual((status, body["sent"]), (200, True))
            self.assertEqual(self.call("POST", "/api/join", dict(GOOD, init=signed(now=now)))[0], 429)
            self.assertEqual(self.call("POST", "/api/join", dict(GOOD, init=signed(now=now)), {"Sec-Fetch-Site": "cross-site"})[0], 403)
            self.assertEqual(self.call("GET", "/api/join")[0], 401)
        finally:
            self.syncer.join.close()


if __name__ == "__main__":
    unittest.main()
