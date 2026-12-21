"""Что люди делают в BuddyVPN: журнал действий со входа Green Live (раздел actions; пишется с 21.12.2026 10:38 МСК).

Каналы входа: бот (command — команда, tap — кнопка, sent — Telegram принял экран, прочтение неизвестно; error),
мини-приложение (view — экран, tap — нажатие, hidden — свернул, может значить переход в банк; resume — вернулся)
и сервер (request, success, error — например, счёт Tribute или пробный период). Квитанции (ledger) повторяют раздел
оплат — их не храним. Вход помнит 30 дней и не больше 10 000 строк на весь VPN — у нас история копится.

Первую страницу читаем каждые POLL секунд (так советует вход); изменилась — дочитываем страницы, пока не пойдут уже
виденные строки; раз в FULL_EVERY — всё окно (поменялись паузы у старых строк). Время — UTC, как у оплат проектов.
Ключ — только у LiveClient; Telegram ID храним для карточки человека, в журнал сервиса не пишем.
"""
import json
import logging
import re
import time

from .client import ApiError, AuthError
from .live import DAY, DIGITS, RETRY_AUTH, RETRY_MAX, _count, _text, utc

log = logging.getLogger("live")

POLL = 5                  # секунд между чтениями первой страницы
FULL_EVERY = 3600         # всё окно входа — раз в столько секунд
PAGE = 200
MAX_PAGES = 60            # 10 000 строк окна — это 50 страниц
PAUSE = 0.3               # между страницами одного чтения: вход не наш, не торопим его
PERSON_ROWS = 200
TOP_ROWS = 15
LAST_ROWS = 40
CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
PRIVATE = {"event_id", "at", "day", "telegram_id", "channel", "kind", "action", "months", "status_code",
           "reported_reason", "gap_after_seconds", "latest_for_user", "username", "first_name", "last_name", "name", "user"}
HIDDEN_KINDS = ("request",)   # «сервер принял запрос» — за ним всегда идёт успех или ошибка; храним, но не показываем

SCHEMA = """
CREATE TABLE IF NOT EXISTS vpn_actions(
  event_id TEXT PRIMARY KEY, at TEXT NOT NULL, day TEXT NOT NULL, telegram_id TEXT NOT NULL,
  channel TEXT NOT NULL, kind TEXT NOT NULL, action TEXT NOT NULL,
  months INTEGER, status_code INTEGER, reason TEXT, gap_after INTEGER, extra TEXT) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS vpn_actions_time ON vpn_actions(at);
CREATE INDEX IF NOT EXISTS vpn_actions_user ON vpn_actions(telegram_id, at);
"""
COLS = ("event_id", "at", "day", "telegram_id", "channel", "kind", "action", "months", "status_code", "reason",
        "gap_after", "extra")

# ---- действия словами ----

