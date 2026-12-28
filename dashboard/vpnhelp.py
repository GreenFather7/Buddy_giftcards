"""«Откройте ключ» — новичку VPN-бота через 15 минут после экрана «Готово», если он на нём остановился.

Замер 28.12.2026 за 6 дней: 40% новичков доходят до «Готово» и за 15 минут больше ничего не нажимают, подключаются из них
3%. Кто после «Готово» открыл ключ, подключился в 63% случаев. Поэтому письмо сразу открывает ключ, а не
начинает разговор заново. Обычное письмо таким людям (vpn_join) приходит через сутки, когда человек уже остыл.

Пришёл ночью — письмо утром, в 10:00. Помощь одна на человека: дальше неделю ему не пишем, как и всем (winback.REST_DAYS).
"""
from datetime import timedelta

from . import friendtest, vpngroups as vg, vpnwinback

WAIT_MIN = 15                      # столько минут после «Готово» человек ничего не нажимает
LATE_HOURS = 12                    # пришёл после 22:45 — дождётся десяти утра
CAP = 200                          # писем в день: свой лимит, чтобы не ждать в очереди за остальными
ACTED = "(a.kind IN ('tap','command') OR a.channel IN ('app','api'))"      # сделал сам человек, а не бот прислал


def is_open(now):
    return friendtest.HOURS[0] <= now[11:16] < friendtest.HOURS[1]


def waiting(con, t):
    """Кто остановился на «Готово»: [человек]. Новичок — ни разу не подключался, не открывал ключ и не платил, а его
    бесплатные дни не кончились. Кого ещё нет в списке людей (он обновляется раз в час) — тот только что пришёл; самого
    списка нет — новичка от старого не отличить, не пишем никому."""
    shift = timedelta(seconds=vpnwinback._shift(con))
    utc = lambda **gap: (t - shift - timedelta(**gap)).strftime(friendtest.FMT)   # noqa: E731
    now = t.strftime(friendtest.FMT)
    return [int(uid) for uid, in con.execute(
        "SELECT r.telegram_id FROM (SELECT telegram_id, MAX(at) AS at FROM vpn_actions WHERE channel='bot' AND kind='sent' "
        "AND action='ready' AND at>? GROUP BY telegram_id) r WHERE r.at<=? AND EXISTS(SELECT 1 FROM vpn_people) "
        "AND NOT EXISTS(SELECT 1 FROM vpn_actions a WHERE a.telegram_id=r.telegram_id AND (a.at>r.at AND " + ACTED
        + " OR a.action IN (" + vpnwinback.OPENED_KEY + "))) "
        "AND NOT EXISTS(SELECT 1 FROM vpn_pays p WHERE p.user_id=CAST(r.telegram_id AS INTEGER)) "
        "AND NOT EXISTS(SELECT 1 FROM vpn_people g WHERE g.user_id=CAST(r.telegram_id AS INTEGER) AND (g.online IS NOT NULL "
        "OR g.payments>0 OR g.paid_until>? OR g.trial_end<=?)) "
        "AND r.telegram_id NOT IN (SELECT CAST(user_id AS TEXT) FROM users WHERE is_admin=1) ORDER BY r.at",
        (utc(hours=LATE_HOURS), utc(minutes=WAIT_MIN), now, now))]
