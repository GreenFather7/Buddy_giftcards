"""Кого из людей VPN-бота выбрать сегодня и в какую группу (тексты и сроки — vpngroups.py).

Людей знаем из трёх мест: список всех людей VPN-бота (vpnpeople, с 24.12.2026: пробный, срок подписки, подключения,
доходят ли письма), оплаты VPN (live_payments) и журнал действий (vpn_actions, с 21.12.2026). Срок подписки берём из
списка; оплаты и журнал добавляют то, что случилось после него.
  vpn_cart  — открыл счёт или способы оплаты 1–2 дня назад и не заплатил;
  vpn_soon  — пользуется, до конца срока 3 или 5 дней, автопродления нет: один раз за срок. В последний день напоминает
              сам VPN-бот; кому Tribute продлит сам — не пишем: напоминание только подтолкнуло бы отключить;
  vpn_back  — платил, срок вышел: на 3-й или 7-й день, дальше раз в BACK_EVERY дней, до BACK_MAX; сюда же — кому бот
              показал «Подписка закончилась», а оплат у нас нет (платил раньше нашей истории или кончился пробный);
  vpn_old  — платил, а срок вышел больше BACK_MAX дней назад: раз в OLD_EVERY дней;
  vpn_join — бесплатные дни идут, а к VPN ни разу не подключился (а платят почти только те, кто подключался), и осталось больше JOIN_LEFT дня: один раз;
  vpn_trial — подключался в пробный период и не платил: на 4-й или 6-й день после ключа (пробный — 3 дня), один раз;
  vpn_setup — до ключа не дошёл: через 1–2 дня, один раз;
  vpn_free — пришёл давно, а бесплатные дни так и не взял: один раз;
  vpn_past — подключался в пробный период, не купил, прошло PAST_FROM–PAST_MAX дней: один раз;
  vpn_invite — платит и пользуется: «позовите друга, 3 дня бесплатно обоим». Самое последнее по старшинству (winback._candidates).
  vpn_lost — взял пробный, ни разу не подключился, и пробный кончился (таких больше всего): один раз. Половине —
              «позовите друга, 3 дня обоим» (дни за друга бот даёт и после конца пробного), половине — месяц за деньги.
  vpn_week — то же, но пришёл не раньше vg.WEEK_DAYS дней назад: дарим 7 дней, пока есть чем начислять (vpndays.py).
  vpn_month — платил и ушёл или пробовал и не купил: оплатит месяц — второй дарим (vpnmonth.py). Один раз, до vg.MONTH_UNTIL;
              пока письмо можно слать, оно вместо vpn_back, vpn_old и vpn_past.
  vpn_month_new — то же предложение тем, кому полагалось бы vpn_lost: ни разу не подключался. Сначала кто пришёл недавно.
Большие группы идут частями, и части растут, пока бота редко блокируют (vpngroups.QUOTA и GROW).
Общие правила — как у остальных ботов (winback.pick): одному человеку одно сообщение в неделю на все боты, купил где
угодно за 3 дня — не пишем, заблокировал VPN-бот — VPN-бот ему больше не пишет, админам ботов не пишем.
У VPN-бота есть своя система возврата для тех, кто не платил; пока она «в тени» и никому не пишет. Включат — наши
письма им (vpngroups.UNPAID) сами замолчат, чтобы человек не получил два письма.
"""
import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta

from . import campaign, friendtest, reffriend, vpndays, vpngroups as vg, vpnpeople

FMT = "%Y-%m-%d %H:%M:%S"
MONTH_DAYS = 30
REST_DAYS = 7             # как winback.REST_DAYS (импорт отсюда зациклился бы)
JUST_BOUGHT_DAYS = 3
FRESH_DAYS = 2
BACK_EVERY, BACK_MAX = 30, 90
SILENT_MINUTES = 60       # днём бот молчит не дольше 47 минут (замер 21–23.12.2026); час тишины — не отвечает
SOON_LEFT = 1             # осталось меньше — сегодня в 12:00 напомнит сам VPN-бот
PAY_WEIGHT = 2            # оплата VPN против обычного захода — при выборе часа отправки
CART_MAX = 5              # экран оплаты старше — уже не догоняем
CART_LEFT = 3             # подписка действует ещё дольше — заглянул в цены впрок, не торопим
TRIAL_MAX, SETUP_MAX = 21, 10
TRIAL_DAYS = 3
JOIN_LEFT = 1             # письмо придёт в его час этого же дня: до конца пробного должно остаться время подключиться
PAST_FROM, PAST_MAX = 45, 330   # раньше — рядом с письмом vpn_trial; позже «в марте» читалось бы как этот март
OLD_EVERY = 90
LIMITS_META = "vpn_limits"
JOINED_AFTER = 2          # подключился ли после письма — смотрим через столько дней
FRIEND_DAYS = 14          # с чем сравнивать письма про друга: столько дней до них
INVITE_EVERY = 60         # звать друга — не чаще; сам открыл приглашение за это время — тоже не зовём
INVITE_LEFT = REST_DAYS + 5   # меньше дней до конца — письмо про друга не дало бы на этой неделе напомнить о сроке (vpn_soon)
EXTRA_DEVICE = "+1 device"
MONTHS_GEN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
              "ноября", "декабря")
