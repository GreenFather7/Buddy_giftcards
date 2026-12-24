"""Живые данные проектов smartAIbot (ai) и BuddyVPN (vpn) со входа Green Live (только чтение).

Оплаты — ожиданием (wait): вход держит запрос, пока не появится оплата или возврат, и отдаёт свежую первую
страницу. Строки храним по (product, id): повтор обновляет прежнюю (например, отметку возврата).
Вход помнит 90 дней — у нас история копится дольше; раз в час перечитываем всё (возвраты старых покупок).
Сводки — по дням, база пользователей и подписки VPN — раз в 2 минуты (вход пересчитывает их так же).
У GPT тогда же — лимиты (кто упёрся) и модели (gptstats); раз в 3 часа, своим потоком, — профиль каждого человека
GPT для рассылок (gptpeople: все страницы раздела limits) и сколько людей подходит в каждую группу GPT, а за ним —
путь людей, заказы, генерации и сводки (gptjourney). Тем же потоком: свежие заказы — раз в 10 минут, письма бота —
тем, кого рассылка GPT выбрала сегодня (до отправки).
Ключ — только в заголовке Authorization и только на сервере; перенаправления не выполняем.
Имена и ники покупателей храним для страницы, в журнал не пишем.
"""
import datetime as dt
import json
import logging
import math
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .client import ApiError, AuthError

log = logging.getLogger("live")

PRODUCTS = {"ai": "GPT", "vpn": "BuddyVPN"}            # названия на странице (smartAIbot показываем как GPT)
SECTIONS = ("payments", "daily", "overview", "subscriptions", "limits", "models",
            # GPT, с декабря 2026 (gptjourney): путь людей, заказы, генерации, письма бота и сводки
            "people", "orders", "generations", "reminders", "events", "actions", "failures", "checkout", "gifts",
            "cohorts", "funnel", "retention", "sources")
WAIT = 25                 # сколько вход держит запрос оплат без изменений
PAGE = 200
AGG_EVERY = 120
FULL_EVERY = 3600
DAILY_DAYS = 35
RETRY_AUTH = 3600         # ключ не принят — не стучимся час и ничего не повторяем
RETRY_MAX = 300
LAST_ROWS = 12
PULSE_MINUTES = 15        # кометы на главном экране — только свежие оплаты (догрузка старых не прилетает)
PULSE_ROWS = 12
MOSCOW = dt.timezone(dt.timedelta(hours=3))
FMT = "%Y-%m-%d %H:%M:%S"

DAY = re.compile(r"^\d{4}-\d\d-\d\d$")
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$")
CURRENCY = re.compile(r"^[A-Z_]{2,12}$")
USERNAME = re.compile(r"^[A-Za-z0-9_]{1,32}$")
DIGITS = re.compile(r"^\d{1,20}$")
DAILY_COUNTS = ("registrations", "inviters", "invited", "payments", "payers", "first_purchases", "refunded_orders",
                "active", "writers", "generations", "completed", "failed", "subscriptions_created")
OVERVIEW_COUNTS = ("users", "active_plans", "blocked", "active_24h", "active_7d", "active_30d", "trial_used",
                   "unexpired_paid_or_granted", "unexpired_trials", "expired")

SCHEMA = """
CREATE TABLE IF NOT EXISTS live_payments(
  product TEXT NOT NULL, id TEXT NOT NULL, paid_at TEXT NOT NULL, day TEXT NOT NULL, refunded INTEGER NOT NULL,
  title TEXT, amount REAL, currency TEXT, method TEXT, purchase_no INTEGER,
  telegram_id TEXT, username TEXT, first_name TEXT, recurring INTEGER,
  PRIMARY KEY(product, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS live_payments_time ON live_payments(product, paid_at);
CREATE TABLE IF NOT EXISTS live_daily(product TEXT NOT NULL, day TEXT NOT NULL, data TEXT NOT NULL,
  PRIMARY KEY(product, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS live_meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS live_models(product TEXT NOT NULL, day TEXT NOT NULL, type TEXT NOT NULL, model TEXT NOT NULL,
  status TEXT NOT NULL, requests INTEGER NOT NULL, users INTEGER NOT NULL, credits INTEGER NOT NULL, cost REAL,
  PRIMARY KEY(product, day, type, model, status)) WITHOUT ROWID;
"""
COLS = ("id", "paid_at", "day", "refunded", "title", "amount", "currency", "method", "purchase_no",
        "telegram_id", "username", "first_name", "recurring")   # recurring — с автопродлением (Tribute); NULL — не знаем
PAYMENT_COLUMNS = {"recurring": "INTEGER"}      # для старых баз (Store._upgrade)


# ---- проверка того, что пришло со входа ----

def _text(value, limit):
    if not isinstance(value, str):
        return None
    out = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())[:limit]
    return out or None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) and out >= 0 else None


def _count(value):
    out = _number(value)
    return int(out) if out is not None else None


def utc(stamp):
    """'2026-12-16T08:14:32.284+00:00' → '2026-12-16 08:14:32' по UTC; не дата — ValueError."""
    if not isinstance(stamp, str) or not STAMP.match(stamp):
        raise ValueError("не дата: %r" % (stamp,))
    # Доли секунды отбрасываем: Python до 3.11 не разбирает их, если знаков не 3 и не 6 (а вход шлёт и «.28»)
    when = dt.datetime.fromisoformat(re.sub(r"\.\d+", "", stamp).replace("Z", "+00:00"))
    return when.astimezone(dt.timezone.utc).strftime(FMT)


