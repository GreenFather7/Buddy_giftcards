"""Второй месяц VPN в подарок: человек оплатил месяц после нашего письма (vpngroups.MONTHS) — сервер сам добавляет 30 дней и пишет,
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
STUCK, STUCK_MIN = 2, 30           # столько не начисленных месяцев за столько минут — дело не в человеке
SOON_MIN = 60                      # начислили только что — пишем и ночью: человек сам сейчас платил


def _ago(now, **gap):
    return (datetime.strptime(now[:19], FMT) - timedelta(**gap)).strftime(FMT)


def due(con, now):
    """Кто оплатил после письма, а месяца ещё не получил: [человек]. Сначала те, кому ещё не начисляли, потом — кого давно не
    повторяли: сбой на одном не держит остальных. Письмо, на которое Telegram не ответил вовремя (ok пуст), могло дойти —
    обещание в силе. Доплата за устройство срока не даёт — это не месяц. Письмо — обычное или новогоднее всем (vpnnewyear)."""
    rows = con.execute(
        "SELECT v.user_id, v.title, v.units FROM vpn_pays v LEFT JOIN vpn_days d ON d.user_id=v.user_id AND d.label=? "
        "WHERE (EXISTS(SELECT 1 FROM winback w WHERE w.user_id=v.user_id AND w.at<v.ts AND w.sent<v.ts AND w.reason IN (?,?) "
        "AND COALESCE(w.ok,1)=1) OR EXISTS(SELECT 1 FROM vpn_newyear n WHERE n.user_id=v.user_id AND n.sent<v.ts AND n.wave<>? "
        "AND COALESCE(n.ok,1)=1)) AND (d.state IS NULL OR d.state<>? AND d.at<=?) AND v.ts<=? ORDER BY d.at IS NOT NULL, d.at, v.ts",
        (LABEL, *vg.MONTHS, vpnwinback.NEWYEAR_FRIEND, vpndays.GIVEN, _ago(now, minutes=RETRY_MIN), _ago(now, minutes=SETTLE_MIN))).fetchall()
    return list(dict.fromkeys(uid for uid, title, units in rows if vpnwinback.months_of(title, units) != 0))


def stuck(con, now):
    """Начисление стоит: за последние STUCK_MIN минут не вышло у STUCK человек. Новым 30 дней пока не обещаем. Отказ одному
    человеку (REFUSED) и запрос, на который ещё ждём ответа (error пуст), — не поломка."""
    return con.execute("SELECT COUNT(*) FROM vpn_days WHERE label=? AND state=? AND error IS NOT NULL AND at>=?",
                       (LABEL, vpndays.ASKED, _ago(now, minutes=STUCK_MIN))).fetchone()[0] >= STUCK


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
    """Спишет ли Tribute следующую оплату сам: по последней оплате срока. Звёзды и крипта — разовые."""
    for title, units, recurring in con.execute(
            "SELECT v.title, v.units, l.recurring FROM vpn_pays v LEFT JOIN live_payments l ON l.product='vpn' AND l.id=v.id "
            "WHERE v.user_id=? ORDER BY v.ts DESC", (uid,)):
        if vpnwinback.months_of(title, units) != 0:
            return bool(recurring)
    return False


def letter(now):
    """Ответ на оплату; с Новым годом поздравляем, пока идут праздники."""
    return dict(vg.MONTH_DONE, text=vg.MONTH_DONE["text"] + (vg.MONTH_WISH if now[:10] <= vg.MONTH_UNTIL else ""))


def with_subscription(msg):
    """Вторая кнопка — к подписке, где автосписание видно и отключают."""
    *blocks, last = msg["rich_message"]["blocks"]
    extra = {"text": vg.MONTH_AUTOPAY_BUTTON, "url": vg.BOT_URL + vg.START_RENEW}
    return {"rich_message": dict(msg["rich_message"], blocks=[*blocks, dict(last, buttons=[*last["buttons"], extra])])}


def params(until, name):
    end = datetime.strptime(until, FMT)
    return dict({"дата": "%d %s" % (end.day, vpnwinback.MONTHS_GEN[end.month - 1])},
                **({"имя": campaign.clean_name(name)} if campaign.clean_name(name) else {}))
