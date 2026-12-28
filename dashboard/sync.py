"""Фоновая синхронизация с API.

Первый запуск — полная постраничная выгрузка users, invoices, steam_orders бота звёзд.
Дальше — «живой» режим: каждые poll_seconds забираются новые строки и заново
читается окно последних часов, реже — окна в 2, 8 и 35 дней: статусы, прибыль
и возвраты меняются уже после создания строки (совет из справочника API).

Gram-бот и Steam-бот читаются тем же ключом из своих разделов API (/gram, /steam)
после бота звёзд. Их история догружается порциями, уже при работающей странице,
а сбой или закрытый раздел одного бота не мешает ни другому, ни боту звёзд.
"""
import logging
import sqlite3
import threading
import time
import typing

from . import winback
from .client import ApiError, AuthError
from .fast import Fast
from .green import EVERY as GREEN_EVERY, RETRY_LATER as GREEN_LATER, RETRY_SOON as GREEN_SOON
from .store import DATE_COL, FEEDS, USER_TABLES

log = logging.getLogger("sync")

PAGE = 20000
WINBACK_RETRY = 3600   # сбой выбора возвратов — следующая попытка через час
EVENTS_RETRY = 600     # сбой загрузки действий людей — повтор через 10 минут
# (название, глубина окна в часах, как часто перечитывать, секунд)
WINDOWS = (
    ("fast", 3, 0),
    ("2 дня", 48, 10 * 60),
    ("8 дней", 8 * 24, 3 * 3600),
    ("35 дней", 35 * 24, 24 * 3600),
)
SETTINGS_EVERY = 30 * 60
MAIN = "stars"
INVOICES, GAMES = 0, 1       # orders.kind двух таблиц бота звёзд


class Source(typing.NamedTuple):
    """Раздел API другого бота."""
    bot: str
    section: str     # приставка адреса раздела
    title: str       # как назвать бота в подсказке на странице
    orders: str      # таблица заказов в разделе
    save: str        # метод Store, принимающий её строки


SOURCES = (
    Source("gram", "/gram", "Gram-бот", "invoices", "upsert_gram"),
    Source("steam", "/steam", "Steam-бот", "orders", "upsert_steam"),
)
FEED_OF = {feed.bot: feed for feed in FEEDS if feed.bot != MAIN}
BACKFILL_PAGES = 3           # страниц истории на таблицу за проход: продажи бота звёзд не должны ждать
RETRY_SOON = 2 * 60          # пауза после временного сбоя раздела
LOCKED_RETRY = 5             # база занята другой записью — весь проход повторяем через столько секунд
RETRY_LATER = 3600           # пауза, если раздел закрыт или его строки не удалось разобрать
CLOSED = (401, 403, 404)     # раздел выключен или не открыт для ключа


def brief(exc):
    """Причина сбоя API для страницы. Текст ответа API туда не попадает — он остаётся в журнале."""
    return "ответ %s" % exc.status if exc.status else "нет связи"


