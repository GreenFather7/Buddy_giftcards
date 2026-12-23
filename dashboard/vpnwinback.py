"""Кого из людей VPN-бота выбрать сегодня и в какую группу (тексты и сроки — vpngroups.py).

Людей знаем из двух мест: оплаты VPN (live_payments) и журнал действий (vpn_actions, с 21.12.2026). Общего списка
людей VPN вход не отдаёт, поэтому тем, кто ушёл раньше и не платил, отсюда не написать.
  vpn_cart  — открыл счёт или способы оплаты 1–2 дня назад и не заплатил;
  vpn_back  — платил, срок вышел: на 3-й или 7-й день, дальше раз в BACK_EVERY дней, до BACK_MAX; сюда же — кому бот
              показал «Подписка закончилась», а оплат у нас нет (платил раньше нашей истории или кончился пробный);
  vpn_trial — получил ключ и не платил: на 4-й или 6-й день после ключа (пробный период — 3 дня), один раз;
  vpn_setup — до ключа не дошёл: через 1–2 дня, один раз.
Общие правила — как у остальных ботов (winback.pick): одному человеку одно сообщение в неделю на все боты, купил где
угодно за 3 дня — не пишем, заблокировал VPN-бот — VPN-бот ему больше не пишет, админам ботов не пишем.
У VPN-бота есть своя система возврата для тех, кто не платил; пока она «в тени» и никому не пишет. Включат — наши
vpn_trial и vpn_setup сами замолчат, чтобы человек не получил два письма.
"""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta

from . import campaign, reffriend, vpngroups as vg

FMT = "%Y-%m-%d %H:%M:%S"
MONTH_DAYS = 30
REST_DAYS = 7             # как winback.REST_DAYS (импорт отсюда зациклился бы)
JUST_BOUGHT_DAYS = 3
FRESH_DAYS = 2
BACK_EVERY, BACK_MAX = 30, 90
SILENT_MINUTES = 60       # днём бот молчит не дольше 47 минут (замер 21–23.12.2026); час тишины — не отвечает
CART_MAX = 5              # экран оплаты старше — уже не догоняем
CART_LEFT = 3             # подписка действует ещё дольше — заглянул в цены впрок, не торопим
TRIAL_MAX, SETUP_MAX = 21, 10
EXTRA_DEVICE = "+1 device"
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
EXPIRED = ("bot", "sent", "expired")
PAID = {("ledger", "receipt", "paid"), ("bot", "sent", "payment_success"), ("app", "view", "payment_success"),
        ("bot", "sent", "tribute_active")}   # заплатил, а среди оплат его (ещё) нет: за «не платил» не считаем

SCHEMA = """
CREATE TABLE IF NOT EXISTS vpn_pays(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, ts TEXT NOT NULL, rub REAL,
  title TEXT, units REAL, no INTEGER, name TEXT) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS vpn_pays_user ON vpn_pays(user_id, ts);
"""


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


def term_end(pays, expired=None):
    """Когда кончается (или кончилась) подписка по оплатам [(когда, месяцев)] по порядку; продлил заранее — срок
    складывается. Не знаем срока последней покупки — смотрим, когда бот показал «Подписка закончилась»; не показывал — None."""
    end, known = None, True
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


def own_mail(con):
    """Пишет ли VPN-бот сам тем, кто не платил (раздел retention входа): «в тени» или доля 0 — не пишет."""
    row = con.execute("SELECT value FROM live_meta WHERE key='extra_vpn'").fetchone()
    try:
        state = (json.loads(row[0]) if row else {}).get("retention") or {}
    except (TypeError, ValueError, AttributeError):
        return False
    return state.get("mode") not in (None, "shadow", "off") and bool(state.get("share"))


def bot_silent(con, now):
    """Не отвечает ли VPN-бот: в журнале нет его действий уже SILENT_MINUTES. Тогда письма ждут — кнопка привела бы
    человека в бота, который молчит (23.12.2026 он лежал 14 часов). Встал сам журнал — тоже ждём."""
    last = con.execute("SELECT MAX(at) FROM vpn_actions WHERE channel='bot'").fetchone()[0]
    return last is None or _dt(now) - _dt(last) - timedelta(seconds=_shift(con)) > timedelta(minutes=SILENT_MINUTES)


def _pays(con):
    out = defaultdict(list)
    for uid, ts, title, units, no, name in con.execute("SELECT user_id, ts, title, units, no, name FROM vpn_pays ORDER BY ts"):
        out[uid].append({"at": _dt(ts), "months": months_of(title, units), "title": title or "", "no": no, "name": name})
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


def _end(pays, acts):
    """Когда кончается (или кончилась) подписка; не знаем — None. Оплат нет — когда бот показал «Подписка закончилась»."""
    terms, told = [p for p in pays if p["months"] != 0], _last(acts, (EXPIRED,))
    return term_end([(p["at"], p["months"]) for p in terms], told) if terms else told