def clean_payment(row):
    """Строка оплаты → кортеж по COLS; непонятная строка — None."""
    if not isinstance(row, dict):
        return None
    pid = _text(row.get("id"), 100)
    day = row.get("day")
    try:
        paid = utc(row.get("paid_at"))
    except ValueError:
        return None
    if not pid or not isinstance(day, str) or not DAY.match(day):
        return None
    currency = row.get("currency") if isinstance(row.get("currency"), str) and CURRENCY.match(row["currency"]) else None
    tg = row.get("telegram_id")
    tg = str(tg) if isinstance(tg, (str, int)) and not isinstance(tg, bool) and DIGITS.match(str(tg)) else None
    username = row.get("username") if isinstance(row.get("username"), str) and USERNAME.match(row["username"]) else None
    purchase = _count(row.get("purchase_no"))
    return (pid, paid, day, 1 if row.get("refunded") is True else 0,
            _text(row.get("title"), 60) or _text(row.get("item"), 60), _number(row.get("amount")), currency,
            _text(row.get("method"), 30), purchase if purchase else None, tg, username, _text(row.get("first_name"), 64),
            int(row["recurring"]) if isinstance(row.get("recurring"), bool) else None)


def clean_daily(row):
    """Строка «по дням» → (день, словарь известных счётчиков и сумм по валютам); непонятная — None."""
    if not isinstance(row, dict) or not isinstance(row.get("day"), str) or not DAY.match(row["day"]):
        return None
    out = {k: _count(row[k]) for k in DAILY_COUNTS if k in row and _count(row[k]) is not None}
    amounts = row.get("amounts") if isinstance(row.get("amounts"), dict) else {}
    out["amounts"] = {cur: _number(v) for cur, v in amounts.items()
                      if isinstance(cur, str) and CURRENCY.match(cur) and _number(v) is not None}
    return row["day"], out


def clean_overview(row):
    if not isinstance(row, dict):
        return {}
    return {k: _count(row[k]) for k in OVERVIEW_COUNTS if k in row and _count(row[k]) is not None}


def clean_subscriptions(rows):
    out = []
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, dict) and _text(row.get("tariff"), 40):
            out.append({"tariff": _text(row["tariff"], 40), "trial": row.get("trial") is True,
                        **{k: _count(row.get(k)) or 0 for k in ("total", "unexpired", "expiring_7d")}})
    return out[:30]


def clean_retention(rows):
    """Сводка своей системы возврата бота: режим («shadow» — в тени), доля тех, кому пишет, и сколько подходят."""
    row = next((r for r in rows if isinstance(r, dict) and r.get("kind") == "summary"), None) if isinstance(rows, list) else None
    if row is None:
        return {}
    return {"mode": _text(row.get("mode"), 20), "share": _number(row.get("share")), "eligible": _count(row.get("eligible")),
            "day": row["day"] if isinstance(row.get("day"), str) and DAY.match(row["day"]) else None}


