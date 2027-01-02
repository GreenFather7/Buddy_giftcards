"""Ники и имена покупателей (из API ботов, /people) и их аватарки (из Telegram по нику).

Ники и имена в API есть только в /people по известному Telegram ID — в /data их нет. Поэтому статистика
спрашивает их сама и только для тех, кого показывает: страница отмечает, кого не хватает, а обновление
данных забирает их пачками по 200 (сначала у бота звёзд, ненайденных — у Gram- и Steam-бота) и хранит
в своей базе. Ник может смениться — через сутки спрашиваем заново. В журнал имена и ники не пишутся.

Аватарка — открытое фото профиля с t.me/i/userpic по нику. У кого ника или открытого фото нет, страница
показывает первую букву имени. Картинки хранятся в базе статистики и отдаются со своего адреса."""
import logging
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .client import ApiError, AuthError

log = logging.getLogger("people")

SECTIONS = ("", "/gram", "/steam")   # бот звёзд, Gram-бот, Steam-бот
BATCH = 200                          # столько ID API принимает за раз
PER_CYCLE = 600                      # не больше стольких людей за одно обновление
STALE = 86400                        # ник может смениться — спрашиваем заново через сутки
NAME_MAX = 64
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{4,32}$")

AVATAR_URL = "https://t.me/i/userpic/160/%s.jpg"
AVATAR_HOSTS = ("t.me", "telesco.pe")   # куда можно уйти по перенаправлению (и их поддомены)
AVATAR_STALE = 3 * 86400
AVATAR_MAX = 256 * 1024
AVATAR_TIMEOUT = 8
AVATAR_PARALLEL = 4

SCHEMA = """
CREATE TABLE IF NOT EXISTS people(user_id INTEGER PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL DEFAULT '', search TEXT NOT NULL DEFAULT '', fetched INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS avatars(user_id INTEGER PRIMARY KEY, username TEXT NOT NULL, img BLOB,
  fetched INTEGER NOT NULL);
"""


def clean(row):
    """Строка ответа /people → (user_id, username, name); непонятная строка — None."""
    if not isinstance(row, dict):
        return None
    uid = row.get("user_id")
    if isinstance(uid, str) and uid.isdigit():
        uid = int(uid)
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        return None
    username = row.get("username")
    username = username if isinstance(username, str) and USERNAME_RE.match(username) else ""
    name = row.get("name")
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in name).split())[:NAME_MAX] \
        if isinstance(name, str) else ""
    return uid, username, name


