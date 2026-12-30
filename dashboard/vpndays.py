"""Дни VPN в подарок: начисляем сами через метод «начислить дни» VPN-бота (с 29.12.2026), до письма о них.

Письмо обещает только то, что уже включено, поэтому сначала дни, потом письмо (sender._gift). Метка акции срабатывает
для человека один раз: оборвалась связь — повторяем с той же меткой, и лишних дней не будет. Каждое начисление заранее
записываем в vpn_days: видно, кому, сколько и по какой акции, даже если ответ не пришёл.

Ключ — отдельный, пишущий (`install.sh days-key`), только в заголовке запроса: в журнал и ошибки не попадает. Ключ не
приняли — больше не стучимся, пока службу не перезапустят с новым.
"""
import http.client
import json
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from . import vpngroups as vg
from .client import ApiError, AuthError

FMT = "%Y-%m-%d %H:%M:%S"
MAX_DAYS = 30                      # владелец, 28.12.2026: месяц — потолок того, что дарим одному человеку, за все акции
DAY_CAP = 900                      # начислений в сутки: у самого метода предел 1000
LEFT_MIN = 1                       # письмо говорит «дни уже включены»: осталось меньше суток — это неправда
LABEL = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
OPEN_META = "vpn_days"             # 'on' — ключ задан и его принимают: можно выбирать людей на подарок

# Группа рассылки → (метка акции, сколько дней). Новая акция — новая метка: старая тем же людям ничего не добавит.
GIFTS = {vg.WEEK: ("week_2026_12", 7)}
MONTH = ("month_2026_12", 30)      # второй месяц: не до письма, а после оплаты (vpnmonth.py)