# ---- вход ----

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправления не выполняем: иначе ключ из заголовка ушёл бы на другой адрес."""

    def redirect_request(self, *args, **kwargs):
        return None


class LiveClient:
    def __init__(self, url, key, timeout=WAIT + 15):
        self.url = url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def read(self, product, section, **params):
        if product not in PRODUCTS or section not in SECTIONS:
            raise ValueError("нет такого раздела")
        query = urllib.parse.urlencode({"product": product, "section": section,
                                        **{k: v for k, v in params.items() if v is not None}})
        req = urllib.request.Request(self.url + "?" + query, headers={
            "Authorization": "Bearer " + self.key, "Accept": "application/json", "User-Agent": "buddy-dashboard/1.0"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = resp.read(5_000_000)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthError(exc.code, "ключ проектов не принят")
            raise ApiError(exc.code, "вход проектов ответил %s" % exc.code)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiError(0, "нет связи со входом проектов: %s" % exc)
        try:
            out = json.loads(body.decode("utf-8"))
        except ValueError:
            raise ApiError(0, "вход проектов ответил не JSON")
        if not isinstance(out, dict):
            raise ApiError(0, "вход проектов ответил не объект")
        return out


# ---- фоновое чтение и хранение ----

class Live:
    def __init__(self, db_path, client):
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        from .gptjourney import SCHEMA as JOURNEY_SCHEMA
        from .gptpeople import SCHEMA as PEOPLE_SCHEMA     # люди GPT для рассылок (создаёт и Store — на всякий случай)
        from .vpnwinback import SCHEMA as VPN_SCHEMA
        self.db.executescript(PEOPLE_SCHEMA + JOURNEY_SCHEMA + VPN_SCHEMA)
        self.db.commit()
        self.client = client
        self.version = 0
        self.status = {p: {"state": "wait", "error": None, "as_of": None} for p in PRODUCTS}
        self.stop_event = threading.Event()
        self._lock = threading.Lock()

    def start(self):
        for product in PRODUCTS:
            threading.Thread(target=self._run, args=(product,), name="live-" + product, daemon=True).start()
        threading.Thread(target=self._people_run, name="live-ai-people", daemon=True).start()
        threading.Thread(target=self._vpn_people_run, name="live-vpn-people", daemon=True).start()
        from . import vpnactions                       # что люди делают в VPN: журнал действий, своим потоком
        threading.Thread(target=vpnactions.run, args=(self,), name="live-vpn-actions", daemon=True).start()

    # ---- люди GPT для рассылок: долгое чтение всех страниц — своим потоком, чтобы не задерживать оплаты ----

    PEOPLE_CHECK = 60          # как часто проверять, не пора ли перечитать
    PEOPLE_RETRY = 15 * 60     # сбой входа — следующая попытка

    def _people_run(self):
        """Шаги — каждый сам по себе: сбой долгого чтения (профили, путь людей) не задерживает проверку писем бота
        перед отправкой — у сбойного шага своя пауза PEOPLE_RETRY. Ключ не принят — пауза на час для всех."""
        retry = {}
        while not self.stop_event.is_set():
            wait = self.PEOPLE_CHECK
            for name, step in (("письма бота", self.letters_tick), ("профили", self._people_step),
                               ("путь людей", self._journey_step)):
                if time.time() < retry.get(name, 0):
                    continue
                try:
                    step()
                except AuthError:
                    log.error("ai: люди GPT: ключ не принят, пауза на час")
                    wait = RETRY_AUTH
                    break
                except Exception as exc:  # фоновый поток не должен умирать
                    log.warning("ai: люди GPT (%s): %s", name, exc)
                    retry[name] = time.time() + self.PEOPLE_RETRY
            self.stop_event.wait(wait)

    def _vpn_people_run(self):
        """Все люди VPN-бота (vpnpeople) — своим потоком: список читается минуту с лишним."""
        from . import vpnpeople
        while not self.stop_event.is_set():
            wait = self.PEOPLE_CHECK
            try:
                if self._people_due(vpnpeople.EVERY, vpnpeople.META):
                    self.vpn_people_tick()
            except AuthError:
                log.error("vpn: люди VPN: ключ не принят, пауза на час")
                wait = RETRY_AUTH
            except Exception as exc:  # фоновый поток не должен умирать
                log.warning("vpn: люди VPN: %s", exc)
                wait = self.PEOPLE_RETRY
            self.stop_event.wait(wait)

    def vpn_people_tick(self):
        """Перечитать список людей VPN и пересчитать, кто куда подходит. → сколько строк изменилось."""
        from . import gptpeople, vpnpeople
        with self._lock:
            shift = gptpeople.shift_of(self.db)
        rows, total, as_of = vpnpeople.fetch(self.client, shift, stop=self.stop_event)
        if not rows:                              # остановили на полпути или вход отдал пустоту — остаётся прежний список
            return 0
        now, changed = self._bot_now().strftime(FMT), []
        self._save(lambda db: changed.append(vpnpeople.save(db, rows, now, total, as_of)))
        log.info("vpn: люди VPN: %d из %s, изменилось %d", len(rows), total if total is not None else "?", changed[0])
        self.vpn_ready()
        self.version += 1
        return changed[0]

    def _people_step(self):
        from . import gptpeople
        if self._people_due(gptpeople.EVERY):
            self.people_tick()

    _orders_at = 0.0

    def _journey_step(self):
        from . import gptjourney
        if self._people_due(gptjourney.EVERY, "gpt_journey"):
            self.journey_tick()
        elif time.time() >= self._orders_at:
            self.orders_tick()
        else:
            return
        self._orders_at = time.time() + gptjourney.ORDERS_EVERY

    def _people_due(self, every, key="gpt_people"):
        from . import gptjourney
        with self._lock:
            last = gptjourney.meta(self.db, key)
        try:
            at = dt.datetime.strptime((last or {}).get("at") or "", FMT).replace(tzinfo=dt.timezone.utc)
        except ValueError:
            return True
        return (self._bot_now() - at).total_seconds() >= every

    def _bot_now(self):
        """Сейчас по часам бота звёзд (как store.now), но как aware-datetime: сдвиг — из meta time_offset."""
        with self._lock:
            return self._bot_now_locked()

    def _bot_now_locked(self):
        from . import gptpeople
        return dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=gptpeople.shift_of(self.db))

    def people_tick(self):
        """Перечитать всех людей GPT, обновить оплаты GPT для рассылок и пересчитать, кто куда подходит."""
        from . import gptpeople, queries, winback
        with self._lock:
            shift = gptpeople.shift_of(self.db)
        rows, total, free = gptpeople.fetch(self.client, dt.datetime.now(MOSCOW).date(), shift, stop=self.stop_event)
        now = self._bot_now().strftime(FMT)
        with self._lock:
            try:
                gptpeople.save(self.db, rows, now, total, free)
                gptpeople.sync_pays(self.db, shift, queries.star_rub(self.db, now))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
            try:                                  # «сейчас подходят» — отдельно: его сбой не отменяет профили
                winback.ready_now(self.db, now)
                self.db.commit()
            except Exception as exc:
                self.db.rollback()
                log.warning("ai: сколько подходит в группы GPT: %s", exc)
        log.info("ai: люди GPT: %d из %s", len(rows), total if total is not None else "?")
        self.version += 1
        return len(rows)

    def _save(self, write):
        """write(db) под замком и одной транзакцией: сбой — откат и ошибка дальше."""
        with self._lock:
            try:
                write(self.db)
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

    def journey_tick(self):
        """Путь людей GPT, все заказы, сводки и генерации (gptjourney) — раз в gptjourney.EVERY."""
        from . import gptjourney as gj, gptpeople
        with self._lock:
            shift = gptpeople.shift_of(self.db)
            until = (gj.meta(self.db, "gpt_gens") or {}).get("until")
        today = dt.datetime.now(MOSCOW).date()
        people, total = gj.fetch_people(self.client, today, shift, stop=self.stop_event)
        orders = gj.fetch_orders(self.client, gj.first_day(today), today, shift, stop=self.stop_event)
        stats = gj.fetch_stats(self.client, today, stop=self.stop_event)
        now = self._bot_now().strftime(FMT)

        def write(db):
            gj.save_people(db, people, now, total)
            gj.save_orders(db, orders)
            for section, rows in stats.items():
                gj.save_stats(db, section, rows)
        self._save(write)
        gens = self._gens(today, shift, until)
        log.info("ai: путь людей GPT: %d из %s, заказов %d, генераций %d, сводок %d",
                 len(people), total if total is not None else "?", len(orders), gens, len(stats))
        self.version += 1
        return len(people)

    def _gens(self, today, shift, until):
        """Генерации день за днём: в первый раз — всё, что помнит вход, потом — со вчерашнего дня."""
        from . import gptjourney as gj
        first = gj.first_day(today)
        try:
            day = max(first, dt.date.fromisoformat(until) - dt.timedelta(days=1)) if until else first
        except ValueError:
            day = first
        count = 0
        while day <= today and not self.stop_event.is_set():
            rows = gj.fetch_gens_day(self.client, day, shift, stop=self.stop_event)
            mark = {"until": day.isoformat(), "at": self._bot_now().strftime(FMT)}
            self._save(lambda db, rows=rows, mark=mark: (gj.save_gens(db, rows, first), gj.save_meta(db, "gpt_gens", mark)))
            count += len(rows)
            day += dt.timedelta(days=1)
        return count

    def orders_tick(self):
        """Свежие заказы GPT (брошенные оплаты видно сразу, а не через 3 часа)."""
        from . import gptjourney as gj, gptpeople
        with self._lock:
            shift = gptpeople.shift_of(self.db)
        today = dt.datetime.now(MOSCOW).date()
        rows = gj.fetch_orders(self.client, today - dt.timedelta(days=gj.ORDERS_FRESH_DAYS - 1), today, shift,
                               stop=self.stop_event)
        self._save(lambda db: gj.save_orders(db, rows))
        return len(rows)

    def letters_tick(self):
        """Письма, которые GPT-бот сам отправил тем, кого рассылка GPT выбрала сегодня: до отправки нашего сообщения
        (sender._hold ждёт этой проверки). → сколько человек проверили."""
        from . import gptjourney as gj
        with self._lock:
            now = self._bot_now_locked().strftime(FMT)
            try:
                uids = gj.unchecked(self.db, now[:10])
            except sqlite3.Error:                 # таблицы рассылки ещё нет
                return 0
        today = dt.datetime.now(MOSCOW).date()
        done = 0
        for uid in uids:
            if self.stop_event.is_set():
                break
            try:
                rows = gj.fetch_letters(self.client, uid, today)
            except AuthError:
                raise
            except ApiError as exc:            # один человек не мешает остальным; он сам так и останется без письма
                log.warning("ai: письма бота одному из выбранных: %s", exc)
                continue
            finally:
                time.sleep(gj.PAUSE)
            self._save(lambda db, uid=uid, rows=rows: gj.save_letters(db, uid, rows, now))
            done += 1
        return done

    def _run(self, product):
        revision, agg_at, full_at, backoff = None, 0.0, 0.0, 5
        while not self.stop_event.is_set():
            try:
                if time.time() >= full_at:
                    revision = self._load_all(product)
                    if product == "vpn":
                        self._vpn_pays()
                        self.vpn_ready()
                    full_at = time.time() + FULL_EVERY
                if time.time() >= agg_at:
                    self._aggregates(product)
                    agg_at = time.time() + AGG_EVERY
                page = self.client.read(product, "payments", limit=PAGE, revision=revision, wait=WAIT)
                if not page.get("unchanged"):
                    self.save_payments(product, page.get("rows"))
                    revision = page.get("revision") if isinstance(page.get("revision"), str) else None
                self._ok(product, page.get("as_of"))
                backoff = 5
            except AuthError:
                self._fail(product, "ключ не принят — следующая попытка через час")
                log.error("%s: ключ проектов не принят, пауза на час", product)
                self.stop_event.wait(RETRY_AUTH)
            except Exception as exc:  # фоновый поток не должен умирать
                self._fail(product, str(exc)[:200])
                log.warning("%s: %s", product, exc)
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, RETRY_MAX)

    def _ok(self, product, as_of):
        self.status[product] = {"state": "live", "error": None,
                                "as_of": as_of if isinstance(as_of, str) and STAMP.match(as_of) else None}

    def _fail(self, product, text):
        self.status[product] = dict(self.status[product], state="error", error=text)

    def _load_all(self, product):
        """Вся история входа (90 дней) одной версией. Если по ходу пришла оплата — ApiError, повторим."""
        page = self.client.read(product, "payments", limit=PAGE)
        rows, version = list(page.get("rows") or []), page.get("revision")
        while page.get("next_offset") is not None:
            page = self.client.read(product, "payments", limit=PAGE, offset=int(page["next_offset"]))
            if page.get("revision") != version:
                raise ApiError(0, "список оплат обновился по ходу чтения")
            rows += page.get("rows") or []
        self.save_payments(product, rows)
        return version if isinstance(version, str) else None

    def save_payments(self, product, rows):
        """Сохраняет оплаты (повтор обновляет прежнюю строку). Возвращает, сколько строк изменилось."""
        tuples = [t for t in (clean_payment(r) for r in rows or ()) if t]
        if not tuples:
            return 0
        with self._lock:
            before = self.db.total_changes
            self.db.executemany(
                "INSERT INTO live_payments(product,%s) VALUES(?,%s) ON CONFLICT(product,id) DO UPDATE SET %s "
                "WHERE (%s) IS NOT (%s)" % (
                    ",".join(COLS), ",".join("?" * len(COLS)),
                    ",".join("%s=excluded.%s" % (c, c) for c in COLS[1:]),
                    ",".join(COLS[1:]), ",".join("excluded." + c for c in COLS[1:])),
                [(product,) + t for t in tuples])
            self.db.commit()
            changed = self.db.total_changes - before
        if changed:
            if product == "ai":
                self._gpt_pays()                  # рассылки GPT должны сразу видеть покупку («уже купил — не пишем»)
            elif product == "vpn":
                self._vpn_pays()                  # и рассылки VPN тоже
            self.version += 1
        return changed

    def _gpt_pays(self):
        """Оплаты GPT для рассылок (gpt_pays) — заново из сохранённых оплат: дёшево, без чтения входа.
        Сбой не мешает оплатам (например, база ещё без таблиц статистики)."""
        from . import gptpeople, queries
        with self._lock:
            try:
                now = self._bot_now_locked().strftime(FMT)
                gptpeople.sync_pays(self.db, gptpeople.shift_of(self.db), queries.star_rub(self.db, now))
                self.db.commit()
            except sqlite3.Error as exc:
                self.db.rollback()
                log.warning("ai: оплаты GPT для рассылок: %s", exc)

    def _vpn_pays(self):
        """Оплаты VPN для рассылок (vpn_pays) — заново из сохранённых оплат. Сбой не мешает оплатам."""
        from . import gptpeople, queries, vpnwinback
        with self._lock:
            try:
                now = self._bot_now_locked().strftime(FMT)
                vpnwinback.sync_pays(self.db, gptpeople.shift_of(self.db), queries.star_rub(self.db, now))
                self.db.commit()
            except Exception as exc:              # иначе цикл проекта заново читал бы все оплаты на каждой попытке
                self.db.rollback()
                log.warning("vpn: оплаты VPN для рассылок: %s", exc)

    def vpn_ready(self):
        """Сколько людей сейчас подходит в каждую группу рассылок VPN — для вкладки «Возвраты»."""
        from . import winback
        with self._lock:
            try:
                winback.ready_now(self.db, self._bot_now_locked().strftime(FMT), "vpn")
                self.db.commit()
            except Exception as exc:              # подсчёт для вкладки: его сбой не должен останавливать оплаты
                self.db.rollback()
                log.warning("vpn: сколько подходит в группы VPN: %s", exc)

    def save_aggregates(self, product, daily, overview, subscriptions=None, retention=None):
        with self._lock:
            for day, data in (d for d in (clean_daily(r) for r in daily or ()) if d):
                self.db.execute("INSERT INTO live_daily(product,day,data) VALUES(?,?,?) "
                                "ON CONFLICT(product,day) DO UPDATE SET data=excluded.data",
                                (product, day, json.dumps(data, ensure_ascii=False)))
            extra = {"overview": clean_overview(overview)}
            if subscriptions is not None:
                extra["subscriptions"] = clean_subscriptions(subscriptions)
            if product == "vpn":
                extra["retention"] = clean_retention(retention) or self._extra("vpn").get("retention")   # сводки нет — прежняя
            self.db.execute("INSERT INTO live_meta(key,value) VALUES(?,?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            ("extra_" + product, json.dumps(extra, ensure_ascii=False)))
            self.db.commit()
        self.version += 1

    def _extra(self, product):
        row = self.db.execute("SELECT value FROM live_meta WHERE key=?", ("extra_" + product,)).fetchone()
        return json.loads(row[0]) if row else {}

    def _own_mail(self):
        """Своя система возврата VPN-бота: включат её — наши письма тем, кто не платил, замолчат (vpnwinback.own_mail).
        Сбой раздела не мешает оплатам и сводкам: остаётся прошлое состояние."""
        try:
            return self.client.read("vpn", "retention", limit=PAGE).get("rows")
        except AuthError:
            raise
        except ApiError as exc:
            log.warning("vpn: своя система возврата бота: %s", exc)
            return None

    def _aggregates(self, product):
        daily = self.client.read(product, "daily", limit=DAILY_DAYS).get("rows")
        overview = (self.client.read(product, "overview").get("rows") or [None])[0]
        subs = self.client.read(product, "subscriptions", limit=PAGE).get("rows") if product == "vpn" else None
        self.save_aggregates(product, daily, overview, subs, self._own_mail() if product == "vpn" else None)
        if product == "ai":                       # лимиты и модели есть только у GPT
            try:
                self.save_gpt(product, *self._gpt_fetch(product))
            except AuthError:
                raise                             # тот же ключ, что у оплат: пауза на час для всего
            except Exception as exc:              # сбой лимитов не должен останавливать оплаты — попробуем позже
                log.warning("ai: лимиты и модели: %s", exc)

    def _gpt_fetch(self, product):
        from . import gptstats                    # gptstats опирается на проверки этого модуля
        today = dt.datetime.now(MOSCOW).date()
        first = not self.db.execute("SELECT 1 FROM live_models WHERE product=? LIMIT 1", (product,)).fetchone()
        return gptstats.fetch(self.client, product, today, first) + (today,)

    def save_gpt(self, product, limits, models, today):
        from . import gptstats
        with self._lock:
            gptstats.save(self.db, product, limits, models, today)
            self.db.commit()
        self.version += 1


# ---- для страницы ----

def _sums(con, product, day, until=None):
    """Оплаты дня (по Москве) без возвращённых; until — только до этого момента UTC (вчера к этому времени)."""
    where, args = "product=? AND day=? AND refunded=0", [product, day]
    if until:
        where += " AND paid_at<=?"
        args.append(until)
    n, payers, first = con.execute("SELECT COUNT(*), COUNT(DISTINCT telegram_id), SUM(purchase_no=1) "
                                   "FROM live_payments WHERE " + where, args).fetchone()
    amounts = con.execute("SELECT currency, SUM(amount) FROM live_payments WHERE " + where +
                          " AND currency IS NOT NULL GROUP BY currency", args)
    return {"payments": n, "payers": payers, "first": first or 0,
            "amounts": {cur: round(total or 0, 2) for cur, total in amounts}}


def report(con, product, status, now=None):
    """Сводка проекта для страницы: сегодня, вчера к этому времени, по дням, база и последние оплаты."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(MOSCOW).date()
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    same_time = (now - dt.timedelta(days=1)).astimezone(dt.timezone.utc).strftime(FMT)
    daily = [dict(json.loads(data), day=day) for day, data in con.execute(
        "SELECT day, data FROM live_daily WHERE product=? ORDER BY day DESC LIMIT 30", (product,))][::-1]
    extra = con.execute("SELECT value FROM live_meta WHERE key=?", ("extra_" + product,)).fetchone()
    last = [_with_title(dict(zip(("paid_at", "title", "amount", "currency", "method", "purchase_no", "refunded",
                                  "username", "first_name"), r)), product) for r in con.execute(
        "SELECT paid_at, title, amount, currency, method, purchase_no, refunded, username, first_name "
        "FROM live_payments WHERE product=? ORDER BY paid_at DESC LIMIT ?", (product, LAST_ROWS))]
    return dict(status, product=product, name=PRODUCTS[product], today=_sums(con, product, today.isoformat()),
                yesterday_same=_sums(con, product, yesterday, same_time), daily=daily, last=last,
                **(json.loads(extra[0]) if extra else {}))


