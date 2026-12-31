"""Новогоднее письмо VPN-бота 31 декабря — всем его людям: «месяц за 100 ₽ и ещё 30 дней в подарок».

Решение владельца, 31.12.2026: в этот день пишем каждому, даже если на неделе ему уже писали. Поэтому письмо живёт отдельно
от рассылок возврата: своя очередь (vpn_newyear), без недельного отдыха и без контроля; отправка — от разового письма
(oneoff.Oneoff), она пишет пачками параллельно. Тексты — те же одобренные письма групп vpn_month и vpn_month_new.

Кто сейчас платит, получает другое письмо — «позовите близкого человека»: месяц в подарок они и так купили бы. Оно уходит
отдельным решением (friend): текст новый.

Обещанные 30 дней начисляет vpnmonth.py: он смотрит и в эту очередь. Письма «месяц в подарок», которые на этот день уже
выбрала обычная рассылка (winback) и не отправила, переходят сюда; отправитель их с этого момента не трогает (sender).
"""
from . import campaign, oneoff, sender, vpndays, vpngroups as vg, vpnmonth, vpnpeople, vpnwinback
from .gptwinback import admins

KEY = TABLE = vpnwinback.NEWYEAR
DAY = "2026-12-31"
UNTIL = DAY + " 23:00:00"
SETTLE = 120                       # секунд после «начать»: пусть обычная отправка закончит начатую пачку

# Волны по порядку: сначала те, кто ближе к покупке и чаще заходит. FRIEND — кто сейчас платит.
FRIEND, PAID, TRIED, RECENT, OLDER, LONG_AGO = 0, 1, 2, 3, 4, 5
TEXT_OF = {PAID: (vg.MONTH, "month_paid"), TRIED: (vg.MONTH, "month_tried"),
           RECENT: (vg.MONTH_NEW, None), OLDER: (vg.MONTH_NEW, None), LONG_AGO: (vg.MONTH_NEW, None)}
FRIEND_LETTER = {"grp": vg.INVITE, "product": None, "button": "Пригласить друга",
                 "text": "Привет, {имя}!\nС наступающим Новым годом! Спасибо, что вы с нами. Позовите близкого человека: как только он "
                         "подключится, **по 3 дня VPN** в подарок получите вы оба."}


def decide(con, action, now):
    """Решение владельца: start — всем, кто не платит сейчас; friend — и тем, кто платит; pause — пауза."""
    if action not in ("start", "friend", "pause"):
        raise ValueError("непонятное действие")
    if action != "pause" and not DAY <= now < UNTIL:
        raise ValueError("новогоднее письмо отправляем только 31 декабря до 23:00")
    if action == "friend":
        oneoff._set_meta(con, KEY + "_friend", "on")
    if action != "pause" and not oneoff._meta(con, KEY + "_started"):
        oneoff._set_meta(con, KEY + "_started", now[:19])
    oneoff._set_meta(con, KEY + "_state", "paused" if action == "pause" else "on")
    campaign.note(con, now, "sending", "Новогоднее письмо VPN-бота: %s" % {
        "start": "уходит всем", "friend": "и тем, кто сейчас платит", "pause": "пауза"}[action])


def wave_of(who, t):
    """Какое письмо человеку: по тому, платит ли он сейчас, платил ли, подключался ли и когда пришёл."""
    if who.paid_until is not None and who.paid_until > t:
        return FRIEND
    if who.payments:
        return PAID
    if who.online is not None:
        return TRIED
    came = (t - who.registered).days if who.registered is not None else float("inf")
    return RECENT + sum(came > days for days in vg.NEW_DAYS)


def unreachable(con):
    """{человек: когда Telegram в последний раз отказал письму VPN-бота} — закрыл бота."""
    return dict(con.execute("SELECT user_id, MAX(sent) FROM winback WHERE ok=0 AND reason LIKE 'vpn\\_%' ESCAPE '\\' GROUP BY user_id"))


def audience(con, t):
    """[(человек, волна)] — все, кому письмо может дойти и у кого его сегодня ещё не было. Закрыл бота и с тех пор не заходил —
    не дойдёт; админам не пишем; кому сегодня месяц уже предложила обычная рассылка — второй раз то же не шлём. Кому дни уже
    дарили, месяц не обещаем: он вышел бы за потолок (vpndays.MAX_DAYS) и не начислился бы."""
    lost, skip, gifted = unreachable(con), admins(con), vpndays.gifted(con)
    had = {uid for uid, in con.execute("SELECT user_id FROM winback WHERE day=? AND sent IS NOT NULL AND reason IN (?,?)", (DAY, *vg.MONTHS))}
    out = []
    for uid, who in vpnpeople.load(con).items():
        refused = max(filter(None, (who.blocked, vpnwinback._dt(lost[uid]) if lost.get(uid) else None)), default=None)
        if uid in had or uid in skip or refused is not None and (who.seen is None or who.seen <= refused):
            continue
        wave = wave_of(who, t)
        if wave == FRIEND or uid not in gifted:
            out.append((uid, wave))
    return out


