"""Загрузка данных трёх ботов: API заменён копией в памяти, сеть не нужна.

Запуск: python3 -m unittest discover -s tests
"""
import http.server
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import queries, sync  # noqa: E402
from dashboard.client import ApiClient, ApiError, AuthError  # noqa: E402
from dashboard.store import Store  # noqa: E402
from test_bots import (DAY, GAME_COLS, GRAM_COLS, INV_COLS, NEXT_DAY, STEAM_COLS, USER_COLS,  # noqa: E402
                       gram, stars_game, stars_invoice, steam)

SECTIONS = ("/gram", "/steam")


def user(i, uid, reg="2026-06-01 09:00:00"):
    return [i, uid, None, "ru", reg, False]


class FakeApi:
    """API в памяти: общий раздел бота звёзд и разделы /gram и /steam, отдаёт строки страницами."""

    def __init__(self, page=2):
        self.page = page
        self.tables = {
            "": {"users": (USER_COLS, []), "invoices": (INV_COLS, []), "steam_orders": (GAME_COLS, [])},
            "/gram": {"users": (USER_COLS, []), "invoices": (GRAM_COLS, [])},
            "/steam": {"users": (USER_COLS, []), "orders": (STEAM_COLS, [])},
        }
        self.broken = {}        # адрес или раздел → ошибка, которую вернёт API
        self.calls = []

    def _check(self, section, path):
        self.calls.append(path)
        for key in (path, section):
            if key in self.broken:
                raise self.broken[key]

    def get(self, path, params=None, guard=True):
        section = next((s for s in SECTIONS if path.startswith(s + "/")), "")
        self._check(section or "main", path)
        if path.endswith("/settings"):
            return {"rates": {"usdt_rub": 80.0}}
        return {"server_time": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 3 * 3600)),
                "tables": {name: {"approx_rows": len(rows)} for name, (_, rows) in self.tables[section].items()}}

    def rows(self, table, after=None, limit=20000, section="", patient=True):
        self._check(section or "main", section + "/data/" + table)
        cols, rows = self.tables[section][table]
        rest = sorted((r for r in rows if r[0] > (after or 0)), key=lambda r: r[0])
        page = rest[:self.page]
        return cols, page, page[-1][0] if len(rest) > self.page else None

    def asked(self, section):
        return [path for path in self.calls if path.startswith(section + "/")]


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.api = FakeApi()
        tables = self.api.tables
        tables[""]["users"][1].extend([user(1, 10), user(2, 20)])
        tables[""]["invoices"][1].extend([stars_invoice(1, 10, "2026-06-01 10:00:00"),
                                          stars_invoice(2, 20, "2026-06-01 10:30:00", status="CREATED")])
        tables[""]["steam_orders"][1].append(stars_game(1, 10, "2026-06-01 11:00:00"))
        tables["/gram"]["users"][1].extend([user(1, 10), user(2, 30)])
        tables["/gram"]["invoices"][1].extend([
            gram(1, 10, "2026-06-01 12:00:00", "TRIBUTE", "COMPLETED", profit=120),
            gram(2, 10, "2026-06-01 12:00:00", "CRYPTOBOT"),
            gram(3, 30, "2026-06-01 12:10:00", "TRIBUTE", "EXPIRED"),
            gram(4, 30, "2026-06-01 12:10:00", "CRYPTOBOT", "EXPIRED"),
            gram(5, 30, "2026-06-01 12:20:00", "TRIBUTE"),
        ])
        tables["/steam"]["users"][1].extend([user(i, 40 + i) for i in range(1, 8)])
        tables["/steam"]["orders"][1].extend([
            steam(1, 41, "2026-06-01 13:00:00"),
            steam(2, 42, "2026-06-01 13:10:00", "playstation", "WaitingPayment", amount=800, wata=700),
            steam(3, 43, "2026-06-01 13:20:00", "appstore", amount=500, wata=450),
        ])
        self.syncer = sync.Syncer(self.store, self.api, poll_seconds=30)

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def cycles(self, n):
        for _ in range(n):
            self.syncer.cycle()

    def by_bot(self):
        con = self.store.reader()
        try:
            return {row["key"]: (row["orders"], row["rub"]) for row in
                    queries.breakdown(con, "bot", DAY, NEXT_DAY, NEXT_DAY)["rows"]}
        finally:
            con.close()

    def bot_state(self, bot):
        return self.syncer.status["bots"][bot]["state"]

    def test_main_bot_is_ready_first_and_other_bots_follow_in_portions(self):
        # Act: первый проход — история бота звёзд
        self.syncer.cycle()

        # Assert: страница уже работает, другие боты ещё догружаются
        self.assertTrue(self.store.ready)
        self.assertEqual(self.by_bot(), {"stars": (2, 1200)})

        # Act: следующие проходы догружают Gram-бота и Steam-бота порциями
        self.syncer.cycle()
        self.assertEqual(self.bot_state("steam"), "loading")
        self.cycles(8)

        # Assert
        self.assertEqual(self.by_bot(), {"stars": (2, 1200), "gram": (1, 460), "steam": (2, 1600)})
        self.assertEqual((self.bot_state("gram"), self.bot_state("steam")), ("live", "live"))
        self.assertIsNone(self.syncer.status["error"])
        con = self.store.reader()
        k = queries.kpi(con, DAY, NEXT_DAY)
        con.close()
        self.assertEqual((k["attempts"], k["attempts_paid"], k["new_users"]), (3 + 3 + 3, 2 + 1 + 2, 2 + 2 + 7))

    def test_steam_bot_history_is_not_confused_with_steam_orders_of_the_main_bot(self):
        # Arrange: у бота звёзд есть своя таблица steam_orders — отметки загрузки не должны с ней совпасть
        rows_at_adoption = {}
        adopt = self.store.adopt_bot

        def spy(bot):
            rows_at_adoption[bot] = self.store.db.execute("SELECT COUNT(*) FROM steam_games").fetchone()[0]
            return adopt(bot)
        self.store.adopt_bot = spy

        # Act
        self.cycles(10)

        # Assert: к моменту, когда Steam-бот вошёл в итоги, его история уже загружена порциями
        self.assertEqual(rows_at_adoption.get("steam"), 3)

    def test_payment_in_another_bot_shows_up_on_the_next_pass(self):
        self.cycles(10)
        version = self.store.version
        order = self.api.tables["/steam"]["orders"][1][1]
        order[STEAM_COLS.index("status")] = "Success"

        self.syncer.cycle()

        self.assertEqual(self.by_bot()["steam"], (3, 2400))
        self.assertGreater(self.store.version, version)

    def test_closed_section_does_not_stop_other_bots(self):
        # Arrange: раздел Gram-бота закрыт для ключа
        self.api.broken["/gram"] = AuthError(403, "раздел выключен")

        # Act
        self.cycles(10)

        # Assert: остальное работает, закрытый раздел спрошен один раз и оставлен в покое
        self.assertEqual(self.by_bot(), {"stars": (2, 1200), "steam": (2, 1600)})
        self.assertIsNone(self.syncer.status["error"])
        self.assertEqual(self.bot_state("gram"), "error")
        self.assertIn("Gram", self.syncer.status["bots"]["gram"]["error"])
        self.assertEqual(len(self.api.asked("/gram")), 1)

    def test_section_comes_back_after_a_short_outage(self):
        self.api.broken["/steam"] = ApiError(502, "нет ответа")
        self.cycles(3)
        self.assertEqual(self.bot_state("steam"), "error")

        # Act: раздел снова отвечает, пауза после сбоя прошла
        del self.api.broken["/steam"]
        self.syncer.paused_until.clear()
        self.cycles(8)

        self.assertEqual(self.bot_state("steam"), "live")
        self.assertEqual(self.by_bot()["steam"], (2, 1600))

    def test_busy_database_is_retried_in_minutes_not_an_hour(self):
        # Arrange: Gram-бот загружен; в момент записи база занята другим соединением
        self.cycles(10)
        self.api.broken["/gram"] = sqlite3.OperationalError("database is locked")

        # Act
        start = time.time()
        self.syncer.cycle()

        # Assert: «нет свежих данных» — ненадолго, следующая попытка через пару минут
        self.assertEqual(self.bot_state("gram"), "error")
        self.assertIn("база была занята", self.syncer.status["bots"]["gram"]["error"])
        self.assertLessEqual(self.syncer.paused_until["gram"] - start, sync.RETRY_SOON + 5)

    def test_busy_database_in_the_main_pass_is_retried_in_seconds_quietly(self):
        # Arrange: всё загружено; запись счетов натыкается на занятую базу (пишет рассылка)
        self.cycles(10)
        def busy(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")
        self.syncer.store.upsert_invoices = busy

        # Act
        pause = self.syncer.cycle()

        # Assert: не «сбой синхронизации», а короткий повтор
        self.assertIsNone(self.syncer.status["error"])
        self.assertLessEqual(pause, sync.LOCKED_RETRY)

    def write_during_requests(self):
        """Пока идёт запрос к API, в базу пишет другое соединение — как рассылка: несколько записей в секунду."""
        other = sqlite3.connect(self.store.db_path, timeout=0)
        self.addCleanup(other.close)
        other.execute("CREATE TABLE other(n)")
        other.commit()
        rows, refused = self.api.rows, []

        def busy_rows(*args, **kwargs):
            try:
                other.execute("INSERT INTO other VALUES(1)")
                other.commit()
            except sqlite3.OperationalError as exc:
                other.rollback()
                refused.append(str(exc))
            return rows(*args, **kwargs)
        self.api.rows = busy_rows
        return refused

    def test_payment_lands_at_once_while_letters_are_being_written(self):
        # Arrange: всё загружено; пока читаем API, рассылка пишет в базу; приходят оплаты в двух ботах
        self.cycles(10)
        refused = self.write_during_requests()
        self.api.tables[""]["invoices"][1].append(stars_invoice(3, 20, "2026-06-01 15:00:00", rub=700))
        self.api.tables["/gram"]["invoices"][1].append(
            gram(6, 30, "2026-06-01 15:10:00", "TRIBUTE", "COMPLETED", profit=120))

        # Act
        pause = self.syncer.cycle()

        # Assert: обе оплаты на странице с первого прохода, без «база занята» и «нет свежих данных»
        self.assertEqual((self.by_bot()["stars"], self.by_bot()["gram"]), ((3, 1900), (2, 920)))
        self.assertEqual((pause, self.bot_state("gram")), (30, "live"))
        self.assertEqual(refused, [])            # и рассылка не ждала, пока мы читаем API

    def test_green_report_that_could_not_be_saved_does_not_stop_the_sync(self):
        # Arrange: отчёт smartAIbot пришёл, а записать его не вышло — база занята
        self.cycles(10)
        self.syncer.green = type("Green", (), {"report": lambda self: {}})()

        def busy(report):
            raise sqlite3.OperationalError("database is locked")
        self.store.set_green = busy

        # Act
        pause = self.syncer.cycle()

        # Assert: проход состоялся, отчёт спросим снова через несколько минут
        self.assertEqual(pause, 30)
        self.assertEqual(self.syncer.status["green"]["state"], "error")
        self.assertGreater(self.syncer._green_next, time.time())

    def test_pass_that_failed_halfway_is_not_half_saved(self):
        # Arrange: всё загружено; приходит новая оплата, а API падает посреди прохода
        self.cycles(10)
        self.api.tables[""]["invoices"][1].append(stars_invoice(3, 20, "2026-06-01 15:00:00", rub=700))
        self.api.broken["/data/steam_orders"] = ApiError(502, "нет ответа")
        self.syncer.cycle()
        self.assertIn("API", self.syncer.status["error"])

        # Act: следующий проход проходит целиком
        del self.api.broken["/data/steam_orders"]
        self.syncer.cycle()

        # Assert: оплата не потерялась между «строка записана» и «итоги пересчитаны»
        self.assertEqual(self.by_bot()["stars"], (3, 1900))
        self.assertIsNone(self.syncer.status["error"])


class Refusing(http.server.BaseHTTPRequestHandler):
    """Сервер, который на любой запрос отвечает «нет доступа»."""

    def do_GET(self):
        body = json.dumps({"error": "forbidden"}).encode()
        self.send_response(403)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refusing)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = ApiClient("http://127.0.0.1:%d/api/agent" % self.server.server_address[1], "bdy_test")
        self.client.MIN_INTERVAL = 0

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_refusal_in_a_section_does_not_pause_the_whole_client(self):
        with self.assertRaises(AuthError):
            self.client.rows("invoices", section="/gram")
        self.assertEqual(self.client.auth_blocked_until, 0)

    def test_refusal_of_the_key_itself_pauses_all_requests(self):
        with self.assertRaises(AuthError):
            self.client.rows("invoices")
        self.assertGreater(self.client.auth_blocked_until, time.time())
        with self.assertRaises(AuthError):
            self.client.rows("orders", section="/steam")      # пока ключ не исправят — никуда не ходим



class ApiRedirectTest(unittest.TestCase):
    """Ключ API в заголовке не должен уйти по перенаправлению на чужой адрес."""

    def test_only_same_host_redirects_are_followed(self):
        import urllib.request
        from dashboard import client as api_client
        handler = api_client._SameHostRedirect()
        req = urllib.request.Request("https://stars.buddygpt.ru/api/agent/guide", headers={"Authorization": "Bearer x"})
        self.assertIsNotNone(handler.redirect_request(req, None, 302, "Found", {}, "https://stars.buddygpt.ru/api/agent/guide/"))
        for bad in ("https://evil.example/steal", "http://stars.buddygpt.ru/api/agent/guide", "https://stars.buddygpt.ru.evil.example/x"):
            self.assertIsNone(handler.redirect_request(req, None, 302, "Found", {}, bad), bad)


if __name__ == "__main__":
    unittest.main()
