"""Статистика smartAIbot: сводные цифры активности через его вход MCP (только чтение).

Вход отдаёт только суммы по дням и группы последних действий — личных данных и переписки в нём нет.
Ключ передаётся только в заголовке Authorization и живёт на сервере статистики: в страницу не попадает.
Разговор с входом — три запроса JSON-RPC: initialize, notifications/initialized и tools/call.
"""
import datetime as dt
import json
import math
import re
import urllib.error
import urllib.request

from .client import ApiError, AuthError

TOOL = "smartAIbot_metrics"
PROTOCOL = "2025-11-25"
EVERY = 5 * 60            # как часто забирать отчёт: «сегодня» у входа обновляется раз в минуту
RETRY_SOON = 2 * 60       # вход не ответил — следующая попытка
RETRY_LATER = 60 * 60     # ключ не принят — не стучимся час (и ничего не повторяем)
MAX_DAYS = 31
MAX_STEPS = 20
COUNTS = ("active", "writers", "requests", "completed")

POINTS_DAYS = 15          # сколько дней хранить отметки «сегодня к этому часу» (нужен только вчерашний день)
HISTORY_DAYS = 400        # сколько полных дней отдавать странице
SAME_TIME_SLACK = 15      # минут: вчерашняя отметка не раньше, чем за столько до того же часа
MOSCOW = dt.timezone(dt.timedelta(hours=3))     # Москва живёт без перехода на летнее время
MINUTE = "%Y-%m-%d %H:%M"

DAY = re.compile(r"^\d{4}-\d\d-\d\d$")
STEP = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$")
ZONE = re.compile(r"^[A-Za-z_]+(/[A-Za-z_+-]+){0,2}$")


def _count(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError("%s: не число" % what)
    return int(value)


def _day(row, what):
    if not isinstance(row, dict) or not DAY.match(str(row.get("day", ""))):
        raise ValueError("%s: нет даты дня" % what)
    out = {"day": row["day"]}
    out.update({name: _count(row.get(name), "%s.%s" % (what, name)) for name in COUNTS})
    return out


def clean(raw):
    """Проверенный отчёт в том виде, в каком его покажет страница. Что-то не так — ValueError."""
    if not isinstance(raw, dict):
        raise ValueError("отчёт не объект")
    daily = raw.get("daily")
    if not isinstance(daily, list):
        raise ValueError("daily не список")
    steps = raw.get("inactive_steps") or []
    if not isinstance(steps, list):
        raise ValueError("inactive_steps не список")
    quiet = raw.get("inactivity") or {}
    if not isinstance(quiet, dict):
        raise ValueError("inactivity не объект")
    as_of, zone = str(raw.get("as_of", "")), str(raw.get("time_zone") or "Europe/Moscow")
    if not STAMP.match(as_of):
        raise ValueError("as_of: нет времени отчёта")
    if not ZONE.match(zone):
        raise ValueError("time_zone: странный часовой пояс")
    out_steps = []
    for row in steps[:MAX_STEPS]:
        name = str((row or {}).get("step", "")) if isinstance(row, dict) else ""
        if not STEP.match(name):
            raise ValueError("inactive_steps: странное имя шага")
        out_steps.append({"step": name, "people": _count(row.get("people"), "inactive_steps.people")})
    return {
        "as_of": as_of,
        "time_zone": zone,
        "daily": [_day(row, "daily") for row in daily[-MAX_DAYS:]],
        "today": _day(raw["today"], "today") if raw.get("today") else None,
        "inactivity": {name: _count(quiet.get(name, 0), "inactivity." + name) for name in ("inactive_7d", "observed_30d")},
        "inactive_steps": out_steps,
    }


# ---- история: вход хранит только 7 дней, остальное копим сами ----------------------------

def local_minute(as_of, zone):
    """Время отчёта по часам проекта: 'ГГГГ-ММ-ДД ЧЧ:ММ'. Дробная часть секунд у входа бывает любой длины."""
    m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)$", as_of)
    if not m:
        raise ValueError("as_of: нет времени отчёта")
    when = dt.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")
    shift = m.group(2)
    if shift != "Z":
        sign = 1 if shift[0] == "+" else -1
        when -= sign * dt.timedelta(hours=int(shift[1:3]), minutes=int(shift[4:6]))
    when = when.replace(tzinfo=dt.timezone.utc)
    try:
        from zoneinfo import ZoneInfo           # Python 3.9+
        local = when.astimezone(ZoneInfo(zone))
    except Exception:  # нет базы часовых поясов — считаем по Москве, как у smartAIbot
        local = when.astimezone(MOSCOW)
    return local.strftime(MINUTE)


def _shift_day(day, days):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


