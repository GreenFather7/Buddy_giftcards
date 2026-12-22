"""Живые данные проектов (smartAIbot и BuddyVPN): проверка строк, хранение и сводка для страницы.

Запуск: python3 -m unittest discover -s tests
"""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import live, queries  # noqa: E402
from dashboard.store import Store  # noqa: E402


def pay(pid, paid_at, day, amount="67", currency="RUB", refunded=False, no=2, tg="111", **more):
    return dict({"id": pid, "paid_at": paid_at, "day": day, "refunded": refunded, "item": "x34", "title": "34 ток.",
                 "amount": amount, "currency": currency, "method": "SBP", "purchase_no": no, "telegram_id": tg,
                 "username": "some_user", "first_name": "Имя"}, **more)


class CleanTest(unittest.TestCase):
    def test_payment_is_checked_and_time_goes_to_utc(self):
        row = live.clean_payment(pay("card:1", "2026-12-16T11:14:32.284+03:00", "2026-12-16"))
        self.assertEqual(row[:4], ("card:1", "2026-12-16 08:14:32", "2026-12-16", 0))
        self.assertEqual(row[5:7], (67.0, "RUB"))

    def test_any_fraction_of_a_second(self):
        for stamp in ("2026-12-16T08:14:32.2+00:00", "2026-12-16T08:14:32.28Z", "2026-12-16T08:14:32Z",
                      "2026-12-16T08:14:32.1234567+00:00"):
            self.assertEqual(live.utc(stamp), "2026-12-16 08:14:32", stamp)

    def test_bad_rows_and_fields(self):
        self.assertIsNone(live.clean_payment(pay("x", "вчера", "2026-12-16")))
        self.assertIsNone(live.clean_payment(pay("", "2026-12-16T08:00:00Z", "2026-12-16")))
        self.assertIsNone(live.clean_payment("строка"))
        row = live.clean_payment(pay("x", "2026-12-16T08:00:00Z", "2026-12-16", amount="abc", currency="rub<",
                                     tg="12a", username="bad name", first_name="A\u0000B" * 50))
        self.assertEqual((row[5], row[6], row[9], row[10]), (None, None, None, None))
        self.assertLessEqual(len(row[11]), 64)

    def test_daily_keeps_known_counts_and_amounts(self):
        day, data = live.clean_daily({"day": "2026-12-16", "payments": 12, "payers": 4, "secret": "x",
                                      "amounts": {"RUB": "639", "XTR": "90", "bad": "1"}})
        self.assertEqual(day, "2026-12-16")
        self.assertEqual(data, {"payments": 12, "payers": 4, "amounts": {"RUB": 639.0, "XTR": 90.0}})
        self.assertIsNone(live.clean_daily({"day": "16.12"}))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.live = live.Live(self.path, client=None)
        self.con = sqlite3.connect(self.path)

    def tearDown(self):
        self.con.close()
        self.live.db.close()
        self.dir.cleanup()

    def test_repeat_updates_refund_and_same_row_changes_nothing(self):
        rows = [pay("a", "2026-12-16T08:00:00Z", "2026-12-16")]
        self.assertEqual(self.live.save_payments("ai", rows), 1)
        version = self.live.version
        self.assertEqual(self.live.save_payments("ai", rows), 0)
        self.assertEqual(self.live.version, version)
        self.assertEqual(self.live.save_payments("ai", [pay("a", "2026-12-16T08:00:00Z", "2026-12-16", refunded=True)]), 1)
        self.assertEqual(self.con.execute("SELECT refunded FROM live_payments").fetchone(), (1,))
        self.live.save_payments("vpn", rows)                    # тот же id у другого проекта — другая строка
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM live_payments").fetchone(), (2,))

    def test_report_today_and_yesterday_by_this_time(self):
        now = dt.datetime(2026, 12, 16, 9, 0, tzinfo=dt.timezone.utc)          # 12:00 по Москве
        self.live.save_payments("ai", [
            pay("1", "2026-12-16T08:00:00Z", "2026-12-16", tg="1", no=1),
            pay("2", "2026-12-16T08:30:00Z", "2026-12-16", tg="1", amount="90", currency="XTR"),
            pay("3", "2026-12-16T08:40:00Z", "2026-12-16", tg="2", refunded=True),
            pay("4", "2026-12-15T08:00:00Z", "2026-12-15", tg="3"),
            pay("5", "2026-12-15T15:00:00Z", "2026-12-15", tg="4"),           # вчера, но позже этого часа
        ])
        self.live.save_aggregates("ai", [{"day": "2026-12-16", "registrations": 104, "amounts": {"RUB": "67"}}],
                                  {"users": 25960, "active_24h": 1741})
        rep = live.report(self.con, "ai", {"state": "live", "error": None, "as_of": None}, now)
        self.assertEqual(rep["today"], {"payments": 2, "payers": 1, "first": 1, "amounts": {"RUB": 67.0, "XTR": 90.0}})
        self.assertEqual(rep["yesterday_same"]["payments"], 1)
        self.assertEqual(rep["daily"][0]["registrations"], 104)
        self.assertEqual(rep["overview"], {"users": 25960, "active_24h": 1741})
        self.assertEqual([r["title"] for r in rep["last"]][:1], ["34 ток."])
        self.assertEqual(len(rep["last"]), 5)
        self.assertEqual(rep["name"], "GPT")

    def test_pulse_has_only_fresh_paid_rows_of_both_projects_without_names(self):
        now = dt.datetime(2026, 12, 16, 9, 0, tzinfo=dt.timezone.utc)
        self.live.save_payments("ai", [
            pay("1", "2026-12-16T08:50:00Z", "2026-12-16", amount="299"),
            pay("2", "2026-12-16T08:55:00Z", "2026-12-16", refunded=True),        # возврат — кометы нет
            pay("3", "2026-12-16T08:30:00Z", "2026-12-16", amount="90", currency="XTR"),   # давно — только в сумме
        ])
        self.live.save_payments("vpn", [pay("1", "2026-12-16T08:58:00Z", "2026-12-16", amount="100", currency="VPN_UNITS")])
        self.live.save_payments("ai", [pay("7", "2026-12-15T08:00:00Z", "2026-12-15", amount="40"),     # вчера к этому часу
                                       pay("8", "2026-12-15T15:00:00Z", "2026-12-15", amount="60")])    # вчера позже
        self.live.save_payments("vpn", [pay("5", "2026-12-09T09:00:00Z", "2026-12-09", amount="10", currency="VPN_UNITS"),   # неделю назад
                                        pay("6", "2026-12-09T20:00:00Z", "2026-12-09", amount="15", currency="VPN_UNITS")])  # и позже
        got = live.pulse(self.con, 2.0, now)
        self.assertEqual([(r["product"], r["id"]) for r in got["feed"]], [("vpn", "1"), ("ai", "1")])
        self.assertEqual(set(got["feed"][0]), {"product", "id", "paid_at", "amount", "currency"})
        self.assertEqual(got["today"], {"ai": {"RUB": 299.0, "XTR": 90.0}, "vpn": {"VPN_UNITS": 100.0}})
        # к общей сумме: рубли как есть, звёзды по курсу 2 ₽
        self.assertEqual(got["rub"]["today"], 299 + 90 * 2 + 100 * 2)
        self.assertEqual((got["rub"]["yesterday_same"], got["rub"]["yesterday"]), (40, 100))
        self.assertEqual((got["rub"]["week_same"], got["rub"]["week"]), (20, 50))
        self.assertEqual((got["rub"]["pace"]["week"][12], sum(got["rub"]["pace"]["week"])), (20, 50))
        self.assertEqual(got["rub"]["total"], 679 + 100 + 50)
        self.assertEqual(got["rub"]["pace"]["today"][11], 299 + 90 * 2 + 100 * 2)     # 11:xx по Москве
        self.assertEqual(sum(got["rub"]["pace"]["yesterday"]), 100)
        # общий список: сегодняшние и последние оплаты, время по Москве, сумма в рублях, без возвратов
        rows = got["rows"]
        self.assertEqual([(r["product"], r["id"]) for r in rows], [("vpn", "1"), ("ai", "1"), ("ai", "3"), ("ai", "8"), ("ai", "7"),
                                                                       ("vpn", "6"), ("vpn", "5")])
        self.assertEqual((rows[0]["ts"], rows[0]["rub"], rows[0]["first_name"]), ("2026-12-16 11:58:00", 200, "Имя"))
        self.assertEqual(rows[2]["rub"], 180)
        # звездопад: секунда от полуночи по Москве и сумма в рублях; возвраты и будущее — мимо
        self.assertEqual(live.day_orders(self.con, "2026-12-16", 2.0),
                         [[11 * 3600 + 30 * 60, 180], [11 * 3600 + 50 * 60, 299], [11 * 3600 + 58 * 60, 200]])
        self.assertEqual(len(live.day_orders(self.con, "2026-12-16", 2.0, until=11 * 3600 + 40 * 60)), 1)


