"""«Подарить Premium» — сразу, как человек взял Premium себе: через 10 минут после покупки, а не через неделю.

Замер 22.12.2026, 763 человека купили Premium себе. За 30 дней 6,6% подарили Premium и другому: четверть из них — в первые
10 минут (без нас), почти половина — за сутки, и только треть — после недели. Друга, который купил, привели 1,7%,
поэтому после своего Premium пишем про подарок, а не «посоветуйте другу» (friendtest.py).

Купил ночью — письмо утром, в 10:00. Сразу нельзя (писали на этой неделе) — позже позовёт список (winback._own_premium).
"""
from datetime import timedelta

from . import friendtest

GROUP = "premium_gift"
ARM = "10m"                        # срок «через 10 минут» (campaign.ARMS); «3» — кого не застали сразу
LATE_HOURS = 12                    # купил после 22:45 — дождётся десяти утра
CAP = 200                          # писем в день: свой лимит, чтобы не ждать в очереди за остальными покупателями
OWN_PREMIUM = "(o.product='premium' AND o.self=1)"


def is_open(now):
    return friendtest.HOURS[0] <= now[11:16] < friendtest.HOURS[1]


def buyers(con, t, guest_from):
    """Кто взял Premium себе, уже 10 минут ничего не покупает и сам Premium никому не подарил: [(человек, месяцев)].
    +o.user_id — чтобы SQLite искал по времени, а не перебирал всех покупателей."""
    ago = lambda **gap: (t - timedelta(**gap)).strftime(friendtest.FMT)   # noqa: E731
    quiet = ago(minutes=friendtest.WAIT_MIN)
    return con.execute(
        "SELECT o.user_id, MAX(o.qty) FROM orders o WHERE o.bot='stars' AND o.state=1 AND " + OWN_PREMIUM +
        " AND o.ts>? AND o.ts<=? AND +o.user_id>0 AND +o.user_id<? "
        "AND o.user_id NOT IN (SELECT user_id FROM users WHERE is_admin=1) "
        "AND NOT EXISTS(SELECT 1 FROM orders n WHERE n.user_id=o.user_id AND n.state=1 AND n.ts>o.ts "
        "AND (n.ts>? OR (n.product='premium' AND n.self=0))) "
        "AND NOT EXISTS(SELECT 1 FROM friend_test f WHERE f.user_id=o.user_id AND f.at>=o.ts) "
        "GROUP BY o.user_id ORDER BY o.ts", (ago(hours=LATE_HOURS), quiet, guest_from, quiet)).fetchall()
