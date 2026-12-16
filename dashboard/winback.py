"""Возвраты: каждый день выбираем покупателей бота звёзд, которым пора напомнить о себе, и считаем, помогло ли.

Группы (человек попадает в одну, по старшинству):
  premium — свой Telegram Premium кончается в ближайшие 3 дня;
  rhythm  — покупал 2+ раза и молчит в полтора раза дольше обычного (не меньше недели), но меньше 60 дней;
  second  — купил один раз, прошло 14–59 дней;
  lapsing — молчит 60–89 дней.
Дольше 90 дней не пишем: сами почти не возвращаются, а лишние сообщения ведут к блокировке бота.
Покупки в течение суток — одна покупка (человек оплатил два экрана подряд).

Не выбираем: админов, гостей сайта (им не написать в Telegram), тех, у кого свой Premium ещё надолго,
кого выбирали последние 7 дней, кого уже выбирали в эту же группу после последней покупки
и кому сообщение не дошло (заблокировал бота).

Контроль: 15% выбранных (по хешу дня и ID — при пересчёте ответ тот же) сообщение не получают.
Итог через 7 дней: доля купивших среди тех, кому писали, против контроля; разница — «сработала».
Покупка в любом из ботов — возврат: человек вернулся к нам (контроль считается так же).
Дни, когда бот никому не писал, — просто замер: сколько выбранных возвращаются сами.
"""
import hashlib
import statistics
from collections import defaultdict
from datetime import datetime, timedelta

FMT = "%Y-%m-%d %H:%M:%S"
PICK_HOUR = 17            # выбор раз в день после 17:00 по часам бота — к вечерней рассылке
CONTROL_PCT = 15
WINDOW_DAYS = 7           # покупка за столько дней после выбора — «вернулся»
REST_DAYS = 7             # одного человека выбираем не чаще
RESULT_DAYS = 30          # итоги — по выбранным за столько дней, у кого неделя уже прошла
GUEST_ID_BASE = 1 << 52   # гости сайта у бота звёзд — синтетические ID от этого числа
PREMIUM_AHEAD = 3
MONTH_DAYS = 30.4
RHYTHM_FACTOR = 1.5
RHYTHM_MIN = 7
SECOND_FROM = 14
LAPSING_FROM = 60
GIVE_UP = 90
FEW = 30                  # меньше стольких в контроле — сравнение неточное

SCHEMA = """
CREATE TABLE IF NOT EXISTS winback(
  day TEXT NOT NULL, user_id INTEGER NOT NULL, reason TEXT NOT NULL, control INTEGER NOT NULL,
  at TEXT NOT NULL, qty INTEGER, sent TEXT, ok INTEGER,
  PRIMARY KEY(day, user_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS winback_user ON winback(user_id, at);
"""

# Тексты — черновики: в фигурных скобках то, что бот подставит каждому своё.
GROUPS = (
    {"key": "premium", "title": "Кончается Premium",
     "who": "Брал Telegram Premium себе, до конца осталось 3 дня или меньше",
     "text": "Ваш Telegram Premium закончится {дата}. Продлить можно за минуту, как в прошлый раз.",
     "button": "Продлить Premium"},
    {"key": "rhythm", "title": "Пора пополнить",
     "who": "Покупал 2 раза и больше, а сейчас молчит в полтора раза дольше обычного: не меньше недели и до 2 месяцев",
     "text": "Привет! Звёзды ещё остались? 😉 Повторить прошлый заказ — {звёзды} ⭐ — можно в одно касание.",
     "button": "Повторить заказ"},
    {"key": "second", "title": "Вторая покупка",
     "who": "Купил один раз, 2–8 недель назад",
     "text": "Спасибо, что выбрали нас! Когда снова понадобятся звёзды — {звёзды} ⭐ в одно касание, как в прошлый раз.",
     "button": "Повторить заказ"},
    {"key": "lapsing", "title": "Давно не виделись",
     "who": "Не покупал 2–3 месяца",
     "text": "Давно не виделись! Звёзды, Premium и подарки — всё так же быстро, в пару касаний.",
     "button": "Открыть магазин"},
)
KEYS = tuple(g["key"] for g in GROUPS)


