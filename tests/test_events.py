"""Действия людей в ботах: забираем журналы трёх ботов и экраны оплаты, показываем словами в карточке.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import events  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2026-12-18 12:00:00"
LABELS = {"click": {"MENU_BUY_PREMIUM": "«Premium»"}, "start": {"new": "/start (новый)"},
          "notice": {"pending_limit": "лимит неоплаченных счетов"}, "game_steps": {"section": "открыл раздел"}}


class FakeClient:
    """Отдаёт страницы как API: /data/<таблица> с after и from."""

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, path, params=None, guard=True):
        self.calls.append((path, dict(params or {})))
        if path.endswith("/schema"):
            return {"labels": LABELS}
        pages = self.pages.get(path, [])
        after = (params or {}).get("after")
        i = 0 if after is None else next((n + 1 for n, p in enumerate(pages) if str(p.get("next_after")) == str(after)), len(pages))
        return pages[i] if i < len(pages) else {"columns": [], "rows": [], "next_after": None}


STARS_COLS = ["id", "user_id", "event", "detail", "ts"]
STEAM_COLS = ["id", "ts", "user_id", "step", "channel", "product", "region", "amount", "source", "at", "forced"]
PAY_COLS = ["id", "user_id", "invoice_ids", "product_type", "amount_in_stars", "premium_months", "gift_id", "price_kind",
            "created_at", "reminded_at", "closed_at", "paid_by_close", "reminder_sent", "recipient_hash"]


class EventsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.store.time_offset = 3 * 3600                    # часы бота звёзд — Москва
        self.store.db.execute("INSERT INTO steam_users(id,user_id,label,lang,reg,is_admin) VALUES(1,99,'','ru','2026-01-01',1)")
        self.client = FakeClient({
            "/data/bot_events": [
                {"columns": STARS_COLS, "rows": [[1, 7, "start", "new", "2026-12-17 20:00:00"],
                                                 [2, 7, "click", "MENU_BUY_PREMIUM", "2026-12-17 20:01:00"]],
                 "next_after": 2},
                {"columns": STARS_COLS, "rows": [[3, 7, "notice", "pending_limit", "2026-12-17 20:02:00"]],
                 "next_after": None}],
            "/steam/data/funnel_events": [
                {"columns": STEAM_COLS, "rows": [
                    ["a1", "2026-12-17T17:00:00", 7, "item", "bot", "appstore", "TR", 1500, None, None, None],
                    ["a2", "2026-12-17T17:01:00", 99, "section", "bot", "steam", None, None, None, None, None]],
                 "next_after": None}],
            "/data/pay_nudges": [
                {"columns": PAY_COLS, "rows": [
                    [10, 7, "1,2", "stars", 500, None, None, "regular", "2026-12-17 20:05:00", None,
                     "2026-12-17 20:35:00", 0, 1, "h"]],
                 "next_after": None}],
        })
        self.ev = events.Events(self.store, self.client)

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def test_pull_keeps_every_bots_actions_in_bot_time_without_admins(self):
        self.assertEqual(self.ev.pull(NOW), 4)                       # 3 бота звёзд + 1 Steam (админ Steam-бота — нет)
        rows = self.store.db.execute("SELECT bot, id, ts FROM events ORDER BY ts").fetchall()
        self.assertIn(("steam", "a1", "2026-12-17 20:00:00"), rows)    # журнал Steam-бота в UTC → часы бота звёзд
        self.assertEqual(self.store.get_meta("ev_after_stars"), "3")
        self.assertEqual(self.ev.pull(NOW), 0)                       # второй проход — только новое

    def test_card_shows_actions_and_payment_screens_in_words(self):
        self.ev.pull(NOW)
        card = events.person(self.store.db, 7)
        texts = [a["text"] for a in card["actions"]]
        self.assertIn("нажал «Premium»", texts)
        self.assertIn("бот отказал: лимит неоплаченных счетов", texts)
        self.assertIn("выбрал товар: App Store, TR, 1 500 ₽", texts)
        self.assertEqual(card["screens"], [{"ts": "2026-12-17 20:05:00", "what": "500 звёзд", "price": "regular",
                                            "paid": 0}])

    def test_our_messages_are_in_the_timeline(self):
        self.ev.pull(NOW)
        self.store.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)",
                              ("2026-12-17", 7, "cart", 0, "2026-12-17 20:10:00", "2026-12-17 20:10:30", 1))
        acts = events.person(self.store.db, 7)["actions"]
        ours = [a for a in acts if a.get("ours")]
        self.assertEqual(ours[0]["text"], "получил нашу рассылку «Бросил оплату»")
        self.assertEqual(acts[0]["ts"], "2026-12-17 20:10:30")             # по времени — вместе с действиями

    def test_old_actions_are_dropped(self):
        self.ev.pull(NOW)
        self.ev.cleanup("2027-07-01 00:00:00")
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
