"""Кого из людей GPT-бота выбрать сегодня и в какую группу (тексты и сроки — gptgroups.py).

По профилю со входа GPT (gptpeople: заходы, отказы бота по задачам, остаток бесплатного, баланс, тариф, пакеты)
и оплатам GPT (gpt_pays). Человек попадает в одну группу, по старшинству:
  gpt_plan    — тариф Plus или Pro кончается через 1–3 дня; пока тариф действует, другого не пишем;
  gpt_regular — ни разу не платил, а запросы были в 5 и больше из последних 14 дней, и бот отказывал в фото или вопросах:
                предлагаем Plus, раз в REGULAR_EVERY дней; пока этих текстов не одобрили — как все, по группам ниже;
  gpt_limit   — бот отказал (кончилось бесплатное или нет токенов) 1–2 дня назад, не позже LIMIT_MAX_DAYS, и человек
                после этого ничего не купил: текст — про задачу, в которой отказывали чаще всего; чат и картинки —
                только если их бесплатное кончилось сейчас (обновляется по понедельникам, старые отказы — не повод);
  есть токены или пакеты, а не заходит 7 или 14 дней (до 2 месяцев) — gpt_balance; пока заходит — не трогаем;
  покупатель без остатка — как у ботов Steam и Gram: gpt_rhythm, gpt_second, gpt_away (по оплатам GPT);
  gpt_quiet   — не платил, пользовался ботом (упирался в лимит или заходил дольше суток) и пропал на 7 или 14 дней;
  gpt_first   — запустил бота 1 или 3 дня назад и ничего в нём не купил (свой текст тем, кто зашёл и ничего не спросил).
Общие правила — как у остальных ботов (winback.pick): одному человеку одно сообщение в неделю на все боты, купил
где угодно за последние 3 дня — не пишем (кроме тарифа), заблокировал GPT-бот — GPT-бот ему больше не пишет (и по
нашим отправкам, и по входу GPT: gptjourney.blocked); админам ботов (отметка is_admin в ботах звёзд, Steam и Gram) не
пишем. Если GPT-бот сам писал человеку на этой неделе (его письма d1-all, d4-photo…), сообщение не уходит — это решает
последняя проверка перед отправкой (sender._hold), когда письма бота этому человеку прочитаны со входа.
"""
import statistics
from collections import defaultdict
from datetime import datetime, timedelta

from . import campaign, gptgroups, gptjourney

FMT = "%Y-%m-%d %H:%M:%S"
REST_DAYS = 7             # как winback.REST_DAYS
JUST_BOUGHT_DAYS = 3      # как winback.JUST_BOUGHT_DAYS
FRESH_DAYS = 2            # как winback.FRESH_DAYS
RHYTHM_MIN = 7
LAPSING_FROM = 60
DORMANT_MAX = 3 * 365
REGULAR_EVERY = 60        # «постоянным» про Plus — не чаще
REGULAR_WINDOW = 14       # за сколько последних дней (с сегодняшним) считаем дни с запросами
LIMIT_EVERY = 21          # «упёрся в лимит» одному человеку — не чаще
LIMIT_MAX_DAYS = 7        # отказ старше — уже не про то, что человек хочет сейчас
QUIET_EVERY = 30
BALANCE_EVERY = 30
SEEN_MAX = 60             # затихшим и тем, у кого остались токены, — пока не пропали дольше
PLAN_DAYS = 30            # тарифы — на 30 дней: напоминание — раз за срок тарифа
FIRST_MAX_DAYS = 10
IDLE_MINUTES = 10         # после запуска больше не появлялся — «зашёл и ничего не спросил»
ACTIVE_DAYS = 1           # «пользовался ботом»: последний заход хотя бы через сутки после первого
PLANS = {"plus": "Plus", "pro": "Pro"}
MONTHS_GEN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
              "ноября", "декабря")
PEOPLE_COLS = ("user_id", "name", "registered", "seen", "hit", "chat", "image", "video", "music", "voice", "last_hit",
               "balance", "plan", "plan_until", "photo_units", "video_units", "music_units", "payer", "text_out",
               "photo_out")
OUT_FLAG = {"chat": "text_out", "image": "photo_out"}   # кончилось ли бесплатное этой недели прямо сейчас
ADMIN_TABLES = ("users", "steam_users", "gram_users")