SCHEMA = """
CREATE TABLE IF NOT EXISTS vpn_days(
  user_id INTEGER NOT NULL, label TEXT NOT NULL, days INTEGER NOT NULL, state TEXT NOT NULL, at TEXT NOT NULL,
  until TEXT, created INTEGER, error TEXT, told TEXT, PRIMARY KEY(user_id, label)) WITHOUT ROWID;
"""
COLUMNS = {"told": "TEXT"}         # добавлены позже (store.py): когда написали, что второй месяц включён
ASKED, GIVEN, REFUSED = "asked", "given", "refused"      # спросили, а ответа (ещё) нет · начислено · отказ


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class DaysClient:
    def __init__(self, url, key, timeout=15):
        if not url.startswith("https://"):
            raise ValueError("адрес начисления дней — только https")
        self.url, self._key, self.timeout = url, key, timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def grant(self, uid, days, label):
        """Начислить дни. → (до какого времени теперь доступ, UTC, создан ли он сейчас). Повтор с той же меткой дней не
        добавляет и отвечает тем же. Отказ — AuthError (ключ) или ApiError (status 0 — ответа нет, могло и начислиться)."""
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
            raise ValueError("дней — от 1 до %d" % MAX_DAYS)
        if not LABEL.fullmatch(label) or int(uid) <= 0:
            raise ValueError("метка или человек не те")
        req = urllib.request.Request(self.url, method="POST", data=json.dumps(
            {"telegram_id": int(uid), "days": days, "label": label}).encode("utf-8"), headers={
                "Authorization": "Bearer " + self._key, "Content-Type": "application/json", "Accept": "application/json",
                "User-Agent": "buddy-dashboard/1.0"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = resp.read(100_000)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthError(exc.code, "ключ начисления дней не принят") from None
            raise ApiError(exc.code, "начисление дней ответило %s" % exc.code) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            raise ApiError(0, "нет связи с начислением дней: %s" % type(exc).__name__) from None
        try:
            out = json.loads(body.decode("utf-8"))
        except ValueError:
            out = None
        until = out.get("expiry_at") if isinstance(out, dict) else None
        if not isinstance(out, dict) or out.get("ok") is not True or not isinstance(until, str) or not STAMP.fullmatch(until):
            raise ApiError(0, "начисление дней ответило непонятно")
        return datetime.strptime(until[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc), out.get("created") is True


def set_open(db, ready):
    """Отметка для выбора людей: есть ли чем начислять. Сохраняет вызывающий."""
    db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (OPEN_META, "on" if ready else "off"))


def left(con, group=vg.WEEK):
    """Скольким ещё можно подарить в первой части (vg.QUOTA): дальше — только после её итогов. Считаем начисления, а не
    письма: подарок уходит раньше письма, а заблокировавшим бота дней не даём."""
    given = con.execute("SELECT COUNT(*) FROM vpn_days WHERE label=? AND state<>?", (GIFTS[group][0], REFUSED)).fetchone()[0]
    return max(0, vg.QUOTA[group] - given)


def owed(con, t, group=vg.WEEK):
    """Кому дни начислены (или спрошены, а ответа нет), а письмо о них так и не ушло: {человек: ещё не поздно ли написать}."""
    try:
        rows = con.execute("SELECT user_id, until FROM vpn_days d WHERE label=? AND state<>? AND NOT EXISTS(SELECT 1 FROM winback w "
                           "WHERE w.user_id=d.user_id AND w.reason=? AND w.sent IS NOT NULL)", (GIFTS[group][0], REFUSED, group)).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {uid: end is None or datetime.strptime(end, FMT) - t >= timedelta(days=LEFT_MIN) for uid, end in rows}


def ready(con, group):
    """Для каких «товаров» группы подарок можно обещать: есть ключ, и текст одобрен."""
    try:
        if con.execute("SELECT value FROM meta WHERE key=?", (OPEN_META,)).fetchone() != ("on",):
            return set()
        return {product for product, in con.execute("SELECT product FROM wb_variants WHERE grp=? AND status='active'", (group,))}
    except sqlite3.OperationalError:              # таблиц рассылки ещё нет
        return set()


def is_open(con, group=vg.WEEK):
    """Держать ли этих людей для подарка: есть ключ и текст одобрен. Первая часть разошлась — остальные ждут её итогов
    (vpnwinback.big_limits), другими письмами их не тратим."""
    return bool(ready(con, group))


def gifted(con):
    """Кому уже дарили дни (или спрашивали, а ответа нет): целый месяц сверху вышел бы за потолок MAX_DAYS."""
    try:
        return {uid for uid, in con.execute("SELECT DISTINCT user_id FROM vpn_days WHERE state<>?", (REFUSED,))}
    except sqlite3.OperationalError:
        return set()


def until(con):
    """{человек: до какого времени ему подарили дни} — в часах бота звёзд."""
    try:
        return {uid: datetime.strptime(ts, FMT) for uid, ts in con.execute(
            "SELECT user_id, MAX(until) FROM vpn_days WHERE state=? AND until IS NOT NULL GROUP BY user_id", (GIVEN,))}
    except sqlite3.OperationalError:
        return {}


def credit(db, client, uid, label, days, now, shift):
    """Начислить человеку дни акции, если ещё не начислены. → до какого времени у него доступ (часы бота) или None: вышло бы
    больше месяца на человека. Не вышло — ApiError. shift — часы бота против UTC."""
    row = db.execute("SELECT state, until FROM vpn_days WHERE user_id=? AND label=?", (uid, label)).fetchone()
    if row is not None and row[0] == GIVEN:
        return datetime.strptime(row[1], FMT)
    given = db.execute("SELECT COALESCE(SUM(days),0) FROM vpn_days WHERE user_id=? AND label<>? AND state<>?",
                       (uid, label, REFUSED)).fetchone()[0]
    if given + days > MAX_DAYS:
        return None
    if db.execute("SELECT COUNT(*) FROM vpn_days WHERE at>=?", (now[:10],)).fetchone()[0] >= DAY_CAP:
        raise ApiError(429, "сегодня подарков уже %d" % DAY_CAP)
    db.execute("INSERT INTO vpn_days(user_id,label,days,state,at) VALUES(?,?,?,?,?) ON CONFLICT(user_id,label) "
               "DO UPDATE SET state=excluded.state, at=excluded.at", (uid, label, days, ASKED, now[:19]))
    db.commit()                                    # сначала запись: ответ не придёт — будет видно, что спрашивали
    try:
        end, created = client.grant(uid, days, label)
    except ApiError as exc:
        unsure = row is not None and row[0] == ASKED          # прошлый ответ потерялся: могло и начислиться — отказ этого не отменяет
        db.execute("UPDATE vpn_days SET state=?, error=? WHERE user_id=? AND label=?",
                   (REFUSED if 400 <= exc.status < 500 and not unsure else ASKED, str(exc)[:200], uid, label))
        db.commit()
        raise
    until = end.replace(tzinfo=None) + timedelta(seconds=shift)
    db.execute("UPDATE vpn_days SET state=?, until=?, created=?, error=NULL WHERE user_id=? AND label=?",
               (GIVEN, until.strftime(FMT), int(created), uid, label))
    db.commit()
    return until


def give(db, client, uid, group, now, shift):
    """Начислить человеку подарок группы перед письмом. True — дни у него есть; False — ему не положено (больше месяца на
    человека, первая часть разошлась или дни акции уже прошли). Не вышло — ApiError: письмо не посылаем."""
    label, days = GIFTS[group]
    asked = db.execute("SELECT 1 FROM vpn_days WHERE user_id=? AND label=?", (uid, label)).fetchone()
    if asked is None and left(db, group) <= 0:
        return False
    end = credit(db, client, uid, label, days, now, shift)
    return end is not None and end - datetime.strptime(now[:19], FMT) >= timedelta(days=LEFT_MIN)
