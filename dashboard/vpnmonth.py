"""Второй месяц VPN в подарок: человек оплатил месяц после нашего письма (vpn_month) — сервер сам добавляет 30 дней и пишет,
что они включены. Разработчик бота для этого не нужен: дни начисляет его метод (vpndays.py).

Обещание держим по письму, а не по группе: месяц получает тот, кому письмо ушло, за первую оплату срока после него. Срока в письме
нет — нет его и здесь. Поэтому работаем в любой час и даже когда рассылку выключили или текст убрали: письма уже у людей. Метка одна на
человека, второй раз месяц не начислится. Сбой — повторим: пока месяц не начислен, человек остаётся в due.
"""
from datetime import datetime, timedelta

from . import campaign, vpndays, vpngroups as vg, vpnwinback

FMT = vpndays.FMT
LABEL, DAYS = vpndays.MONTH
SETTLE_MIN = 2                     # сначала бот сам продлит доступ и ответит на оплату, потом — мы
RETRY_MIN = 10                     # не начислилось — этого человека повторим не раньше
SOON_MIN = 60                      # начислили только что — пишем и ночью: человек сам сейчас платил


def _ago(now, **gap):
    return (datetime.strptime(now[:19], FMT) - timedelta(**gap)).strftime(FMT)


def due(con, now):
    """Кто оплатил после письма, а месяца ещё не получил: [человек]. Сначала те, кому ещё не начисляли, потом — кого давно не
    повторяли: сбой на одном не держит остальных. Письмо, на которое Telegram не ответил вовремя (ok пуст), могло дойти —
    обещание в силе. Доплата за устройство срока не даёт — это не месяц. CROSS JOIN — идём от оплат: их в разы меньше писем."""
    rows = con.execute(
        "SELECT v.user_id, v.title, v.units FROM vpn_pays v CROSS JOIN winback w ON w.user_id=v.user_id AND w.at<v.ts AND w.sent<v.ts "
        "LEFT JOIN vpn_days d ON d.user_id=v.user_id AND d.label=? WHERE w.reason=? AND COALESCE(w.ok,1)=1 "
        "AND (d.state IS NULL OR d.state<>? AND d.at<=?) AND v.ts<=? ORDER BY d.at IS NOT NULL, d.at, v.ts",
        (LABEL, vg.MONTH, vpndays.GIVEN, _ago(now, minutes=RETRY_MIN), _ago(now, minutes=SETTLE_MIN))).fetchall()
    return list(dict.fromkeys(uid for uid, title, units in rows if vpnwinback.months_of(title, units) != 0))


def untold(con, now, awake):
    """Кому месяц начислен, а мы об этом ещё не написали: [(человек, до какого времени доступ, имя)]. awake — сейчас часы рассылки."""
    return con.execute(
        "SELECT d.user_id, d.until, (SELECT v.name FROM vpn_pays v WHERE v.user_id=d.user_id AND v.name IS NOT NULL ORDER BY v.ts DESC LIMIT 1) "
        "FROM vpn_days d WHERE d.label=? AND d.state=? AND d.told IS NULL AND (? OR d.at>=?) ORDER BY d.at",
        (LABEL, vpndays.GIVEN, int(awake), _ago(now, minutes=SOON_MIN))).fetchall()


def told(db, uid, now):
    db.execute("UPDATE vpn_days SET told=? WHERE user_id=? AND label=?", (now[:19], uid, LABEL))
    db.commit()


def autopay(con, uid):
    """На сколько месяцев последняя оплата срока, если следующую Tribute спишет сам; None — автосписания нет (звёзды, крипта)."""
    for title, units, recurring in con.execute(
            "SELECT v.title, v.units, l.recurring FROM vpn_pays v LEFT JOIN live_payments l ON l.product='vpn' AND l.id=v.id "
            "WHERE v.user_id=? ORDER BY v.ts DESC", (uid,)):
        months = vpnwinback.months_of(title, units)
        if months != 0:
            return (months or 0) if recurring else None
    return None


def letter(now, months=None):
    """Ответ на оплату; months — автосписание через столько месяцев (0 — срок неизвестен), None — его нет. С Новым годом
    поздравляем, пока идут праздники."""
    auto = "" if months is None else vg.MONTH_AUTOPAY % vg.MONTH_WHEN.get(months, "в конце оплаченного срока")
    return dict(vg.MONTH_DONE, text=vg.MONTH_DONE["text"] + auto + (vg.MONTH_WISH if now[:10] <= vg.MONTH_UNTIL else ""))


def with_autopay(msg, months):
    """Кнопка туда, где автосписание отключают, — тем, у кого оно есть."""
    if months is None:
        return msg
    *blocks, last = msg["rich_message"]["blocks"]
    extra = {"text": vg.MONTH_AUTOPAY_BUTTON, "url": vg.BOT_URL + vg.START_RENEW}
    return {"rich_message": dict(msg["rich_message"], blocks=[*blocks, dict(last, buttons=[*last["buttons"], extra])])}


def params(until, name):
    end = datetime.strptime(until, FMT)
    return dict({"дата": "%d %s" % (end.day, vpnwinback.MONTHS_GEN[end.month - 1])},
                **({"имя": campaign.clean_name(name)} if campaign.clean_name(name) else {}))