def _dt(ts):
    try:
        return datetime.strptime(str(ts)[:19], FMT) if ts else None
    except ValueError:
        return None


def _days(a, b):
    return (a - b).total_seconds() / 86400


def week_start(t):
    """Начало недели бесплатного (понедельник, 00:00 по часам бота)."""
    return datetime(t.year, t.month, t.day) - timedelta(days=t.weekday())


def _word(n, one, few, many):
    tail, last = n % 100, n % 10
    return many if 11 <= tail <= 14 else one if last == 1 else few if 2 <= last <= 4 else many


def _num(n):
    return "{:,}".format(n).replace(",", " ")


def buy_text(title):
    """Что брал — для {покупка}: «10 ток.» → «10 токенов», «Plus · 30 дней» → «Plus на 30 дней», остальное — как есть."""
    title = " ".join(str(title or "").split())
    parts = title.split(" ")
    if len(parts) == 2 and parts[1] == "ток." and parts[0].isdigit():
        n = int(parts[0])
        return "%s %s" % (_num(n), _word(n, "токен", "токена", "токенов"))
    if " · " in title:
        head, tail = title.split(" · ", 1)
        return "%s на %s" % (head, tail)
    return title[:40] or None


def left_text(balance, photo, video, music):
    """Что осталось — для {остаток}: «120 токенов», «3 видео», «120 токенов и 3 видео»."""
    parts = []
    if balance:
        parts.append("%s %s" % (_num(balance), _word(balance, "токен", "токена", "токенов")))
    if video:
        parts.append("%d видео" % video)
    if photo:
        parts.append("%d %s" % (photo, _word(photo, "картинка", "картинки", "картинок")))
    if music:
        parts.append("%d %s" % (music, _word(music, "трек", "трека", "треков")))
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " и " + parts[-1]


def main_task(person, t):
    """В чём бот отказывал чаще всего (при равенстве — платные задачи первыми). Чат и картинки — только если их
    бесплатное кончилось сейчас (отметка входа) и последний отказ был на этой неделе: счётчики отказов — за всё время,
    а бесплатное обновляется по понедельникам, так что старые отказы в чате не перебьют вчерашний отказ в видео.
    None — не в чем."""
    this_week = person["last_hit"] is not None and person["last_hit"] >= week_start(t)
    counts = {task: person[task] or 0 for task in gptgroups.TASK_ORDER
              if task not in gptgroups.WEEKLY_TASKS or (this_week and person.get(OUT_FLAG[task]))}
    best = max(counts.values(), default=0)
    return next((task for task in gptgroups.TASK_ORDER if counts.get(task) == best), None) if best > 0 else None


def _people(con):
    out = {}
    for row in con.execute("SELECT %s FROM gpt_people" % ",".join(PEOPLE_COLS)):
        p = dict(zip(PEOPLE_COLS, row))
        for key in ("registered", "seen", "last_hit", "plan_until"):
            p[key] = _dt(p[key])
        out[p["user_id"]] = p
    return out


def _pays(con):
    """Оплаты GPT по людям: начала покупок (сутки — одна), последняя и что купил последним."""
    visits, last, title = defaultdict(list), {}, {}
    for uid, ts, what in con.execute("SELECT user_id, ts, title FROM gpt_pays ORDER BY ts"):
        when = _dt(ts)
        if when is None:
            continue
        if not visits[uid] or when - visits[uid][-1] >= timedelta(days=1):
            visits[uid].append(when)
        last[uid], title[uid] = when, what
    return visits, last, title


def admins(con):
    """Админы ботов звёзд, Steam и Gram: им рассылки не пишем (как и в группах этих ботов)."""
    out = set()
    for table in ADMIN_TABLES:
        try:
            out |= {uid for (uid,) in con.execute("SELECT user_id FROM %s WHERE is_admin=1" % table)}
        except Exception:     # таблицы бота нет — у него и админов нет
            continue
    return out


def _orders_last(con):
    """Последняя покупка в ботах звёзд, Steam и Gram по людям (если в GPT человек тоже покупатель)."""
    return {uid: _dt(ts) for uid, ts in con.execute("SELECT user_id, MAX(ts) FROM orders WHERE state=1 GROUP BY user_id")}


def _date_ru(when):
    return "%d %s" % (when.day, MONTHS_GEN[when.month - 1])


