"""Все люди VPN-бота со входа: чтение списка, срок подписки из него, группы, лимиты и проверка перед отправкой.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import threading
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, live, sender, vpngroups as vg, vpnpeople as vp, vpnwinback as vw, winback  # noqa: E402
from tests.test_winback_vpn import NOW, T, Base as VpnBase, FakeBot, ago  # noqa: E402

SHIFT = 3 * 3600


def api(uid, **fields):
    return dict({"telegram_id": str(uid), "registered_at": None, "last_seen_at": None, "vpn_online_at": None, "blocked_at": None,
                 "trial_ended_at": None, "paid_until": None, "payments_count": 0}, **fields)


class FakeClient:
    """Вход: отдаёт список страницами по size."""

    def __init__(self, rows, size=2):
        self.rows, self.size, self.asked = rows, size, []

    def read(self, product, section, limit=None, offset=None):
        self.asked.append((product, section, offset))
        start = offset or 0
        nxt = start + self.size
        return {"as_of": "2026-12-23T14:00:00.500Z", "total": len(self.rows), "rows": self.rows[start:nxt],
                "next_offset": nxt if nxt < len(self.rows) else None}


class ListTest(VpnBase):
    def test_reads_every_page_in_bot_hours_and_skips_garbage(self):
        client = FakeClient([api(1, registered_at="2026-03-18T21:30:00Z", paid_until="2026-12-31T22:00:00Z", payments_count=2),
                             api("x"), None, api(1), api(2, blocked_at="не дата", payments_count=-5)])
        rows, total, as_of = vp.fetch(client, SHIFT, pause=0)
        self.assertEqual([o for *_, o in client.asked], [None, 2, 4])
        self.assertEqual((total, as_of), (5, "2026-12-23 17:00:00"))
        self.assertEqual(rows, [(1, "2026-03-19 00:30:00", None, None, None, None, "2027-01-01 01:00:00", 2),
                                (2, None, None, None, None, None, None, 0)])

    def test_stopped_half_way_keeps_the_old_list(self):
        stop = threading.Event()
        stop.set()
        self.assertIsNone(vp.fetch(FakeClient([api(1)]), SHIFT, pause=0, stop=stop)[0])

    def test_writes_only_what_changed(self):
        rows = [(1, None, None, None, None, None, None, 0), (2, None, None, None, None, None, None, 1)]
        self.assertEqual(vp.save(self.db, rows, NOW), 2)
        self.assertEqual(vp.save(self.db, rows, NOW), 0)
        self.assertEqual(vp.save(self.db, [rows[0][:-1] + (3,), rows[1]], NOW, as_of=ago(0, 1)), 1)
        people = vp.load(self.db)
        self.assertEqual((people[1].payments, people[2].payments, people[1].at), (3, 1, T - timedelta(hours=1)))

    def test_live_keeps_the_list_and_counts_who_fits(self):
        self.db.commit()
        lv = live.Live(self.store.db_path, FakeClient([api(7, registered_at="2026-03-18T10:00:00Z")]))
        self.assertEqual(lv.vpn_people_tick(), 1)
        self.assertFalse(lv._people_due(vp.EVERY, vp.META))
        lv.client = FakeClient([])                                                      # вход отдал пустоту — список цел
        self.assertEqual(lv.vpn_people_tick(), 0)
        lv.db.close()
        self.assertEqual(len(vp.load(self.db)), 1)
        ready = {g["key"]: g.get("ready") for g in winback.report(self.db, NOW)["groups"]}
        self.assertEqual((ready[vg.FREE], ready[vg.PAST]), (1, 0))


class Base(VpnBase):
    def person(self, uid, **days):
        """Человек списка: registered=60 — пришёл 60 дней назад, paid_until=-5 — подписка ещё на 5 дней."""
        payments = days.pop("payments", 0)
        self.people = dict(getattr(self, "people", {}))
        self.people[uid] = (uid,) + tuple(ago(days[c]) if days.get(c) is not None else None for c in vp.TIMES) + (payments,)
        vp.save(self.db, list(self.people.values()), NOW)

    def groups(self, **kw):
        return {uid: group for uid, (group, _) in self.picked(**kw).items()}


class TermFromListTest(Base):
    def test_list_knows_the_term_better_than_payments(self):
        self.pay(1, ago(60)), self.person(1, paid_until=-20, payments=3)                # срок ещё идёт: подарили дни
        self.pay(2, ago(60)), self.person(2, paid_until=30, payments=1)
        self.pay(3, ago(100), title="basic", units=420), self.person(3, paid_until=9, payments=2)   # срока по оплате не знаем
        self.person(4, paid_until=20, payments=4)                                       # платил раньше нашей истории
        got = self.picked(arm_weights={vg.INVITE: {"3": 1.0}})
        self.assertEqual({u: g for u, (g, _) in got.items()}, {1: vg.INVITE, 2: vg.BACK, 3: vg.BACK, 4: vg.BACK})
        self.assertEqual(got[4][1], {"товар": "many", "раз": "4 раза"})

    def test_payment_after_the_list_extends_the_term(self):
        who = vp.Person(None, None, None, None, None, T - timedelta(days=5), 1, T - timedelta(days=1))
        pay = lambda days, months=1: {"at": T - timedelta(days=days), "months": months}   # noqa: E731
        self.assertEqual(vw._end([pay(40)], {}, who), T - timedelta(days=5))            # уже учтена в списке
        self.assertEqual(vw._end([pay(40), pay(0.5)], {}, who), T + timedelta(days=29.5))
        early = who._replace(paid_until=T + timedelta(days=3))
        self.assertEqual(vw._end([pay(0.5)], {}, early), T + timedelta(days=33))        # продлил заранее

    def test_paid_long_ago_is_a_group_of_its_own_and_rare(self):
        self.person(1, paid_until=91, payments=1), self.person(2, paid_until=250, payments=5)
        self.person(3, paid_until=89, payments=1), self.person(4, paid_until=250, payments=1)
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,4,?,0,?,?,1)",
                        (ago(80)[:10], vg.OLD, ago(80), ago(80)))
        self.assertEqual(self.groups(), {1: vg.OLD, 2: vg.OLD, 3: vg.BACK})


class FreeTest(Base):
    def test_trial_running_and_never_connected(self):
        self.person(1, registered=1, trial_end=-2)                                      # вчера получил ключ, впереди 2 дня
        self.person(2, registered=1, trial_end=-2, online=0.5)                          # подключался
        self.person(3, registered=2.5, trial_end=-0.5)                                  # осталось меньше суток
        self.person(4, registered=0.05, trial_end=-2.95)                                # час назад — может, сам подключится
        self.person(5, registered=8, trial_end=5)                                       # пробный прошёл впустую, но недавно
        self.assertEqual(self.groups(), {1: vg.JOIN})

    def test_days_burned_without_connecting(self):
        for uid in range(1, 41):
            self.person(uid, registered=60, trial_end=57)
        self.person(50, registered=60, trial_end=57, online=58)                         # пользовался
        self.person(51, registered=60, trial_end=57, payments=1, paid_until=50)         # платил
        self.person(52, registered=60, trial_end=-1)                                    # друг пришёл, дни снова идут
        got = self.picked()
        self.assertEqual({got[u][0] for u in range(1, 41)}, {vg.LOST})
        halves = {u: got[u][1]["товар"] for u in range(1, 41)}
        self.assertEqual(set(halves.values()), {"lost_friend", "lost_price"})
        self.assertEqual(halves, {u: v[1]["товар"] for u, v in self.picked().items() if u <= 40})   # половина у человека одна
        self.assertEqual((got[50][0], got[51][0], got[52][0]), (vg.PAST, vg.BACK, vg.JOIN))
        url = sender.message({"grp": vg.LOST, "product": "lost_friend", "text": "Привет, {имя}!\nТекст", "button": "Позвать друга"},
                             {"имя": "Аня"}, 7)["rich_message"]["blocks"][-1]["buttons"][0]["url"]
        self.assertIn("ref_7", url)
        self.assertNotIn("%D0%AF%20%D0%BF%D0%BE%D0%BB%D1%8C%D0%B7%D1%83%D1%8E%D1%81%D1%8C", url)   # «Я пользуюсь» — неправда

    def test_tried_and_did_not_buy_by_time(self):
        arms = {vg.TRIAL: {"4": 1.0}}
        for uid, ended, online in ((1, 0.5, 2), (2, 1.5, 2), (3, 25, 27), (4, 60, 61), (5, 60, None), (6, 400, 401)):
            self.person(uid, registered=ended + 3, trial_end=ended, online=online)
        got = self.picked(arm_weights=arms)
        self.assertEqual({u: g for u, (g, _) in got.items()}, {2: vg.TRIAL, 4: vg.PAST, 5: vg.LOST})
        month = (T - timedelta(days=61)).month
        self.assertEqual(got[4][1], {"дата": "в " + vw.MONTHS_IN[month - 1]})

    def test_never_took_the_free_days(self):
        self.person(1, registered=200)
        self.person(2, registered=1)                                                    # пришёл вчера
        self.person(3, registered=200), self.act(3, "app_question", 2)                  # на днях спрашивали про приложение
        self.person(4, registered=200), self.act(4, "app_question", 12)                 # спрашивали давно
        self.person(5, registered=200), self.act(5, "ready", 0, 5)                      # ключ взял уже после списка
        self.assertEqual(self.groups(), {1: vg.FREE, 3: vg.SETUP, 4: vg.FREE})

    def test_unreachable_are_skipped_until_they_come_back(self):
        self.person(1, registered=200, blocked=3)
        self.person(2, registered=200, blocked=3, seen=1)
        self.person(3, paid_until=20, payments=1, blocked=3), self.act(3, "renewal", 1)
        self.person(4, paid_until=20, payments=1, blocked=3), self.act(4, "renewal", 5)
        self.assertEqual(self.groups(), {2: vg.FREE, 3: vg.BACK})

    def test_old_letters_wait_when_the_bot_writes_itself(self):
        import json
        self.person(1, registered=200), self.person(2, paid_until=120, payments=1)
        self.db.execute("INSERT INTO live_meta(key,value) VALUES('extra_vpn',?)", (json.dumps({"retention": {"mode": "live", "share": 20}}),))
        self.assertEqual(self.groups(), {2: vg.OLD})

    def test_hour_of_a_silent_person_is_when_he_connected(self):
        vp.save(self.db, [(1, "2026-03-18 12:00:00", None, "2026-03-19 20:15:00", None, None, None, 0),
                          (2, "2026-03-18 12:00:00", None, None, None, None, None, 0)], NOW)
        self.assertEqual(vw.hours(self.db, [1, 2]), {1: campaign.send_hour({20: 1}), 2: campaign.send_hour({12: 1})})


class FlowTest(Base):
    def on(self, *groups):
        for v in campaign.variants(self.db, ("pending",)):
            if v["grp"] in groups:
                campaign.decide(self.db, v["id"], "approve", ago(1))
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('wb_send','on')")

    def test_big_group_goes_in_parts(self):
        self.on(vg.FREE, vg.BACK)
        n = vg.QUOTA[vg.FREE]
        vp.save(self.db, [(uid, ago(200), None, None, None, None, None, 0) for uid in range(1, 2 * n)]
                + [(uid, ago(200), None, None, None, None, ago(20), 1) for uid in range(5000, 6000)], NOW)
        winback.assign(self.db, NOW, bots=("vpn",))
        sent = dict(self.db.execute("SELECT reason, COUNT(*) FROM winback WHERE control=0 GROUP BY 1").fetchall())
        control = dict(self.db.execute("SELECT reason, COUNT(*) FROM winback WHERE control=1 GROUP BY 1").fetchall())
        self.assertEqual(sent[vg.FREE], n)
        self.assertTrue(0 < control[vg.FREE] < n * 0.3)                                 # для сравнения — столько же долей, не вся очередь
        self.assertEqual(sent[vg.BACK], winback.DEFAULT_CAP)                            # обычные группы места большой не отнимают
        self.db.execute("DELETE FROM winback"), self.db.execute("DELETE FROM meta WHERE key='winback_day'")
        self.db.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('wb_cap','40')")  # лимит на вкладке снизили — и ей меньше
        winback.assign(self.db, NOW, bots=("vpn",))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM winback WHERE control=0 AND reason=?", (vg.FREE,)).fetchone()[0], 40)

    def test_big_group_grows_while_few_block_the_bot(self):
        def sent(n, blocked, day):
            self.db.execute("DELETE FROM winback"), self.db.execute("DELETE FROM vpn_people")
            self.db.executemany("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,0,?,?,1)",
                                [(ago(day)[:10], u, vg.PAST, ago(day), ago(day)) for u in range(1, n + 1)])
            vp.save(self.db, [(u, ago(90), None, None, ago(day - 0.5) if u <= blocked else None, ago(87), None, 0) for u in range(1, n + 1)], NOW)
            return vw.big_limits(self.db, NOW[:10])[vg.PAST]
        self.assertEqual([sent(60, 0, 1), sent(200, 5, 1), sent(200, 20, 1), sent(600, 20, 1), sent(200, 0, 0)],
                         [1000, 5000, 1000, 5000, 1000])                                   # сегодняшние письма ещё не показатель
        self.assertEqual(vw.saved_limits(self.db, NOW[:10]), {})
        vw.save_limits(self.db, NOW[:10], {vg.PAST: 5000})
        saved = vw.saved_limits(self.db, NOW[:10])
        self.assertEqual((saved, vw.saved_limits(self.db, "2030-01-01")), ({vg.PAST: 5000}, {}))
        self.assertEqual(winback.stream_limits(winback.DEFAULT_CAP, saved)[vg.PAST], 5000)   # общий лимит 800 ей не мешает
        self.assertEqual(winback.stream_limits(100, saved)[vg.PAST], 100)               # а если его снизили — действует

    def test_letter_that_is_no_longer_true_is_not_sent(self):
        self.on(vg.FREE, vg.JOIN, vg.BACK, vg.LOST)
        for uid in range(1, 121):
            self.people = dict(getattr(self, "people", {}))
            kind = (uid - 1) // 30
            self.people[uid] = ((uid, ago(200), None, None, None, None, None, 0), (uid, ago(1), None, None, None, ago(-2), None, 0),
                                (uid, ago(200), None, ago(30), None, None, ago(20), 1), (uid, ago(60), None, None, None, ago(57), None, 0))[kind]
        vp.save(self.db, list(self.people.values()), NOW)
        winback.assign(self.db, NOW, bots=("vpn",))
        self.db.execute("UPDATE winback SET hour='17'")
        rows = self.db.execute("SELECT user_id, reason, control FROM winback").fetchall()
        self.assertEqual({r for _, r, _ in rows}, {vg.FREE, vg.JOIN, vg.BACK, vg.LOST})
        pick = lambda group, control: next(u for u, r, c in rows if r == group and c == control)   # noqa: E731
        gone = {pick(g, c): g for g in (vg.FREE, vg.JOIN, vg.BACK, vg.LOST) for c in (0, 1)}
        after = {vg.FREE: lambda p: p[:5] + (ago(-3),) + p[6:], vg.JOIN: lambda p: p[:3] + (ago(0),) + p[4:],
                 vg.BACK: lambda p: p[:6] + (ago(-30),) + p[7:],                       # взял дни, подключился, вернул подписку,
                 vg.LOST: lambda p: p[:5] + (ago(-3),) + p[6:]}                         # друг уже пришёл — дни снова идут
        vp.save(self.db, [after[g](self.people[u]) for u, g in gone.items()], NOW)
        self.act(999, "ready", -1 / 1440), self.db.commit()
        bot, now = FakeBot("Олег"), "2026-12-23 17:45:00"
        s = sender.Sender(self.store.db_path, {"vpn": bot}, lambda: now)
        s.stop_event.wait = lambda *_: False
        for _ in range(8):
            s.tick(now)
        s.db.close()
        self.assertEqual({p["chat_id"] for p in bot.sent}, {u for u, _, c in rows if not c} - set(gone))
        skipped = {u for (u,) in self.db.execute("SELECT user_id FROM winback WHERE skipped=1")}
        self.assertEqual(skipped, set(gone))                                            # контроль — так же, иначе сравнение кривое

    def test_tab_shows_how_many_connected(self):
        add = "INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,?)"
        for uid, control, days, online in ((1, 0, 5, 4), (2, 0, 5, None), (3, 1, 5, None), (4, 0, 1, 0.5), (5, 0, 5, 9)):
            self.db.execute(add, (ago(days)[:10], uid, vg.FREE, control, ago(days), None if control else ago(days), None if control else 1))
            self.person(uid, registered=200, online=online)
        group = next(g for g in winback.report(self.db, NOW)["groups"] if g["key"] == vg.FREE)
        self.assertEqual(group["joined"], {"send": 3, "send_joined": 1, "control": 1, "control_joined": 0})


class TextTest(unittest.TestCase):
    def test_sample_and_season(self):
        self.assertEqual(sender.example_for({"grp": vg.PAST, "product": None})["дата"], "в сентябре")
        self.assertEqual(len(vw.MONTHS_IN), 12)
        self.assertEqual(vw.MONTHS_IN[datetime(2026, 5, 1).month - 1], "мае")
        text = campaign.fill(vg.TEXTS[vg.PAST], {"имя": "Аня", "дата": "в марте"})
        self.assertIn("Вы пробовали наш VPN в марте.", text)


if __name__ == "__main__":
    unittest.main()