# ---- страница проекта: всё за выбранный период ----

PERIODS = {"today": (0, 1), "yesterday": (1, 1), "7d": (0, 7), "30d": (0, 30), "90d": (0, 90)}   # (дней назад, длина)
STAR_CURRENCIES = ("XTR", "VPN_UNITS")
STAR_RATE_FALLBACK = 1.3      # ₽ за звезду, если курс не передали (обычно его считает queries.star_rub)
ROWS_MAX = 500
PAY_COLS = ("id", "paid_at", "title", "amount", "currency", "method", "purchase_no", "refunded", "username", "first_name",
            "telegram_id")


# Покупки VPN вход называет по-английски: «basic / monthly», «+1 device». На странице — по-русски и со сроком.
# Тариф basic стоит 70 звёзд VPN за устройство в месяц: за 140 и 210 продлевают тоже через ~30 дней (медиана по
# 130 повторам), значит это тот же месяц на 2 и 3 устройства, а не 2–3 месяца.
VPN_UNIT_PRICE = 70
VPN_PERIODS = {"monthly": "на месяц", "quarterly": "на 3 месяца", "yearly": "на год", "weekly": "на неделю"}
VPN_PLAN = re.compile(r"([a-z_]+) / ([a-z]+)")
VPN_PLUS = re.compile(r"\+(\d{1,3}) devices?")