def _cart(pays, acts, t, arm):
    seen = _last(acts, PAY)
    paid = max([d for d in (pays[-1]["at"] if pays else None, _last(acts, PAID)) if d is not None], default=None)
    if seen is None or (paid is not None and paid >= seen - timedelta(minutes=1)):
        return None
    if pays:
        end = _end(pays, acts)
        if end is None or _days(end, t) > CART_LEFT:
            return None
    label, after = arm(vg.CART)
    age = _days(t, seen)
    return (vg.CART, seen, label, {}, age - after < FRESH_DAYS) if after <= age <= CART_MAX else None


def _back(pays, acts, t, arm):
    terms, end, paid = [p for p in pays if p["months"] != 0], _end(pays, acts), _last(acts, PAID)
    if end is None or (paid is not None and paid > end):       # заплатил, а среди оплат этого ещё нет
        return None
    label, after = arm(vg.BACK)
    age = _days(t, end)
    if age < after or age > BACK_MAX:
        return None
    count = max(terms[-1]["no"] or 0, len(terms)) if terms else 0
    product = "outage" if terms and in_outage(end) else "many" if count > 1 else "once"
    params = {"товар": product, "раз": reffriend.times_text(count)} if count > 1 else {"товар": product}
    return vg.BACK, max(end, t - timedelta(days=BACK_EVERY)), label, params, age - after < FRESH_DAYS


def _free(acts, t, arm):
    """Тот, кто не платил: дошёл до ключа — «пробный закончился», не дошёл — «не подключился»."""
    key = _first(acts, KEY)
    since = key or _first(acts, ASKED)
    if since is None:
        return None
    group, limit = (vg.TRIAL, TRIAL_MAX) if key else (vg.SETUP, SETUP_MAX)
    label, after = arm(group)
    age = _days(t, since)
    if age < after or age > limit:
        return None
    params = {} if key else {"товар": "noapp" if NO_APP in acts else "silent"}
    return group, datetime.min, label, params, age - after < FRESH_DAYS


def reason(pays, acts, t, arm, quiet=False):
    """Группа человека сейчас: (группа, с какого момента «уже выбирали», срок, подстановки, свежий) или None.
    quiet — тем, кто не платил, VPN-бот пишет сам: мы — только покупателям."""
    if not pays and (quiet or any(a in acts for a in PAID)):
        return None
    found = _cart(pays, acts, t, arm)
    if found or pays or EXPIRED in acts:
        return found or _back(pays, acts, t, arm)
    return _free(acts, t, arm)


def _shift(con):
    from .gptpeople import shift_of        # часы бота звёзд против UTC
    return shift_of(con)


def picks(con, t, past, blocked, arm_weights=None, last_any=None):
    """Все, кого VPN-бот может выбрать сегодня (без лимитов и токена) — как gptwinback.picks."""
    from .gptwinback import _orders_last, admins
    pays, journal = _pays(con), _journal(con, _shift(con))
    last_any = _orders_last(con) if last_any is None else last_any
    skip, quiet, out = admins(con), own_mail(con), []
    for uid in set(pays) | set(journal):
        mine = past.get(uid, ())
        if (uid, vg.BOT) in blocked or uid in skip or any((t.date() - at.date()).days < REST_DAYS for _, at in mine):
            continue
        own = pays.get(uid, [])
        found = reason(own, journal.get(uid, {}), t, lambda g, uid=uid: campaign.arm_for(uid, g, arm_weights), quiet)
        if not found or any(r == found[0] and at > found[1] for r, at in mine):
            continue
        group, _, label, params, fresh = found
        bought = max([d for d in (own[-1]["at"] if own else None, last_any.get(uid)) if d is not None], default=None)
        if bought is not None and _days(t, bought) < JUST_BOUGHT_DAYS:
            continue
        name = campaign.clean_name(own[-1]["name"]) if own else None
        out.append((uid, group, None, label, dict(params, имя=name) if name else params, fresh))
    return out


def hours(con, uids):
    """Свой час: кто платил — когда платит за VPN, остальные — когда заходили в бота последний раз."""
    uids, shift = set(uids), _shift(con)
    counts, last = defaultdict(lambda: defaultdict(int)), {}
    if not uids:
        return {}
    for uid, ts in con.execute("SELECT user_id, ts FROM vpn_pays ORDER BY ts"):
        if uid in uids:
            counts[uid][int(ts[11:13])] += 1
            last[uid] = int(ts[11:13])
    out = {uid: campaign.send_hour(dict(c), last[uid]) for uid, c in counts.items()}
    for tg, at in con.execute("SELECT telegram_id, MAX(at) FROM vpn_actions GROUP BY telegram_id"):
        if int(tg) in uids and int(tg) not in out:
            out[int(tg)] = campaign.send_hour({(_dt(at) + timedelta(seconds=shift)).hour: 1})
    return out