def save_history(db, report):
    """Копит то, чего вход не хранит: полные дни, «сегодня» каждые несколько минут и число затихших по дням.

    Транзакцию закрывает вызывающий (Store.set_green).
    """
    db.executemany(
        "INSERT INTO green_days(day,active,writers,requests,completed) VALUES(?,?,?,?,?) "
        "ON CONFLICT(day) DO UPDATE SET active=excluded.active, writers=excluded.writers, "
        "requests=excluded.requests, completed=excluded.completed",
        [(d["day"],) + tuple(d[name] for name in COUNTS) for d in report["daily"]])
    today = report.get("today")
    if not today:
        return
    quiet = report["inactivity"]
    db.execute("INSERT INTO green_days(day,quiet,seen) VALUES(?,?,?) "
               "ON CONFLICT(day) DO UPDATE SET quiet=excluded.quiet, seen=excluded.seen",
               (today["day"], quiet["inactive_7d"], quiet["observed_30d"]))
    at = local_minute(report["as_of"], report["time_zone"])
    if at[:10] != today["day"]:
        return                                  # отчёт ещё за прошлый день — отметку «к этому часу» не пишем
    db.execute("INSERT OR REPLACE INTO green_points(at,active,writers,requests,completed) VALUES(?,?,?,?,?)",
               (at,) + tuple(today[name] for name in COUNTS))
    db.execute("DELETE FROM green_points WHERE at < ?", (_shift_day(today["day"], -POINTS_DAYS),))


def history(con):
    """Накопленное для сравнений: полные дни (и затихшие по дням) и «вчера к этому же часу».

    same_time — вчерашняя отметка не позже того же часа и не раньше чем на SAME_TIME_SLACK минут;
    now — время последней сегодняшней отметки, с которой её сравнивать.
    """
    rows = con.execute("SELECT day, active, writers, requests, completed, quiet, seen FROM green_days "
                       "ORDER BY day DESC LIMIT ?", (HISTORY_DAYS,)).fetchall()
    days = [dict(zip(("day",) + COUNTS + ("quiet", "seen"), row)) for row in reversed(rows)]
    last = con.execute("SELECT at FROM green_points ORDER BY at DESC LIMIT 1").fetchone()
    same = None
    if last:
        then = dt.datetime.strptime(last[0], MINUTE) - dt.timedelta(days=1)
        row = con.execute(
            "SELECT at, active, writers, requests, completed FROM green_points WHERE at <= ? AND at >= ? "
            "ORDER BY at DESC LIMIT 1",
            (then.strftime(MINUTE), (then - dt.timedelta(minutes=SAME_TIME_SLACK)).strftime(MINUTE))).fetchone()
        if row:
            same = dict(zip(("at",) + COUNTS, row), now=last[0])
    return {"days": days, "same_time": same}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправления не выполняем: иначе ключ из заголовка ушёл бы на другой адрес."""

    def redirect_request(self, *args, **kwargs):
        return None


class GreenClient:
    """Вход статистики smartAIbot (MCP Streamable HTTP)."""

    def __init__(self, url, key, timeout=30):
        self.url = url
        self.key = key
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _post(self, payload, session):
        headers = {
            "Authorization": "Bearer " + self.key,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "buddy-dashboard/1.0",
        }
        if session:
            headers["Mcp-Session-Id"] = session
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = resp.read(2_000_000).decode("utf-8", "replace")
                kind = resp.headers.get("Content-Type", "")
                session = resp.headers.get("Mcp-Session-Id") or session
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            if exc.code in (401, 403):
                raise AuthError(exc.code, detail or "ключ smartAIbot не принят")
            raise ApiError(exc.code, detail)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiError(0, "нет связи со smartAIbot: %s" % exc)
        if "event-stream" in kind:
            data = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")]
            body = data[-1] if data else ""
        if not body.strip():
            return None, session
        try:
            return json.loads(body), session
        except ValueError:
            raise ApiError(0, "smartAIbot ответил не JSON")

    def _result(self, answer):
        if not isinstance(answer, dict) or "error" in answer or not isinstance(answer.get("result"), dict):
            raise ApiError(0, "smartAIbot: ошибка запроса %s" % (answer or {}).get("error"))
        return answer["result"]

    def report(self):
        """Свежий отчёт smartAIbot (проверенный clean)."""
        answer, session = self._post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "buddy-stats", "version": "1"}}}, None)
        self._result(answer)
        _, session = self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
        answer, _ = self._post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                "params": {"name": TOOL, "arguments": {}}}, session)
        result = self._result(answer)
        content = result.get("content") or []
        text = content[0].get("text", "") if content and isinstance(content[0], dict) else ""
        if result.get("isError") or not text:
            raise ApiError(0, "smartAIbot: отчёт не получен")
        try:
            return clean(json.loads(text))
        except ValueError as exc:
            raise ApiError(0, "smartAIbot: отчёт не разобран (%s)" % exc)
