"""Быстрый ход: оплата — на странице через пару секунд после выдачи, не дожидаясь обычного прохода синхронизации.

Обычный проход (sync.py) перечитывает по три часа каждой таблицы и занимает с паузой около 40 секунд. Между его
шагами и всю его паузу читаем только последние минуты и записываем только заказы, которые бот уже выдал, а у нас
они ещё не отмечены. Остальное — неоплаченные счета, прибыль, возвраты, попытки покупки — дело обычного прохода.

Окно короткое, чтобы не нагружать API бота; если выдача встала в очередь (наплыв покупателей), оно растягивается до
самого старого оплаченного и ещё не выданного заказа. Чем дольше отвечает API, тем реже спрашиваем.
Всё идёт в потоке синхронизации: одно соединение с базой и общий счёт запросов к API.
"""
import logging
import sqlite3
import time
import typing

from .client import ApiError, AuthError
from .store import DATE_COL, FEEDS, GAME_PAID, PAID_STATUSES, USER_TABLES

log = logging.getLogger("fast")

RETRY = 60                 # пауза после сбоя: обычный проход тем временем работает
RETRY_CLOSED = 3600        # раздел закрыт для ключа
RETRY_LOCKED = 5           # база занята другой записью — это на секунды
SHARE = 5                  # запрос длился N секунд — следующий не раньше чем через N × SHARE
WAITING_MINUTES = 60       # дольше оплаченный заказ ждёт только на ручной проверке — его увидит обычный проход
PAID = {"invoices": PAID_STATUSES, "games": GAME_PAID}
WAITING = {"PAYMENT COMPLETED", "PROCESSING", "TRANSACTION_COMPLETED"}    # деньги пришли, выдача ещё идёт
PAGE = 20000


class Lane(typing.NamedTuple):
    """Одна таблица заказов: где её читать, как часто и сколько последних минут."""
    kind: int        # orders.kind
    section: str     # приставка адреса раздела API
    table: str       # таблица в разделе
    save: str        # метод Store, принимающий её строки
    every: int       # секунд между чтениями
    minutes: int


LANES = (
    Lane(0, "", "invoices", "upsert_invoices", 2, 10),        # звёзды, Premium, подарки — почти все продажи
    Lane(1, "", "steam_orders", "upsert_games", 10, 30),
    Lane(2, "/gram", "invoices", "upsert_gram", 10, 30),
    Lane(3, "/steam", "orders", "upsert_steam", 10, 30),
)
FEED_OF = {feed.kind: feed for feed in FEEDS}


class Fast:
    def __init__(self, syncer):
        self.syncer = syncer
        self.days = set()          # дни новых оплат: попытки покупки за них пересчитает обычный проход
        self._next = {}            # Lane.kind → когда читать снова
        self._waiting = {}         # Lane.kind → {номер оплаченного, но ещё не выданного заказа: когда увидели}
        self._busy = False

    def wait(self):
        """Сколько секунд до ближайшего чтения."""
        if not self.syncer.store.ready:
            return RETRY
        return max(0.1, min(self._next.get(lane.kind, 0) for lane in LANES) - time.time())

    def tick(self):
        """Прочитать таблицы, которым пора. Свои сбои — в журнал: обычному проходу они не мешают."""
        if self._busy or not self.syncer.store.ready:
            return
        self._busy = True          # чтение новых людей идёт теми же страницами, между которыми зовут и нас
        try:
            for lane in LANES:
                if time.time() >= self._next.get(lane.kind, 0):
                    self._next[lane.kind] = time.time() + self._run(lane)
        finally:
            self._busy = False

    def _run(self, lane):
        """Прочитать одну таблицу. → через сколько секунд читать её снова."""
        bot = FEED_OF[lane.kind].bot
        if not self.syncer.is_live(bot):
            return lane.every
        began = time.time()
        try:
            self._read(lane)
            return max(lane.every, SHARE * (time.time() - began))
        except AuthError as exc:
            log.warning("%s: доступ закрыт (%s)", bot, exc.status)
            return RETRY_CLOSED if lane.section else RETRY
        except ApiError as exc:
            log.warning("%s: API не ответил (%s)", bot, exc.status)
            return RETRY
        except sqlite3.OperationalError as exc:
            self.syncer.undo()
            log.warning("%s: база занята (%s)", bot, exc)
            return RETRY_LOCKED
        except Exception:          # поток синхронизации не должен умирать
            self.syncer.undo()
            log.exception("%s: сбой быстрого чтения", bot)
            return RETRY

    def _read(self, lane):
        store, feed = self.syncer.store, FEED_OF[lane.kind]
        start = self._start(lane, feed)
        cols, rows, _ = self.syncer.client.rows(lane.table, after=start, limit=PAGE, section=lane.section, patient=False)
        at, status, buyer = cols.index("id"), cols.index("status"), cols.index("user_id")

        def is_in(row, statuses):
            return (row[status] or "").strip().upper() in statuses
        seen = self._waiting.get(lane.kind, {})
        self._waiting[lane.kind] = {r[at]: seen.get(r[at], time.time()) for r in rows if is_in(r, WAITING)}
        known = {i for (i,) in store.db.execute("SELECT id FROM %s WHERE id>? AND paid=1" % feed.table, (start,))}
        fresh = [r for r in rows if is_in(r, PAID[feed.shape]) and r[at] not in known]
        if not fresh:
            return
        self._meet({r[buyer] for r in fresh}, feed.bot, lane.section)
        store.begin()
        ids, buyers, days = getattr(store, lane.save)(cols, fresh)
        store.derive((), (), buyers, (), more={lane.kind: ids})
        store.sold()
        self.days |= days

    def _start(self, lane, feed):
        """Номер, после которого читать: заказы последних минут и все, что оплачены и ждут выдачи."""
        db = self.syncer.store.db
        first = db.execute("SELECT MIN(id) FROM %s WHERE %s >= datetime(?, ?)" % (feed.table, DATE_COL[feed.shape]),
                           (self.syncer.store.now(), "-%d minutes" % lane.minutes)).fetchone()[0]
        if first is None:          # тихий час: только то, чего у нас ещё нет
            first = db.execute("SELECT COALESCE(MAX(id),0) FROM %s" % feed.table).fetchone()[0] + 1
        old = time.time() - WAITING_MINUTES * 60
        return max(0, min([first] + [i for i, at in self._waiting.get(lane.kind, {}).items() if at > old]) - 1)

    def _meet(self, buyers, bot, section):
        """Покупатель пришёл только что и у нас его ещё нет: сначала он, иначе оплата останется без метки рекламы."""
        find = "SELECT 1 FROM %s WHERE user_id=?" % USER_TABLES[bot]
        if any(self.syncer.store.db.execute(find, (uid,)).fetchone() is None for uid in buyers):
            self.syncer.read_users(bot, section)