MONTHS_IN = ("январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре",
             "декабре")
MONTHS = re.compile(r"(\d{1,2}) мес")
# Старые покупки вход отдаёт без срока: 70, 140 и 210 — месяц на 1–3 устройства (замер в live.VPN_UNIT_PRICE).
# Больше — может быть и полгода: срока не знаем и не пишем, пока сам бот не покажет «Подписка закончилась».
MONTH_UNITS = (70, 140, 210)
KEY = {("bot", "sent", "ready"), ("bot", "sent", "my_key"), ("app", "tap", "copy_link"), ("app", "tap", "connect"),
       ("api", "success", "activate_trial")}
PAY = {("api", "success", "tribute_checkout"), ("bot", "sent", "payment_methods"), ("bot", "sent", "stars"),
       ("app", "tap", "pay_sbp")}
ASKED = {("bot", "sent", "app_question"), ("app", "view", "onboarding")}
NO_APP = ("bot", "tap", "app_no")
INVITED = {("bot", "tap", "invite"), ("app", "tap", "invite_copy")}
EXPIRED = ("bot", "sent", "expired")
PAID = {("ledger", "receipt", "paid"), ("bot", "sent", "payment_success"), ("app", "view", "payment_success"),
        ("bot", "sent", "tribute_active")}   # заплатил, а среди оплат его (ещё) нет: за «не платил» не считаем
AUTO_ON = ("bot", "sent", "tribute_active")
AUTO_OFF = {("bot", "sent", "tribute_cancelled"), ("api", "success", "confirm_stop")}
# 23.12.2026 бот пролежал 14 часов и за две минуты ответил на всё, что накопилось (UTC): это не часы, когда люди заходили.
QUEUE = ("2026-12-23 12:10:00", "2026-12-23 12:12:00")

SCHEMA = """
CREATE TABLE IF NOT EXISTS vpn_pays(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, ts TEXT NOT NULL, rub REAL,
  title TEXT, units REAL, no INTEGER, name TEXT) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS vpn_pays_user ON vpn_pays(user_id, ts);
""" + vpnpeople.SCHEMA + vpndays.SCHEMA

# Очередь новогоднего письма всем (vpnnewyear.py). Здесь — потому что отбор обычных писем должен о нём знать.
NEWYEAR = "vpn_newyear"
NEWYEAR_SCHEMA = """
CREATE TABLE IF NOT EXISTS vpn_newyear(
  user_id INTEGER PRIMARY KEY, wave INTEGER NOT NULL, sent TEXT, ok INTEGER, error TEXT);
CREATE INDEX IF NOT EXISTS vpn_newyear_next ON vpn_newyear(wave, user_id) WHERE sent IS NULL;
CREATE TABLE IF NOT EXISTS vpn_newyear_stat(
  wave INTEGER PRIMARY KEY, total INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0, gone INTEGER NOT NULL DEFAULT 0);
"""
SCHEMA += NEWYEAR_SCHEMA
NEWYEAR_FRIEND = 0                 # волна тех, кто платит: им месяц не обещали
AFTER_NEWYEAR = (vg.CART, vg.SOON, vg.BACK, vg.HELP)     # откликнулся или срок кончается — неделю после письма всем не ждём