def _devices(n):
    tail = n % 100
    word = "устройств" if 10 < tail < 20 else ("устройство" if n % 10 == 1 else
                                                "устройства" if 2 <= n % 10 <= 4 else "устройств")
    return "%d %s" % (n, word)


def title_ru(product, title, amount, currency):
    """Что купили — словами: у VPN «на месяц», «на месяц, 2 устройства», «+1 устройство»; остальное как есть."""
    if product != "vpn" or not title:
        return title
    plus = VPN_PLUS.fullmatch(title)
    if plus:
        return "+" + _devices(int(plus.group(1)))
    plan = VPN_PLAN.fullmatch(title)
    if not plan or plan.group(2) not in VPN_PERIODS:
        return title
    tariff, period = plan.groups()
    text = VPN_PERIODS[period] + ("" if tariff == "basic" else " (%s)" % tariff)
    per_month = tariff == "basic" and period == "monthly" and currency == "VPN_UNITS"
    units = amount / VPN_UNIT_PRICE if per_month and amount else 1
    many = units > 1 and units == int(units)
    return text + (", " + _devices(int(units)) if many else "")


def _with_title(row, product=None):
    """Та же строка оплаты, но с названием покупки по-русски."""
    return dict(row, title=title_ru(product or row.get("product"), row.get("title"), row.get("amount"), row.get("currency")))


