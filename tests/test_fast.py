"""Быстрый ход: оплата на странице через пару секунд после выдачи, а не после целого прохода синхронизации.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import fast, sync  # noqa: E402
from dashboard.client import ApiClient, ApiError  # noqa: E402
from dashboard.store import FMT, Store  # noqa: E402
from test_bots import INV_COLS, gram, stars_invoice  # noqa: E402
from test_sync import FakeApi, user  # noqa: E402

STATUS = INV_COLS.index("status")


class FastTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.api = FakeApi(page=100)
        self.main = self.api.tables[""]
        self.main["users"][1].extend([user(1, 10), user(2, 20)])
        self.main["invoices"][1].extend([stars_invoice(1, 10, self.ago(90)),
                                         stars_invoice(2, 20, self.ago(3), status="CREATED")])
        self.api.tables["/gram"]["users"][1].append(user(1, 10))
        self.syncer = sync.Syncer(self.store, self.api, poll_seconds=30)
        for _ in range(4):
            self.syncer.cycle()
        self.api.calls.clear()

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    @staticmethod
    def ago(minutes):
        """Время по часам бота звёзд: FakeApi говорит, что они на три часа впереди UTC."""
        return time.strftime(FMT, time.gmtime(time.time() + 3 * 3600 - minutes * 60))

    def tick(self):
        self.syncer.fast._next.clear()
        self.syncer.fast.tick()

    def orders(self):
        return dict(self.store.db.execute("SELECT id, label FROM orders WHERE kind=0"))

    def paid_attempts(self):
        return self.store.db.execute("SELECT SUM(paid) FROM attempts").fetchone()[0]

    def test_delivered_order_lands_without_waiting_for_the_pass(self):
        # Arrange
        sales = self.store.sales
        self.main["invoices"][1][1][STATUS] = "COMPLETED"

        # Act
        self.tick()

        # Assert: оплата уже в итогах, странице есть чего не ждать; второй раз ничего не пишем
        self.assertEqual(set(self.orders()), {1, 2})
        self.assertEqual(self.store.sales, sales + 1)
        self.tick()
        self.assertEqual(self.store.sales, sales + 1)

        # Assert: попытки покупки за этот день пересчитал обычный проход
        self.assertEqual(self.paid_attempts(), 1)
        self.main["invoices"][1].append(stars_invoice(3, 20, self.ago(0), status="CREATED"))
        self.syncer.cycle()
        self.assertEqual(self.paid_attempts(), 2)
        self.assertEqual(self.syncer.fast.days, set())

    def test_buyer_who_came_a_minute_ago_keeps_the_ad_label(self):
        # Arrange: человек пришёл по рекламе и сразу купил — обычный проход его ещё не видел
        self.main["users"][1].append([3, 30, "holly", "ru", self.ago(1), False])
        self.main["invoices"][1].append(stars_invoice(3, 30, self.ago(1)))

        self.tick()

        self.assertEqual(self.orders()[3], "holly")

    def test_unpaid_screens_do_not_disturb_the_page(self):
        version = self.store.version
        self.main["invoices"][1].append(stars_invoice(3, 20, self.ago(0), status="CREATED"))

        self.tick()

        self.assertEqual(self.store.version, version)

    def test_order_waiting_in_the_delivery_queue_is_not_lost_from_sight(self):
        # Arrange: деньги пришли, выдача ещё идёт
        self.main["invoices"][1][1][STATUS] = "PROCESSING"
        self.tick()

        # Act: через 20 минут (счёт уже старше короткого окна) заказ выдан
        self.store.time_offset += 20 * 60
        self.main["invoices"][1][1][STATUS] = "COMPLETED"
        self.tick()

        # Assert
        self.assertIn(2, self.orders())

    def test_order_of_another_bot(self):
        self.api.tables["/gram"]["invoices"][1].append(gram(1, 10, self.ago(1), "TRIBUTE", "COMPLETED", profit=120))

        self.tick()

        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM orders WHERE bot='gram'").fetchone()[0], 1)

    def test_failure_makes_a_pause_and_does_not_touch_the_rest(self):
        self.api.broken["/data/invoices"] = ApiError(429, "слишком много запросов")

        self.tick()

        self.assertGreater(self.syncer.fast._next[0], time.time() + fast.RETRY - 5)
        self.assertIn("/steam/data/orders", self.api.calls)
        self.assertIsNone(self.syncer.status["error"])

    def test_payments_are_read_during_the_pause_and_between_pages(self):
        # Act: пауза между проходами
        self.main["invoices"][1][1][STATUS] = "COMPLETED"
        self.syncer.fast._next.clear()
        self.syncer._rest(0.2)
        self.assertIn(2, self.orders())

        # Act: обычный проход читает людей, а в это время выдают ещё один заказ
        self.main["invoices"][1].append(stars_invoice(3, 20, self.ago(1)))
        self.syncer.fast._next.clear()
        sales = self.store.sales
        for _ in self.syncer._pages("users", 0):
            pass
        self.assertEqual(self.store.sales, sales + 1)

    def test_nothing_is_read_before_the_first_load(self):
        self.store.ready = False
        self.tick()
        self.assertEqual(self.api.calls, [])
        self.assertGreater(self.syncer.fast.wait(), 1)


class ImpatientClientTest(unittest.TestCase):
    def test_too_many_requests_is_an_error_at_once(self):
        client = ApiClient("http://127.0.0.1:1/api", "bdy_test")

        def refuse(*args, **kwargs):
            raise ApiError(429, "слишком много запросов")
        client.get = refuse
        began = time.time()
        with self.assertRaises(ApiError):
            client.rows("invoices", patient=False)
        self.assertLess(time.time() - began, 1)


if __name__ == "__main__":
    unittest.main()