# Письмо уже неправда: пока человек ждал своего часа, он сделал то, о чём оно просит (вернул подписку, взял бесплатные
# дни, подключился), или список обновился. Проверка перед самой отправкой — и так же для контроля (sender). Параметр — сейчас.
_NO_TERM = ",".join("'%s'" % g for g in (vg.BACK, vg.OLD, vg.TRIAL, vg.PAST, vg.FREE, vg.JOIN, vg.HELP, vg.SETUP, vg.LOST, *vg.MONTHS))
OPENED_KEY = "'my_key','copy_link','connect'"          # открыл ключ: помогать с ним уже не нужно (vpnhelp)
CHANGED_SQL = ("(EXISTS(SELECT 1 FROM vpn_people g WHERE g.user_id=winback.user_id AND (winback.reason IN (" + _NO_TERM
               + ") AND g.paid_until>? OR winback.reason IN ('" + vg.FREE + "','" + vg.SETUP + "') AND g.trial_end IS NOT NULL "
               "OR winback.reason IN ('" + vg.JOIN + "','" + vg.HELP + "','" + vg.LOST + "','" + vg.WEEK + "','" + vg.MONTH_NEW + "') AND g.online IS NOT NULL "
               "OR winback.reason IN ('" + vg.LOST + "','" + vg.MONTH_NEW + "') AND g.trial_end>winback.at)) "      # получил новые дни: друг уже пришёл
               "OR winback.reason='" + vg.HELP + "' AND EXISTS(SELECT 1 FROM vpn_actions a WHERE a.telegram_id=CAST(winback.user_id AS TEXT) "
               "AND a.action IN (" + OPENED_KEY + ")))")


def _dt(ts):
    return datetime.strptime(ts[:19], FMT)


def _days(a, b):
    return (a - b).total_seconds() / 86400


def sync_pays(db, shift, rate):
    """Оплаты VPN для рассылок — из оплат входа: без возвратов, во времени бота звёзд, в рублях («звёзды» — по курсу)."""
    db.execute("DELETE FROM vpn_pays")
    db.execute(
        "INSERT INTO vpn_pays(id,user_id,ts,rub,title,units,no,name) SELECT id, CAST(telegram_id AS INTEGER), "
        "strftime('%Y-%m-%d %H:%M:%S', paid_at, ?), CASE WHEN currency='RUB' THEN amount "
        "WHEN currency IN ('XTR','VPN_UNITS') THEN amount*? END, title, CASE WHEN currency='VPN_UNITS' THEN amount END, "
        "purchase_no, first_name FROM live_payments WHERE product='vpn' AND refunded=0 AND telegram_id GLOB '[0-9]*'",
        ("%+d seconds" % shift, rate))


def months_of(title, units):
    """На сколько месяцев покупка: 0 — ещё одно устройство (срок не меняет), None — неизвестно."""
    if title == EXTRA_DEVICE:
        return 0
    found = MONTHS.search(title or "")
    if found:
        return int(found.group(1))
    return 1 if units in MONTH_UNITS and "monthly" in (title or "") else None


def term_end(pays, expired=None, end=None):
    """Когда кончается (или кончилась) подписка по оплатам [(когда, месяцев)] по порядку; продлил заранее — срок
    складывается. end — какой срок был до этих оплат. Не знаем срока последней покупки — смотрим, когда бот показал
    «Подписка закончилась»; не показывал — None."""
    known = True
    for when, months in pays:
        if months == 0:
            continue
        if months is None:
            end, known = when, False
            continue
        start = when if end is None or not known else max(end, when)
        end, known = start + timedelta(days=MONTH_DAYS * months), True
    if known:
        return end
    return expired if expired and expired > end else None


def in_outage(end):
    return any(first <= end.strftime("%Y-%m-%d") <= last for first, last in vg.OUTAGES)


def in_holidays(end):
    first, last = vg.HOLIDAYS
    return end.strftime("%m-%d") >= first or end.strftime("%m-%d") <= last


def newyear_letters(con):
    """Кому ушло новогоднее письмо всем: {человек: (волна, когда, дошло ли)}."""
    try:
        return {uid: (wave, _dt(sent), ok) for uid, wave, sent, ok in
                con.execute("SELECT user_id, wave, sent, ok FROM vpn_newyear WHERE sent IS NOT NULL")}
    except sqlite3.OperationalError:              # таблицы ещё нет
        return {}


def newyear_today(con, day):
    """Идёт ли сегодня новогоднее письмо всем: предложения купить месяц в этот день — только оно (sender)."""
    row = con.execute("SELECT value FROM meta WHERE key=?", (NEWYEAR + "_started",)).fetchone()
    return row is not None and row[0][:10] == day


def own_mail(con):
    """Пишет ли VPN-бот сам тем, кто не платил (раздел retention входа): «в тени» или доля 0 — не пишет."""
    row = con.execute("SELECT value FROM live_meta WHERE key='extra_vpn'").fetchone()
    try:
        state = (json.loads(row[0]) if row else {}).get("retention") or {}
    except (TypeError, ValueError, AttributeError):
        return False
    return state.get("mode") not in (None, "shadow", "off") and bool(state.get("share"))