def in_rub(amounts, rate):
    """Сумма в рублях: рубли как есть, звёзды Telegram и «звёзды» VPN — по курсу rate."""
    return round(sum(v if cur == "RUB" else v * rate if cur in STAR_CURRENCIES else 0
                     for cur, v in amounts.items()), 2)


def _range(con, product, first, last, rate, until=None):
    """Итог за дни first..last (по Москве) без возвратов; until — только до этого момента UTC."""
    where, args = "product=? AND day BETWEEN ? AND ? AND refunded=0", [product, first, last]
    if until:
        where += " AND paid_at<=?"
        args.append(until)
    n, payers, first_buys = con.execute("SELECT COUNT(*), COUNT(DISTINCT telegram_id), SUM(purchase_no=1) "
                                        "FROM live_payments WHERE " + where, args).fetchone()
    amounts = {cur: round(total or 0, 2) for cur, total in con.execute(
        "SELECT currency, SUM(amount) FROM live_payments WHERE " + where + " AND currency IS NOT NULL GROUP BY currency", args)}
    rub = in_rub(amounts, rate)
    return {"payments": n, "payers": payers, "first": first_buys or 0, "amounts": amounts, "rub": rub,
            "avg": round(rub / n) if n else 0}


def _series(con, product, first, last, grain, rate):
    """Столбики: по часам (один день), по дням или по неделям (с понедельника); пустые — нулями."""
    if grain == "hour":
        rows = con.execute("SELECT CAST(strftime('%H', paid_at, '+3 hours') AS INTEGER), currency, COUNT(*), SUM(amount) "
                           "FROM live_payments WHERE product=? AND day=? AND refunded=0 GROUP BY 1, 2", (product, first))
        keys = list(range(24))
    else:
        rows = con.execute("SELECT day, currency, COUNT(*), SUM(amount) FROM live_payments "
                           "WHERE product=? AND day BETWEEN ? AND ? AND refunded=0 GROUP BY 1, 2", (product, first, last))
        start, end = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
        if grain == "week":
            start -= dt.timedelta(days=start.weekday())
        step = 7 if grain == "week" else 1
        keys = [(start + dt.timedelta(days=i)).isoformat() for i in range(0, (end - start).days + 1, step)]
    buckets = {k: {"key": k, "payments": 0, "amounts": {}} for k in keys}
    for key, cur, n, total in rows:
        if grain == "week":
            day = dt.date.fromisoformat(key)
            key = (day - dt.timedelta(days=day.weekday())).isoformat()
        b = buckets.get(key)
        if b is None:
            continue
        b["payments"] += n
        if cur:
            b["amounts"][cur] = round(b["amounts"].get(cur, 0) + (total or 0), 2)
    return [dict(b, rub=in_rub(b["amounts"], rate)) for b in buckets.values()]