class VpnNewYear(oneoff.Oneoff):
    KEY = TABLE = KEY
    SCHEMA, UNTIL = vpnwinback.NEWYEAR_SCHEMA, UNTIL
    BOT_TITLE, BOT_NAME = "VPN-бот", "VPN-бота"

    def __init__(self, db_path, client, now, flights=oneoff.FLIGHTS):
        super().__init__(db_path, client, now, flights)
        self.letters = {}                      # волна → письмо; не убираем: пачки в пути ещё берут его отсюда

    def _open(self, now):
        """Час подходящий, общая рассылка включена, и VPN-бот отвечает: кнопка ведёт в него."""
        return super()._open(now) and oneoff._meta(self.db, "wb_send") == "on" and not vpnwinback.bot_silent(self.db, now)

    def _fill(self):
        """Очередь — один раз, когда разрешили: месяц в подарок из обычной рассылки, который не ушёл, переходит сюда."""
        started = oneoff._meta(self.db, KEY + "_started")
        if not started or oneoff._meta(self.db, KEY + "_filled"):
            return
        now = self.now()
        if sender._ts(now) - sender._ts(started) < SETTLE:
            return
        people = audience(self.db, vpnwinback._dt(now))
        if not people:                         # список людей ещё не прочитан
            return
        self.db.execute("DELETE FROM winback WHERE day=? AND sent IS NULL AND reason IN (?,?)", (DAY, *vg.MONTHS))
        self.db.executemany("INSERT OR IGNORE INTO %s(user_id,wave) VALUES(?,?)" % TABLE, people)
        self.db.execute("INSERT INTO {0}_stat(wave,total) SELECT wave, COUNT(*) FROM {0} WHERE 1 GROUP BY wave "
                        "ON CONFLICT(wave) DO UPDATE SET total=excluded.total".format(TABLE))
        oneoff._set_meta(self.db, KEY + "_filled", now[:19])
        self.db.commit()
        self.version += 1

    def _allowed(self):
        """Письма, которые сейчас можно слать: текст одобрен, а 30 дней есть чем начислить — иначе обещать их нельзя."""
        ready = set() if vpnmonth.stuck(self.db, self.now()) else {(g, p) for g in vg.MONTHS for p in vpndays.ready(self.db, g)}
        texts = {(v["grp"], v["product"]): v for v in campaign.variants(self.db)}
        out = {wave: texts[key] for wave, key in TEXT_OF.items() if key in ready}
        return {**out, FRIEND: FRIEND_LETTER} if oneoff._meta(self.db, KEY + "_friend") == "on" else out

    def _claim(self, now):
        """Следующая пачка [(человек, волна, имя)] — уже с отметкой «отправлено». Успел купить сам — письмо ему не нужно."""
        if not oneoff._meta(self.db, KEY + "_filled"):
            return []
        allowed = self._allowed()
        self.letters = {**self.letters, **allowed}
        if not allowed:
            return []
        rows = self.db.execute(
            "SELECT q.user_id, q.wave, COALESCE((SELECT p.name FROM people p WHERE p.user_id=q.user_id AND p.name<>''), "
            "(SELECT v.name FROM vpn_pays v WHERE v.user_id=q.user_id AND v.name IS NOT NULL ORDER BY v.ts DESC LIMIT 1)) "
            "FROM %s q WHERE q.sent IS NULL AND q.wave IN (%s) AND (q.wave=? OR NOT EXISTS(SELECT 1 FROM vpn_pays b "
            "WHERE b.user_id=q.user_id AND b.ts>=?)) ORDER BY q.wave, q.user_id LIMIT ?"
            % (TABLE, ",".join(str(w) for w in sorted(allowed))), (FRIEND, DAY + " 00:00:00", oneoff.BATCH)).fetchall()
        self._take(rows, now)
        return rows

    def _idle(self, now):
        """held — остались те, кому письмо сейчас слать нельзя: не разрешили, нечем начислить или уже купили сами."""
        return "held" if self.db.execute("SELECT 1 FROM %s WHERE sent IS NULL LIMIT 1" % TABLE).fetchone() else "done"

    def _letter(self, row):
        name = campaign.clean_name(row[2])
        return sender.message(self.letters[row[1]], {"имя": name} if name else {}, row[0])

    def _send(self, row):
        """Имени нет среди покупателей — спрашиваем Telegram (вход VPN его не отдаёт). Чата нет — письмо и не пробуем."""
        if not campaign.clean_name(row[2]):
            try:
                row = (*row[:2], (self.client.call("getChat", {"chat_id": row[0]}) or {}).get("first_name"))
            except sender.TelegramError as exc:
                if sender.blocked(exc) or exc.code in (0, 401, 429):          # письмо ещё не уходило
                    return exc
        return super()._send(row)

    def test(self, chat_id, wave=FRIEND):
        """Образец письма волны одному человеку (себе); очередь не трогаем."""
        self.letters = {**{w: dict(v) for w, v in self._allowed().items()}, FRIEND: FRIEND_LETTER}
        self._sample = lambda chat, name: self._letter((chat, wave, name))
        return super().test(chat_id)


def report(con, now):
    """Сколько людей в каждой волне, сколько ушло и дошло и кто после письма заплатил за VPN."""
    waves = {w: dict(total=t, sent=s, ok=o, gone=g) for w, t, s, o, g in
             con.execute("SELECT wave, total, sent, ok, gone FROM %s_stat" % TABLE)}
    for wave, people, rub in con.execute(
            "SELECT q.wave, COUNT(DISTINCT v.user_id), COALESCE(SUM(v.rub),0) FROM %s q JOIN vpn_pays v ON v.user_id=q.user_id "
            "WHERE q.ok=1 AND v.ts>q.sent AND v.ts<=? GROUP BY q.wave" % TABLE, (now[:19],)):
        waves.setdefault(wave, {}).update(paid=people, rub=round(rub))
    return waves