def _now(now):
    return int(time.time() if now is None else now)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправления — только по https и только на адреса Telegram."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in AVATAR_HOSTS):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_avatar(username, opener=None):
    """Фото профиля по нику: JPEG или None (фото нет или оно скрыто). Нет связи — OSError."""
    if not USERNAME_RE.match(username or ""):
        return None
    opener = opener or urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(AVATAR_URL % username, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with opener.open(req, timeout=AVATAR_TIMEOUT) as resp:
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
            body = resp.read(AVATAR_MAX + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308, 403, 404, 410):
            return None
        raise
    if ctype != "image/jpeg" or len(body) > AVATAR_MAX or not body.startswith(b"\xff\xd8"):
        return None
    return body


class People:
    """Кто есть кто: ник и имя по Telegram ID. Своё соединение с базой статистики."""

    def __init__(self, db_path, fetch=fetch_avatar):
        self._db = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()
        self._lock = threading.Lock()
        self._fetch = fetch
        self._known = {uid: (username, name, fetched) for uid, username, name, fetched
                       in self._db.execute("SELECT user_id, username, name, fetched FROM people")}
        self._wanted = set()
        self._avatar_locks = {}
        self._parallel = threading.BoundedSemaphore(AVATAR_PARALLEL)
        self.version = 0                  # меняется, когда узнали новых — страница обновит ответы

    def close(self):
        self._db.close()

    # ---- для страницы ----------------------------------------------------

    def who(self, uid, now=None):
        """{"name", "username"} или None, если ещё не знаем (тогда спросим при следующем обновлении)."""
        try:
            uid = int(uid)
        except (TypeError, ValueError):
            return None
        now = _now(now)
        with self._lock:
            known = self._known.get(uid)
            if known is None or now - known[2] >= STALE:
                self._wanted.add(uid)
        if not known or not (known[0] or known[1]):
            return None
        return {"name": known[1], "username": known[0]}

    def attach(self, rows, now=None):
        """Копии строк с полем who (ник и имя), где они уже известны."""
        out = []
        for row in rows:
            who = self.who(row.get("user_id"), now)
            out.append(dict(row, who=who) if who else row)
        return out

    def want(self, uids, now=None):
        """Попросить имена этих людей (рассылка обращается по имени): кого ещё не знаем или знаем давно."""
        now = _now(now)
        with self._lock:
            for uid in uids:
                known = self._known.get(int(uid))
                if known is None or now - known[2] >= STALE:
                    self._wanted.add(int(uid))

    # ---- для обновления данных -------------------------------------------

    def take(self, limit=PER_CYCLE):
        with self._lock:
            ids = sorted(self._wanted)[:limit]
            self._wanted.difference_update(ids)
        return ids

    def save(self, found, asked, now=None):
        """found: {uid: (username, name)}; кого спрашивали и не нашли — запоминаем пустым, чтобы не спрашивать снова."""
        now = _now(now)
        rows = []
        for uid in asked:
            username, name = found.get(uid, ("", ""))
            rows.append((uid, username, name, " ".join((name.lower(), username.lower())).strip(), now))
        if not rows:
            return
        with self._lock, self._db:
            changed = any(self._known.get(r[0], (None, None))[:2] != (r[1], r[2]) for r in rows)
            self._db.executemany(
                "INSERT INTO people(user_id, username, name, search, fetched) VALUES(?,?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, name=excluded.name, "
                "search=excluded.search, fetched=excluded.fetched", rows)
            self._db.commit()
            for uid, username, name, _, fetched in rows:
                self._known[uid] = (username, name, fetched)
            if changed:
                self.version += 1

    def refresh(self, client, now=None):
        """Спрашивает у ботов тех, кого не хватает странице. Сбой API — вернём их в очередь (ключ — выше)."""
        asked = self.take()
        if not asked:
            return 0
        found, pending = {}, list(asked)
        for section in SECTIONS:
            try:
                self._ask(client, section, pending, found)
            except (AuthError, ApiError) as exc:
                if section == "":
                    # Бот звёзд не ответил — спросим всех снова в следующий раз. Ключ не принят — решает обновление.
                    self._requeue(asked)
                    if isinstance(exc, AuthError):
                        raise
                    log.warning("ники и имена: API не ответил (%s)", exc.status or "нет связи")
                    return 0
                log.warning("ники и имена: раздел %s не ответил (%s)", section, exc.status or "нет связи")
                continue                 # сбой раздела другого бота не мешает остальным
            pending = [uid for uid in pending if uid not in found]
            if not pending:
                break
        self.save(found, asked, now)
        return len(found)

    @staticmethod
    def _ask(client, section, ids, found):
        for i in range(0, len(ids), BATCH):
            rows = client.get(section + "/people", {"ids": ",".join(map(str, ids[i:i + BATCH]))}, guard=not section)
            for row in rows if isinstance(rows, list) else ():
                item = clean(row)
                if item and item[0] not in found:
                    found[item[0]] = item[1:]

    def _requeue(self, ids):
        with self._lock:
            self._wanted.update(ids)

    # ---- аватарки ----------------------------------------------------------

    def avatar(self, uid, now=None):
        """JPEG аватарки или None (нет ника, фото скрыто, Telegram не ответил)."""
        now = _now(now)
        with self._lock:
            known = self._known.get(uid)
            username = known[0] if known else ""
            if not username:
                return None
            row = self._db.execute("SELECT username, img, fetched FROM avatars WHERE user_id=?", (uid,)).fetchone()
            gate = self._avatar_locks.setdefault(uid, threading.Lock())
        if row and row[0] == username and now - row[2] < AVATAR_STALE:
            return row[1]
        with gate, self._parallel:
            with self._lock:      # пока ждали, картинку мог скачать соседний запрос
                again = self._db.execute("SELECT username, img, fetched FROM avatars WHERE user_id=?", (uid,)).fetchone()
            if again and again[0] == username and now - again[2] < AVATAR_STALE:
                return again[1]
            try:
                img = self._fetch(username)
            except (OSError, ValueError):
                return row[1] if row and row[0] == username else None   # нет связи — отдадим старую, если была
            with self._lock, self._db:
                self._db.execute(
                    "INSERT INTO avatars(user_id, username, img, fetched) VALUES(?,?,?,?) "
                    "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, img=excluded.img, "
                    "fetched=excluded.fetched", (uid, username, img, now))
                self._db.commit()
                if len(self._avatar_locks) > 5000:
                    self._avatar_locks.clear()
            return img