def friends_per_day(con, now):
    """Сколько друзей в день приходит по приглашениям VPN: до писем «Позовите друга» (последние FRIEND_DAYS дней) и с тех
    пор, как они уходят, — целыми днями, без сегодняшнего. Кто кого привёл, вход не говорит, поэтому только общий счёт."""
    first = con.execute("SELECT MIN(substr(sent,1,10)) FROM winback WHERE reason=? AND sent IS NOT NULL", (vg.INVITE,)).fetchone()[0]
    days = {}
    for day, data in con.execute("SELECT day, data FROM live_daily WHERE product='vpn' AND day<? ORDER BY day DESC LIMIT 400", (now[:10],)):
        count = (json.loads(data) or {}).get("invited")
        if count is not None:
            days[day] = count
    mean = lambda values: round(sum(values) / len(values), 1) if values else None   # noqa: E731
    after = [n for day, n in days.items() if first and day > first]
    start = _dt((first or now)[:10] + " 00:00:00") - timedelta(days=FRIEND_DAYS)
    before = [n for day, n in days.items() if start.strftime("%Y-%m-%d") <= day < (first or now[:10])]
    return {"before": mean(before), "now": mean(after), "days": len(after)}


def bot_silent(con, now):
    """Не отвечает ли VPN-бот: в журнале нет его действий уже SILENT_MINUTES. Тогда письма ждут — кнопка привела бы
    человека в бота, который молчит (23.12.2026 он лежал 14 часов). Встал сам журнал — тоже ждём."""
    last = con.execute("SELECT MAX(at) FROM vpn_actions WHERE channel='bot'").fetchone()[0]
    return last is None or _dt(now) - _dt(last) - timedelta(seconds=_shift(con)) > timedelta(minutes=SILENT_MINUTES)


def _pays(con):
    out = defaultdict(list)
    for uid, ts, title, units, no, name, auto in con.execute(
            "SELECT v.user_id, v.ts, v.title, v.units, v.no, v.name, l.recurring FROM vpn_pays v "
            "LEFT JOIN live_payments l ON l.product='vpn' AND l.id=v.id ORDER BY v.ts"):
        out[uid].append({"at": _dt(ts), "months": months_of(title, units), "title": title or "", "no": no, "name": name,
                         "auto": auto})
    return out


def _journal(con, shift):
    """Журнал действий по людям: {человек: {действие: (первый раз, последний раз)}} в часах бота звёзд."""
    out, gap = defaultdict(dict), timedelta(seconds=shift)
    for tg, channel, kind, action, first, last in con.execute(
            "SELECT telegram_id, channel, kind, action, MIN(at), MAX(at) FROM vpn_actions "
            "GROUP BY telegram_id, channel, kind, action"):
        out[int(tg)][(channel, kind, action)] = (_dt(first) + gap, _dt(last) + gap)
    return out


def _last(acts, wanted):
    return max((acts[a][1] for a in wanted if a in acts), default=None)


def _first(acts, wanted):
    return min((acts[a][0] for a in wanted if a in acts), default=None)


def _end(pays, acts, who=None):
    """Когда кончается (или кончилась) подписка; не знаем — None. who — человек из списка входа: срок — оттуда, а оплаты
    после списка его продлевают. Нет в списке — считаем по оплатам, нет и их — когда бот показал «Подписка закончилась»."""
    terms, told = [(p["at"], p["months"]) for p in pays if p["months"] != 0], _last(acts, (EXPIRED,))
    if who is not None:
        return term_end([p for p in terms if p[0] > who.at], told, who.paid_until)
    return term_end(terms, told) if terms else told


def _times(terms, who=None):
    """Сколько раз человек платил за срок: по номеру покупки (часть оплат — раньше нашей истории); оплат не видим —
    по списку входа."""
    return max(terms[-1]["no"] or 0, len(terms)) if terms else who.payments if who else 0


def auto_renews(pays, acts):
    """Продлит ли подписку сам Tribute: последняя покупка срока — с автопродлением, и человек его после не отключил."""
    last = next((p for p in reversed(pays) if p["months"] != 0), None)
    if last is None or not last["auto"]:
        return False
    off, on = _last(acts, AUTO_OFF), _last(acts, (AUTO_ON,))
    return off is None or off < max(last["at"], on or last["at"])


