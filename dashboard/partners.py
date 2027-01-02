"""Партнёры: вход в статистику по личной ссылке вместо пароля.

Владелец (вошёл паролем) добавляет партнёра и получает ссылку-приглашение. Ссылка срабатывает один раз:
партнёр открывает её, и этот браузер помнит вход, как после пароля. Для другого устройства — новая ссылка.
Удалённый партнёр сразу теряет вход на всех устройствах. Партнёры видят всё, что владелец,
кроме самого списка партнёров.

Код приглашения хранится только как отпечаток (sha256): по базе ссылку не восстановить."""
import hashlib
import secrets
import sqlite3
import threading
import time

INVITE_DAYS = 7          # сколько живёт неоткрытая ссылка
NAME_MAX = 40
MAX_PARTNERS = 50
CODE_PREFIX = "inv-"
CODE_MAX = 64
SEEN_STEP = 300          # «был в статистике» записывается не чаще раза в 5 минут

SCHEMA = """
CREATE TABLE IF NOT EXISTS partners(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  nonce TEXT NOT NULL,
  created INTEGER NOT NULL,
  invite TEXT,
  invite_exp INTEGER,
  devices INTEGER NOT NULL DEFAULT 0,
  seen INTEGER
)"""


def clean_name(raw):
    """Имя партнёра одной строкой без управляющих знаков, не длиннее NAME_MAX. Пустое — ValueError."""
    if not isinstance(raw, str):
        raise ValueError("Напишите имя партнёра")
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in raw).split())[:NAME_MAX].strip()
    if not text:
        raise ValueError("Напишите имя партнёра")
    return text


def _digest(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _now(now):
    return int(time.time() if now is None else now)


class Partners:
    """Список партнёров в той же базе, что и статистика, через своё соединение."""

    def __init__(self, db_path):
        self._db = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
        self._db.execute(SCHEMA)
        self._db.commit()
        self._lock = threading.Lock()
        rows = self._db.execute("SELECT id, nonce, name FROM partners").fetchall()
        self._nonces = {pid: nonce for pid, nonce, _ in rows}
        self._names = {pid: name for pid, _, name in rows}
        self._seen = {}

    def close(self):
        self._db.close()

    def _invite(self, now):
        code = CODE_PREFIX + secrets.token_urlsafe(18)
        return code, _digest(code), now + INVITE_DAYS * 86400

    def add(self, name, now=None):
        """Новый партнёр и его первая ссылка: {id, name, code}. Плохое имя или лишний партнёр — ValueError."""
        name, now = clean_name(name), _now(now)
        code, digest, exp = self._invite(now)
        nonce = secrets.token_hex(16)
        with self._lock, self._db:
            if len(self._nonces) >= MAX_PARTNERS:
                raise ValueError("Партнёров уже %d — удалите кого-нибудь" % MAX_PARTNERS)
            cur = self._db.execute(
                "INSERT INTO partners(name, nonce, created, invite, invite_exp) VALUES(?,?,?,?,?)",
                (name, nonce, now, digest, exp))
            self._db.commit()
            pid = cur.lastrowid
            self._nonces[pid], self._names[pid] = nonce, name
        return {"id": pid, "name": name, "code": code}

    def new_link(self, pid, now=None):
        """Новая ссылка партнёру (прежняя неоткрытая перестаёт работать). Нет такого партнёра — None."""
        code, digest, exp = self._invite(_now(now))
        with self._lock, self._db:
            cur = self._db.execute("UPDATE partners SET invite=?, invite_exp=? WHERE id=?", (digest, exp, pid))
            self._db.commit()
            if not cur.rowcount:
                return None
            return {"id": pid, "name": self._names.get(pid), "code": code}

    def remove(self, pid):
        """Удаляет партнёра: его входы перестают действовать сразу. Возвращает имя или None."""
        with self._lock, self._db:
            cur = self._db.execute("DELETE FROM partners WHERE id=?", (pid,))
            self._db.commit()
            self._nonces.pop(pid, None)
            self._seen.pop(pid, None)
            name = self._names.pop(pid, None)
            return name if cur.rowcount else None

    def redeem(self, code, now=None):
        """Открывает ссылку и гасит её. Возвращает номер партнёра; ссылки нет, она открыта или устарела — None."""
        if not isinstance(code, str) or not code.startswith(CODE_PREFIX) or not 10 < len(code) <= CODE_MAX:
            return None
        now = _now(now)
        with self._lock, self._db:
            row = self._db.execute("SELECT id, invite_exp FROM partners WHERE invite=?", (_digest(code),)).fetchone()
            if not row or row[1] < now:
                return None
            self._db.execute("UPDATE partners SET invite=NULL, invite_exp=NULL, devices=devices+1, seen=? WHERE id=?",
                             (now, row[0]))
            self._db.commit()
            self._seen[row[0]] = now
            return row[0]

    def nonce(self, pid):
        """Секрет партнёра для подписи его входа. Удалён — None, и все его входы недействительны."""
        with self._lock:
            return self._nonces.get(pid)

    def name(self, pid):
        with self._lock:
            return self._names.get(pid)

    def touch(self, pid, now=None):
        """Отмечает, что партнёр смотрит статистику."""
        now = _now(now)
        with self._lock, self._db:
            if pid not in self._nonces or now - self._seen.get(pid, 0) < SEEN_STEP:
                return
            self._seen[pid] = now
            self._db.execute("UPDATE partners SET seen=? WHERE id=?", (now, pid))
            self._db.commit()

    def listing(self, now=None):
        """Партнёры для владельца: имя, сколько ссылок открыто, когда был, ждёт ли неоткрытая ссылка."""
        now = _now(now)
        with self._lock:
            rows = self._db.execute(
                "SELECT id, name, created, invite_exp, devices, seen FROM partners ORDER BY id").fetchall()
        return [{"id": pid, "name": name, "created": created, "devices": devices, "seen": seen,
                 "waiting": bool(exp and exp >= now), "link_until": exp if exp and exp >= now else None}
                for pid, name, created, exp, devices, seen in rows]
