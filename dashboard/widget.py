"""Виджет статистики на айфоне (через приложение Scriptable, сам виджет — static/scriptable.js).

Владелец в статистике копирует текст виджета с одноразовым кодом. Телефон при первом запуске меняет код на свой
ключ и хранит его в защищённом хранилище iOS. Ключ открывает только /api/widget — суммы дня, без покупателей.
В базе лежат только отпечатки кода и ключа; отпечаток зависит от пароля, поэтому смена пароля отключает и виджеты.
"""
import secrets
import sqlite3
import threading
import time

from .live import in_rub

CODE_LIFE = 86400         # сколько живёт неиспользованный код
CODES_KEPT = 5            # и сколько последних таких кодов работает: окно «Виджет» каждый раз готовит новый
MAX_PHONES = 20
CODE_PREFIX, KEY_PREFIX = "wcode-", "wkey-"
TEXT_MAX = 80             # длиннее ни кода, ни ключа не бывает
SEEN_STEP = 300           # «обновлялся» записывается не чаще раза в 5 минут
PROJECTS = (("ai", "GPT"), ("vpn", "VPN"), ("pro", "Pro"))
DAY_FIGURES = ("orders", "avg", "profit", "new_buyers")

SCHEMA = """
CREATE TABLE IF NOT EXISTS widgets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT,
  code_exp INTEGER,
  key TEXT UNIQUE,
  created INTEGER NOT NULL,
  seen INTEGER
)"""


def _now(now):
    return int(time.time() if now is None else now)


class Widgets:
    """Подключённые телефоны в той же базе, через своё соединение. fingerprint — отпечаток кода или ключа."""

    def __init__(self, db_path, fingerprint):
        self._db = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
        self._db.execute(SCHEMA)
        self._db.commit()
        self._lock = threading.Lock()
        self._fingerprint = fingerprint

    def close(self):
        self._db.close()

    def new_code(self, now=None):
        """Одноразовый код для текста виджета. Телефонов подключено слишком много — ValueError."""
        now, code = _now(now), CODE_PREFIX + secrets.token_urlsafe(18)
        with self._lock, self._db:
            if self._db.execute("SELECT COUNT(*) FROM widgets WHERE key IS NOT NULL").fetchone()[0] >= MAX_PHONES:
                raise ValueError("Подключено уже %d телефонов — отключите лишние" % MAX_PHONES)
            self._db.execute("INSERT INTO widgets(code, code_exp, created) VALUES(?,?,?)",
                             (self._fingerprint(code), now + CODE_LIFE, now))
            self._db.execute("DELETE FROM widgets WHERE key IS NULL AND (code_exp<? OR id NOT IN "
                             "(SELECT id FROM widgets WHERE key IS NULL ORDER BY id DESC LIMIT ?))", (now, CODES_KEPT))
            self._db.commit()
        return code

    def exchange(self, code, now=None):
        """Код из текста виджета → ключ этого телефона; код уже использован, устарел или чужой — None."""
        if not isinstance(code, str) or not code.startswith(CODE_PREFIX) or len(code) > TEXT_MAX:
            return None
        now, key = _now(now), KEY_PREFIX + secrets.token_urlsafe(24)
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE widgets SET code=NULL, code_exp=NULL, key=?, created=?, seen=? WHERE code=? AND code_exp>=?",
                (self._fingerprint(key), now, now, self._fingerprint(code), now))
            self._db.commit()
        return key if cur.rowcount else None

    def check(self, key, now=None):
        """Подходит ли ключ телефона (заодно отмечает, что виджет обновлялся)."""
        if not isinstance(key, str) or not key.startswith(KEY_PREFIX) or len(key) > TEXT_MAX:
            return False
        now = _now(now)
        with self._lock, self._db:
            row = self._db.execute("SELECT id, seen FROM widgets WHERE key=?", (self._fingerprint(key),)).fetchone()
            if row and now - (row[1] or 0) >= SEEN_STEP:
                self._db.execute("UPDATE widgets SET seen=? WHERE id=?", (now, row[0]))
                self._db.commit()
        return row is not None

    def remove(self, phone_id):
        with self._lock, self._db:
            cur = self._db.execute("DELETE FROM widgets WHERE id=? AND key IS NOT NULL", (phone_id,))
            self._db.commit()
        return cur.rowcount > 0

    def listing(self):
        with self._lock:
            rows = self._db.execute("SELECT id, created, seen FROM widgets WHERE key IS NOT NULL ORDER BY id").fetchall()
        return [{"id": pid, "created": created, "seen": seen} for pid, created, seen in rows]

    def manage(self, body):
        """Действие владельца из окна «Виджет»: (код ответа, ответ)."""
        action, phone = (body or {}).get("action"), (body or {}).get("id")
        if action == "new":
            try:
                return 200, {"ok": True, "code": self.new_code()}
            except ValueError as exc:
                return 400, {"error": str(exc)}
        if action != "remove" or not isinstance(phone, int) or isinstance(phone, bool):
            return 400, {"error": "неверный запрос"}
        return (200, {"ok": True}) if self.remove(phone) else (404, {"error": "этот телефон уже отключён"})


def summary(live):
    """Цифры виджета из ответа главного экрана (/api/live): те же суммы, что под счётчиком, и ничего о людях."""
    projects = live.get("projects") or {}
    rub = projects.get("rub") or {}
    pace, extra = live["pace"], rub.get("pace") or {}

    def total(part, key):
        return None if part is None else round(part["rub"] + rub.get(key, 0))

    def pair(same, whole, name):
        return None if whole is None else {"same": total(same, name + "_same"), "day": total(whole, name)}

    def hours(name):
        mine, theirs = pace.get(name), extra.get(name) or [0] * 24
        return None if mine is None else [round(a + b) for a, b in zip(mine, theirs)]

    usual = live.get("usual")
    today = projects.get("today") or {}
    return {
        "now": live["now"], "today": total(live["today"], "today"),
        "yesterday": pair(live["yesterday_same_time"], live["yesterday"], "yesterday"),
        "week": pair(live["week_same_time"], live["week"], "week"),
        "usual": usual and {"same": usual["same"], "day": usual["day"]},
        "pace": {"today": hours("today"), "week": hours("week")},
        "projects": [["Звёзды", live["today"]["rub"]]] + [
            [title, round(in_rub(today[key], projects["star_rub"]))] for key, title in PROJECTS if key in today],
        "day": {key: live["day"][key] for key in DAY_FIGURES},
    }