def _dt(ts):
    return datetime.strptime(ts[:19], FMT)


def _fmt(dt):
    return dt.strftime(FMT)


def in_control(day, user_id):
    """Попал ли человек в контроль в этот день: стабильно при пересчёте, около CONTROL_PCT процентов."""
    digest = hashlib.sha256(("%s:%s" % (day, user_id)).encode()).digest()
    return int.from_bytes(digest[:4], "big") % 100 < CONTROL_PCT


def _history(con):
    """Покупки бота звёзд по людям: начала покупок (сутки — одна), последняя, звёзд в последней, свой Premium."""
    visits, last, stars, premium = defaultdict(list), {}, {}, {}
    rows = con.execute(
        "SELECT user_id, ts, product, qty, self FROM orders WHERE state=1 AND bot='stars' AND user_id>0 AND user_id<? "
        "AND user_id NOT IN (SELECT user_id FROM users WHERE is_admin=1) ORDER BY ts", (GUEST_ID_BASE,))
    for uid, ts, product, qty, self_ in rows:
        when = _dt(ts)
        if not visits[uid] or when - visits[uid][-1] >= timedelta(days=1):
            visits[uid].append(when)
        last[uid] = when
        if product == "stars" and qty:
            stars[uid] = qty
        if product == "premium":
            premium[uid] = (when, qty or 0, self_ == 1)
    return visits, last, stars, premium


def _picks_so_far(con):
    """Прошлые выборы по людям: [(группа, когда)] и кто не получил сообщение (бот заблокирован)."""
    past, blocked = defaultdict(list), set()
    for uid, reason, at, ok in con.execute("SELECT user_id, reason, at, ok FROM winback"):
        past[uid].append((reason, _dt(at)))
        if ok == 0:
            blocked.add(uid)
    return past, blocked


def _reason(now, visits, last, premium):
    """Группа человека сейчас (или None) и с какого момента считать «уже выбирали в эту группу»."""
    own = premium if premium and premium[2] and premium[1] else None
    if own:
        end = own[0] + timedelta(days=MONTH_DAYS * own[1])
        if now <= end <= now + timedelta(days=PREMIUM_AHEAD):
            return "premium", own[0]
        if end > now:
            return None, None              # свой Premium ещё надолго — напомним, когда будет кончаться
    pause = (now - last).total_seconds() / 86400
    if LAPSING_FROM <= pause < GIVE_UP:
        return "lapsing", last
    if len(visits) == 1 and SECOND_FROM <= pause < LAPSING_FROM:
        return "second", last
    if len(visits) >= 2 and pause < LAPSING_FROM:
        usual = statistics.median((b - a).total_seconds() / 86400 for a, b in zip(visits, visits[1:]))
        if pause >= max(RHYTHM_FACTOR * usual, RHYTHM_MIN):
            return "rhythm", last
    return None, None


def pick(con, now):
    """Кого выбрать сейчас: [(user_id, группа, qty)]; qty — звёзд в последней покупке звёзд или месяцев Premium."""
    t = _dt(now)
    visits, last, stars, premium = _history(con)
    past, blocked = _picks_so_far(con)
    out = []
    for uid in visits:
        if uid in blocked:
            continue
        mine = past.get(uid, ())
        if any((t.date() - at.date()).days < REST_DAYS for _, at in mine):   # по дням: поздний выбор вчера не сдвигает
            continue
        reason, since = _reason(t, visits[uid], last[uid], premium.get(uid))
        if reason is None or any(r == reason and at > since for r, at in mine):
            continue
        out.append((uid, reason, premium[uid][1] if reason == "premium" else stars.get(uid)))
    return out


