"""Разовое письмо всем людям бота звёзд: «в январе Premium подорожает» — с анимацией сверху и одной кнопкой.

Живёт отдельно от рассылок возврата (winback, sender): у каждого из них свой выбор людей, лимиты и отдых в неделю,
а это письмо уходит всем по одному разу, даже если сегодня человеку уже писала обычная рассылка бота звёзд. GPT и VPN —
другие проекты: после их письма это ждёт сутки (sender.APART), и наоборот.

Без «Одобрить» во вкладке «Возвраты» не уходит никому: до этого только считаем людей. Очередь — таблица oneoff,
волнами: купившие, потом кто заходил в бота, потом кто открывал оплату (WAVES). Записи без единого следа — в базе бота
их большинство, 798 тысяч из них загружены одной секундой 2 апреля — отдельная волна REST со своей кнопкой: сначала
видно, сколько писем доходит до живых.

Отметка «взяли в отправку» ставится ДО отправки: упал процесс или Telegram не ответил — второй раз не пришлём.
Вернуть человека в очередь можно, только когда Telegram точно не принял письмо (429, нет связи, токен, сбой письма).
Скорость RATE ниже лимита Telegram (около 30 в секунду): тем же токеном бот отвечает покупателям.
"""
import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import campaign, sender

log = logging.getLogger("oneoff")

BOT = "stars"
TITLE = "Premium в январе дороже"
TEXT = ("Привет, {имя}!\nTelegram предупреждает: в январе Premium подорожает. **Самое время** продлить его себе или "
        "подарить близким, пока цена прежняя. С наступающим!")
BUTTON = "Порадовать себя и близких"
BUTTON_ACTION = "MENU_BUY_PREMIUM"       # раздел Premium: сроки с ценами и «Подарить» (сроки вне раздела бот не открывает)
# Ролик уже лежит в Telegram: номер файла работает только у бота звёзд. Исходник — previews/premium-january.
CLIP = {"type": "animation", "media": "CgACAgQAAxUHayzMhhd9viWlaVt2zvr5GEVnw-4AAt0kAAIaomhRZI08193I3Wk9BA",
        "width": 1200, "height": 900, "duration": 4}
UNTIL = "2026-12-31 23:00:00"            # с января текст — неправда

WAVES = ("покупали у нас", "заходили в бота", "открывали оплату")
MAIN, REST = len(WAVES), len(WAVES) + 1  # волны 1…MAIN уходят по «Одобрить», REST — по своей кнопке
USER_MAX = 10 ** 12                      # длиннее — не люди из Telegram (служебные записи)

RATE = 14                                # писем в секунду
BATCH = 20
FLIGHTS = 6                              # пачек в пути: письмо с роликом Telegram принимает до 2 с, ждать каждую — вдвое медленнее
IDLE = 15
RETRY_DOWN = 60                          # Telegram недоступен — пауза в минуту
CHUNK = 20000                            # записей очереди за раз: долго базу не держим
SLOWER, PERIOD_MAX = 1.3, 10             # после «слишком часто» — реже, но не реже пачки в 10 секунд…
FASTER = 0.995                           # …и понемногу обратно к RATE, пока Telegram принимает
SHOW_EVERY = 30                          # секунд: как часто страница узнаёт новые цифры, пока письмо уходит
USUAL_DAYS = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS oneoff(
  user_id INTEGER PRIMARY KEY, wave INTEGER NOT NULL, sent TEXT, ok INTEGER, error TEXT);
CREATE INDEX IF NOT EXISTS oneoff_next ON oneoff(wave, user_id) WHERE sent IS NULL;
CREATE TABLE IF NOT EXISTS oneoff_stat(
  wave INTEGER PRIMARY KEY, total INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0, gone INTEGER NOT NULL DEFAULT 0);
