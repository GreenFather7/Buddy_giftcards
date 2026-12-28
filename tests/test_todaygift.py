"""Подарок дня и его эмодзи для бота: что отдаём, когда ищем заново, доступ без входа."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import todaygift  # noqa: E402
from tests import test_web  # noqa: E402

SWORD, FLOAT = "https://t.me/nft/LightSword-72187", "https://t.me/nft/PoolFloat-161137"


class Api:
    def __init__(self, url):
        self.url, self.fail = url, None

    def get(self, path):
        if self.fail:
            raise self.fail
        return {"raffle": {"gift": {"url": self.url} if self.url else None}}


class Finding(unittest.TestCase):
    def setUp(self):
        self.api, self.asked, self.icons, self.time = Api(SWORD), [], {SWORD: "111", FLOAT: "222"}, 1000.0
        self.gift = todaygift.TodayGift(None, self.api, self.find, lambda: self.time)

    def find(self, client, url):
        self.asked.append(url)
        icon = self.icons[url]
        if isinstance(icon, Exception):
            raise icon
        return icon

    def test_before_the_first_look(self):
        self.assertEqual(self.gift.now, {"url": None, "emoji_id": None})

    def test_gift_and_emoji_and_no_second_search(self):
        self.gift.tick()
        self.gift.tick()
        self.assertEqual((self.gift.now, self.asked), ({"url": SWORD, "emoji_id": "111"}, [SWORD]))

    def test_new_gift_after_the_draw(self):
        self.gift.tick()
        self.api.url = FLOAT
        self.gift.tick()
        self.assertEqual(self.gift.now, {"url": FLOAT, "emoji_id": "222"})

    def test_old_emoji_never_goes_with_a_new_gift(self):
        self.gift.tick()
        self.api.url, self.icons[FLOAT] = FLOAT, OSError("нет связи")
        with self.assertRaises(OSError):
            self.gift.tick()
        self.assertEqual(self.gift.now, {"url": FLOAT, "emoji_id": None})

    def test_not_found_is_searched_again_in_ten_minutes(self):
        self.icons[SWORD] = None
        self.gift.tick()
        self.icons[SWORD] = "111"
        self.gift.tick()
        self.assertEqual((self.gift.now["emoji_id"], len(self.asked)), (None, 1))
        self.time += todaygift.AGAIN
        self.gift.tick()
        self.assertEqual(self.gift.now["emoji_id"], "111")

    def test_no_gift_or_strange_answer(self):
        self.gift.tick()
        for url in (None, "https://example.com/nft/A-1", 5):
            self.api.url = url
            self.gift.tick()
            self.assertEqual(self.gift.now, {"url": None, "emoji_id": None}, url)
        self.api.get = lambda path: []
        self.gift.tick()
        self.assertEqual(self.gift.now, {"url": None, "emoji_id": None})

    def test_api_down_keeps_the_last_answer(self):
        self.gift.tick()
        self.api.fail = OSError("нет связи")
        self.gift.stop_event.wait = lambda seconds: self.gift.stop_event.set()
        with self.assertLogs("todaygift", "WARNING"):
            self.gift._run()
        self.assertEqual(self.gift.now, {"url": SWORD, "emoji_id": "111"})


class Address(test_web.WebTest):
    def test_open_without_login(self):
        for gift, want in ((None, {"url": None, "emoji_id": None}),
                           (type("G", (), {"now": {"url": SWORD, "emoji_id": "111"}})(), {"url": SWORD, "emoji_id": "111"})):
            self.syncer.gift = gift
            status, _, body = self.call("GET", "/api/gift")
            self.assertEqual((status, body), (200, want))


if __name__ == "__main__":
    unittest.main()
