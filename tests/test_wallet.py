"""Баланс USDT (TON) на главном экране: разбор адресов, ответ TON-сервиса, сбои.

Адреса здесь выдуманные. Запуск: python3 -m unittest discover -s tests
"""
import base64
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import wallet  # noqa: E402


def address(fill):
    """Выдуманный, но правильный адрес TON: 32 одинаковых байта и настоящая контрольная сумма."""
    head = bytes([0x51, 0]) + bytes([fill]) * 32
    return base64.urlsafe_b64encode(head + wallet.crc16(head).to_bytes(2, "big")).decode("ascii")


ONE, TWO = address(0x11), address(0x22)


def row(fill, balance, jetton=wallet.USDT):
    return {"owner": "0:" + ("%02X" % fill) * 32, "balance": balance, "jetton": jetton}


def answer(*rows):
    return {"jetton_wallets": list(rows)}


def accounts(*pairs):
    """Ответ об остатках TON: (чем заполнен адрес, сколько миллиардных долей)."""
    return {"accounts": [{"address": "0:" + ("%02X" % fill) * 32, "balance": balance} for fill, balance in pairs]}


class AddressTest(unittest.TestCase):
    def test_list_from_settings(self):
        self.assertEqual([w.name for w in wallet.parse(" %s, %s " % (ONE, TWO))], ["…" + ONE[-4:], "…" + TWO[-4:]])
        self.assertEqual(wallet.parse(""), ())
        self.assertEqual(len(wallet.parse(ONE + "," + ONE)), 1)             # один и тот же дважды не считаем

    def test_typo_is_refused(self):
        broken = ("A" if ONE[10] != "A" else "B").join((ONE[:10], ONE[11:]))
        for bad in (broken, ONE[:-1], "не адрес", ONE + "x"):
            with self.assertRaises(ValueError):
                wallet.parse(bad)


class BalanceTest(unittest.TestCase):
    def setUp(self):
        self.wallets = wallet.parse(ONE + "," + TWO)

    def test_sum_and_parts_in_settings_order(self):
        found = wallet.balances(answer(row(0x22, "769351891"), row(0x11, "1266721259")), self.wallets)
        self.assertEqual(found, (1266721259, 769351891))

    def test_missing_wallet_or_strange_number_is_an_error_not_zero(self):
        for bad in (answer(row(0x11, "5")), answer(row(0x11, "5"), row(0x22, "-1")), answer(row(0x11, "5"), row(0x22, "x")),
                    answer(row(0x11, "5"), row(0x22, "7", jetton="0:" + "0" * 64)), {}, [], None):
            with self.assertRaises(ValueError):
                wallet.balances(bad, self.wallets)


class TonTest(unittest.TestCase):
    def setUp(self):
        self.wallets = wallet.parse(ONE + "," + TWO)

    def test_settings_order(self):
        self.assertEqual(wallet.tons(accounts((0x22, "12081234567"), (0x11, "4351234567")), self.wallets), (4351234567, 12081234567))

    def test_unknown_balance_is_not_zero(self):
        self.assertEqual(wallet.tons(accounts((0x11, "5"), (0x22, None)), self.wallets), (5, None))
        self.assertEqual(wallet.tons(accounts((0x11, "0")), self.wallets), (0, None))
        for bad in ({}, [], None, {"accounts": None}):
            with self.assertRaises(ValueError):
                wallet.tons(bad, self.wallets)


class WalletTest(unittest.TestCase):
    def setUp(self):
        pause = mock.patch.object(wallet, "PAUSE", 0)
        pause.start()
        self.addCleanup(pause.stop)
        self.answers = [answer(row(0x11, "1266721259"), row(0x22, "769351891")), accounts((0x11, "4351234567"), (0x22, "1530741234567"))]
        self.urls = []

        def fetch(url):
            self.urls.append(url)
            result = self.answers.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        self.wallet = wallet.Wallet(wallet.parse(ONE + "," + TWO), fetch)

    def test_nothing_until_first_answer(self):
        self.assertIsNone(self.wallet.state(now=100))

    def test_state_for_page_has_no_full_address(self):
        self.wallet.refresh(now=100)
        self.wallet.refresh_ton(now=101)
        state = self.wallet.state(now=160)
        self.assertEqual(state, {"usdt": 2036.07, "age": 60, "rows": [
            {"name": "…" + ONE[-4:], "usdt": 1266.72, "ton": 4.35}, {"name": "…" + TWO[-4:], "usdt": 769.35, "ton": 1530.74}]})
        self.assertNotIn(ONE, repr(state))
        self.assertEqual(len(self.urls), 2)                                  # USDT и TON — по одному запросу на все кошельки
        for url in self.urls:
            self.assertIn(ONE, url)
            self.assertIn(TWO, url)

    def test_balance_follows_the_live_screen(self):
        # с кошелька платят каждые пару минут: остаток не должен отставать от ленты продаж на минуты
        self.assertEqual(self.wallet.step(), wallet.EVERY)
        self.assertLessEqual(wallet.EVERY, 15)
        self.assertGreater(wallet.RETRY, wallet.EVERY)                       # сервис не отвечает — стучимся реже

    def test_failure_keeps_last_balance_and_its_age(self):
        self.wallet.refresh(now=100)
        self.answers = [OSError("нет сети"), answer()]
        for _ in range(2):
            self.assertEqual(self.wallet.step(), wallet.RETRY)
        self.assertEqual((self.wallet.state(now=700)["usdt"], self.wallet.state(now=700)["age"]), (2036.07, 600))

    def test_ton_failure_does_not_hide_usdt(self):
        self.answers[1] = OSError("нет сети")
        self.assertEqual(self.wallet.step(), wallet.RETRY)
        state = self.wallet.state()
        self.assertEqual((state["usdt"], [r["ton"] for r in state["rows"]]), (2036.07, [None, None]))

    def test_old_ton_is_not_shown(self):
        # USDT обновляется, а TON давно нет: старую цифру не выдаём за сегодняшнюю
        self.wallet.refresh(now=100)
        self.wallet.refresh_ton(now=100)
        self.assertEqual(self.wallet.state(now=100 + wallet.TON_KEEP)["rows"][0]["ton"], 4.35)
        self.assertIsNone(self.wallet.state(now=101 + wallet.TON_KEEP)["rows"][0]["ton"])


if __name__ == "__main__":
    unittest.main()