def period_report(con, product, period, rate, offset=0, limit=50, now=None):
    """Страница проекта: итог периода и прошлый такой же период, столбики, активность по дням и оплаты.

    Сегодня сравниваем со вчера к этому же времени; остальное — с таким же периодом прямо перед ним
    (если история до него не дотягивается — сравнения нет, а не «рост из нуля»). Один день (сегодня, вчера)
    сравниваем ещё и с тем же днём прошлой недели — week.
    """
    if product not in PRODUCTS or period not in PERIODS:
        raise ValueError("нет такого проекта или периода")
    offset, limit = max(0, int(offset)), max(1, min(ROWS_MAX, int(limit)))
    now = now or dt.datetime.now(dt.timezone.utc)
    back, days = PERIODS[period]
    last = now.astimezone(MOSCOW).date() - dt.timedelta(days=back)
    first = last - dt.timedelta(days=days - 1)
    prev_last, prev_first = first - dt.timedelta(days=1), first - dt.timedelta(days=days)
    iso = dt.date.isoformat
    total = _range(con, product, iso(first), iso(last), rate)
    since = con.execute("SELECT MIN(day) FROM live_payments WHERE product=?", (product,)).fetchone()[0]
    if period == "today":
        prev = _range(con, product, iso(prev_first), iso(prev_last), rate,
                      (now - dt.timedelta(days=1)).astimezone(dt.timezone.utc).strftime(FMT))
    else:
        prev = _range(con, product, iso(prev_first), iso(prev_last), rate) if since and since <= iso(prev_first) else None
    week, week_day = None, iso(first - dt.timedelta(days=7))
    if days == 1 and since and since <= week_day:
        until = (now - dt.timedelta(days=7)).astimezone(dt.timezone.utc).strftime(FMT) if period == "today" else None
        week = dict(_range(con, product, week_day, week_day, rate, until), day=week_day)
    grain = "hour" if days == 1 else "day" if days <= 31 else "week"
    where = "product=? AND day BETWEEN ? AND ?"
    args = (product, iso(first), iso(last))
    refunds, count = con.execute("SELECT SUM(refunded), COUNT(*) FROM live_payments WHERE " + where, args).fetchone()
    rows = [_with_title(dict(zip(PAY_COLS, r)), product) for r in con.execute(
        "SELECT " + ", ".join(PAY_COLS) + " FROM live_payments WHERE " + where + " ORDER BY paid_at DESC LIMIT ? OFFSET ?",
        args + (limit, offset))]
    activity = [dict(json.loads(data), day=day) for day, data in con.execute(
        "SELECT day, data FROM live_daily WHERE product=? AND day BETWEEN ? AND ? ORDER BY day", args)]
    return {"product": product, "name": PRODUCTS[product], "period": period, "first": iso(first), "last": iso(last),
            "grain": grain, "rate": rate, "total": dict(total, refunds=refunds or 0), "prev": prev, "week": week,
            "series": _series(con, product, iso(first), iso(last), grain, rate), "activity": activity,
            "rows": rows, "count": count, "offset": offset, "since": since}


def _hourly(con, day, rate):
    """Выручка проектов (обоих) по часам одних суток по Москве, в рублях: всегда 24 значения."""
    hours = [0.0] * 24
    for hour, cur, total in con.execute(
            "SELECT CAST(strftime('%H', paid_at, '+3 hours') AS INTEGER), currency, SUM(amount) FROM live_payments "
            "WHERE day=? AND refunded=0 AND currency IS NOT NULL GROUP BY 1, 2", (day,)):
        if 0 <= hour < 24:
            hours[hour] = round(hours[hour] + in_rub({cur: total or 0}, rate), 2)
    return hours


def _all_rub(con, rate, where="", args=()):
    """Выручка обоих проектов в рублях (без возвратов) — для общей суммы на главном экране."""
    return in_rub({cur: total or 0 for cur, total in con.execute(
        "SELECT currency, SUM(amount) FROM live_payments WHERE refunded=0 AND currency IS NOT NULL" + where +
        " GROUP BY currency", args)}, rate)


def day_rub(con, day, rate, until=None):
    """Выручка обоих проектов за сутки по Москве, ₽; until (время UTC) — только до этого момента."""
    return _all_rub(con, rate, " AND day=?" + (" AND paid_at<=?" if until else ""), (day, until) if until else (day,))


def day_orders(con, day, rate, until=None):
    """Оплаты обоих проектов за сутки по Москве для «звездопада»: [секунда от начала суток, ₽] по порядку.
    until — только первые столько секунд суток (сегодня — до текущей минуты)."""
    out = []
    for second, cur, amount in con.execute(
            "SELECT CAST(strftime('%s', paid_at, '+3 hours') AS INTEGER) - CAST(strftime('%s', day) AS INTEGER), "
            "currency, amount FROM live_payments WHERE day=? AND refunded=0 AND currency IS NOT NULL ORDER BY paid_at",
            (day,)):
        if 0 <= second < 86400 and (until is None or second <= until):
            out.append([second, round(in_rub({cur: amount or 0}, rate))])
    return out


