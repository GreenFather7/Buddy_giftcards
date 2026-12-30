"""Письмо за час до розыгрыша NFT: «не хватает билета — докупите звёзды и участвуете».

Каждый день в 20:00 бот звёзд разыгрывает NFT-подарок между теми, у кого MIN_TICKETS билета и больше (билет — за каждые
STARS купленных звёзд и за друга). В 19:00 пишем тем, у кого билетов один или два. Сколько их у человека и что разыгрывают
сегодня, говорит API бота: таблица raffle_tickets и раздел raffle в /settings.

Это проверка на неделю (FIRST_DAY…LAST_DAY, решение владельца 28.12.2026): половине подходящих (HOLD, по хешу ID) не пишем
и сравниваем, сколько людей докупило звёзды до 20:00 с письмом и без. Дальше письмо само не уходит.
Похожее письмо 25.12.2026 всем купившим покупок не прибавило: 1,1% с письмом против 1,3% без него.

Одному человеку — не чаще раза в неделю (REST_DAYS), и без письма остаётся тоже он сам, а не новый каждый день. Не пишем:
купил только что; наше письмо было меньше трёх часов назад; за сутки было или сегодня ждёт письмо GPT или VPN.
Отметка «взяли в отправку» ставится ДО отправки: упал процесс или Telegram не ответил — второй раз не пришлём.
Не успели до SEND_UNTIL (сервер лежал) — сегодня не пишем: письмо обещает «до 19:45».
"""
import logging
import sqlite3
import threading
import time
from datetime import date, timedelta

from . import campaign, newyear, oneoff, prizeicon, sender
from .client import ApiError

log = logging.getLogger("raffle")

BOT = "stars"
TITLE = "Не хватает билета до розыгрыша NFT"
FIRST_DAY, LAST_DAY = "2026-12-28", "2027-01-03"
PREPARE_FROM, SEND_FROM, GIVE_UP, SEND_UNTIL = "10:00:00", "19:00:00", "19:15:00", "19:20:00"
DRAW = "20:00:00"
MIN_TICKETS, STARS = 3, 50               # на этих правилах написан текст: сменились — письмо не уходит
HOLD = 0.5
SALT = "raffle-week-1228"
REST_DAYS = 7
FRESH_MIN, QUIET_HOURS = 10, 3           # купил столько минут назад; другое наше письмо — столько часов назад
PAGE = 20000

BUTTON, BUTTON_ACTION = "Докупить звёзды", "MENU_BUY_SELF"
CAPSULE = "Посмотреть подарок"
TICKET = ("5377599075237502153", "🎟")
CHANNEL = {"type": "url", "text": "Звёзды • Buddy", "url": "https://t.me/stars_buddy"}
# **так** — жирным. Ключ — сколько билетов уже есть.
TEXTS = {2: "У вас уже **2 билета** в розыгрыш NFT-подарка, не хватает всего одного. Купите ещё **50 звёзд** до 19:45, "
            "и вы участвуете. Итоги сегодня в 20:00 в канале ",
         1: "У вас уже есть **билет** в розыгрыш NFT-подарка. Для участия нужно 3: купите ещё **100 звёзд** до 19:45, "
            "и вы участвуете. Итоги сегодня в 20:00 в канале "}

BATCH = 20
GAP = 0.08                               # секунд между письмами: не чаще ~12 в секунду, лимит Telegram — около 30
IDLE = 15
ICON_EVERY = 600                         # не нашли эмодзи или нет связи — спросим через 10 минут
ODD_MAX = 3                              # столько отказов подряд — дело в письме, а не в людях

SCHEMA = """
CREATE TABLE IF NOT EXISTS raffle_days(
  day TEXT PRIMARY KEY, url TEXT, icon TEXT, at TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS raffle_letters(
  user_id INTEGER NOT NULL, day TEXT NOT NULL, tickets INTEGER NOT NULL, control INTEGER NOT NULL,
  at TEXT NOT NULL, sent TEXT, ok INTEGER, error TEXT, PRIMARY KEY(user_id, day)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS raffle_letters_day ON raffle_letters(day, control, sent);
"""
# meta: raffle_state=paused — владелец поставил на паузу (нет — идёт).