def assign(db, now):
    """Раз в день после PICK_HOUR записывает выбранных. Возвращает, сколько записал (0 — рано или уже выбрали)."""
    day = now[:10]
    if int(now[11:13]) < PICK_HOUR:
        return 0
    if db.execute("SELECT value FROM meta WHERE key='winback_day'").fetchone() == (day,):
        return 0
    rows = [(day, uid, reason, int(in_control(day, uid)), now, qty) for uid, reason, qty in pick(db, now)]
    db.executemany("INSERT OR IGNORE INTO winback(day,user_id,reason,control,at,qty) VALUES(?,?,?,?,?,?)", rows)
    db.execute("INSERT INTO meta(key,value) VALUES('winback_day',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (day,))
    db.commit()
    return len(rows)


def outcome(send, bought, rub, control, control_bought, control_rub):
    """Итог группы: сколько купили благодаря сообщению, сколько купили бы и так, сколько писали вхолостую."""
    out = {"send": send, "bought": bought, "rub": round(rub), "control": control,
           "control_bought": control_bought, "control_rub": round(control_rub),
           "extra": None, "extra_rub": None, "anyway": None, "idle": send - bought, "few": control < FEW}
    if send and control:
        extra = round((bought / send - control_bought / control) * send)
        out.update(extra=extra, extra_rub=round((rub / send - control_rub / control) * send),
                   anyway=bought - max(0, min(extra, bought)))
    return out


def report(con, now):
    """Для вкладки «Возвраты»: последний выбор, итоги по группам за RESULT_DAYS и замер дней без рассылки."""
    t = _dt(now)
    since, closed = _fmt(t - timedelta(days=RESULT_DAYS + WINDOW_DAYS)), _fmt(t - timedelta(days=WINDOW_DAYS))
    last_day = (con.execute("SELECT MAX(day) FROM winback").fetchone() or (None,))[0]
    rows = con.execute(
        "SELECT w.day, w.reason, w.control, w.sent IS NOT NULL, w.ok, w.at, COUNT(o.ts), COALESCE(SUM(o.rub),0) "
        "FROM winback w LEFT JOIN orders o ON o.user_id=w.user_id AND o.state=1 AND o.ts>w.at "
        "AND o.ts<=datetime(w.at, ?) WHERE w.at>=? OR w.day=? GROUP BY w.day, w.user_id",
        ("+%d days" % WINDOW_DAYS, since, last_day or "")).fetchall()
    sent_days = {r[0] for r in rows if r[3]}
    acc = {k: {"last": [0, 0], "waiting": 0, "res": [0, 0, 0.0, 0, 0, 0.0], "base": [0, 0], "delivered": 0}
           for k in KEYS}
    for day, reason, control, sent, ok, at, bought, rub in rows:
        a = acc.get(reason)
        if a is None:
            continue
        if day == last_day:
            a["last"][1 if control else 0] += 1
        if at < since:
            continue
        if at >= closed:
            a["waiting"] += 1
        elif day in sent_days:
            i = 3 if control else 0
            a["res"][i] += 1
            a["res"][i + 1] += 1 if bought else 0
            a["res"][i + 2] += rub
            a["delivered"] += 1 if ok == 1 else 0
        else:
            a["base"][0] += 1
            a["base"][1] += 1 if bought else 0
    groups = []
    for g in GROUPS:
        a = acc[g["key"]]
        res = outcome(*a["res"]) if a["res"][0] or a["res"][3] else None
        if res:
            res["delivered"] = a["delivered"]
        groups.append(dict(g, last={"send": a["last"][0], "control": a["last"][1]}, waiting=a["waiting"], result=res,
                           baseline={"n": a["base"][0], "bought": a["base"][1]} if a["base"][0] else None))
    sums = [sum(acc[k]["res"][i] for k in KEYS) for i in range(6)]
    total = outcome(*sums) if sums[0] or sums[3] else None
    if total:
        total["delivered"] = sum(acc[k]["delivered"] for k in KEYS)
    sending = con.execute("SELECT 1 FROM winback WHERE sent IS NOT NULL LIMIT 1").fetchone() is not None
    return {"now": now, "last_day": last_day, "pick_hour": PICK_HOUR, "control_pct": CONTROL_PCT,
            "window_days": WINDOW_DAYS, "result_days": RESULT_DAYS, "sending": sending,
            "groups": groups, "total": total}