def _plan(p, t, arm):
    end = p["plan_until"]
    if not p["plan"] or end is None or end < t:
        return None
    label, ahead = arm("gpt_plan")
    if end > t + timedelta(days=ahead):
        return "active"                           # тариф ещё действует — ничего другого не пишем
    params = {"дата": _date_ru(end), "тариф": PLANS.get(p["plan"], p["plan"].capitalize())}
    return ("gpt_plan", end - timedelta(days=PLAN_DAYS), label, params, ahead - _days(end, t) < FRESH_DAYS)


def active_days(con, t):
    """Во сколько из последних REGULAR_WINDOW дней у человека были выполненные запросы: {человек: дней}."""
    since = (t.date() - timedelta(days=REGULAR_WINDOW - 1)).isoformat()
    return dict(con.execute("SELECT user_id, COUNT(DISTINCT substr(at,1,10)) FROM gpt_gens WHERE status='completed' "
                            "AND at>=? AND day>=date(?, '-1 day') GROUP BY user_id", (since, since)))


def _regular(p, t, days, arm):
    """Почти каждый день в боте, бесплатного не хватало, но не платил: про фото — если отказывали в фото."""
    product = "regular_photo" if p["image"] else "regular_ask" if p["chat"] else None
    label, least = arm(gptgroups.REGULAR)
    if product is None or p.get("payer") or days < least:
        return None
    return (gptgroups.REGULAR, t - timedelta(days=REGULAR_EVERY), label, {"товар": product}, False)


def _limit(p, t, paid_last, arm):
    if not p["hit"] or p["last_hit"] is None:
        return None
    if paid_last is not None and paid_last > p["last_hit"]:
        return None                               # после отказа купил — вопрос решён
    label, after = arm("gpt_limit")
    age = _days(t, p["last_hit"])
    task = main_task(p, t)
    if task is None or age < after or age > LIMIT_MAX_DAYS:
        return None
    return ("gpt_limit", t - timedelta(days=LIMIT_EVERY), label, {"товар": task}, age - after < FRESH_DAYS)


def _balance(p, t, arm):
    left = left_text(p["balance"], p["photo_units"], p["video_units"], p["music_units"])
    if not left or p["seen"] is None:
        return None
    label, after = arm("gpt_balance")
    age = _days(t, p["seen"])
    if age < after or age > SEEN_MAX:
        return "wait"                             # пока заходит — пользуется остатком сам
    return ("gpt_balance", t - timedelta(days=BALANCE_EVERY), label, {"остаток": left}, age - after < FRESH_DAYS)


def _buyer(visits, last, title, t, arm):
    """Как у ботов Steam и Gram (winback._reason_bot): давно не покупал, вторая покупка или пора пополнить."""
    pause = _days(t, last)
    if pause >= LAPSING_FROM:
        if pause > DORMANT_MAX:
            return None
        label, every = arm("gpt_away")
        return ("gpt_away", t - timedelta(days=every), label, {}, True)
    what = buy_text(title)
    params = {"покупка": what} if what else {}
    if len(visits) == 1:
        label, start = arm("gpt_second")
        return ("gpt_second", last, label, params, pause - start < FRESH_DAYS) if pause >= start else None
    usual = statistics.median(_days(b, a) for a, b in zip(visits, visits[1:]))
    label, factor = arm("gpt_rhythm")
    start = max(factor * usual, RHYTHM_MIN)
    return ("gpt_rhythm", last, label, params, pause - start < FRESH_DAYS) if pause >= start else None


def _quiet(p, t, arm):
    if p["seen"] is None or p["registered"] is None:
        return None
    if not p["hit"] and _days(p["seen"], p["registered"]) < ACTIVE_DAYS:
        return None                               # толком не пользовался — это не «затих»
    label, after = arm("gpt_quiet")
    age = _days(t, p["seen"])
    if age < after or age > SEEN_MAX:
        return None
    return ("gpt_quiet", t - timedelta(days=QUIET_EVERY), label, {"товар": "hit" if p["hit"] else "plain"},
            age - after < FRESH_DAYS)


def _first(p, t, arm):
    if p["registered"] is None:
        return None
    label, after = arm("gpt_first")
    age = _days(t, p["registered"])
    if age < after or age > FIRST_MAX_DAYS:
        return None
    idle = p["seen"] is None or (p["seen"] - p["registered"]).total_seconds() < IDLE_MINUTES * 60
    return ("gpt_first", datetime.min, label, {"товар": "idle" if idle else "used"}, age - after < FRESH_DAYS)


