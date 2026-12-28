"""Помощь новичку VPN-бота через 15 минут после «Готово» (dashboard/vpnhelp.py): кому, когда и что перед отправкой.

Запуск: python3 -m unittest discover -s tests
"""
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import campaign, sender, sync, vpngroups as vg, vpnhelp, vpnpeople as vp, vpnwinback as vw, winback  # noqa: E402
from dashboard.gptjourney import save_meta  # noqa: E402
from tests.test_winback_vpn import NOW, T, Base, FakeBot, ago  # noqa: E402

FMT = "%Y-%m-%d %H:%M:%S"


def after(minutes):
    return (T + timedelta(minutes=minutes)).strftime(FMT)


class HelpBase(Base):
    def setUp(self):
        super().setUp()
        self.db.execute("UPDATE wb_variants SET status='active', decided=? WHERE grp=?", (ago(2), vg.HELP))
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_send','on')")
        self.people((999, ago(50), None, None, None, ago(47), None, 0))         # список людей уже читали
        no_control = mock.patch.object(winback, "in_control", lambda day, uid: False)
        no_control.start()
        self.addCleanup(no_control.stop)

    def people(self, *rows):
        self.db.executemany("INSERT OR REPLACE INTO vpn_people(%s) VALUES(?,?,?,?,?,?,?,?)" % ",".join(vp.COLS), rows)
        save_meta(self.db, vp.META, {"as_of": "2026-12-23 01:00:00"})            # без отметки времени списка как будто нет

    def step(self, uid, action, minutes, channel="bot", kind="sent", now=T):
        """Действие человека столько минут назад; журнал — по UTC."""
        self.n += 1
        at = (now - timedelta(minutes=minutes, hours=3)).strftime(FMT)
        self.db.execute("INSERT INTO vpn_actions(event_id,at,day,telegram_id,channel,kind,action) VALUES(?,?,?,?,?,?,?)",
                        ("h%d" % self.n, at, at[:10], str(uid), channel, kind, action))

    def go(self, now=NOW, bots=(vg.BOT,)):
        return winback.assign_help(self.db, now, bots)

    def chosen(self):
        return {uid: (reason, bool(control)) for uid, reason, control in self.db.execute("SELECT user_id, reason, control FROM winback")}


class WhoTest(HelpBase):
    def test_a_newcomer_who_stopped_after_ready_gets_help_once(self):
        self.step(1, "ready", 16)
        self.step(2, "ready", 9)                                         # ещё не прошло 15 минут
        self.step(3, "ready", 16); self.step(3, "my_key", 14, kind="tap")          # открыл ключ
        self.step(4, "ready", 16); self.step(4, "home", 14, "app", "view")         # зашёл в приложение
        self.step(5, "app_question", 16)                                 # до «Готово» не дошёл: ключа ещё нет
        self.step(6, "ready", 13 * 60)                                   # слишком давно
        self.assertEqual(self.go(), 1)
        self.assertEqual(self.chosen(), {1: (vg.HELP, False)})
        self.assertEqual(self.go(after(1)), 0)

    def test_waits_until_he_has_been_quiet_for_fifteen_minutes(self):
        self.step(1, "ready", 30); self.step(1, "start", 5, kind="command")
        self.step(2, "ready", 40); self.step(2, "renew", 20, kind="tap")           # посмотрел цены и замолчал: помогать с ключом рано
        self.assertEqual(self.go(), 0)

    def test_old_users_are_not_newcomers(self):
        for uid in (1, 2, 3, 4, 5):
            self.step(uid, "ready", 16)
        self.people((1, ago(90), None, ago(1), None, ago(87), None, 0),            # подключался
                    (2, ago(90), None, None, None, ago(87), None, 0),              # бесплатные дни давно прошли
                    (3, ago(90), None, None, None, ago(87), ago(-9), 1),           # платит
                    (4, ago(0, 1), None, None, None, ago(-3), None, 0))            # новый, уже в списке
        self.pay(5, ago(40))                                                       # платил, а в списке его нет
        self.go()
        self.assertEqual(set(self.chosen()), {4})

    def test_without_the_list_of_people_nobody_is_new(self):
        self.db.execute("DELETE FROM vpn_people")
        self.step(1, "ready", 16)
        self.assertEqual(self.go(), 0)

    def test_came_at_night_gets_it_in_the_morning(self):
        night = datetime(2026, 12, 23, 1, 30)
        self.step(1, "ready", 0, now=night)
        self.assertEqual(self.go("2026-12-23 01:46:00"), 0)
        self.assertEqual(self.go("2026-12-23 10:00:30"), 1)

    def test_night_newcomer_is_not_taken_by_the_daily_list_first(self):
        self.db.execute("UPDATE wb_variants SET status='active' WHERE grp=?", (vg.JOIN,))
        self.step(1, "ready", 0, now=datetime(2026, 12, 23, 1, 30))
        self.people((1, "2026-12-23 01:29:00", None, None, None, "2026-12-26 01:30:00", None, 0))
        self.db.commit()
        syncer = sync.Syncer.__new__(sync.Syncer)
        syncer.store, syncer.people, syncer._winback_retry = self.store, None, 0
        syncer.sender = mock.Mock(bots=(vg.BOT,))
        with mock.patch.object(self.store, "now", lambda: "2026-12-23 10:00:30"):
            syncer._pick_winback()
        self.assertEqual(self.chosen(), {1: (vg.HELP, False)})

    def test_common_rules_hold(self):
        for uid in (1, 2):
            self.step(uid, "ready", 16)
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,1,'rhythm',0,?,?,1)", (ago(3)[:10], ago(3), ago(3)))
        self.assertEqual(self.go(bots=("stars",)), 0)                    # нет токена VPN-бота
        with mock.patch.object(vw, "own_mail", lambda con: True):        # VPN-бот пишет таким сам
            self.assertEqual(self.go(), 0)
        self.db.execute("UPDATE meta SET value='off' WHERE key='wb_send'")
        self.assertEqual(self.go(), 0)
        self.db.execute("UPDATE meta SET value='on' WHERE key='wb_send'")
        self.go()
        self.assertEqual(set(self.chosen()) - {1}, {2})                  # первому на этой неделе уже писали

    def test_waits_for_approval(self):
        self.db.execute("UPDATE wb_variants SET status='pending' WHERE grp=?", (vg.HELP,))
        self.step(1, "ready", 16)
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.chosen(), {})

    def test_daily_list_does_not_write_to_him_again(self):
        self.step(1, "ready", 16)
        self.people((1, ago(0, 1), None, None, None, ago(-3), None, 0))
        listed = lambda now: {p[0]: p[1] for p in winback.pick(self.db, now)}.get(1)   # noqa: E731
        self.assertEqual(listed(after(6 * 60)), vg.JOIN)                 # без помощи его взял бы список
        self.go()
        self.db.execute("UPDATE winback SET sent=at, ok=1")
        self.assertIsNone(listed(after(6 * 60)))
        self.assertIsNone(listed(ago(-1)))