LABELS = {
    ("bot", "command", "start"): "открыл бота",
    ("bot", "command", "start_referral"): "открыл бота по приглашению",
    ("bot", "command", "start_renew"): "открыл бота по ссылке продления",
    ("bot", "tap", "renew"): "нажал «Продлить»",
    ("bot", "tap", "duration"): "выбрал срок",
    ("bot", "tap", "payment_continue"): "нажал «Перейти к оплате»",
    ("bot", "tap", "tribute_plan"): "выбрал подписку с автопродлением",
    ("bot", "tap", "tribute_confirm"): "подтвердил автопродление",
    ("bot", "tap", "tribute_stop"): "нажал «Отключить автопродление»",
    ("bot", "tap", "my_key"): "нажал «Мой ключ»",
    ("bot", "tap", "app_yes"): "ответил: приложение есть",
    ("bot", "tap", "app_no"): "ответил: приложения нет",
    ("bot", "tap", "install_iphone"): "выбрал установку на iPhone",
    ("bot", "tap", "app_continue"): "нажал «Продолжить в приложении»",
    ("bot", "sent", "ready"): "бот: экран «Готово»",
    ("bot", "sent", "renewal"): "бот: экран продления",
    ("bot", "sent", "app_question"): "бот: спросил, есть ли приложение",
    ("bot", "sent", "payment_methods"): "бот: способы оплаты",
    ("bot", "sent", "install"): "бот: как установить",
    ("bot", "sent", "install_video"): "бот: видео по установке",
    ("bot", "sent", "expired"): "бот: подписка закончилась",
    ("bot", "sent", "my_key"): "бот: показал ключ",
    ("bot", "sent", "tribute_active"): "бот: автопродление включено",
    ("bot", "sent", "tribute_stop"): "бот: спросил, отключить ли автопродление",
    ("bot", "sent", "tribute_cancelled"): "бот: автопродление отключено",
    ("bot", "error", "display_failed"): "бот: экран не показался",
    ("app", "view", "home"): "приложение: главный экран",
    ("app", "view", "connect"): "приложение: подключение",
    ("app", "view", "onboarding"): "приложение: первый запуск",
    ("app", "tap", "start_trial"): "приложение: нажал «Пробный период»",
    ("api", "success", "activate_trial"): "пробный период включён",
    ("api", "success", "tribute_checkout"): "создан счёт Tribute",
    ("api", "error", "activate_trial"): "пробный период не включился",
    ("api", "error", "tribute_checkout"): "счёт Tribute не создался",
}
# Незнакомое действие — по каналу и виду, с кодом как есть
FALLBACK = {
    ("bot", "command"): "команда /%s", ("bot", "tap"): "нажал %s", ("bot", "sent"): "бот: экран %s",
    ("bot", "error"): "бот: ошибка %s", ("app", "view"): "приложение: экран %s", ("app", "tap"): "приложение: нажал %s",
    ("app", "hidden"): "приложение: свернул (%s) — мог уйти в банк", ("app", "resume"): "приложение: вернулся (%s)",
    ("api", "request"): "сервер: запрос %s", ("api", "success"): "сервер: %s — успешно", ("api", "error"): "сервер: ошибка %s",
}
REASONS = {"price": "цена", "setup": "настройка", "connection": "связь", "payment": "оплата",
           "not_needed": "не нужен", "other": "другое"}
WHERE = {"bot": "бот", "app": "приложение", "api": "сервер"}


def label(channel, kind, action):
    """Действие словами без подробностей (для сводки): «нажал «Продлить»», «приложение: экран settings»."""
    known = LABELS.get((channel, kind, action))
    if known:
        return known
    pattern = FALLBACK.get((channel, kind))
    return pattern % action if pattern else "%s: %s %s" % (WHERE.get(channel, channel), kind, action)


def text(channel, kind, action, months=None, status_code=None):
    """Действие словами для журнала: со сроком и кодом ответа, если они есть."""
    out = label(channel, kind, action)
    if months:
        out += (": " if action == "duration" else " · ") + "%d мес." % months
    if status_code and kind == "error":
        out += " (код %d)" % status_code
    return out


