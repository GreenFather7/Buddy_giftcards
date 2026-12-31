"""Новогоднее письмо GPT-бота: 31 декабря всем, кто не закрыл бота, — «поздравим близких», с роликом и одной кнопкой.

Отправка — от разового письма бота звёзд (oneoff.Oneoff): своя таблица, свой бот, свой текст. Без «Одобрить» во вкладке
«Возвраты» не уходит никому.

Людей делим по хешу ID на две равные половины: первой пишем с 11:00, второй — с 16:00. Письмо получают все, а пять часов
между половинами — честная проверка: одни уже с письмом, другие ещё без него (_effect).

Первая строка — о самом человеке: сколько раз обращался к боту в этом году (gpt_journey.requests). Кому за сутки писал
другой наш бот, ждёт, пока сутки пройдут (sender.APART). После 23:00 «сегодня» — неправда: письмо больше не уходит.
"""
import sqlite3
import time

from . import campaign, oneoff, sender

BOT = "gpt"
TITLE = "Поздравить близких с Новым годом"
HEAD = "С наступающим, {имя}!"
HEAD_ICON = ("5290020955450553912", "🎄")      # свой анимированный значок GPT-бота (previews/gpt-emoji)
MANY = 5                                       # от стольких обращений называем их число
THANKS_MANY = "Спасибо, что были со мной в этом году: вы обращались ко мне уже **{раз}**."
THANKS_FEW = "Спасибо, что заглядывали ко мне в этом году."
THANKS_NEW = "Мы ещё толком не поговорили, а тут такой хороший повод."
TEXT = ("Давайте создадим видео для ваших близких: с Новым годом их поздравит **Дед Мороз, Снегурочка или Санта-Клаус**. "
        "Напишите, кого поздравить и что пожелать, остальное сделаю я.")
# Раздел «Поздравление» GPT-бота: Дед Мороз ребёнку и взрослым, Санта-Клаус, Снегурочка, своё фото, питомец, свой сюжет.
BUTTON, BUTTON_ACTION = "Создать видео", "sh:greeting"
# Ролик уже лежит в Telegram: номер файла работает только у GPT-бота. Исходник — previews/gpt-newyear.
CLIP = {"type": "animation", "media": "CgACAgQAAxkDAAEO3QxrNWeERKEUe0MaUS2NsPI5JAHV4gACaSUAAjoIqFF9OuyZypWDBT0E",
        "width": 1200, "height": 900, "duration": 6}

DAY = "2026-12-31"
WAVES = (DAY + " 11:00:00", DAY + " 16:00:00")   # с какого времени пишем каждой половине
UNTIL = DAY + " 23:00:00"
SALT = "gpt-newyear-2027"
USUAL_DAYS = 7
EFFECT_MIN = 3600                                # секунд между половинами: меньше — сравнивать нечего

SCHEMA = """
CREATE TABLE IF NOT EXISTS newyear(
  user_id INTEGER PRIMARY KEY, wave INTEGER NOT NULL, sent TEXT, ok INTEGER, error TEXT);
CREATE INDEX IF NOT EXISTS newyear_next ON newyear(wave, user_id) WHERE sent IS NULL;
CREATE TABLE IF NOT EXISTS newyear_stat(
  wave INTEGER PRIMARY KEY, total INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0, gone INTEGER NOT NULL DEFAULT 0);
"""
# meta: newyear_state — on или paused (нет — ждёт «Одобрить»); newyear_started — когда одобрили;
# newyear_filled — очередь собрана: count — до «Одобрить», start — после.

# Кому можно: бота не закрыл, не админ, язык не английский (письмо на русском).
WHO_SQL = ("SELECT j.user_id FROM gpt_journey j WHERE j.blocked IS NULL AND j.user_id>0 AND j.user_id<%d AND NOT EXISTS("
           "SELECT 1 FROM users u WHERE u.user_id=j.user_id AND (u.is_admin=1 OR u.lang='en'))" % oneoff.USER_MAX)
# Письма других наших ботов за сутки (q — запись очереди newyear).
REST_SQL = ("NOT EXISTS(SELECT 1 FROM winback w WHERE w.user_id=q.user_id AND w.control=0 AND COALESCE(w.ok,1)=1 AND w.sent>:since) "
            "AND NOT EXISTS(SELECT 1 FROM oneoff o WHERE o.user_id=q.user_id AND COALESCE(o.ok,1)=1 AND o.sent>:since) "
            "AND NOT EXISTS(SELECT 1 FROM raffle_letters r WHERE r.user_id=q.user_id AND r.control=0 AND COALESCE(r.ok,1)=1 "
            "AND r.sent>:since)")