# Людям, у кого сейчас меньше MIN_TICKETS билетов (таблица raffle_now), можно ли писать.
WHO_SQL = """
SELECT t.user_id, t.tickets FROM raffle_now t
WHERE EXISTS(SELECT 1 FROM users u WHERE u.user_id=t.user_id AND {eligible})
  AND NOT EXISTS(SELECT 1 FROM raffle_letters r WHERE r.user_id=t.user_id AND r.day>:rest)
  AND NOT EXISTS(SELECT 1 FROM orders o WHERE o.user_id=t.user_id AND o.state=1 AND o.seen>:fresh)
  AND NOT EXISTS(SELECT 1 FROM oneoff q WHERE q.user_id=t.user_id AND q.sent>:quiet)
  AND NOT EXISTS(SELECT 1 FROM newyear n WHERE n.user_id=t.user_id AND COALESCE(n.ok,1)=1 AND n.sent>:apart)
  AND NOT EXISTS(SELECT 1 FROM winback w WHERE w.user_id=t.user_id AND w.control=0 AND (w.sent>:quiet OR ({project}
        AND (w.sent>:apart OR (w.day=:day AND w.sent IS NULL AND w.variant IS NOT NULL AND COALESCE(w.skipped,0)=0)))))
ORDER BY t.tickets DESC, t.user_id"""


class Rules(ValueError):
    """Сегодня письма не будет: приза нет или правила розыгрыша уже не те, что в тексте."""


def _meta(con, key):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _ago(now, seconds):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(sender._ts(now) - seconds))


def _bold(text):
    """«У вас **2 билета**» → куски RichText."""
    return [{"type": "bold", "text": bit} if i % 2 else bit for i, bit in enumerate(text.split("**")) if bit]


def message(name, tickets, url, icon=None):
    """Письмо для sendRichMessage: приветствие, текст, отдельной строкой капсула с подарком и кнопка «Докупить»."""
    pre = campaign._emoji(icon, "🎁") if icon else "🎁"
    blocks = [
        {"type": "heading", "size": 1, "text": [campaign._emoji(*TICKET), " Привет, %s!" % name if name else " Привет!"]},
        {"type": "paragraph", "text": _bold(TEXTS[tickets]) + [CHANNEL, "."]},
        {"type": "paragraph", "text": "\u00a0"},           # пустая строка: отделяет капсулу от текста
        {"type": "paragraph", "text": [{"type": "button", "button": {"text": [pre, " " + CAPSULE], "url": url}}]},
        {"type": "buttons", "buttons": [{"text": BUTTON, "style": "success", "callback_data": BUTTON_ACTION}]}]
    return {"rich_message": {"blocks": blocks}}


def prize(settings, day):
    """Ссылка на сегодняшний приз из /settings; Rules — писать нельзя."""
    raffle = settings.get("raffle") if isinstance(settings, dict) else None
    raffle = raffle if isinstance(raffle, dict) else {}
    url = (raffle.get("gift") or {}).get("url")
    if not prizeicon.parse(url):
        raise Rules("бот не выбрал подарок для розыгрыша")
    if raffle.get("draw_at") != "%s %s" % (day, DRAW):
        raise Rules("розыгрыш сегодня не в 20:00")
    if (raffle.get("min_tickets"), raffle.get("stars_per_ticket")) != (MIN_TICKETS, STARS):
        raise Rules("правила билетов сменились, текст письма устарел")
    return url


def short(cols, rows, day):
    """{человек: билетов} — у кого в сегодняшнем розыгрыше билеты есть, но меньше MIN_TICKETS.
    В таблице бота остались и строки старых розыгрышей — их не берём."""
    at = {name: i for i, name in enumerate(cols)}
    kinds = [i for name, i in at.items() if name.startswith("tickets_")]
    have = {}
    for row in rows:
        if str(row[at["raffle_date"]])[:10] == day:
            uid = int(row[at["user_id"]])
            have[uid] = have.get(uid, 0) + sum(int(row[i] or 0) for i in kinds)
    return {uid: n for uid, n in have.items() if 0 < n < MIN_TICKETS}