def reason(p, t, pays, arm, days=0):
    """Группа человека сейчас: (группа, с какого момента «уже выбирали», срок, подстановки, свежий) или None.
    pays — (начала покупок, последняя, что брал последним) в GPT или None; days — дней с запросами (active_days)."""
    plan = _plan(p, t, arm) if p else None
    if plan == "active":
        return None
    if plan:
        return plan
    regular = _regular(p, t, days, arm) if p and not pays else None
    if regular:
        return regular
    paid_last = pays[1] if pays else None
    hit = _limit(p, t, paid_last, arm) if p else None
    if hit:
        return hit
    left = _balance(p, t, arm) if p else None
    if left == "wait":
        return None
    if left:
        return left
    if pays:
        return _buyer(*pays, t, arm)
    if p and p.get("payer"):
        return None                               # платил, но оплат у нас нет (раньше нашей истории) — не гадаем
    return (_quiet(p, t, arm) or _first(p, t, arm)) if p else None


def picks(con, t, past, blocked, arm_weights=None, last_any=None, regular=True):
    """Все, кого GPT-бот может выбрать сегодня (без лимитов и токена): [(user_id, группа, qty, срок, подстановки,
    свежий)]. past — прошлые выборы {человек: [(группа, когда)]}, blocked — {(человек, бот)}, last_any — последняя
    покупка в ботах звёзд, Steam и Gram (None — посчитать самим). regular — пишем ли сейчас «постоянным» про Plus."""
    people = _people(con)
    days = active_days(con, t) if regular else {}
    visits, last, title = _pays(con)
    last_any = _orders_last(con) if last_any is None else last_any
    skip = admins(con) | gptjourney.blocked(con)          # админы и кто заблокировал GPT-бот
    out = []
    for uid in set(people) | set(visits):
        if (uid, gptgroups.BOT) in blocked or uid in skip:
            continue
        mine = past.get(uid, ())
        if any((t.date() - at.date()).days < REST_DAYS for _, at in mine):
            continue
        p = people.get(uid)
        pays = (visits[uid], last[uid], title.get(uid)) if uid in visits else None
        asked = any(r == gptgroups.REGULAR and _days(t, at) < REGULAR_EVERY for r, at in mine)   # про Plus уже писали
        found = reason(p, t, pays, lambda group, uid=uid: campaign.arm_for(uid, group, arm_weights),
                       0 if asked else days.get(uid, 0))
        if not found:
            continue
        group, since, label, params, fresh = found
        if group == "gpt_first" and any(r == group for r, _ in mine):
            continue                              # новичку — один раз
        if any(r == group and at > since for r, at in mine):
            continue
        bought = max([d for d in (last.get(uid), last_any.get(uid)) if d is not None], default=None)
        if bought is not None and group != "gpt_plan":
            ago = _days(t, bought)
            if ago < JUST_BOUGHT_DAYS or (group == "gpt_away" and ago < LAPSING_FROM):
                continue                          # только что купил где-то у нас — или покупает в другом боте
        name = campaign.clean_name(p["name"]) if p else None
        if name:
            params = dict(params, имя=name)
        out.append((uid, group, None, label, params, fresh))
    return out


def hours(con, uids):
    """Свой час: покупателям — когда платят в GPT, остальным — когда заходили в бота последний раз."""
    out, counts, last_hour = {}, defaultdict(lambda: defaultdict(int)), {}
    uids = list(uids)
    for start in range(0, len(uids), 500):
        chunk = uids[start:start + 500]
        marks = ",".join("?" * len(chunk))
        for uid, ts in con.execute("SELECT user_id, ts FROM gpt_pays WHERE user_id IN (%s) ORDER BY ts" % marks, chunk):
            counts[uid][int(ts[11:13])] += 1
            last_hour[uid] = int(ts[11:13])
        for uid, seen in con.execute("SELECT user_id, seen FROM gpt_people WHERE user_id IN (%s)" % marks, chunk):
            if uid not in counts and seen:
                out[uid] = campaign.send_hour({int(seen[11:13]): 1})
    out.update({uid: campaign.send_hour(dict(c), last_hour.get(uid)) for uid, c in counts.items()})
    return out
