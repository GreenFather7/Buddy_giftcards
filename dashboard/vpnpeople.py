"""Все люди VPN-бота со входа Green Live — раздел people (появился 24.12.2026, только чтение): для рассылок.

По каждому: когда пришёл, когда последний раз заходил (журнал — с 21.12.2026) и подключался к VPN, доходят ли до него
письма (с 17.12.2026), когда кончился пробный, до какого числа подписка (оплаченная или подаренная) и сколько раз платил.
Это точнее, чем считать по оплатам: виден и подаренный срок, и те, кто платил раньше нашей истории.
Вход собирает список раз в 5 минут; читаем все страницы раз в EVERY секунд и пишем только то, что изменилось: весь
список каждый час занял бы базу. Время — в часах бота звёзд, как у остальных рассылок. Имён в списке нет.
"""
import logging
import sqlite3
import time
from collections import namedtuple
from datetime import datetime

from .gptjourney import meta, save_meta
from .gptpeople import _when
from .live import DIGITS, _count

log = logging.getLogger("live")

EVERY = 3600
PAGE = 200
MAX_PAGES = 2000
PAUSE = 0.15               # секунд между страницами: вход не наш, не торопим его
META = "vpn_people"
TIMES = ("registered", "seen", "online", "blocked", "trial_end", "paid_until")
FIELDS = ("registered_at", "last_seen_at", "vpn_online_at", "blocked_at", "trial_ended_at", "paid_until")
COLS = ("user_id",) + TIMES + ("payments",)

SCHEMA = """
CREATE TABLE IF NOT EXISTS vpn_people(
  user_id INTEGER PRIMARY KEY, registered TEXT, seen TEXT, online TEXT, blocked TEXT, trial_end TEXT, paid_until TEXT,
  payments INTEGER NOT NULL DEFAULT 0);
"""

# at — на какой момент вход собрал список: оплаты и действия после него человека уже изменили.
Person = namedtuple("Person", TIMES + ("payments", "at"))


def clean(row, shift):
    """Строка раздела → кортеж по COLS; без Telegram ID или непонятная — None."""
    if not isinstance(row, dict):
        return None
    tg = row.get("telegram_id")
    tg = str(tg) if isinstance(tg, (str, int)) and not isinstance(tg, bool) else ""
    if not DIGITS.match(tg) or int(tg) <= 0:
        return None
    return (int(tg),) + tuple(_when(row.get(f), shift) for f in FIELDS) + (_count(row.get("payments_count")) or 0,)


def fetch(client, shift, pause=PAUSE, stop=None):
    """Все страницы → (строки по COLS, сколько всего у входа, на какой момент список). Прервали — (None, …): половину
    списка не сохраняем. Человек дважды (список сдвинулся по ходу чтения) — берём первую строку."""
    out, seen, offset, total, as_of = [], set(), 0, None, None
    for _ in range(MAX_PAGES):
        if stop is not None and stop.is_set():
            return None, total, as_of
        page = client.read("vpn", "people", limit=PAGE, offset=offset or None)
        if as_of is None:
            total, as_of = _count(page.get("total")), _when(page.get("as_of"), shift)
        rows = page.get("rows") if isinstance(page.get("rows"), list) else []
        for item in (clean(r, shift) for r in rows):
            if item and item[0] not in seen:
                seen.add(item[0])
                out.append(item)
        nxt = page.get("next_offset")
        if not rows or not isinstance(nxt, int) or isinstance(nxt, bool) or nxt <= offset:
            break
        offset = nxt
        if pause:
            time.sleep(pause)
    return out, total, as_of


def save(db, rows, now, total=None, as_of=None):
    """Новых и тех, у кого что-то изменилось, — в базу. → сколько строк записали. Транзакцию закрывает вызывающий."""
    known = {r[0]: r for r in db.execute("SELECT %s FROM vpn_people" % ",".join(COLS))}
    fresh = [r for r in rows if known.get(r[0]) != r]
    db.executemany("INSERT OR REPLACE INTO vpn_people(%s) VALUES(%s)" % (",".join(COLS), ",".join("?" * len(COLS))), fresh)
    save_meta(db, META, {"at": now, "as_of": as_of or now, "rows": len(rows), "total": total})
    return len(fresh)


def load(con):
    """{человек: Person}; списка ещё нет — пусто."""
    when = lambda ts: datetime.fromisoformat(ts) if ts else None   # noqa: E731
    try:
        at = when((meta(con, META) or {}).get("as_of"))
        if at is None:
            return {}
        return {uid: Person(*map(when, times), payments, at) for uid, *times, payments in
                con.execute("SELECT %s FROM vpn_people" % ",".join(COLS))}
    except sqlite3.OperationalError:              # таблицы ещё нет
        return {}