def decide(con, action, now):
    """Кнопки владельца: pause — пауза, start — продолжить."""
    if action not in ("start", "pause"):
        raise ValueError("непонятное действие")
    con.execute("INSERT INTO meta(key,value) VALUES('raffle_state',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("paused" if action == "pause" else "on",))
    campaign.note(con, now, "sending", "Письмо «%s»: %s" % (TITLE, "пауза" if action == "pause" else "продолжили"))


class Raffle:
    def __init__(self, db_path, client, api, now, find=prizeicon.find):
        """client — sender.BotClient бота звёзд; api — client.ApiClient (только чтение); now — часы бота (store.now)."""
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(oneoff.SCHEMA + newyear.SCHEMA + SCHEMA)
        self.path, self.client, self.api, self.now, self._find = db_path, client, api, now, find
        self.stop_event = threading.Event()
        self.version = 0
        self.status = {"state": "wait", "error": None}
        self._icon_at, self._paused_until, self._odd = 0, 0, 0

    def start(self):
        threading.Thread(target=self._run, name="raffle", daemon=True).start()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                busy = self.tick()
            except Exception:  # фоновый поток не должен умирать
                log.exception("сбой письма о розыгрыше")
                self.db.rollback()
                busy = False
            self.stop_event.wait(GAP if busy else IDLE)

    def _set(self, state, error=None):
        if (state, error) != (self.status["state"], self.status["error"]):
            self.version += 1
            self.status = {"state": state, "error": error}

    def tick(self, now=None):
        """Один шаг. True — письма ещё уходят, следующую пачку можно брать сразу."""
        now = now or self.now()
        day, clock = now[:10], now[11:19]
        if not FIRST_DAY <= day <= LAST_DAY:
            self._set("over" if day > LAST_DAY else "wait")
            return False
        if _meta(self.db, "raffle_state") == "paused":
            self._set("paused")
            return False
        if not PREPARE_FROM <= clock < SEND_UNTIL:
            self._set("wait")
            return False
        if clock < SEND_FROM:
            self._prepare(day)
            self._set("wait")
            return False
        if time.time() < self._paused_until:
            return False
        try:
            url, icon = self._chosen(day) or self._choose(day, now)
        except Rules as exc:                         # подарок могут выбрать позже: до GIVE_UP спрашиваем ещё
            self._set("error", str(exc))
            if clock >= GIVE_UP:
                self._skip(day, now, str(exc))
            return False
        except ApiError as exc:
            log.warning("письмо о розыгрыше: API бота не ответил (%s)", exc.status)
            self._set("error", "бот не ответил, сколько у людей билетов")
            return False
        return self._batch(day, url, icon) if url else False

    # ---- подарок и люди ----

    def _saved(self, day):
        return self.db.execute("SELECT url, icon, at FROM raffle_days WHERE day=?", (day,)).fetchone()

    def _chosen(self, day):
        """(ссылка, эмодзи), если людей на сегодня уже выбрали; день пропускаем — (None, None)."""
        row = self._saved(day)
        return (row[0], row[1]) if row and row[2] else None

    def _prepare(self, day):
        """Заранее, до 19:00: какой сегодня подарок и его эмодзи."""
        row = self._saved(day)
        if time.time() < self._icon_at or (row and (row[1] or row[2])):
            return
        self._icon_at = time.time() + ICON_EVERY
        try:
            url = prize(self.api.get("/settings"), day)
        except (Rules, ApiError) as exc:
            log.warning("письмо о розыгрыше: подарок пока не узнали (%s)", exc)
            return
        self._save_prize(day, url, self._icon(url))

    def _icon(self, url):
        """Эмодзи подарка; не вышло — None: в капсуле будет обычный 🎁."""
        try:
            icon = self._find(self.client, url)
        except Exception as exc:                     # эмодзи — украшение: из-за него письмо не отменяем
            log.warning("письмо о розыгрыше: эмодзи подарка не получили (%s)", type(exc).__name__)
            return None
        log.info("письмо о розыгрыше: подарок %s, эмодзи %s", url, icon or "не нашли")
        return icon

    def _save_prize(self, day, url, icon):
        self.db.execute("INSERT INTO raffle_days(day,url,icon) VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET "
                        "url=excluded.url, icon=excluded.icon", (day, url, icon))
        self.db.commit()

    def _choose(self, day, now):
        """19:00: кому не хватает билетов прямо сейчас; половине из них не пишем — для сравнения."""
        url = prize(self.api.get("/settings"), day)
        row = self._saved(day)
        if not row or row[0] != url:                 # подарок сменили после подготовки
            self._save_prize(day, url, self._icon(url))
        have = short(*self._tickets(), day)
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS raffle_now(user_id INTEGER PRIMARY KEY, tickets INTEGER)")
        self.db.execute("DELETE FROM raffle_now")
        self.db.executemany("INSERT INTO raffle_now VALUES(?,?)", have.items())
        self.db.commit()                             # иначе запись ниже не дождётся соседних потоков: «database is locked»
        rest = (date.fromisoformat(day) - timedelta(days=REST_DAYS)).isoformat()
        people = self.db.execute(
            WHO_SQL.format(eligible=oneoff._eligible(), project=campaign.PROJECT_LETTER_SQL),
            {"day": day, "rest": rest, "fresh": _ago(now, FRESH_MIN * 60), "quiet": _ago(now, QUIET_HOURS * 3600),
             "apart": sender.apart_since(now)}).fetchall()
        self.db.executemany(
            "INSERT OR IGNORE INTO raffle_letters(user_id,day,tickets,control,at) VALUES(?,?,?,?,?)",
            [(uid, day, n, int(campaign.unit(uid, SALT) < HOLD), now[:19]) for uid, n in people])
        self.db.execute("UPDATE raffle_days SET at=?, error=NULL WHERE day=?", (now[:19], day))
        self.db.commit()
        self.version += 1
        log.info("письмо о розыгрыше: билетов не хватает %d, выбрали %d", len(have), len(people))
        return self._chosen(day)

    def _tickets(self):
        cols, rows, after = self.api.rows("raffle_tickets", limit=PAGE, patient=False)
        while after is not None:
            _, more, after = self.api.rows("raffle_tickets", after=after, limit=PAGE, patient=False)
            if not more:
                break
            rows = rows + more
        return cols, rows

    def _skip(self, day, now, why):
        """Сегодня не пишем: приза нет или правила сменились."""
        self.db.execute("INSERT INTO raffle_days(day,at,error) VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET url=NULL, "
                        "at=excluded.at, error=excluded.error", (day, now[:19], why))
        campaign.note(self.db, now, "sending", "Письмо «%s» сегодня не ушло: %s" % (TITLE, why))
        self.db.commit()
        self.version += 1
        log.warning("письмо о розыгрыше: сегодня не пишем — %s", why)

    # ---- отправка ----

    def _batch(self, day, url, icon):
        rows = self.db.execute(
            "SELECT r.user_id, r.tickets, (SELECT p.name FROM people p WHERE p.user_id=r.user_id) FROM raffle_letters r "
            "WHERE r.day=? AND r.control=0 AND r.sent IS NULL ORDER BY r.tickets DESC, r.user_id LIMIT ?",
            (day, BATCH)).fetchall()
        if not rows:
            self._set("done")
            return False
        self._set("sending")
        for uid, tickets, name in rows:
            now = self.now()
            if (self.stop_event.is_set() or now[11:19] >= SEND_UNTIL or now[:10] != day
                    or _meta(self.db, "raffle_state") == "paused"):
                return False
            self._mark(uid, day, now[:19], None, None)
            if not self._answer(uid, day, now, self._send(uid, message(campaign.clean_name(name), tickets, url, icon))):
                return False
            self.stop_event.wait(GAP)
        self.version += 1
        return True

    def _send(self, uid, letter):
        """None — ушло, иначе отказ Telegram."""
        try:
            self.client.call(sender.SEND, dict(letter, chat_id=uid))
        except sender.TelegramError as exc:
            return exc
        except Exception as exc:                     # неизвестно, дошло ли: второй раз не пришлём
            log.exception("письмо о розыгрыше: сбой отправки")
            return sender.TelegramError(sender.TIMEOUT, "сбой отправки: %s" % type(exc).__name__)
        return None

    def _answer(self, uid, day, now, exc):
        """Ответ Telegram — на диск. False — пауза: Telegram просит подождать, лежит или отклоняет само письмо."""
        if exc is None:
            self._mark(uid, day, now[:19], 1, None)
            self._odd = 0
            return True
        if sender.blocked(exc):
            self._mark(uid, day, now[:19], 0, sender.blocked(exc))
            return True
        if exc.code in (0, 401, 429):                # письмо точно не принято — человек вернётся в очередь
            self._mark(uid, day, None, None, None)
            wait = int(exc.retry_after or 5) + 1 if exc.code == 429 else sender.RETRY_AUTH if exc.code == 401 else IDLE
            return self._pause(exc, wait)
        self._mark(uid, day, now[:19], 0 if exc.code == 400 else None, exc.text)
        self._odd += 1
        return self._pause(exc, sender.RETRY_BAD) if self._odd >= ODD_MAX else True

    def _pause(self, exc, wait):
        self._paused_until, self._odd = time.time() + wait, 0
        log.warning("письмо о розыгрыше: отказ %s (%s), пауза %d с", exc.code, exc.text, wait)
        if exc.code != 429:
            self._set("error", "токен бота звёзд не принят" if exc.code == 401 else exc.text)
        return False

    def _mark(self, uid, day, sent, ok, error):
        self.db.execute("UPDATE raffle_letters SET sent=?, ok=?, error=? WHERE user_id=? AND day=?",
                        (sent, ok, error and error[:200], uid, day))
        self.db.commit()

    def test(self, chat_id):
        """Это же письмо одному человеку (себе) с сегодняшним подарком. Возвращает (текст ошибки или None, пояснение)."""
        con = sqlite3.connect(self.path, timeout=30)     # свой доступ: зовут из потока страницы
        try:
            row = con.execute("SELECT url, icon FROM raffle_days WHERE url IS NOT NULL ORDER BY day DESC LIMIT 1").fetchone()
        finally:
            con.close()
        if not row:
            return "сегодняшний подарок ещё не известен", None
        try:
            name = campaign.clean_name((self.client.call("getChat", {"chat_id": chat_id}) or {}).get("first_name"))
            letter = message(name, 2, *row)
            sent = self.client.call(sender.SEND, dict(letter, chat_id=chat_id))
        except sender.TelegramError as exc:
            if sender.blocked(exc):
                return "Бот звёзд не может вам написать: сначала откройте его и нажмите «Старт»", None
            return exc.text, None
        return None, sender.emoji_note(len(campaign.emoji_ids(letter)), sent)


# ---- для вкладки ----

# Считаем всех, кого распределили, даже если письмо не дошло или не успело: иначе сравнение с контролем нечестное.
RESULT_SQL = """
SELECT r.day, r.control, COUNT(*), SUM(r.sent IS NOT NULL), SUM(r.ok=1), SUM(r.ok=0), SUM(b.n>0), SUM(b.rub), SUM(b.profit)
FROM raffle_letters r LEFT JOIN (
  SELECT l.user_id, l.day, COUNT(*) n, SUM(o.rub) rub, SUM(o.profit) profit FROM raffle_letters l
  JOIN orders o ON o.user_id=l.user_id AND o.ts>l.at AND o.ts<=l.day||' {draw}'
  WHERE o.bot='stars' AND o.product='stars' AND o.state=1 GROUP BY l.user_id, l.day) b ON b.user_id=r.user_id AND b.day=r.day
GROUP BY r.day, r.control ORDER BY r.day""".format(draw=DRAW)
SIDES = ("letter", "control")


def _side(row=None):
    people, sent, ok, gone, bought, rub, profit = [x or 0 for x in row] if row else [0] * 7
    return {"people": people, "sent": sent, "ok": ok, "gone": gone, "bought": bought,
            "rub": round(rub), "profit": round(profit)}


def _sum(sides):
    return {key: sum(side[key] for side in sides) for key in _side()}


def report(con, now, status=None):
    """Карточка во вкладке «Возвраты»: сколько людей докупило звёзды до розыгрыша с письмом и без него.
    None — таблицы ещё нет (нет токена бота звёзд)."""
    try:
        found = con.execute(RESULT_SQL).fetchall()
        prizes = con.execute("SELECT day, url, error FROM raffle_days ORDER BY day").fetchall()
    except sqlite3.OperationalError:
        return None
    sides = {(day, SIDES[control]): _side(rest) for day, control, *rest in found}
    days = [dict({side: sides.get((day, side), _side()) for side in SIDES}, day=day, url=url, error=error)
            for day, url, error in prizes]
    state = "over" if now[:10] > LAST_DAY else "paused" if _meta(con, "raffle_state") == "paused" else "on"
    return {"title": TITLE, "texts": {str(n): text + CHANNEL["text"] + "." for n, text in TEXTS.items()}, "button": BUTTON,
            "capsule": CAPSULE, "state": state, "first": FIRST_DAY, "last": LAST_DAY, "hour": int(SEND_FROM[:2]), "days": days,
            "live": status, "total": {side: _sum([d[side] for d in days]) for side in SIDES}}