class SendTest(HelpBase):
    def tick(self, now):
        self.db.commit()
        self.bot = FakeBot("Анна")
        self.db.execute("INSERT INTO vpn_actions(event_id,at,day,telegram_id,channel,kind,action) VALUES(?,?,?,'777','bot','sent','start')",
                        ("alive" + now, (datetime.strptime(now, FMT) - timedelta(hours=3)).strftime(FMT), now[:10]))
        self.db.commit()
        return sender.Sender(self.store.db_path, {vg.BOT: self.bot}, lambda: now).tick(now)

    def test_leaves_at_once_with_a_button_to_the_key(self):
        self.step(1, "ready", 16)
        self.go()
        self.assertEqual(self.tick(after(1)), 1)                         # имя не ждём: спросили у Telegram
        blocks = self.bot.sent[0]["rich_message"]["blocks"]
        self.assertIn("Анна", str(blocks[0]))
        button = blocks[-1]["buttons"][0]
        self.assertEqual((button["text"], button["callback_data"]), (vg.BUTTONS[vg.HELP], "my_key"))

    def test_not_sent_if_he_opened_the_key_meanwhile(self):
        self.step(1, "ready", 16)
        self.go()
        self.step(1, "my_key", -1, kind="tap")
        self.assertEqual(self.tick(after(2)), 0)
        self.assertEqual(self.db.execute("SELECT sent, skipped FROM winback").fetchone(), (None, 1))

    def test_daily_limit_of_the_tab_does_not_hold_it(self):
        self.db.execute("INSERT INTO meta(key,value) VALUES('wb_cap','1') ON CONFLICT(key) DO UPDATE SET value='1'")
        self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,99,?,0,?,?,1)", (NOW[:10], vg.CART, ago(0, 5), ago(0, 5)))
        self.step(1, "ready", 16)
        self.go()
        self.assertEqual(self.tick(after(1)), 1)
        with mock.patch.object(vpnhelp, "CAP", 1):                       # свой предел у неё есть
            self.step(2, "ready", 16)
            self.go(after(1))
            self.assertEqual(self.tick(after(2)), 0)

    def test_judged_by_connections(self):
        for uid, control, online in ((1, 0, ago(4)), (2, 0, None), (3, 1, None)):
            self.db.execute("INSERT INTO winback(day,user_id,reason,control,at,sent,ok) VALUES(?,?,?,?,?,?,1)",
                            (ago(5)[:10], uid, vg.HELP, control, ago(5), None if control else ago(5)))
            self.people((uid, ago(5), None, online, None, ago(2), None, 0))
        self.assertEqual(vw.joined(self.db, NOW)[vg.HELP], {"send": 2, "send_joined": 1, "control": 1, "control_joined": 0})


class TextTest(Base):
    def test_text_waits_for_approval_and_promises_what_the_bot_gives(self):
        mine = [v for v in campaign.variants(self.db, ("pending", "active")) if v["grp"] == vg.HELP]
        self.assertEqual([v["status"] for v in mine], ["pending"])
        self.assertIn("3 бесплатных дня", mine[0]["text"].replace("\u00a0", " "))
        self.assertIsNone(campaign.check_variant(vg.HELP, mine[0]["text"], mine[0]["button"]))


if __name__ == "__main__":
    unittest.main()