class Syncer(threading.Thread):
    def __init__(self, store, client, poll_seconds=30, green=None, people=None):
        super().__init__(name="sync", daemon=True)
        self.store = store
        self.client = client
        self.green = green              # вход статистики smartAIbot (None — не настроен)
        self.people = people            # ники и имена покупателей, которых показывает страница
        self._green_next = 0.0
        self._winback_retry = 0.0       # после сбоя выбора возвратов — когда пробовать снова
        self.events = None              # действия людей в ботах (events.Events); None — не собираем
        self._events_retry = 0.0
        self._events_day = None
        self.poll_seconds = poll_seconds
        self.stop_event = threading.Event()
        self.status = {
            "phase": "backfill" if not store.ready else "live",
            "progress": 0.0,
            "step": "",
            "last_ok": 0.0,
            "error": None,
            "bots": {src.bot: {"state": "live" if self._adopted(src) else "wait", "progress": 0.0, "error": None}
                     for src in SOURCES},
            "green": {"state": "off" if green is None else "wait", "error": None},
        }
        self.paused_until = {}     # бот → когда снова спрашивать его раздел после сбоя
        self._window_done = {}
        self._settings_at = 0.0
        self._totals = {}
        self._clock_at = {}
        self._bot_totals = {}
        self.fast = Fast(self)     # новые оплаты — каждые пару секунд, между шагами прохода и в его паузе

    # ---- цикл ------------------------------------------------------------

    def run(self):
        while not self.stop_event.is_set():
            self._rest(self.cycle())

    def _rest(self, pause):
        """Пауза между проходами: новые оплаты продолжаем читать."""
        until = time.time() + pause
        while not self.stop_event.is_set() and time.time() < until:
            self.fast.tick()
            self.stop_event.wait(max(0.0, min(until - time.time(), self.fast.wait())))

    def cycle(self):
        """Один проход синхронизации. Возвращает, сколько секунд ждать до следующего."""
        pause = self.poll_seconds
        self._refresh_green()
        try:
            if self.store.ready and not self.store.lookers_ready:
                started = time.time()
                self.store.fill_lookers()           # один раз после обновления: люди, смотревшие цену, за всю историю
                log.info("люди, смотревшие цену, посчитаны за всю историю за %.1f с", time.time() - started)
            self._refresh_settings()
            if self.store.ready:
                if self.store.apply_paid_rule():
                    log.info("правило оплаты сменилось: отметки и итоги пересчитаны по статусам")
                self._tick()
                self._other_bots()
                self._refresh_people()
                self.fast.tick()
                self._pick_winback()
                self.fast.tick()
                self._pull_events()
            else:
                self._backfill()
            self.status["last_ok"] = time.time()
            self.status["error"] = None
            return pause
        except AuthError as exc:
            self.status["error"] = "Ключ API не принят (%s). Проверьте BUDDY_API_KEY." % exc.status
            log.error("ключ API не принят, пауза")
            pause = 120
        except ApiError as exc:
            self.status["error"] = "API недоступен (%s)" % brief(exc)
            log.warning("ошибка API: %s", exc)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):     # база на секунды занята другой записью (рассылка, кометы проектов): повторим
                log.warning("база занята другой записью — повторю через %d с", LOCKED_RETRY)
                pause = LOCKED_RETRY
            else:
                self.status["error"] = "Сбой синхронизации: %s" % exc
                log.exception("сбой синхронизации")
        except Exception as exc:  # не даём фоновому потоку умереть
            self.status["error"] = "Сбой синхронизации: %s" % exc
            log.exception("сбой синхронизации")
        self.undo()
        return pause

    def _refresh_green(self):
        """Отчёт smartAIbot — раз в несколько минут. Его сбой не трогает остальную синхронизацию."""
        if self.green is None or time.time() < self._green_next:
            return
        try:
            self.store.set_green(self.green.report())
        except AuthError as exc:
            wait, text = GREEN_LATER, "ключ GPT не принят (%s)" % exc.status
            log.error("smartAIbot: ключ не принят, следующая попытка через час")
        except ApiError as exc:
            wait, text = GREEN_SOON, "GPT не отвечает (%s)" % brief(exc)
            log.warning("smartAIbot: %s", exc)
        except Exception:  # фоновый поток не должен умирать из-за чужого отчёта
            wait, text = GREEN_SOON, "сбой чтения отчёта GPT"
            log.exception("smartAIbot: сбой")
            self.undo()
        else:
            self._green_next = time.time() + GREEN_EVERY
            self.status["green"] = {"state": "live", "error": None}
            return
        self._green_next = time.time() + wait
        self.status["green"] = {"state": "error", "error": text}

    def _refresh_people(self):
        """Ники и имена тех, кого показывает страница. Их сбой не мешает оплатам; неверный ключ — как везде."""
        if self.people is None:
            return
        try:
            self.people.refresh(self.client)
        except AuthError:
            raise
        except Exception:  # фоновый поток не должен умирать из-за имён
            log.exception("ники и имена: сбой")

    def _pull_events(self):
        """Действия людей в ботах (events.py) — порциями; сбой не мешает оплатам: повтор через EVENTS_RETRY."""
        if self.events is None or time.time() < self._events_retry:
            return
        now = self.store.now()
        try:
            n = self.events.pull(now, self.fast.tick)
            if self._events_day != now[:10]:
                self.events.cleanup(now)
                self._events_day = now[:10]
        except AuthError:
            raise
        except Exception:  # фоновый поток не должен умирать из-за журнала действий
            self.store.db.rollback()
            self._events_retry = time.time() + EVENTS_RETRY
            log.exception("действия людей: сбой загрузки")
            return
        if n >= 1000:                     # обычный проход — несколько событий: журнал не засоряем
            log.info("действия людей: +%d", n)

    def _pick_winback(self):
        """Раз в день выбирает, кому из покупателей пора напомнить о себе. Сбой не мешает оплатам."""
        if time.time() < self._winback_retry:
            return
        try:
            sender = getattr(self, "sender", None)    # выбираем только для ботов, у которых есть токен
            bots = getattr(sender, "bots", ("stars",)) if sender else ("stars",)
            # Новичок VPN остановился на «Готово». Раньше общего списка: иначе в 10:00 он забрал бы ночных себе, на вечер.
            n = winback.assign_help(self.store.db, self.store.now(), bots)
            n += winback.assign(self.store.db, self.store.now(), bots)
            n += winback.assign_carts(self.store.db, self.store.now(), bots)   # бросил оплату — в течение дня
            n += winback.assign_gift(self.store.db, self.store.now(), bots)    # взял Premium себе — можно и подарить
            n += winback.assign_after(self.store.db, self.store.now(), bots)   # купил 10 минут назад — про друга
        except Exception:  # фоновый поток не должен умирать из-за возвратов
            self.store.db.rollback()
            self._winback_retry = time.time() + WINBACK_RETRY   # не перечитываем все оплаты каждые 30 секунд
            log.exception("возвраты: сбой выбора")
            return
        if n:
            log.info("возвраты: выбрано %d человек", n)
            self.store.bump()
            if self.people is not None:          # рассылка обращается по имени — подтянуть имена выбранных
                day = self.store.now()[:10]
                self.people.want(uid for (uid,) in self.store.db.execute(
                    "SELECT user_id FROM winback WHERE day=? AND control=0 AND variant IS NOT NULL AND sent IS NULL", (day,)))

    def undo(self):
        """Отменяет недописанный проход: иначе строки остались бы записанными, а итоги по ним — нет."""
        try:
            self.store.db.rollback()
        except Exception:
            log.exception("не удалось отменить незавершённый проход")

    def _refresh_settings(self):
        if time.time() - self._settings_at < SETTINGS_EVERY:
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

    def _loaded(self, key):
        return int(self.store.get_meta("bf_rows_" + key, "0"))

    def _load_history(self, table, save, section="", key=None, pages=None, on_page=None):
        """Читает историю таблицы с места, где остановились. True — дочитана до конца.

        pages — сколько страниц можно прочитать за этот вызов (None — сколько потребуется).
        """
        store, key = self.store, key or table
        if store.get_meta("bf_done_" + key) == "1":
            return True
        after, count = int(store.get_meta("bf_after_" + key, "0")), self._loaded(key)
        while not self.stop_event.is_set() and (pages is None or pages > 0):
            cols, rows, nxt = self.client.rows(table, after=after, limit=PAGE, section=section)
            save(cols, rows)
            count += len(rows)
            after = after if nxt is None else nxt
            store.set_meta("bf_after_" + key, after)
            store.set_meta("bf_rows_" + key, count)
            if nxt is None:
                store.set_meta("bf_done_" + key, "1")
            store.db.commit()
            if on_page:
                on_page()
            if nxt is None:
                return True
            pages = None if pages is None else pages - 1
        return False

    def _backfill(self):
        store, st = self.store, self.status
        st["phase"] = "backfill"
        tables = (
            ("users", "пользователи", store.upsert_users),
            ("invoices", "счета и оплаты", lambda cols, rows: store.upsert_invoices(cols, rows, fresh=True)),
            ("steam_orders", "заказы игр", store.upsert_games),
        )
        total = sum(self._totals.get(table, 0) for table, _, _ in tables) or 1

        def progress():
            st["progress"] = min(0.97, sum(self._loaded(table) for table, _, _ in tables) / total)

        for table, title, save in tables:
            st["step"] = title
            if not self._load_history(table, save, on_page=progress):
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

    def _pages(self, table, after, section=""):
        while not self.stop_event.is_set():
            cols, rows, nxt = self.client.rows(table, after=after, limit=PAGE, section=section)
            yield cols, rows
            self.fast.tick()       # страница записана: пока читаем долгие окна, новые оплаты не ждут
            if nxt is None:
                return
            after = nxt

    def _due(self, bot, now):
        """Самое глубокое окно, которому у бота пора обновиться: (часов, названия окон)."""
        hours, due = WINDOWS[0][1], []
        for name, depth, every in WINDOWS:
            if now - self._window_done.get((bot, name), 0) >= every:
                hours = max(hours, depth)
                due.append(name)
        return hours, due

    def _mark(self, bot, due, now):
        for name in due:
            self._window_done[(bot, name)] = now

    def _last_id(self, table):
        return self.store.db.execute("SELECT COALESCE(MAX(id),0) FROM %s" % table).fetchone()[0]

    def _tick(self):
        store = self.store
        now = time.time()
        hours, due = self._due(MAIN, now)

        self.read_users(MAIN)
        # Новые строки, если сервис долго стоял, и окно последних часов.
        start = min(self._last_id("invoices"), self._window_start("invoices", "date", hours))
        for cols, rows in self._pages("invoices", start):
            self._save_orders(store.upsert_invoices, INVOICES, cols, rows)
        for cols, rows in self._pages("steam_orders", self._window_start("games", "created", hours)):
            self._save_orders(store.upsert_games, GAMES, cols, rows)
        self._mark(MAIN, due, now)

    # Страница ответа API и всё, что из неё следует, — одна короткая запись. Пока ждём сеть, база свободна:
    # рассылка и другие потоки пишут в неё несколько раз в секунду.

    def read_users(self, bot, section=""):
        """Люди, пришедшие в бота после последнего известного."""
        for cols, rows in self._pages("users", self._last_id(USER_TABLES[bot]), section):
            self._save_users(bot, cols, rows)

    def _save_users(self, bot, cols, rows):
        store = self.store
        if not rows:
            return
        store.begin()
        days, admins_changed = store.upsert_users(cols, rows, bot=bot)
        if admins_changed and bot == MAIN:
            store.rebuild_all()
        else:
            store.recount_user_days(days, bot)
        store.bump()

    def _save_orders(self, save, kind, cols, rows):
        """save — метод Store, принимающий строки; kind — какие это заказы (orders.kind)."""
        store = self.store
        if not rows:
            return
        store.begin()
        newest = store.newest_sale()
        ids, buyers, days = save(cols, rows)
        if ids:
            late = set(self.fast.days)               # дни оплат, которые записал быстрый ход
            store.derive((), (), buyers, days | late, more={kind: ids})
            if store.newest_sale() != newest:
                store.sold()
            else:
                store.bump()
            self.fast.days -= late
        else:
            store.db.commit()

    # ---- другие боты -------------------------------------------------------

    def is_live(self, bot):
        """История бота загружена, и его раздел сейчас не на паузе после сбоя."""
        return bot == MAIN or (self.store.get_meta("bf_done_bot_" + bot) == "1"
                               and time.time() >= self.paused_until.get(bot, 0))

    def _adopted(self, src):
        return self.store.get_meta("bf_done_bot_" + src.bot) == "1"

    def _note(self, src, state, error=None, progress=1.0):
        """Что страница покажет про бота. Словарь заменяется целиком: его читает веб-поток."""
        bots = dict(self.status["bots"])
        bots[src.bot] = {"state": state, "progress": round(progress, 3), "error": error}
        self.status["bots"] = bots

    def _other_bots(self):
        for src in SOURCES:
            if self.stop_event.is_set() or time.time() < self.paused_until.get(src.bot, 0):
                continue
            try:
                self._bot_clock(src)
                if self._adopted(src):
                    self._bot_tick(src)
                    self._note(src, "live")
                elif self._bot_backfill(src):
                    self._note(src, "live")
                else:
                    self._note(src, "loading", progress=self._bot_progress(src))
            except Exception as exc:  # сбой одного раздела не должен задеть остальные
                self.undo()
                self._bot_failed(src, exc)

    def _bot_failed(self, src, exc):
        if isinstance(exc, sqlite3.OperationalError):
            # База была занята другой записью (кометы проектов, Buddy Pay, люди) — это на секунды, а не на час.
            wait, text = RETRY_SOON, "база была занята, повторю через 2 минуты"
            log.warning("%s: база занята (%s), повтор через 2 минуты", src.title, exc)
        elif not isinstance(exc, ApiError):
            wait, text = RETRY_LATER, "не удалось разобрать данные (%s)" % exc
            log.exception("%s: сбой загрузки", src.title)
        elif exc.status in CLOSED:
            wait, text = RETRY_LATER, "раздел API закрыт для ключа или выключен (%s)" % exc.status
            log.warning("%s: раздел API закрыт (%s), следующая попытка через час", src.title, exc.status)
        else:
            wait, text = RETRY_SOON, "API не отвечает (%s)" % brief(exc)
            log.warning("%s: ошибка API: %s", src.title, exc)
        self.paused_until[src.bot] = time.time() + wait
        self._note(src, "error", "%s не обновляется: %s" % (src.title, text), self._bot_progress(src))

    def _bot_clock(self, src):
        """Часы раздела и размер его таблиц — раз в полчаса.

        Сдвиг часов применяется к строкам в момент чтения: уже загруженные строки не пересчитываются.
        """
        if time.time() - self._clock_at.get(src.bot, 0) < SETTINGS_EVERY:
            return
        schema = self.client.get(src.section + "/schema", guard=False)
        if schema.get("server_time"):
            self.store.set_bot_time(src.bot, schema["server_time"])
        tables = schema.get("tables") or {}
        self._bot_totals[src.bot] = sum((tables.get(name) or {}).get("approx_rows") or 0
                                        for name in ("users", src.orders))
        self.store.db.commit()
        self._clock_at[src.bot] = time.time()

    def _bot_keys(self, src):
        # С приставкой: «steam» + «orders» иначе совпало бы с таблицей steam_orders самого бота звёзд.
        return ["bot_%s_%s" % (src.bot, table) for table in ("users", src.orders)]

    def _bot_progress(self, src):
        if self._adopted(src):
            return 1.0
        total = self._bot_totals.get(src.bot) or 1
        return min(0.97, sum(self._loaded(key) for key in self._bot_keys(src)) / total)

    def _bot_backfill(self, src):
        """Первая загрузка другого бота — порциями. True — история загружена и вошла в итоги."""
        store = self.store
        saves = (
            ("users", lambda cols, rows: store.upsert_users(cols, rows, bot=src.bot)),
            (src.orders, getattr(store, src.save)),
        )
        for (table, save), key in zip(saves, self._bot_keys(src)):
            if not self._load_history(table, save, src.section, key, BACKFILL_PAGES):
                return False
        store.adopt_bot(src.bot)
        store.set_meta("bf_done_bot_" + src.bot, "1")
        store.bump()
        log.info("%s: история загружена", src.title)
        return True

    def _bot_tick(self, src):
        store, feed = self.store, FEED_OF[src.bot]
        now = time.time()
        hours, due = self._due(src.bot, now)

        self.read_users(src.bot, src.section)
        start = self._window_start(feed.table, DATE_COL[feed.shape], hours)
        for cols, rows in self._pages(src.orders, start, src.section):
            self._save_orders(getattr(store, src.save), feed.kind, cols, rows)
        self._mark(src.bot, due, now)