class PeriodTest(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 16, 9, 0, tzinfo=dt.timezone.utc)          # 12:00 по Москве

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.live = live.Live(self.path, client=None)
        self.con = sqlite3.connect(self.path)
        self.live.save_payments("ai", [
            pay("1", "2026-12-16T08:00:00Z", "2026-12-16", amount="100", tg="1", no=1),          # сегодня 11:00 МСК
            pay("2", "2026-12-16T08:30:00Z", "2026-12-16", amount="90", currency="XTR", tg="1"),
            pay("3", "2026-12-16T08:40:00Z", "2026-12-16", amount="50", tg="2", refunded=True),
            pay("4", "2026-12-15T07:00:00Z", "2026-12-15", amount="40", tg="3"),               # вчера к этому часу
            pay("5", "2026-12-15T15:00:00Z", "2026-12-15", amount="60", tg="4"),               # вчера, позже
            pay("6", "2026-12-03T10:00:00Z", "2026-12-03", amount="30", tg="5"),               # прошлая неделя, её первый день
        ])
        self.live.save_aggregates("ai", [{"day": "2026-12-16", "registrations": 104}], None)

    def tearDown(self):
        self.con.close()
        self.live.db.close()
        self.dir.cleanup()

    def test_today_by_hours_with_stars_in_rubles_and_yesterday_by_this_time(self):
        rep = live.period_report(self.con, "ai", "today", 1.5, now=self.NOW)
        self.assertEqual((rep["first"], rep["last"], rep["grain"]), ("2026-12-16", "2026-12-16", "hour"))
        self.assertEqual(rep["total"]["rub"], 100 + 90 * 1.5)
        self.assertEqual((rep["total"]["payments"], rep["total"]["payers"], rep["total"]["first"], rep["total"]["refunds"]), (2, 1, 1, 1))
        self.assertEqual(rep["prev"]["rub"], 40)
        self.assertEqual(len(rep["series"]), 24)
        self.assertEqual(rep["series"][11]["rub"], 235)
        self.assertEqual(rep["count"], 3)                       # в списке и возврат — с пометкой
        self.assertEqual(rep["rows"][0]["refunded"], 1)
        self.assertEqual(rep["activity"][0]["registrations"], 104)

    def test_one_day_is_also_compared_with_the_same_weekday(self):
        self.live.save_payments("ai", [
            pay("7", "2026-12-09T08:00:00Z", "2026-12-09", amount="25", tg="6"),               # прошлая среда к этому часу
            pay("8", "2026-12-09T18:00:00Z", "2026-12-09", amount="35", tg="7"),               # прошлая среда, позже
            pay("9", "2026-12-08T18:00:00Z", "2026-12-08", amount="45", tg="7"),               # прошлый вторник
        ])
        today = live.period_report(self.con, "ai", "today", 1.0, now=self.NOW)["week"]
        self.assertEqual((today["day"], today["rub"]), ("2026-12-09", 25))
        yesterday = live.period_report(self.con, "ai", "yesterday", 1.0, now=self.NOW)["week"]
        self.assertEqual((yesterday["day"], yesterday["rub"]), ("2026-12-08", 45))              # вчера — день целиком
        self.assertIsNone(live.period_report(self.con, "ai", "7d", 1.0, now=self.NOW)["week"])
        self.assertIsNone(live.period_report(self.con, "vpn", "today", 1.0, now=self.NOW)["week"])   # истории нет

    def test_week_by_days_and_no_comparison_without_history(self):
        rep = live.period_report(self.con, "ai", "7d", 1.0, now=self.NOW)
        self.assertEqual((rep["first"], rep["grain"], len(rep["series"])), ("2026-12-10", "day", 7))
        self.assertEqual(rep["total"]["rub"], 100 + 90 + 40 + 60)
        self.assertEqual(rep["prev"]["rub"], 30)                # 3–9 декабря: история дотягивается до их начала
        self.assertIsNone(live.period_report(self.con, "ai", "30d", 1.0, now=self.NOW)["prev"])
        weeks = live.period_report(self.con, "ai", "90d", 1.0, now=self.NOW)
        self.assertEqual(weeks["grain"], "week")
        self.assertEqual(weeks["series"][-1]["key"], "2026-12-14")      # понедельник последней недели
        self.assertEqual(sum(b["rub"] for b in weeks["series"]), 320)

    def test_person_card_gathers_one_telegram_id_across_projects(self):
        self.live.save_payments("vpn", [pay("9", "2026-12-14T10:00:00Z", "2026-12-14", amount="100", currency="VPN_UNITS", tg="1",
                                            first_name="Аня")])
        got = live.person(self.con, 1, 2.0)
        self.assertEqual(set(got["totals"]), {"ai", "vpn"})
        self.assertEqual((got["totals"]["ai"]["payments"], got["totals"]["ai"]["rub"]), (2, 100 + 90 * 2))
        self.assertEqual((got["totals"]["vpn"]["rub"], got["totals"]["vpn"]["last"]), (200, "2026-12-14 13:00:00"))
        self.assertEqual([r["id"] for r in got["rows"]], ["2", "1", "9"])
        self.assertEqual(got["rows"][0]["rub"], 180)
        self.assertEqual(got["who"]["name"], "Имя")              # самое свежее имя из оплат
        self.assertEqual(live.person(self.con, 777, 2.0), {"totals": {}, "rows": [], "who": None, "rate": 2.0})
        with self.assertRaises(ValueError):
            live.person(self.con, "abc", 2.0)

    def test_vpn_purchase_in_russian_with_term_and_devices(self):
        say = lambda title, amount=70, currency="VPN_UNITS", product="vpn": live.title_ru(product, title, amount, currency)  # noqa: E731
        self.assertEqual(say("basic / monthly"), "на месяц")
        self.assertEqual(say("basic / monthly", 140), "на месяц, 2 устройства")
        self.assertEqual(say("basic / monthly", 350), "на месяц, 5 устройств")
        self.assertEqual(say("basic / monthly", 105), "на месяц")                  # не кратно цене — устройства не гадаем
        self.assertEqual(say("basic / monthly", 140, "RUB"), "на месяц")
        self.assertEqual(say("basic / yearly", 840), "на год")
        self.assertEqual(say("basic_whitelist / monthly", 140), "на месяц (basic_whitelist)")
        self.assertEqual(say("+1 device", 130), "+1 устройство")
        self.assertEqual(say("+2 devices", 260), "+2 устройства")
        self.assertEqual(say("premium / lifetime"), "premium / lifetime")       # незнакомое — как прислали
        self.assertEqual(say("34 ток.", 67, "RUB", "ai"), "34 ток.")             # GPT и так по-русски
        self.assertIsNone(say(None))
        self.live.save_payments("vpn", [pay("9", "2026-12-14T10:00:00Z", "2026-12-14", amount="140", currency="VPN_UNITS",
                                            tg="1", title="basic / monthly")])
        now = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)
        feed = [r["title"] for r in live.pulse(self.con, 2.0, now)["rows"] if r["product"] == "vpn"]
        self.assertEqual(feed, ["на месяц, 2 устройства"])
        card = [r["title"] for r in live.person(self.con, 1, 2.0)["rows"] if r["product"] == "vpn"]
        self.assertEqual(card, ["на месяц, 2 устройства"])
        page = live.period_report(self.con, "vpn", "7d", 2.0, now=now)["rows"]
        self.assertEqual([r["title"] for r in page], ["на месяц, 2 устройства"])

    def test_paging_and_bad_input(self):
        rep = live.period_report(self.con, "ai", "90d", 1.0, offset=2, limit=2, now=self.NOW)
        self.assertEqual((rep["count"], len(rep["rows"]), rep["rows"][0]["paid_at"]), (6, 2, "2026-12-16 08:00:00"))
        with self.assertRaises(ValueError):
            live.period_report(self.con, "steam", "today", 1.0)
        with self.assertRaises(ValueError):
            live.period_report(self.con, "ai", "year", 1.0)


class StarRateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.db = self.store.db

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def buy(self, oid, ts, product, rub, profit, qty, state=1):
        self.db.execute("INSERT INTO orders(kind,id,user_id,ts,seen,product,channel,method,label,rub,profit,qty,title,state,self,bot) "
                        "VALUES(0,?,1,?,?,?,'bot','SBP','',?,?,?,'',?,1,'stars')", (oid, ts, ts, product, rub, profit, qty, state))

    def test_star_costs_what_we_pay_for_it_over_last_month(self):
        now = "2026-12-16 12:00:00"
        self.assertEqual(queries.star_rub(self.db, now), queries.STAR_RATE_DEFAULT)      # продаж звёзд нет
        self.buy(1, "2026-12-10 10:00:00", "stars", 1570, 260, 1000)     # закупка 1 310 ₽ за 1 000 звёзд
        self.buy(2, "2026-12-12 10:00:00", "stars", 157, 27, 100)        # 130 ₽ за 100
        self.buy(3, "2026-10-01 10:00:00", "stars", 5000, 0, 1000)       # давно — не в счёт
        self.buy(4, "2026-12-12 11:00:00", "premium", 2000, 100, 3)      # не звёзды
        self.buy(5, "2026-12-12 12:00:00", "stars", 999, 0, 100, state=0)   # не оплачено
        self.assertEqual(queries.star_rub(self.db, now), round(1440 / 1100, 3))


if __name__ == "__main__":
    unittest.main()