def _pause(seconds):
    """Пауза после действия словами: «потом пауза 45 мин», «… 3 ч», «… 2 дн.»."""
    if not seconds:
        return None
    minutes = seconds // 60
    if minutes < 60:
        return "потом пауза %d мин" % max(1, minutes)
    if minutes < 48 * 60:
        return "потом пауза %d ч" % (minutes // 60)
    return "потом пауза %d дн." % (minutes // (24 * 60))


def mark(reason, gap_after):
    """Пометка к действию: жалоба «Что-то не получилось?» и пауза до следующего действия."""
    parts = []
    if reason:
        parts.append("«Что-то не получилось?»: " + REASONS.get(reason, reason))
    pause = _pause(gap_after)
    if pause:
        parts.append(pause)
    return " · ".join(parts) or None


# ---- проверка того, что пришло со входа ----

def _code(value):
    value = value if isinstance(value, str) else ""
    return value if CODE.match(value) else None


def _extra(row):
    """Прочие простые поля строки (срок, устройства и т. п.) как есть — без личного."""
    out = {}
    for key, value in row.items():
        if not isinstance(key, str) or key in PRIVATE or len(key) > 40:
            continue
        if isinstance(value, str):
            out[key] = _text(value, 120)
        elif value is None or isinstance(value, (bool, int, float)):
            out[key] = value
    return json.dumps(out, ensure_ascii=False, sort_keys=True) if out else None


def clean(row):
    """Строка журнала → кортеж по COLS; квитанция (ledger) или непонятная строка — None."""
    if not isinstance(row, dict) or row.get("channel") == "ledger":
        return None
    eid = _text(row.get("event_id"), 100)
    tg = row.get("telegram_id")
    tg = str(tg) if isinstance(tg, (str, int)) and not isinstance(tg, bool) and DIGITS.match(str(tg)) else None
    day = row.get("day") if isinstance(row.get("day"), str) and DAY.match(row["day"]) else None
    channel, kind, action = _code(row.get("channel")), _code(row.get("kind")), _code(row.get("action"))
    try:
        at = utc(row.get("at"))
    except ValueError:
        return None
    if not (eid and tg and day and channel and kind and action):
        return None
    reason = _code(row.get("reported_reason"))
    return (eid, at, day, tg, channel, kind, action, _count(row.get("months")), _count(row.get("status_code")),
            reason, _count(row.get("gap_after_seconds")), _extra(row))


# ---- чтение входа ----

class Reader:
    """Помнит, какие строки уже видел (event_id → сама строка), чтобы дочитывать только новое."""

    def __init__(self):
        self.seen = {}
        self.first = None          # первая страница прошлого чтения: не изменилась — дальше не читаем
        self.full_at = 0.0

    def _page(self, client, offset):
        page = client.read("vpn", "actions", limit=PAGE, offset=offset or None)
        rows = page.get("rows") if isinstance(page.get("rows"), list) else []
        nxt = page.get("next_offset")
        nxt = nxt if isinstance(nxt, int) and not isinstance(nxt, bool) and nxt > offset else None
        return page, rows, nxt

    def tick(self, client, sleep=time.sleep):
        """Одно чтение → строки (кортежи clean), которые надо сохранить; ничего нового — пустой список."""
        full = time.time() >= self.full_at
        page, rows, nxt = self._page(client, 0)
        mark_ = json.dumps([page.get("total"), rows], sort_keys=True, default=str)
        if not full and mark_ == self.first:
            return []
        out, offset, seen = [], 0, {}
        for _ in range(MAX_PAGES):
            sigs = [(r, json.dumps(r, sort_keys=True, default=str)) for r in rows if isinstance(r, dict)]
            fresh = [r for r, sig in sigs if self.seen.get(r.get("event_id")) != sig]
            seen.update((r["event_id"], sig) for r, sig in sigs if r.get("event_id"))
            out += [t for t in (clean(r) for r in fresh) if t]
            # Строки — свежие сверху: на странице есть уже виденная — всё новое уже прочитано
            # (поменявшиеся паузы у строк поглубже подберёт чтение всего окна раз в час)
            if nxt is None or (not full and len(fresh) < len(sigs)):
                break
            offset = nxt
            sleep(PAUSE)
            _, rows, nxt = self._page(client, offset)
        if full:                   # всё окно прочитано — помним только его, старое забываем
            self.seen = seen
            self.full_at = time.time() + FULL_EVERY
        else:
            self.seen.update(seen)
        self.first = mark_
        return out


# ---- хранение (транзакцию закрывает вызывающий) ----

def save(db, rows):
    if not rows:
        return
    db.executemany("INSERT INTO vpn_actions(%s) VALUES(%s) ON CONFLICT(event_id) DO UPDATE SET %s" % (
        ",".join(COLS), ",".join("?" * len(COLS)), ",".join("%s=excluded.%s" % (c, c) for c in COLS[1:])), rows)


def run(live):
    """Фоновый поток при Live: журнал VPN, пока сервис жив. Ключ не принят — пауза на час, ничего не повторяем."""
    live._save(lambda db: db.executescript(SCHEMA))
    reader, backoff = Reader(), POLL
    while not live.stop_event.is_set():
        wait = POLL
        try:
            rows = reader.tick(live.client, sleep=lambda s: live.stop_event.wait(s))
            if rows:
                live._save(lambda db: save(db, rows))
                live.version += 1
            backoff = POLL
        except AuthError:
            log.error("vpn: журнал действий: ключ не принят, пауза на час")
            wait = RETRY_AUTH
        except (ApiError, ValueError, OSError) as exc:
            log.warning("vpn: журнал действий: %s", exc)
            backoff = wait = min(backoff * 2, RETRY_MAX)
        except Exception as exc:       # фоновый поток не должен умирать
            log.warning("vpn: журнал действий: %s", exc)
            backoff = wait = min(backoff * 2, RETRY_MAX)
        live.stop_event.wait(wait)


# ---- для страницы ----

MSK = "strftime('%Y-%m-%d %H:%M:%S', {}, '+3 hours')"
NAME_SQL = ("(SELECT {0} FROM live_payments p WHERE p.product='vpn' AND p.telegram_id=a.telegram_id "
            "AND p.{0} IS NOT NULL ORDER BY p.paid_at DESC LIMIT 1)")


def _item(row):
    at, channel, kind, action, months, code, reason, gap = row[:8]
    return {"ts": at, "text": text(channel, kind, action, months, code), "mark": mark(reason, gap),
            "bot": WHERE.get(channel, channel)}


def person(con, telegram_id):
    """Что человек делал в VPN, свежее сверху (время по Москве) — для карточки; журнала нет — пусто."""
    try:
        rows = con.execute(
            "SELECT " + MSK.format("at") + ", channel, kind, action, months, status_code, reason, gap_after "
            "FROM vpn_actions WHERE telegram_id=? AND kind NOT IN (%s) ORDER BY at DESC LIMIT ?"
            % ",".join("?" * len(HIDDEN_KINDS)), (str(int(telegram_id)),) + HIDDEN_KINDS + (PERSON_ROWS,)).fetchall()
    except Exception:         # таблицы ещё нет
        return []
    return [_item(r) for r in rows]


def report(con, first, last):
    """Страница VPN за дни first..last (по Москве): сколько людей и действий, что делают чаще, свежие действия."""
    hide = " AND a.kind NOT IN (%s)" % ",".join("?" * len(HIDDEN_KINDS))
    args = (first, last) + HIDDEN_KINDS
    try:
        people, actions = con.execute("SELECT COUNT(DISTINCT telegram_id), COUNT(*) FROM vpn_actions a "
                                      "WHERE a.day BETWEEN ? AND ?" + hide, args).fetchone()
        top = con.execute("SELECT channel, kind, action, COUNT(*), COUNT(DISTINCT telegram_id) FROM vpn_actions a "
                          "WHERE a.day BETWEEN ? AND ?" + hide + " GROUP BY 1, 2, 3 ORDER BY 4 DESC, 5 DESC LIMIT ?",
                          args + (TOP_ROWS,)).fetchall()
        recent = con.execute(                 # время — UTC: страница проекта сама переводит в Москву
            "SELECT a.at, a.channel, a.kind, a.action, a.months, a.status_code, a.reason, "
            "a.gap_after, a.telegram_id, " + NAME_SQL.format("first_name") + ", " + NAME_SQL.format("username") +
            " FROM vpn_actions a WHERE a.day BETWEEN ? AND ?" + hide + " ORDER BY a.at DESC LIMIT ?",
            args + (LAST_ROWS,)).fetchall()
        paid = con.execute("SELECT COUNT(DISTINCT a.telegram_id) FROM vpn_actions a WHERE a.day BETWEEN ? AND ?" + hide +
                           " AND EXISTS(SELECT 1 FROM live_payments p WHERE p.product='vpn' AND p.refunded=0 "
                           "AND p.telegram_id=a.telegram_id AND p.day BETWEEN ? AND ?)", args + (first, last)).fetchone()[0]
        since = con.execute("SELECT " + MSK.format("MIN(at)") + " FROM vpn_actions").fetchone()[0]
    except Exception:         # таблицы ещё нет
        return None
    return {"people": people, "actions": actions, "paid": paid, "since": since,
            "top": [{"text": label(c, k, a), "count": n, "people": u} for c, k, a, n, u in top],
            "last": [dict(_item(r), telegram_id=r[8], first_name=r[9], username=r[10]) for r in recent]}