"""
# meta: oneoff_state — on или paused (нет — ждёт «Одобрить»); oneoff_started — когда одобрили; oneoff_rest=on — и молчунам;
# oneoff_filled — какой набор людей уже в очереди (шаги FILL_*).
FILL_COUNT, FILL_START, FILL_REST = "count", "start", "rest"


def _meta(con, key):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _set_meta(con, key, value):
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def message(name):
    """Письмо для sendRichMessage: ролик, приветствие по имени (нет имени — просто «Привет!»), текст и кнопка."""
    text = campaign.fill(TEXT, {"имя": name} if name else {})
    rich = campaign.rich_message(text, "premium_gift", BUTTON)
    button = {"text": [campaign._emoji(campaign.PREMIUM_EMOJI, "👑"), " " + BUTTON], "style": "success",
              "callback_data": BUTTON_ACTION}
    body = [b for b in rich["blocks"] if b["type"] != "buttons"]
    return {"rich_message": dict(rich, blocks=[{"type": "animation", "animation": dict(CLIP)}] + body
                                 + [{"type": "buttons", "buttons": [button]}])}


def decide(con, action, now):
    """Решение владельца со страницы: start — одобрить или продолжить, pause — пауза, rest — отправить и молчунам."""
    if action not in ("start", "pause", "rest"):
        raise ValueError("непонятное действие")
    if action != "pause" and now >= UNTIL:
        raise ValueError("письмо про январские цены после Нового года не отправляем")
    started = _meta(con, "oneoff_started")
    if action == "rest":
        if not started:
            raise ValueError("сначала одобрите письмо")
        _set_meta(con, "oneoff_rest", "on")
        campaign.note(con, now, "sending", "Письмо «%s»: отправляем и тем, кто давно молчит" % TITLE)
        return
    if action == "pause" and not started:
        raise ValueError("письмо ещё не отправляется")
    _set_meta(con, "oneoff_state", "on" if action == "start" else "paused")
    if action == "start" and not started:
        _set_meta(con, "oneoff_started", now)
    campaign.note(con, now, "sending", "Письмо «%s»: %s" % (
        TITLE, "пауза" if action == "pause" else "продолжили" if started else "одобрено, уходит людям"))


def _eligible():
    """Условие на запись users u: живой человек с русским языком, не админ, этого бота не блокировал."""
    groups = ",".join("'%s'" % g for g in campaign.ARMS if campaign.bot_of(g) == BOT)
    return ("u.is_admin=0 AND u.user_id>0 AND u.user_id<%d AND COALESCE(u.lang,'')<>'en' AND u.user_id NOT IN "
            "(SELECT user_id FROM winback WHERE ok=0 AND reason IN (%s))" % (USER_MAX, groups))


class Oneoff:
    """Отправка разового письма. Другое такое письмо (newyear) берёт её целиком: своя таблица, свой бот, свои люди и текст."""
    KEY = TABLE = "oneoff"                   # приставка отметок в meta и таблица очереди (рядом — <TABLE>_stat)
    SCHEMA, UNTIL = SCHEMA, UNTIL
    BOT_TITLE, BOT_NAME = "Бот звёзд", "бота звёзд"

    def __init__(self, db_path, client, now, flights=FLIGHTS):
        """client — клиент бота (keepclient.KeepClient); now — часы бота (store.now); flights — сколько пачек сразу в пути."""
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.executescript(self.SCHEMA)
        self.client, self.now = client, now
        self.period = BATCH / RATE               # секунд на пачку; после 429 — больше
        self.paused_until = 0
        self.stop_event = threading.Event()
        self.version, self._shown = 0, 0
        self.status = {"state": "wait", "error": None}
        self.flights, self._flight = flights, []  # пачки, чьих ответов ещё ждём: [(люди, ответы)]
        self._pool = ThreadPoolExecutor(BATCH * flights, thread_name_prefix=self.KEY)

    def start(self):
        threading.Thread(target=self._run, name=self.KEY, daemon=True).start()

    def close(self):
        self.stop_event.set()
        self._pool.shutdown(wait=True)
        self.db.close()

    def _run(self):
        while not self.stop_event.is_set():
            began = time.time()
            try:
                busy = self.tick()
            except Exception:  # фоновый поток не должен умирать
                log.exception("сбой разового письма")
                self.db.rollback()
                busy = False
            self.stop_event.wait(max(0.05, self.period - (time.time() - began)) if busy else IDLE)

    def _set(self, state, error=None):
        if (state, error) != (self.status["state"], self.status["error"]) or time.time() - self._shown > SHOW_EVERY:
            self.version += 1
            self._shown = time.time()
        self.status = {"state": state, "error": error}

    def tick(self, now=None):
        """Одна пачка. True — письма ещё уходят, следующую пачку можно брать без долгой паузы."""
        now = now or self.now()
        self._collect(self.flights)              # ответы ушедших пачек сохраняем и на паузе, и ночью
        if now >= self.UNTIL:
            self._set("over")
            return bool(self._flight)
        self._fill()
        state = _meta(self.db, self.KEY + "_state")
        if state != "on":
            self._set("paused" if state else "pending")
            return bool(self._flight)
        if not self._open(now):
            self._set("hours")
            return bool(self._flight)
        if time.time() < self.paused_until:
            return bool(self._flight)
        rows = self._claim(now)
        if not rows:
            if self._flight:                     # кого-то из них Telegram ещё может вернуть в очередь
                return True
            self._set(self._idle(now))
            return False
        self._flight.append((rows, [self._pool.submit(self._send, row) for row in rows]))
        self._collect(self.flights)
        return bool(self._flight) or time.time() >= self.paused_until

    def _open(self, now):
        """Можно ли сейчас писать людям."""
        return sender.SEND_FROM <= int(now[11:13]) < sender.SEND_UNTIL

    def _idle(self, now):
        """Почему писать больше некому (для карточки)."""
        return "done"

    def _collect(self, most):
        """Ответы пачек, которые уже пришли целиком, — на диск; пачек в пути не меньше most — ждём самую старую."""
        while self._flight and (len(self._flight) >= most or all(f.done() for f in self._flight[0][1])):
            rows, answers = self._flight[0]
            self._settle(rows, [f.result() for f in answers])
            self._flight.pop(0)

    # ---- очередь ----

    def _fill(self):
        """Очередь людей: до «Одобрить» — посчитать, после — добавить новых; молчуны — только по своей кнопке."""
        filled = _meta(self.db, "oneoff_filled")
        rest = _meta(self.db, "oneoff_rest") == "on"
        want = FILL_REST if rest else FILL_START if _meta(self.db, "oneoff_started") else FILL_COUNT
        if filled == want:
            return
        self._fill_main()
        if rest:
            self._fill_rest()
        silent = self.db.execute("SELECT COUNT(DISTINCT u.user_id) FROM users u WHERE " + _eligible()
                                 + " AND NOT EXISTS(SELECT 1 FROM oneoff q WHERE q.user_id=u.user_id AND q.wave<=?)",
                                 (MAIN,)).fetchone()[0]
        totals = dict(self.db.execute("SELECT wave, COUNT(*) FROM oneoff GROUP BY wave"))
        totals[REST] = max(silent, totals.get(REST, 0))
        for wave in range(1, REST + 1):
            self.db.execute("INSERT INTO oneoff_stat(wave,total) VALUES(?,?) ON CONFLICT(wave) DO UPDATE SET total=excluded.total",
                            (wave, totals.get(wave, 0)))
        _set_meta(self.db, "oneoff_filled", want)
        self.db.commit()
        self.version += 1
        log.info("разовое письмо: в очереди %s", totals)

    def _fill_main(self):
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS trace(user_id INTEGER PRIMARY KEY, wave INTEGER)")
        self.db.execute("DELETE FROM trace")
        for wave, source in enumerate(("orders WHERE bot=? AND state=1", "events WHERE bot=?", "lookers WHERE bot=?"), 1):
            self.db.execute("INSERT OR IGNORE INTO trace SELECT DISTINCT user_id, %d FROM %s AND user_id IS NOT NULL"
                            % (wave, source), (BOT,))
        self.db.commit()
        self._copy("SELECT t.user_id, t.wave FROM trace t WHERE t.user_id>? AND EXISTS(SELECT 1 FROM users u WHERE "
                   "u.user_id=t.user_id AND " + _eligible() + ") ORDER BY t.user_id LIMIT ?")
        self.db.execute("DELETE FROM trace")
        self.db.commit()

    def _fill_rest(self):
        self._copy("SELECT DISTINCT u.user_id, %d FROM users u WHERE u.user_id>? AND %s ORDER BY u.user_id LIMIT ?"
                   % (REST, _eligible()))

    def _copy(self, query):
        """Людей из запроса — в очередь частями; кто уже в ней, остаётся со своей волной и отметкой."""
        last = 0
        while not self.stop_event.is_set():
            rows = self.db.execute(query, (last, CHUNK)).fetchall()
            if not rows:
                return
            self.db.executemany("INSERT OR IGNORE INTO oneoff(user_id,wave) VALUES(?,?)", rows)
            self.db.commit()
            last = rows[-1][0]
        raise InterruptedError("остановка: очередь дособерём после запуска")

    # ---- отправка ----

    def _claim(self, now):
        """Следующая пачка [(человек, волна, имя)] — уже с отметкой «отправлено»: повтора не будет, что бы ни случилось."""
        top = REST if _meta(self.db, "oneoff_rest") == "on" else MAIN
        rows = self.db.execute(
            "SELECT q.user_id, q.wave, (SELECT p.name FROM people p WHERE p.user_id=q.user_id) FROM oneoff q "
            "WHERE q.sent IS NULL AND q.wave<=? AND NOT EXISTS(SELECT 1 FROM winback w WHERE w.user_id=q.user_id AND "
            + campaign.PROJECT_LETTER_SQL + " AND w.control=0 AND COALESCE(w.ok,1)=1 AND w.sent>?) "
            "ORDER BY q.wave, q.user_id LIMIT ?", (top, sender.apart_since(now), BATCH)).fetchall()
        self._take(rows, now)
        return rows

    def _take(self, rows, now):
        """Отметка «взяли в отправку» — до самой отправки."""
        self.db.executemany("UPDATE %s SET sent=? WHERE user_id=?" % self.TABLE, [(now[:19], row[0]) for row in rows])
        self._count("sent", [row[1] for row in rows], 1)
        self.db.commit()

    def _count(self, column, waves, sign):
        self.db.executemany("UPDATE %s_stat SET %s=%s+? WHERE wave=?" % (self.TABLE, column, column), [(sign, w) for w in waves])

    def _letter(self, row):
        """Письмо человеку из очереди: row — (человек, волна, имя, …)."""
        return message(campaign.clean_name(row[2]))

    def _send(self, row):
        """Письмо одному человеку (в своём потоке, базу не трогаем): None — ушло, иначе отказ Telegram."""
        try:
            letter = dict(self._letter(row), chat_id=row[0])
        except Exception as exc:                     # письмо не собралось — людям оно точно не ушло
            log.exception("разовое письмо не собралось")
            return sender.TelegramError(400, "письмо не собралось: %s" % type(exc).__name__)
        try:
            self.client.call(sender.SEND, letter)
        except sender.TelegramError as exc:
            return exc
        except Exception as exc:                     # неизвестно, дошло ли: второй раз не пришлём
            log.exception("разовое письмо: сбой отправки")
            return sender.TelegramError(sender.TIMEOUT, "сбой отправки: %s" % type(exc).__name__)
        return None

    def _settle(self, rows, answers):
        """Ответы Telegram на одну пачку — на диск; отказ всей пачке — пауза."""
        back, odd, lost, offline, trouble = [], [], [], [], None
        for (uid, wave), exc in zip((row[:2] for row in rows), answers):
            if exc is None:
                self._mark(uid, wave, 1, None)
            elif sender.blocked(exc):
                self._mark(uid, wave, 0, sender.blocked(exc))
            elif exc.code == 0:                      # соединение не открылось: письмо не ушло, человек — снова в очередь
                back.append((uid, wave))
                offline.append(exc)
            elif exc.code in (401, 429):             # письмо точно не принято — человек вернётся в очередь
                back.append((uid, wave))
                trouble = exc if trouble is None or exc.code == 401 else trouble
            elif exc.code == 400:
                odd.append((uid, wave, exc))
            else:                                    # не ответил вовремя или сбой у Telegram: могло дойти
                self._mark(uid, wave, None, exc.text)
                lost.append(exc)
        if len(odd) * 2 > len(rows) and len(odd) > 1:   # отказ почти всем — дело в письме, а не в людях
            back += [(uid, wave) for uid, wave, _ in odd]
            trouble = trouble or odd[0][2]
        else:
            for uid, wave, exc in odd:
                self._mark(uid, wave, 0, exc.text)
        if len(offline) * 2 > len(rows):             # связи нет почти ни у кого; одиночный сбой никого не держит
            trouble = trouble or offline[0]
        if len(lost) * 2 > len(rows) and len(lost) > 1:   # Telegram лежит — ждём, а не жжём очередь
            trouble = trouble or lost[0]
        self.db.executemany("UPDATE %s SET sent=NULL WHERE user_id=?" % self.TABLE, [(uid,) for uid, _ in back])
        self._count("sent", [wave for _, wave in back], -1)
        self.db.commit()
        if trouble is None:
            self.period = max(BATCH / RATE, self.period * FASTER)
            if time.time() >= self.paused_until:  # сбой предыдущей пачки ещё показываем
                self._set("sending")
            return
        self._rest_after(trouble)

    def _rest_after(self, exc):
        """Пауза после отказа: сколько — зависит от причины."""
        if exc.code == 429:
            wait = int(exc.retry_after or 5) + 1
            self.period = min(PERIOD_MAX, self.period * SLOWER)
            self._set("sending")
            log.warning("разовое письмо: Telegram просит подождать %d с, дальше пачка раз в %.1f с", wait, self.period)
        elif exc.code == 401:
            wait = sender.RETRY_AUTH
            self._set("error", "токен %s не принят — пауза на час" % self.BOT_NAME)
        elif exc.code == 0 or exc.code == sender.TIMEOUT or exc.code >= 500:
            wait = RETRY_DOWN
            self._set("error", exc.text)
        else:
            wait = sender.RETRY_BAD
            self._set("error", "Telegram отклонил письмо: %s" % exc.text)
        if exc.code != 429:
            log.warning("разовое письмо: отказ %s (%s), пауза %d с", exc.code, exc.text, wait)
        self.paused_until = time.time() + wait

    def _mark(self, uid, wave, ok, error):
        self.db.execute("UPDATE %s SET ok=?, error=? WHERE user_id=?" % self.TABLE, (ok, error and error[:200], uid))
        if ok is not None:
            self._count("ok" if ok else "gone", [wave], 1)

    def _sample(self, chat_id, name):
        """Письмо для пробы: как его увидит этот человек."""
        return self._letter((chat_id, None, name))

    def test(self, chat_id):
        """Это же письмо одному человеку (себе), очередь не трогаем. Возвращает (текст ошибки или None, пояснение)."""
        try:
            letter = self._sample(chat_id, (self.client.call("getChat", {"chat_id": chat_id}) or {}).get("first_name"))
            sent = self.client.call(sender.SEND, dict(letter, chat_id=chat_id))
        except sender.TelegramError as exc:
            if sender.blocked(exc):
                return "%s не может вам написать: сначала откройте его и нажмите «Старт»" % self.BOT_TITLE, None
            return exc.text, None
        return None, sender.emoji_note(len(campaign.emoji_ids(letter)), sent)


# ---- для вкладки ----

def report(con, now, status=None):
    """Карточка письма во вкладке «Возвраты»: сколько людей, сколько ушло и дошло, кто купил Premium после письма.
    None — таблицы ещё нет (нет токена бота звёзд)."""
    try:
        stat = {w: dict(total=t, sent=s, ok=o, gone=g) for w, t, s, o, g in
                con.execute("SELECT wave, total, sent, ok, gone FROM oneoff_stat")}
    except sqlite3.OperationalError:
        return None
    empty = dict(total=0, sent=0, ok=0, gone=0)
    waves = [dict(stat.get(i, empty), title=title) for i, title in enumerate(WAVES, 1)]
    main = {k: sum(w[k] for w in waves) for k in empty}
    rest, rest_on = stat.get(REST, dict(empty)), _meta(con, "oneoff_rest") == "on"
    chosen, started = _meta(con, "oneoff_state"), _meta(con, "oneoff_started")
    left = main["total"] - main["sent"] + (rest["total"] - rest["sent"] if rest_on else 0)
    if now >= UNTIL:
        state = "over"
    elif not stat:
        state = "counting"
    elif chosen != "on":
        state = chosen or "pending"
    else:
        state = "done" if left <= 0 else "on"
    return {"title": TITLE, "text": TEXT, "button": BUTTON, "state": state, "started": started, "until": UNTIL[:10],
            "waves": waves, "main": main, "rest": rest, "rest_on": rest_on, "left": left, "rate": RATE,
            "live": status, "bought": _bought(con, started, now) if started else None}


def _bought(con, started, now):
    """Кто купил Premium у бота звёзд после письма. Не всех их привело письмо — рядом обычное число покупок в день."""
    where = "o.bot=? AND o.state=1 AND o.product='premium' AND o.ts>=? AND o.ts<=?"
    people, rub, profit = con.execute(
        "SELECT COUNT(DISTINCT o.user_id), COALESCE(SUM(o.rub),0), COALESCE(SUM(o.profit),0) FROM orders o "
        "JOIN oneoff q ON q.user_id=o.user_id WHERE " + where + " AND q.ok=1 AND o.ts>q.sent",
        (BOT, started, now[:19])).fetchone()
    week = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(sender._ts(started) - USUAL_DAYS * 86400))
    usual = con.execute("SELECT COUNT(*) FROM orders o WHERE " + where, (BOT, week, started)).fetchone()[0]
    return {"people": people, "rub": round(rub), "profit": round(profit), "usual_day": round(usual / USUAL_DAYS, 1)}