def _soon(pays, acts, t, arm, who=None):
    """Подписка скоро кончится сама собой: письмо за 3 или 5 дней (в последний день напоминает сам бот)."""
    terms, end, paid = [p for p in pays if p["months"] != 0], _end(pays, acts, who), _last(acts, PAID - {AUTO_ON})
    if not terms or end is None or auto_renews(pays, acts):
        return None
    if paid is not None and paid > pays[-1]["at"] + timedelta(minutes=10):       # заплатил, а среди оплат этого ещё нет
        return None
    label, ahead = arm(vg.SOON)
    left = _days(end, t)
    if not SOON_LEFT < left <= ahead:
        return None
    count = _times(terms)
    product = "soon_holiday" if in_holidays(end) else "soon_many" if count > 1 else "soon_once"
    params = dict({"товар": product, "дата": "%d %s" % (end.day, MONTHS_GEN[end.month - 1])},
                  **({"раз": reffriend.times_text(count)} if count > 1 else {}))
    return vg.SOON, terms[-1]["at"], label, params, ahead - left < FRESH_DAYS


def _cart(pays, acts, t, arm, who=None):
    seen = _last(acts, PAY)
    paid = max([d for d in (pays[-1]["at"] if pays else None, _last(acts, PAID)) if d is not None], default=None)
    if seen is None or (paid is not None and paid >= seen - timedelta(minutes=1)):
        return None
    if pays:
        end = _end(pays, acts, who)
        if end is None or _days(end, t) > CART_LEFT:
            return None
    label, after = arm(vg.CART)
    age = _days(t, seen)
    params = {"товар": "cart_again" if pays or (who is not None and who.payments) else "cart_first"}   # подарок — только за первую покупку
    return (vg.CART, seen, label, params, age - after < FRESH_DAYS) if after <= age <= CART_MAX else None


def _back(pays, acts, t, arm, who=None):
    terms, end, paid = [p for p in pays if p["months"] != 0], _end(pays, acts, who), _last(acts, PAID)
    if end is None or (paid is not None and paid > end):       # заплатил, а среди оплат этого ещё нет
        return None
    label, after = arm(vg.BACK)
    age = _days(t, end)
    if age > BACK_MAX:
        return _old(end, age, t, arm) if who is not None else None
    if age < after:
        return None
    count = _times(terms, who)
    product = "outage" if count and in_outage(end) else "many" if count > 1 else "once"
    params = {"товар": product, "раз": reffriend.times_text(count)} if count > 1 else {"товар": product}
    return vg.BACK, max(end, t - timedelta(days=BACK_EVERY)), label, params, age - after < FRESH_DAYS


def _old(end, age, t, arm):
    """Платил, а срок вышел давно. Только по списку входа: сами считаем срок лишь по оплатам за 90 дней истории."""
    label, after = arm(vg.OLD)
    return (vg.OLD, max(end, t - timedelta(days=OLD_EVERY)), label, {}, age - after < FRESH_DAYS) if age >= after else None


def _month(pays, acts, t, arm, who, products):
    """Второй месяц в подарок. Только из списка людей: по нему видно, что доступа сейчас нет. Первые дни после конца срока
    не трогаем: многие платят сами."""
    if not products or who is None or (who.paid_until is not None and who.paid_until > t):
        return None
    bought = bool(pays or who.payments)
    if bought:
        end, paid, product = _end(pays, acts, who), _last(acts, PAID), "month_paid"
        if end is None or (paid is not None and paid > end):        # заплатил, а среди оплат этого ещё нет
            return None
    else:
        end, product = who.trial_end if who.online is not None else None, "month_tried"
    if end is None or product not in products:
        return None
    label, after = arm(vg.MONTH)
    age = _days(t, end)
    if age < after or (not bought and age > PAST_MAX):
        return None
    return vg.MONTH, datetime.min, label, {"товар": product}, age - after < FRESH_DAYS


def _invite(pays, acts, t, arm, who=None):
    """Платит и пользуется уже несколько дней: самое время позвать друга."""
    terms, end = [p for p in pays if p["months"] != 0], _end(pays, acts, who)
    if not terms or end is None or end <= t:
        return None
    told, opened = _last(acts, (EXPIRED,)), _last(acts, INVITED)
    if told is not None and told > terms[-1]["at"]:            # бот уже показал «Подписка закончилась»
        return None
    if _days(end, t) <= INVITE_LEFT and not auto_renews(pays, acts):
        return None
    if opened is not None and _days(t, opened) < INVITE_EVERY:
        return None
    label, after = arm(vg.INVITE)
    age = _days(t, terms[-1]["at"])
    return (vg.INVITE, t - timedelta(days=INVITE_EVERY), label, {}, age - after < FRESH_DAYS) if age >= after else None