PERSON_SQL = ("(SELECT p.name FROM gpt_people p WHERE p.user_id={id}), "
              "(SELECT j.requests FROM gpt_journey j WHERE j.user_id={id})")


def times(n):
    """«264 раза», «11 раз»."""
    few = 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14
    return "%s %s" % (format(n, ",").replace(",", "\u00a0"), "раза" if few else "раз")


def message(name, requests):
    """Письмо для sendRichMessage: ролик, приветствие, строка о самом человеке, предложение и кнопка."""
    requests = requests or 0
    thanks = THANKS_MANY.replace("{раз}", times(requests)) if requests >= MANY else THANKS_FEW if requests else THANKS_NEW
    head = campaign.fill(HEAD, {"имя": name} if name else {})
    blocks = [{"type": "animation", "animation": dict(CLIP)},
              {"type": "heading", "size": 1, "text": [campaign._emoji(*HEAD_ICON), " " + head]},
              {"type": "paragraph", "text": campaign.rich_text(thanks, {})},
              {"type": "paragraph", "text": campaign.rich_text(TEXT, {})},
              {"type": "buttons", "buttons": [{"text": BUTTON, "style": "success", "callback_data": BUTTON_ACTION}]}]
    return {"rich_message": {"blocks": blocks, "skip_entity_detection": True}}


def decide(con, action, now):
    """Решение владельца со страницы: start — одобрить или продолжить, pause — пауза."""
    if action not in ("start", "pause"):
        raise ValueError("непонятное действие")
    started = oneoff._meta(con, "newyear_started")
    if action == "start" and now >= UNTIL:
        raise ValueError("новогоднее письмо после 23:00 31 декабря не отправляем")
    if action == "pause" and not started:
        raise ValueError("письмо ещё не отправляется")
    oneoff._set_meta(con, "newyear_state", "on" if action == "start" else "paused")
    if action == "start" and not started:
        oneoff._set_meta(con, "newyear_started", now)
    campaign.note(con, now, "sending", "Письмо GPT-бота «%s»: %s" % (
        TITLE, "пауза" if action == "pause" else "продолжили" if started else "одобрено"))


class NewYear(oneoff.Oneoff):
    KEY = TABLE = "newyear"
    SCHEMA, UNTIL = SCHEMA, UNTIL
    BOT_TITLE, BOT_NAME = "GPT-бот", "GPT-бота"

    def __init__(self, db_path, client, now, flights=oneoff.FLIGHTS):
        from . import raffle                     # здесь, а не наверху: он сам смотрит в таблицу newyear
        super().__init__(db_path, client, now, flights)
        self.db.executescript(oneoff.SCHEMA + raffle.SCHEMA)     # письма других ботов (REST_SQL)

    def _open(self, now):
        return now >= WAVES[0] and super()._open(now)

    def _idle(self, now):
        """soon — вторая половина ещё впереди; held — остались те, кому за сутки писал другой наш бот."""
        if now < WAVES[-1]:
            return "soon"
        return "held" if self.db.execute("SELECT 1 FROM newyear WHERE sent IS NULL LIMIT 1").fetchone() else "done"

    def _fill(self):
        """Очередь: до «Одобрить» — посчитать людей, после — один раз добавить тех, кто пришёл позже."""
        want = oneoff.FILL_START if oneoff._meta(self.db, "newyear_started") else oneoff.FILL_COUNT
        if oneoff._meta(self.db, "newyear_filled") in (want, oneoff.FILL_START):
            return
        try:
            people = [uid for (uid,) in self.db.execute(WHO_SQL)]
        except sqlite3.OperationalError:         # вход GPT-бота ещё ни разу не прочитан
            return
        if not people:
            return
        self.db.executemany("INSERT OR IGNORE INTO newyear(user_id,wave) VALUES(?,?)",
                            [(uid, 1 if campaign.unit(uid, SALT) < 0.5 else 2) for uid in people])
        self.db.execute("INSERT INTO newyear_stat(wave,total) SELECT wave, COUNT(*) FROM newyear WHERE 1 GROUP BY wave "
                        "ON CONFLICT(wave) DO UPDATE SET total=excluded.total")
        oneoff._set_meta(self.db, "newyear_filled", want)
        self.db.commit()
        self.version += 1

    def _claim(self, now):
        """Следующая пачка [(человек, половина, имя, сколько раз обращался)] — уже с отметкой «отправлено»."""
        rows = self.db.execute(
            "SELECT q.user_id, q.wave, " + PERSON_SQL.format(id="q.user_id") + " FROM newyear q WHERE q.sent IS NULL "
            "AND q.wave<=:wave AND " + REST_SQL + " ORDER BY q.wave, q.user_id LIMIT :batch",
            {"wave": sum(now >= start for start in WAVES), "since": sender.apart_since(now), "batch": oneoff.BATCH}).fetchall()
        self._take(rows, now)
        return rows

    def _letter(self, row):
        return message(campaign.clean_name(row[2]), row[3])

    def _sample(self, chat_id, name):
        """Владельцу — его собственное письмо: имя из Telegram, число обращений — из данных бота."""
        try:
            row = self.db.execute("SELECT " + PERSON_SQL.format(id="?1"), (chat_id,)).fetchone()
        except sqlite3.OperationalError:         # вход GPT-бота ещё ни разу не прочитан
            row = (None, None)
        return message(campaign.clean_name(name or row[0]), row[1])


