"""Фоновая синхронизация с API.

Первый запуск — полная постраничная выгрузка users, invoices, steam_orders.
Дальше — «живой» режим: каждые poll_seconds забираются новые строки и заново
читается окно последних часов, реже — окна в 2, 8 и 35 дней: статусы, прибыль
и возвраты меняются уже после создания строки (совет из справочника API).
"""
import logging
import threading
import time

from .client import ApiError, AuthError

log = logging.getLogger("sync")

PAGE = 20000
# (название, глубина окна в часах, как часто перечитывать, секунд)
WINDOWS = (
    ("fast", 3, 0),
    ("2 дня", 48, 10 * 60),
    ("8 дней", 8 * 24, 3 * 3600),
    ("35 дней", 35 * 24, 24 * 3600),
)


class Syncer(threading.Thread):
    def __init__(self, store, client, poll_seconds=30):
        super().__init__(name="sync", daemon=True)
        self.store = store
        self.client = client
        self.poll_seconds = poll_seconds
        self.stop_event = threading.Event()
        self.status = {
            "phase": "backfill" if not store.ready else "live",
            "progress": 0.0,
            "step": "",
            "last_ok": 0.0,
            "error": None,
        }
        self._window_done = {}
        self._settings_at = 0.0
        self._totals = {}

    # ---- цикл ------------------------------------------------------------

    def run(self):
        while not self.stop_event.is_set():
            pause = self.poll_seconds
            try:
                self._refresh_settings()
                if not self.store.ready:
                    self._backfill()
                else:
                    self._tick()
                self.status["last_ok"] = time.time()
                self.status["error"] = None
            except AuthError as exc:
                self.status["error"] = "Ключ API не принят (%s). Проверьте BUDDY_API_KEY." % exc.status
                log.error("ключ API не принят, пауза")
                pause = 120
            except ApiError as exc:
                self.status["error"] = "API недоступен: %s" % exc
                log.warning("ошибка API: %s", exc)
            except Exception as exc:  # не даём фоновому потоку умереть
                self.status["error"] = "Сбой синхронизации: %s" % exc
                log.exception("сбой синхронизации")
            self.stop_event.wait(pause)

    def _refresh_settings(self):
        if time.time() - self._settings_at < 30 * 60:
            return
        store = self.store
        store.apply_settings(self.client.get("/settings"))
        schema = self.client.get("/schema")
        if schema.get("server_time"):
            store.set_server_time(schema["server_time"])
        self._totals = {name: (t.get("approx_rows") or 0)
                        for name, t in (schema.get("tables") or {}).items()}
        store.db.commit()
        self._settings_at = time.time()

    # ---- первая загрузка ---------------------------------------------------

    def _backfill(self):
        store, st = self.store, self.status
        st["phase"] = "backfill"
        total = sum(self._totals.get(t, 0) for t in ("users", "invoices", "steam_orders")) or 1
        done = {t: int(store.get_meta("bf_rows_" + t, "0")) for t in ("users", "invoices", "steam_orders")}

        def load(table, title, save):
            after = int(store.get_meta("bf_after_" + table, "0"))
            if store.get_meta("bf_done_" + table) == "1":
                return
            while not self.stop_event.is_set():
                st["step"] = title
                cols, rows, nxt = self.client.rows(table, after=after, limit=PAGE)
                save(cols, rows)
                done[table] += len(rows)
                if nxt is not None:
                    after = nxt
                store.set_meta("bf_after_" + table, after)
                store.set_meta("bf_rows_" + table, done[table])
                if nxt is None:
                    store.set_meta("bf_done_" + table, "1")
                store.db.commit()
                st["progress"] = min(0.97, sum(done.values()) / total)
                if nxt is None:
                    return

        load("users", "пользователи", store.upsert_users)
        load("invoices", "счета и оплаты",
             lambda cols, rows: store.upsert_invoices(cols, rows, fresh=True))
        load("steam_orders", "заказы игр", store.upsert_games)
        if self.stop_event.is_set():
            return
        st["step"] = "расчёт итогов"
        store.rebuild_all()
        store.set_meta("ready", "1")
        store.ready = True
        store.bump()
        st["phase"], st["progress"], st["step"] = "live", 1.0, ""
        log.info("первая загрузка завершена")

    # ---- живой режим -------------------------------------------------------

    def _window_start(self, table, date_col, hours):
        """id, с которого перечитывать таблицу, чтобы захватить последние N часов."""
        db = self.store.db
        newest = db.execute("SELECT MAX(%s) FROM %s" % (date_col, table)).fetchone()[0]
        if not newest:
            return 0
        row = db.execute(
            "SELECT MIN(id) FROM %s WHERE %s >= datetime(?, ?)" % (table, date_col),
            (newest, "-%d hours" % hours)).fetchone()
        return max(0, (row[0] or 1) - 1)

    def _pages(self, table, after):
        while not self.stop_event.is_set():
            cols, rows, nxt = self.client.rows(table, after=after, limit=PAGE)
            yield cols, rows
            if nxt is None:
                return
            after = nxt

    def _tick(self):
        store = self.store
        now = time.time()
        # Самое глубокое окно, которому пора обновиться.
        hours, due = WINDOWS[0][1], []
        for name, depth, every in WINDOWS:
            if now - self._window_done.get(name, 0) >= every:
                hours = max(hours, depth)
                due.append(name)

        user_days, admins_changed = set(), False
        last_user = store.db.execute("SELECT COALESCE(MAX(id),0) FROM users").fetchone()[0]
        for cols, rows in self._pages("users", last_user):
            days, adm = store.upsert_users(cols, rows)
            user_days |= days
            admins_changed |= adm

        inv_ids, game_ids, buyers, days = [], [], set(), set()
        # Новые строки, если сервис долго стоял, и окно последних часов.
        last_inv = store.db.execute("SELECT COALESCE(MAX(id),0) FROM invoices").fetchone()[0]
        start = min(last_inv, self._window_start("invoices", "date", hours))
        for cols, rows in self._pages("invoices", start):
            ids, users, ds = store.upsert_invoices(cols, rows)
            inv_ids += ids
            buyers |= users
            days |= ds
        for cols, rows in self._pages("steam_orders", self._window_start("games", "created", hours)):
            ids, users, ds = store.upsert_games(cols, rows)
            game_ids += ids
            buyers |= users
            days |= ds

        if admins_changed:
            store.rebuild_all()
        elif inv_ids or game_ids:
            store.derive(inv_ids, game_ids, buyers, days)
        if user_days:
            store.recount_user_days(user_days)
        store.db.commit()
        if inv_ids or game_ids or user_days or admins_changed:
            store.bump()
        for name in due:
            self._window_done[name] = now