def _free(acts, t, arm, who=None, gifts=False, months=()):
    """Тот, кто не платил. Взял пробный: не подключался — «бесплатные дни идут», подключался — «попробовали». Не взял:
    недавно спрашивал — «не подключился», давно пришёл — «для вас есть 3 дня»."""
    key, asked = _first(acts, KEY), _first(acts, ASKED)
    if who is not None and who.trial_end is not None:
        return _tried(key, t, arm, who, gifts, months)
    if key is not None:                                     # ключ получил после списка: подключался ли, пока не знаем
        return None
    if asked is not None and _days(t, asked) <= SETUP_MAX:
        label, after = arm(vg.SETUP)
        age = _days(t, asked)
        return (vg.SETUP, datetime.min, label, {"товар": "noapp" if NO_APP in acts else "silent"},
                age - after < FRESH_DAYS) if age >= after else None
    if who is None or who.registered is None:
        return None
    label, after = arm(vg.FREE)
    age = _days(t, who.registered)
    return (vg.FREE, datetime.min, label, {}, age - after < FRESH_DAYS) if age >= after else None


def _tried(key, t, arm, who, gifts=False, months=()):
    """Взял пробный и не платил: группа по тому, подключался ли он к VPN и сколько прошло."""
    since = key or who.trial_end - timedelta(days=TRIAL_DAYS)
    if who.online is None and who.trial_end <= t:           # пробный прошёл впустую; кому какое письмо — в picks
        came = _days(t, who.registered) if who.registered is not None else float("inf")
        group = vg.WEEK if gifts and came <= vg.WEEK_DAYS else vg.MONTH_NEW if vg.MONTH_NEW in months else vg.LOST
        params = {"очередь": sum(came > days for days in vg.NEW_DAYS)} if group == vg.MONTH_NEW else {}      # winback.queue_key
        label, after = arm(group)
        age = _days(t, who.trial_end)
        return (group, datetime.min, label, params, age - after < FRESH_DAYS) if age >= after else None
    if who.online is None:
        label, after = arm(vg.JOIN)
        if _days(t, since) < after or _days(who.trial_end, t) < JOIN_LEFT:
            return None
        return vg.JOIN, datetime.min, label, {}, True
    age = _days(t, who.trial_end) + TRIAL_DAYS
    if age <= TRIAL_MAX:
        label, after = arm(vg.TRIAL)
        return (vg.TRIAL, datetime.min, label, {}, age - after < FRESH_DAYS) if age >= after else None
    label, after = arm(vg.PAST)
    if not after <= age <= PAST_MAX:
        return None
    return vg.PAST, datetime.min, label, {"дата": "в " + MONTHS_IN[who.online.month - 1]}, age - after < FRESH_DAYS


def reason(pays, acts, t, arm, quiet=False, who=None, gifts=False, months=()):
    """Группа человека сейчас: (группа, с какого момента «уже выбирали», срок, подстановки, свежий) или None.
    quiet — тем, кто не платил, VPN-бот пишет сам: мы — только покупателям. who — человек из списка входа. gifts — есть
    чем начислить дни в подарок (vpndays.is_open). months — кому можно обещать 30 дней за оплату:
    «товары» vpn_month (vpndays.ready) и сама группа vpn_month_new."""
    bought = bool(pays or (who is not None and who.payments))
    if not bought and (quiet or any(a in acts for a in PAID)):
        return None
    found = _soon(pays, acts, t, arm, who) or _cart(pays, acts, t, arm, who) or _month(pays, acts, t, arm, who, months)
    if found or bought or (EXPIRED in acts and who is None):
        return found or _back(pays, acts, t, arm, who) or _invite(pays, acts, t, arm, who)
    return _free(acts, t, arm, who, gifts, months)


def _unreachable(who, acts):
    """Telegram не доставляет ему письма VPN-бота, и с тех пор он не заходил."""
    if who is None or who.blocked is None:
        return False
    came = max((d for d in (who.seen, *(last for _, last in acts.values())) if d is not None), default=None)
    return came is None or came <= who.blocked


def _shift(con):
    from .gptpeople import shift_of        # часы бота звёзд против UTC
    return shift_of(con)