# ---- для вкладки ----

def report(con, now, status=None):
    """Карточка письма: сколько людей в каждой половине, сколько ушло и дошло, что изменилось. None — таблицы ещё нет."""
    try:
        stat = {w: dict(total=t, sent=s, ok=o, gone=g) for w, t, s, o, g in
                con.execute("SELECT wave, total, sent, ok, gone FROM newyear_stat")}
    except sqlite3.OperationalError:
        return None
    empty = dict(total=0, sent=0, ok=0, gone=0)
    waves = [dict(stat.get(i, empty), at=start[11:16]) for i, start in enumerate(WAVES, 1)]
    main = {k: sum(w[k] for w in waves) for k in empty}
    chosen, started = oneoff._meta(con, "newyear_state"), oneoff._meta(con, "newyear_started")
    left = main["total"] - main["sent"]
    if now >= UNTIL:
        state = "over"
    elif not stat:
        state = "counting"
    elif chosen != "on":
        state = chosen or "pending"
    else:
        state = "done" if left <= 0 else "on"
    return {"title": TITLE, "head": HEAD.replace("{имя}", "Аня"), "thanks": THANKS_MANY.replace("**", "").replace("{раз}", times(37)),
            "text": TEXT.replace("**", ""), "button": BUTTON, "state": state, "started": started, "waves": waves, "main": main, "left": left,
            "rest": dict(empty), "rate": oneoff.RATE, "live": status,
            "bought": _bought(con, started, now) if main["sent"] else None, "effect": _effect(con, now) if main["sent"] else None}


def _bought(con, started, now):
    """Кто заплатил GPT-боту после своего письма. Не всех привело письмо — рядом обычное число покупателей в день."""
    people, rub = con.execute("SELECT COUNT(DISTINCT g.user_id), COALESCE(SUM(g.rub),0) FROM gpt_pays g JOIN newyear q "
                              "ON q.user_id=g.user_id WHERE q.ok=1 AND g.ts>q.sent AND g.ts<=?", (now[:19],)).fetchone()
    first = con.execute("SELECT MIN(sent) FROM newyear").fetchone()[0] or now[:19]
    week = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(sender._ts(first) - USUAL_DAYS * 86400))
    usual = con.execute("SELECT COUNT(DISTINCT user_id||substr(ts,1,10)) FROM gpt_pays WHERE ts>=? AND ts<?", (week, first)).fetchone()[0]
    return {"people": people, "rub": round(rub), "usual_day": round(usual / USUAL_DAYS, 1)}


def _effect(con, now):
    """Половина с письмом против половины без него, пока вторая ждала: сколько людей что-то сделали в боте и заплатили.
    Считаем всю половину, а не только тех, до кого дошло: иначе сравнение нечестное."""
    first, second = (con.execute("SELECT MIN(sent) FROM newyear WHERE wave=?", (w,)).fetchone()[0] for w in (1, 2))
    until = second or min(now[:19], WAVES[1])
    if not first or sender._ts(until) - sender._ts(first) < EFFECT_MIN:
        return None
    totals = dict(con.execute("SELECT wave, COUNT(*) FROM newyear GROUP BY wave"))
    did = dict(con.execute("SELECT q.wave, COUNT(DISTINCT g.user_id) FROM gpt_gens g JOIN newyear q ON q.user_id=g.user_id "
                           "WHERE g.day>=date(?,'-1 day') AND g.at>=? AND g.at<? GROUP BY q.wave", (first, first, until)))
    paid = dict(con.execute("SELECT q.wave, COUNT(DISTINCT g.user_id) FROM gpt_pays g JOIN newyear q ON q.user_id=g.user_id "
                            "WHERE g.ts>=? AND g.ts<? GROUP BY q.wave", (first, until)))
    return {"from": first[11:16], "to": until[11:16],
            "halves": [{"total": totals.get(w, 0), "did": did.get(w, 0), "paid": paid.get(w, 0)} for w in (1, 2)]}