def pulse(con, rate=STAR_RATE_FALLBACK, now=None):
    """Для главного экрана: оплаты проектов за последние минуты (кометы), суммы за сегодня по валютам
    и всё, что нужно, чтобы прибавить проекты к общей сумме: сегодня, вчера и тот же день прошлой недели
    (к этому времени и целиком), всё время, по часам.

    Без имён и ников: глобусу нужны только проект, номер, сумма и валюта. Возвраты не показываем.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(MOSCOW).date().isoformat()
    yesterday = (now.astimezone(MOSCOW).date() - dt.timedelta(days=1)).isoformat()
    same_time = (now - dt.timedelta(days=1)).astimezone(dt.timezone.utc).strftime(FMT)
    week = (now.astimezone(MOSCOW).date() - dt.timedelta(days=7)).isoformat()
    week_time = (now - dt.timedelta(days=7)).astimezone(dt.timezone.utc).strftime(FMT)
    rub = {"today": _all_rub(con, rate, " AND day=?", (today,)),
           "yesterday_same": _all_rub(con, rate, " AND day=? AND paid_at<=?", (yesterday, same_time)),
           "yesterday": _all_rub(con, rate, " AND day=?", (yesterday,)),
           "week_same": _all_rub(con, rate, " AND day=? AND paid_at<=?", (week, week_time)),
           "week": _all_rub(con, rate, " AND day=?", (week,)),
           "total": _all_rub(con, rate),
           "pace": {"today": _hourly(con, today, rate), "yesterday": _hourly(con, yesterday, rate),
                    "week": _hourly(con, week, rate)}}
    since = (now - dt.timedelta(minutes=PULSE_MINUTES)).astimezone(dt.timezone.utc).strftime(FMT)
    feed = []
    for product in PRODUCTS:
        feed += [dict(zip(("product", "id", "paid_at", "amount", "currency"), r)) for r in con.execute(
            "SELECT product, id, paid_at, amount, currency FROM live_payments "
            "WHERE product=? AND paid_at>=? AND refunded=0 ORDER BY paid_at DESC LIMIT ?",
            (product, since, PULSE_ROWS))]
    feed.sort(key=lambda row: row["paid_at"], reverse=True)
    return {"feed": feed[:PULSE_ROWS], "today": {p: _sums(con, p, today)["amounts"] for p in PRODUCTS},
            "star_rub": rate, "rub": rub, "rows": feed_rows(con, today, rate)}


PERSON_ROWS = 300


def person(con, telegram_id, rate):
    """Оплаты одного человека в GPT и VPN — для общей карточки покупателя.

    Связь — по Telegram ID: он тот же, что у покупателя в боте звёзд, так карточка собирает всё, что человек
    платил у нас. ts — по Москве, rub — в рублях (звёзды по курсу rate). Возвраты в списке есть, в итогах — нет.
    """
    tid = str(int(telegram_id))
    totals = {}
    for product in PRODUCTS:
        n, first, last = con.execute(
            "SELECT COUNT(*), MIN(strftime('%Y-%m-%d %H:%M:%S', paid_at, '+3 hours')), "
            "MAX(strftime('%Y-%m-%d %H:%M:%S', paid_at, '+3 hours')) FROM live_payments "
            "WHERE product=? AND telegram_id=? AND refunded=0", (product, tid)).fetchone()
        if n:
            amounts = {cur: total or 0 for cur, total in con.execute(
                "SELECT currency, SUM(amount) FROM live_payments WHERE product=? AND telegram_id=? AND refunded=0 "
                "AND currency IS NOT NULL GROUP BY currency", (product, tid))}
            totals[product] = {"name": PRODUCTS[product], "payments": n, "rub": round(in_rub(amounts, rate)),
                               "amounts": {cur: round(v, 2) for cur, v in amounts.items()}, "first": first, "last": last}
    rows = [_with_title(dict(zip(("product", "id", "ts", "title", "amount", "currency", "refunded", "purchase_no"), r),
                             rub=None)) for r in con.execute(
        "SELECT product, id, strftime('%Y-%m-%d %H:%M:%S', paid_at, '+3 hours'), title, amount, currency, refunded, "
        "purchase_no FROM live_payments WHERE telegram_id=? ORDER BY paid_at DESC LIMIT ?", (tid, PERSON_ROWS))]
    for row in rows:
        row["rub"] = round(in_rub({row["currency"]: row["amount"] or 0}, rate)) if row["currency"] else None
    name = con.execute("SELECT first_name, username FROM live_payments WHERE telegram_id=? AND "
                       "(first_name IS NOT NULL OR username IS NOT NULL) ORDER BY paid_at DESC LIMIT 1", (tid,)).fetchone()
    who = {"name": name[0] or "", "username": name[1] or ""} if name else None
    return {"totals": totals, "rows": rows, "who": who, "rate": rate}


FEED_LAST = 30           # в общий список оплат: все сегодняшние оплаты проектов и не меньше стольких последних
FEED_TODAY_MAX = 300
FEED_COLS = ("product", "id", "ts", "title", "amount", "currency", "purchase_no", "telegram_id", "username", "first_name")


def feed_rows(con, today, rate):
    """Оплаты GPT и VPN для общего списка на главном экране — рядом с оплатами бота звёзд.

    ts — время по Москве (как у бота звёзд), rub — сумма в рублях (звёзды по курсу rate). Возвраты не показываем.
    Имя и ник — как у покупателей бота звёзд в той же ленте: страница показывает, кто купил.
    """
    sql = ("SELECT product, id, strftime('%Y-%m-%d %H:%M:%S', paid_at, '+3 hours'), title, amount, currency, purchase_no, "
           "telegram_id, username, first_name FROM live_payments WHERE refunded=0 AND {} ORDER BY paid_at DESC LIMIT ?")
    rows = {}
    for r in list(con.execute(sql.format("day=?"), (today, FEED_TODAY_MAX))) + list(con.execute(sql.format("1"), (FEED_LAST,))):
        row = dict(zip(FEED_COLS, r))
        rub = round(in_rub({row["currency"]: row["amount"] or 0}, rate)) if row["currency"] else None
        rows.setdefault((row["product"], row["id"]), _with_title(dict(row, rub=rub)))
    return sorted(rows.values(), key=lambda row: row["ts"], reverse=True)