def picks(con, t, past, blocked, arm_weights=None, last_any=None):
    """Все, кого VPN-бот может выбрать сегодня (без лимитов и токена) — как gptwinback.picks."""
    from .gptwinback import _orders_last, admins
    pays, journal, people = _pays(con), _journal(con, _shift(con)), vpnpeople.load(con)
    last_any = _orders_last(con) if last_any is None else last_any
    skip, quiet, out = admins(con), own_mail(con), []
    gifts, given, owed = vpndays.is_open(con), vpndays.until(con), vpndays.owed(con, t)
    months = set()
    if t.strftime("%Y-%m-%d") <= vg.MONTH_UNTIL:
        months = vpndays.ready(con, vg.MONTH) | ({vg.MONTH_NEW} if vpndays.ready(con, vg.MONTH_NEW) else set())
    gifted = vpndays.gifted(con) if months else set()
    greeted = newyear_letters(con)
    tested = friendtest.running(con, t)              # проверка «когда просить о друге»: вторая просьба её испортит
    for uid in set(pays) | set(journal) | set(people):
        mine, who, acts = past.get(uid, ()), people.get(uid), journal.get(uid, {})
        if (uid, vg.BOT) in blocked or uid in skip or any((t.date() - at.date()).days < REST_DAYS for _, at in mine) \
                or _unreachable(who, acts):
            continue
        wave, greeted_at, reached = greeted.get(uid, (None, None, None))
        if reached == 0 and (who is None or who.seen is None or who.seen <= greeted_at):
            continue
        if who is not None and uid in given and who.trial_end is not None:       # подаренные дни — продолжение бесплатных
            who = who._replace(trial_end=max(who.trial_end, given[uid]))
        own = pays.get(uid, [])
        promised = any(r in vg.MONTHS for r, _ in mine) or wave not in (None, NEWYEAR_FRIEND)
        month = () if uid in gifted or promised else months              # один раз и не больше месяца на человека
        found = reason(own, acts, t, lambda g, uid=uid: campaign.arm_for(uid, g, arm_weights), quiet, who,
                       gifts and uid not in owed and not promised, month)        # подарил бы 7 дней — обещанные 30 вышли бы за потолок
        if gifts and owed.get(uid) and not quiet and not own and who is not None and not who.payments and who.online is None:
            found = vg.WEEK, datetime.min, campaign.CLASSIC[vg.WEEK], {}, True      # дни уже начислены, а письмо не дошло
        if not found or any(r == found[0] and at > found[1] for r, at in mine):
            continue
        group, _, label, params, fresh = found
        if wave is not None and group not in AFTER_NEWYEAR and (t.date() - greeted_at.date()).days < (
                INVITE_EVERY if group == vg.INVITE else REST_DAYS):
            continue
        if group == vg.LOST:                              # пополам и навсегда: сравниваем два предложения
            params = {"товар": "lost_friend" if campaign.unit(uid, "vpn_lost") < 0.5 else "lost_price"}
        if group == vg.LOST and uid in tested:
            continue
        if group == vg.INVITE and (uid in tested or any(r in campaign.REF_GROUPS and _days(t, at) < INVITE_EVERY
                                                        for r, at in mine)):      # про друга уже просили, пусть и другой бот
            continue
        bought = max([d for d in (own[-1]["at"] if own else None, last_any.get(uid)) if d is not None], default=None)
        if bought is not None and _days(t, bought) < JUST_BOUGHT_DAYS:
            continue
        name = campaign.clean_name(own[-1]["name"]) if own else None
        out.append((uid, group, None, label, dict(params, имя=name) if name else params, fresh))
    return out


def _came(con, shift):
    """Когда люди заходили в VPN-бот и приложение: (человек, когда) — раз на каждый час, в часах бота звёзд. Оплаты из
    журнала (ledger) не берём — они есть среди оплат; минуты, когда бот отвечал на очередь после сбоя, — тоже."""
    for tg, at in con.execute(
            "SELECT telegram_id, MIN(at) FROM vpn_actions WHERE channel<>'ledger' AND NOT (channel='bot' AND at>=? AND at<?) "
            "GROUP BY telegram_id, substr(at,1,13) ORDER BY 2", QUEUE):
        yield int(tg), _dt(at) + timedelta(seconds=shift)


def _bought_elsewhere(con, uids):
    """Покупки этих людей в ботах звёзд, Steam и Gram: (человек, когда)."""
    ids = sorted(uids)
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        for uid, ts in con.execute("SELECT user_id, ts FROM orders WHERE state=1 AND user_id IN (%s)"
                                   % ",".join("?" * len(part)), part):
            yield uid, _dt(ts)


