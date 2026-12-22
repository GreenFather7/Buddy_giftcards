"""Проверка «когда просить посоветовать нас»: через 10 минут после покупки или на следующий день.

Каждого, кому письмо про друга вообще можно послать, через WAIT_MIN минут после покупки в боте звёзд один раз и навсегда
относим к одной из двух половин — случайно, по его ID. Поэтому половины одинаковые, и разница — только от времени письма.
Считаем всем одинаково: кто привёл друга за TEST_DAYS дней ОТ ПОКУПКИ. Сравнивать письма с их обычным контролем тут
нельзя: сразу после покупки друзья и так приходят чаще (замер 22.12.2026: 2,5% людей за неделю, а начиная со
следующего дня — 1,65%), и письмо «через 10 минут» выглядело бы лучше, даже если от него нет пользы.

Почему 10 минут: в первые 5 минут в боте ещё сидят 40% покупателей (ждут звёзды, докупают), с 5-й по 10-ю — 4%.
Тексты — те же, что у письма на следующий день (reffriend.TEXTS): проверяем только время. Группы «без письма» нет: людей
мало (около 100 в день), а помогает ли письмо вообще, видно по контролю основной рассылки.

Постоянным покупателям звёзд (их почти 2 000, друзей приводят хуже всех) до END по списку не пишем (waits): письмо
придёт после их следующей покупки. Иначе рассылка за неделю разобрала бы всех, на ком можно проверить время.
"""
import random
from datetime import datetime, timedelta

from . import campaign

FMT = "%Y-%m-%d %H:%M:%S"
START = "2026-12-22 18:50:00"      # владелец сказал «запускай»; письма по списку — с 10:00 23.12
END = "2027-01-10 23:00:00"        # дальше новых не берём, и список снова общий; к этому дню — около 800 в половине
WAIT_MIN = 10                      # столько минут после последней покупки человека не трогаем
LATE_MIN = 40                      # узнали о покупке позже (сервер стоял) — в проверку не берём
HOURS = ("10:00", "22:45")         # письмо должно успеть уйти до 23:00 (sender.SEND_UNTIL), ночью не пишем
CAP = 150                          # писем «через 10 минут» в день — сверх лимита рассылки про друзей
TEST_DAYS = 8                      # столько дней от покупки ждём друзей: у письма на следующий день остаётся неделя
NOW, NEXT_DAY = "now", "day"
ARMS = {NOW: "через 10 минут после покупки", NEXT_DAY: "на следующий день"}
SHARES = {NOW: 0.5, NEXT_DAY: 0.5}
MIN_PEOPLE = 300                   # меньше стольких в половине — не судим
SURE = 0.95
SCHEMA = """
CREATE TABLE IF NOT EXISTS friend_test(
  user_id INTEGER PRIMARY KEY, at TEXT NOT NULL, arm TEXT NOT NULL, added TEXT NOT NULL);
"""


def arm_of(uid):
    """Половина человека: одна и та же при каждом пересчёте."""
    return campaign.by_weight(campaign.unit(uid, "friend-when"), SHARES)


def is_open(now):
    return START <= now < END and HOURS[0] <= now[11:16] < HOURS[1]


def waits(facts, now):
    """Постоянный покупатель звёзд: пока идёт проверка, просим не по списку, а после покупки."""
    return START <= now < END and facts.get("товар") == "regular" and facts.get("брал") == "stars"


def running(con, t):
    """Кто сейчас в проверке: {человек: (половина, когда купил)}. Прошло TEST_DAYS — снова обычная очередь."""
    since = (t - timedelta(days=TEST_DAYS)).strftime(FMT)
    return {uid: (arm, datetime.strptime(at[:19], FMT))
            for uid, arm, at in con.execute("SELECT user_id, arm, at FROM friend_test WHERE at>?", (since,))}


def buyers(con, t, guest_from):
    """Кто купил в боте звёзд WAIT_MIN–LATE_MIN минут назад, с тех пор ничего не купил ни в одном боте и в проверке
    ещё не был: [(человек, когда, товар)]. +o.user_id — чтобы SQLite искал по времени, а не перебирал всех покупателей."""
    ago = lambda minutes: (t - timedelta(minutes=minutes)).strftime(FMT)   # noqa: E731
    return con.execute(
        "SELECT o.user_id, o.ts, o.product FROM orders o WHERE o.bot='stars' AND o.state=1 AND o.ts>? AND o.ts<=? "
        "AND NOT (o.product='premium' AND o.self=1) "         # взял Premium себе — письмо про подарок (premiumgift.py)
        "AND +o.user_id>0 AND +o.user_id<? AND o.user_id NOT IN (SELECT user_id FROM friend_test) "
        "AND o.user_id NOT IN (SELECT user_id FROM users WHERE is_admin=1) "
        "AND NOT EXISTS(SELECT 1 FROM orders n WHERE n.user_id=o.user_id AND n.state=1 AND n.ts>o.ts) "
        "GROUP BY o.user_id ORDER BY o.ts", (ago(LATE_MIN), ago(WAIT_MIN), guest_from)).fetchall()


def report(con, now):
    """Для вкладки «Возвраты»: по каждой половине — сколько людей, кто привёл друга, кто купил снова (не отпугнули ли),
    и вывод: кто лучше, когда это уже видно."""
    since = (datetime.strptime(now[:19], FMT) - timedelta(days=TEST_DAYS)).strftime(FMT)
    window = "+%d days" % TEST_DAYS
    arms = {arm: {"arm": arm, "title": title, "share": SHARES[arm], "all": 0, "n": 0, "friends": 0, "again": 0}
            for arm, title in ARMS.items()}
    first = None
    for arm, at, friends, again in con.execute(
            "SELECT t.arm, t.at, EXISTS(SELECT 1 FROM ref_pairs p JOIN users u ON u.user_id=p.ref WHERE p.owner=t.user_id "
            "AND u.reg>t.at AND u.reg<=datetime(t.at, ?)), EXISTS(SELECT 1 FROM orders o WHERE o.user_id=t.user_id "
            "AND o.state=1 AND o.ts>t.at AND o.ts<=datetime(t.at, ?)) FROM friend_test t", (window, window)):
        a = arms.get(arm)
        if a is None:
            continue
        a["all"] += 1
        first = min(first or at, at)
        if at <= since:                                   # срок прошёл — можно считать
            a["n"] += 1
            a["friends"] += friends
            a["again"] += again
    for a in arms.values():
        a["rate"] = round(100 * a["friends"] / a["n"], 2) if a["n"] else None
        a["again_rate"] = round(100 * a["again"] / a["n"], 1) if a["n"] else None
    ready = min(a["n"] for a in arms.values())
    start = datetime.strptime(first[:19], FMT) if first else datetime.strptime(START, FMT)
    out = {"arms": list(arms.values()), "start": START[:10], "days": TEST_DAYS, "min": MIN_PEOPLE,
           "first_results": (start + timedelta(days=TEST_DAYS)).strftime("%Y-%m-%d"), "leader": None,
           "state": "soon" if first is None else "waiting" if not ready else "early"}
    if ready >= MIN_PEOPLE:
        chance = campaign.p_best({arm: (a["n"], a["friends"]) for arm, a in arms.items()}, random.Random("friend-when"))
        best = max(chance, key=chance.get)
        out["state"] = "sure" if chance[best] >= SURE else "even"
        out["leader"] = best if chance[best] >= SURE else None
    return out