def hours(con, uids):
    """Свой час каждого — когда он обычно с телефоном в руках: оплаты и продления VPN, покупки в других наших ботах и
    заходы в VPN-бот и приложение (сколько бы человек ни нажимал за час — это один заход); оплата весит вдвое: тогда у
    него точно было время. Замер 24.12.2026 на 779 оплатах: час прошлых оплат угадывает следующую (±2 часа) в 47%
    случаев, 17:00 для всех — в 36%. Ничего такого нет — час, когда последний раз подключался к VPN или пришёл в бот."""
    uids = set(uids)
    if not uids:
        return {}
    seen = [(uid, _dt(ts), PAY_WEIGHT) for uid, ts in con.execute("SELECT user_id, ts FROM vpn_pays") if uid in uids]
    seen += [(uid, at, 1) for source in (_bought_elsewhere(con, uids), _came(con, _shift(con))) for uid, at in source if uid in uids]
    counts, last = defaultdict(lambda: defaultdict(int)), {}
    for uid, at, weight in sorted(seen):
        counts[uid][at.hour] += weight
        last[uid] = at.hour
    out = {uid: campaign.send_hour(dict(c), last[uid]) for uid, c in counts.items()}
    for uid, who in vpnpeople.load(con).items() if uids - set(out) else ():
        when = who.online or who.registered
        if uid in uids and uid not in out and when is not None:
            out[uid] = campaign.send_hour({when.hour: 1})
    return out


def big_limits(con, day):
    """Сколько писем в день большим группам (vg.QUOTA, vg.GROW): по тому, сколько писем группы дошло до сегодня и сколько
    человек после письма заблокировали бота (список людей). У подарка — сколько осталось от первой части: он сам не растёт."""
    out = {g: n for g, n in vg.QUOTA.items() if g != vg.WEEK}
    gift = {vg.WEEK: vpndays.left(con) + sum(vpndays.owed(con, _dt(day + " 10:00:00")).values())}
    try:
        rows = con.execute(
            "SELECT w.reason, COUNT(*), SUM(COALESCE(g.blocked>w.sent, 0)) FROM winback w LEFT JOIN vpn_people g ON "
            "g.user_id=w.user_id WHERE w.day<? AND w.ok=1 AND w.reason IN (%s) GROUP BY 1" % ",".join("?" * len(out)),
            (day, *out)).fetchall()
    except sqlite3.OperationalError:              # списка людей ещё нет
        return {**out, **gift}
    for group, came, blocked in rows:
        if blocked <= came * vg.BLOCKED_OK:
            out[group] = max([out[group]] + [limit for enough, limit in vg.GROW if came >= enough])
    return {**out, **gift}


def save_limits(db, day, limits):
    db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (LIMITS_META, json.dumps({"day": day, "limits": limits})))


def saved_limits(con, day):
    """Лимиты, посчитанные утром при выборе (отправка идёт по ним весь день); нет на сегодня — первая часть."""
    row = con.execute("SELECT value FROM meta WHERE key=?", (LIMITS_META,)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except ValueError:
        return {}
    return saved.get("limits") or {} if saved.get("day") == day else {}


def joined(con, now, days=30):
    """Письма тем, кто не подключился: подключились ли после них — против тех, кому не писали. {группа: {send, joined,
    control, control_joined}} — выбранные от JOINED_AFTER до days дней назад; письма, что не дошли, тоже в счёте."""
    t = _dt(now)
    out = {}
    try:
        rows = con.execute(
            "SELECT w.reason, w.control, COUNT(*), SUM(COALESCE(g.online>w.at, 0)) FROM winback w LEFT JOIN vpn_people g "
            "ON g.user_id=w.user_id WHERE w.reason IN (?,?,?,?,?,?) AND w.at>=? AND w.at<? AND COALESCE(w.skipped,0)=0 "
            "AND (w.control=1 OR w.sent IS NOT NULL) GROUP BY 1, 2",
            (vg.JOIN, vg.HELP, vg.FREE, vg.LOST, vg.WEEK, vg.MONTH_NEW, (t - timedelta(days=days)).strftime(FMT), (t - timedelta(days=JOINED_AFTER)).strftime(FMT))).fetchall()
    except sqlite3.OperationalError:              # списка людей ещё нет
        return out
    for group, control, n, k in rows:
        kind = "control" if control else "send"
        out.setdefault(group, {"send": 0, "send_joined": 0, "control": 0, "control_joined": 0}).update(
            {kind: n, kind + "_joined": k or 0})
    return out
