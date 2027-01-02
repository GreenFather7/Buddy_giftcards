"""Отправка сообщений возврата от имени ботов звёзд, Steam, Gram, GPT и VPN (Telegram Bot API: только sendRichMessage
и getChat). Каждое сообщение уходит от того бота, чья группа (campaign.bot_of): где человек покупал.

Бот пишет, только если на сервере задан его токен (STARS_BOT_TOKEN, STEAM_BOT_TOKEN, GRAM_BOT_TOKEN, GPT_BOT_TOKEN,
VPN_BOT_TOKEN — `install.sh bot-token [stars|steam|gram|gpt|vpn]`) и рассылка включена во вкладке «Возвраты» (meta wb_send='on').
Токен — только в адресе запроса к api.telegram.org; в журнал, ответы страницы и ошибки он не попадает,
перенаправления не выполняем. Дневной лимит и паузы после отказов — у каждого бота свои.

Пишем сегодняшним выбранным вне контроля, с SEND_FROM до SEND_UNTIL по часам бота, пачками по BATCH
с паузой PAUSE (лимиты Telegram), и не больше дневного лимита (wb_cap) — даже если включили после выбора.
Отметка «отправлено» сохраняется сразу после каждого сообщения: перезапуск посреди пачки не даст повтора.
Сообщение — Rich Message Telegram: заголовок-приветствие по имени из профиля, ниже текст с жирным
и анимированными эмодзи бота (у Premium — значок срока человека: 3, 6 или 12 месяцев), а внутри сообщения —
кнопка из меню бота (Premium, «Купить звёзды», главное меню): нажатие обрабатывает сам бот и сразу открывает
раздел (заменяет наше сообщение своим меню или присылает его следом).
Сначала пишем тем, чьё имя уже известно; остальным — после NAME_WAIT (имена подтягиваются после выбора).
Заблокировал бота (403) или Telegram прямо пишет, что чата нет, — отметка ok=0: больше не пишем.
Другой отказ (400) — значит, что-то не так с самим сообщением: человека не трогаем, рассылку ставим на паузу.
429 — ждём, сколько скажет Telegram. Токен не принят (401) — останавливаемся на час.
Письмо о подаренных днях VPN — только после того, как дни начислены (_gift, vpndays.py). Второй месяц тем, кто оплатил после
письма о нём, начисляем и подтверждаем сами — в любой час, даже когда рассылка выключена (_months, vpnmonth.py).
"""
import calendar
import http.client
import json
import logging
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request

from . import campaign, friendtest, gptgroups, gptjourney, premiumgift, reffriend, vpndays, vpngroups, vpnhelp, vpnmonth, vpnwinback
from .client import ApiError, AuthError
from .gptpeople import shift_of
from .winback import CART_CAP, NEWBIE_CAP, REF_CAP, REST_DAYS, stream_limits, sending

log = logging.getLogger("sender")

API = "https://api.telegram.org"
SEND_FROM, SEND_UNTIL = 10, 23     # часы бота (Москва): выбор в 10:00, каждому — в его час (campaign.send_hour), ночью не пишем
TIMEOUT = -1                       # код «Telegram не ответил вовремя»: сообщение могло дойти — повторно не шлём
BATCH = 20
PAUSE = 1.5                        # секунд между пачками: ~13 сообщений в секунду — ниже лимита Telegram
IDLE = 20
RETRY_AUTH = 3600
MAX_TRIES = 3
WAIT_MAX = 120                     # дольше по просьбе Telegram (429) за раз не ждём
OVER = "второй месяц VPN обещан, но вышел бы за потолок подарков — не начислен"
DOWN_AFTER = 2                     # столько сбоев начисления подряд — дело не в человеке
RETRY_BAD = 600                    # Telegram отклонил само сообщение — пауза, чтобы не слать вслепую
SEND = "sendRichMessage"
PROBE = "sendChatAction"           # «печатает…»: дойдёт ли письмо, видно до того, как мы начислим подарок
FILE_PATH = re.compile(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*(\.[A-Za-z0-9]+)?")
FILE_MAX = 1024 * 1024
# Проба: имя — настоящее, из профиля получателя; Premium — на 12 месяцев; подарок — медведь (№1 каталога бота).
TEST_EXAMPLE = dict({"друзья": "двух друзей", "раз": "5 раз", "где": "где взять звёзды", "брал": "stars", "звёзды": "500\u00a0звёзд", "дата": "20 декабря", "месяцев": 12, "подарок": 1,   # подарок — медведь
                     "gram": "25 Gram", "сервис": "Steam", "что": "500\u00a0звёзд", "баланс": "12,50 USDT"},
                    **gptgroups.EXAMPLE)   # GPT: тариф, что брал, что осталось


def example_for(variant):
    """Пример для пробы варианта: у «Бросил оплату» — то, что выбирал (Premium — у текстов про Premium), и раздел;
    значок сервиса: у «других карт» — Google Play, у игр бота звёзд — Steam (как в {сервис} примера)."""
    example = dict(TEST_EXAMPLE, карта="gplay" if variant["product"] == "other" else "steam")
    if variant["grp"] == campaign.CART:
        premium = variant["product"] == "premium"
        example.update(что="Premium на 3 месяца" if premium else TEST_EXAMPLE["что"], карта="premium" if premium else "stars",
                       месяцев=3 if premium else TEST_EXAMPLE["месяцев"])
    if variant["grp"] in reffriend.GROUPS and variant["grp"] != reffriend.GROUP:      # пример — про товар этого бота
        item = reffriend.GROUPS[variant["grp"]]
        example.update({"где": reffriend.WHAT[item][0], "брал": item})
    if variant["grp"] == vpngroups.PAST:
        example["дата"] = "в сентябре"
    if variant["grp"] == vpngroups.SOON:
        example["дата"] = "3 января" if variant["product"] == "soon_holiday" else "15 февраля"
    return example


GONE = ("chat not found", "user is deactivated", "peer_id_invalid", "user not found", "bot was blocked")


def blocked(exc):
    """Писать этому человеку больше нельзя (а не «что-то не так с сообщением»): текст отметки или None."""
    if exc.code == 403:
        return "заблокировал бота"
    if exc.code == 400 and any(word in exc.text.lower() for word in GONE):
        return "нет такого чата"
    return None


def _ts(now):
    """Время бота строкой → секунды (считаем как UTC: обратно — через gmtime, сдвиг не важен)."""
    return calendar.timegm(time.strptime(now[:19], "%Y-%m-%d %H:%M:%S"))


class TelegramError(Exception):
    def __init__(self, code, text, retry_after=None):
        super().__init__(text)
        self.code, self.text, self.retry_after = code, text, retry_after


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class BotClient:
    """Минимальный клиент Bot API. Текст ошибок — из ответа Telegram, без адреса запроса (в нём токен)."""

    def __init__(self, token, timeout=20):
        self._token = token
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def call(self, method, payload=None):
        req = urllib.request.Request(API + "/bot" + self._token + "/" + method, method="POST",
                                     data=json.dumps(payload or {}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8") or "{}")
            except (ValueError, OSError):
                body = {}
            raise TelegramError(exc.code, str(body.get("description") or "ошибка Telegram")[:200],
                                (body.get("parameters") or {}).get("retry_after")) from None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in str(reason):
                raise TelegramError(TIMEOUT, "Telegram не ответил вовремя") from None
            if not isinstance(exc, urllib.error.URLError):     # запрос ушёл, а ответ оборвался: могло дойти — не повторяем
                raise TelegramError(TIMEOUT, "ответ Telegram оборвался") from None
            raise TelegramError(0, "нет связи с Telegram") from None
        if not body.get("ok"):
            raise TelegramError(int(body.get("error_code") or 0), str(body.get("description") or "")[:200])
        return body.get("result")

    def file(self, file_id):
        """Содержимое файла, который лежит в Telegram (getFile). Токен — в адресе, поэтому в ошибку адрес не попадает."""
        path = (self.call("getFile", {"file_id": file_id}) or {}).get("file_path")
        if not isinstance(path, str) or not FILE_PATH.fullmatch(path):
            raise TelegramError(400, "непонятный адрес файла")
        try:
            with self._opener.open(API + "/file/bot" + self._token + "/" + path, timeout=self.timeout) as resp:
                return resp.read(FILE_MAX)
        except urllib.error.HTTPError as exc:
            raise TelegramError(exc.code, "Telegram не отдал файл") from None
        except (urllib.error.URLError, OSError, http.client.HTTPException):
            raise TelegramError(0, "нет связи с Telegram") from None


APART = 86400                      # секунд между письмом GPT или VPN и разовым письмом бота звёзд (oneoff): это разные проекты,
                                   # два письма от наших ботов в один день человеку не нужны
# …и письмом о розыгрыше (raffle) — сегодняшним или вчерашним: оно уходит в 19:00, рассылки следующего дня — с 10:00.
# …и новогодним письмом GPT-бота (newyear).
ONEOFF_SQL = ("(EXISTS(SELECT 1 FROM oneoff q WHERE q.user_id=w.user_id AND COALESCE(q.ok,1)=1 AND q.sent>?) OR "
              "EXISTS(SELECT 1 FROM newyear n WHERE n.user_id=w.user_id AND COALESCE(n.ok,1)=1 AND n.sent>?) OR "
              "EXISTS(SELECT 1 FROM raffle_letters r WHERE r.user_id=w.user_id AND r.control=0 AND r.sent IS NOT NULL "
              "AND COALESCE(r.ok,1)=1 AND r.day>=date(w.day,'-1 day')))")
NAME_WAIT = 600                    # секунд после выбора ждём имя из профиля, потом пишем без обращения


def message(variant, params, uid=None):
    """Сообщение для sendRichMessage: текст с подстановками и кнопкой раздела внутри.
    None — этому человеку не хватает данных для текста. uid — кому пишем (для личной ссылки в кнопке)."""
    text = campaign.fill(variant["text"], params)
    if text is None:
        return None
    params = params or {}
    share = None
    if uid and variant["grp"] in reffriend.GROUPS:
        share = reffriend.share_url(uid, variant["grp"], params.get("брал"))
    elif uid and vpngroups.shares(variant["grp"], variant.get("product")):
        share = vpngroups.share_url(uid, variant.get("product"))
    return {"rich_message": campaign.rich_message(text, variant["grp"], variant["button"], params.get("месяцев"),
                                                  variant.get("product"), params.get("подарок"), params.get("карта"), share)}


def emoji_note(wanted, sent):
    """Пояснение к пробе: оставил ли Telegram анимированные эмодзи (ответ sendRichMessage — само сообщение)."""
    if not wanted:
        return None
    if not isinstance(sent, dict) or "rich_message" not in sent:
        return "Отправил пример вам в Telegram"
    kept = len(campaign.emoji_ids(sent["rich_message"]))
    log.info("проба рассылки: анимированных эмодзи ушло %d, Telegram оставил %d", wanted, kept)
    if kept >= wanted:
        return "Отправил пример: анимированных эмодзи %d, Telegram их оставил" % wanted
    return ("Отправил пример, но Telegram заменил анимированные эмодзи обычными (оставил %d из %d) — так бывает, "
            "если у владельца бота нет Telegram Premium" % (kept, wanted))


def apart_since(now):
    """Раньше этого времени письмо другого проекта уже не мешает (APART)."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(_ts(now) - APART))


class Sender:
    def __init__(self, db_path, clients, now, days=None):
        """clients — {бот: BotClient} тех ботов, чей токен задан; один клиент — бот звёзд. days — DaysClient: чем начислять
        дни VPN в подарок; нет — письма о подарках не уходят."""
        from . import newyear, oneoff, raffle  # здесь, а не наверху: они сами берут отсюда отправку
        self.db = sqlite3.connect(db_path, timeout=60, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(oneoff.SCHEMA + newyear.SCHEMA + raffle.SCHEMA + vpndays.SCHEMA)
        self.days, self._days_after = days, 0.0          # сбой начисления — до какого времени подарки ждут
        self._months_after, self._months_error, self._over = 0.0, None, set()     # то же для второго месяца; кому он вышел бы за потолок
        self._months_down = False                                                 # не начисляется никому: новым второй месяц не обещаем
        self._tell_after, self._tell_error = 0.0, None                            # то же для ответа «второй месяц включён»
        vpndays.set_open(self.db, days is not None)
        self.db.commit()
        self.clients = dict(clients) if isinstance(clients, dict) else {"stars": clients}
        self.now = now                         # часы бота: store.now
        self.stop_event = threading.Event()
        self.version = 0
        self.status = {"state": "wait", "error": None, "bot": None}
        self.bot_status = {}                   # бот → его состояние (как status): вкладка показывает по каждому
        self._lock = threading.Lock()
        self._paused_until = {}                # бот → до какого времени не пишет (токен не принят, отказ сообщения)

    @property
    def bots(self):
        """Боты, которым есть чем писать (задан токен), — в порядке campaign.BOTS."""
        return tuple(b for b in campaign.BOTS if b in self.clients)

    def start(self):
        threading.Thread(target=self._run, name="sender", daemon=True).start()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                sent = self.tick()
            except Exception:  # фоновый поток не должен умирать
                log.exception("сбой рассылки")
                self._undo()
                sent = 0
            self.stop_event.wait(PAUSE if sent else IDLE)

    def _undo(self):
        """Отменяет недописанное после сбоя: открытая запись остановила бы и рассылку, и очистку журнала базы."""
        with self._lock:
            self.db.rollback()

    def _set(self, bot, **status):
        """Состояние бота и общее (общее — у бота звёзд, а пока он молчит — у того, кто пишет или сбоит)."""
        self.bot_status[bot] = dict(self.bot_status.get(bot) or {"state": "wait", "error": None}, **status)
        if bot == "stars" or status.get("state") in ("sending", "error") or "stars" not in self.clients:
            self.status = dict(self.status, **status)

    def _auth_failed(self, bot):
        self._paused_until[bot] = time.time() + RETRY_AUTH
        self._set(bot, state="error", error="токен %s не принят — пауза на час" % campaign.BOT_TITLES[bot])
        log.error("рассылка: токен бота %s не принят, пауза на час", bot)

    def tick(self, now=None):
        """Одна пачка от каждого бота. Возвращает, сколько сообщений отправлено."""
        now = now or self.now()
        with self._lock:
            on = self.db.execute("SELECT value FROM meta WHERE key='wb_send'").fetchone() == ("on",)
            hours = SEND_FROM <= int(now[11:13]) < SEND_UNTIL
            sent = 0
            if on and hours:
                self._settle_control(now)
            for bot, client in self.clients.items():
                if time.time() < self._paused_until.get(bot, 0):
                    continue
                if not on:
                    self._set(bot, state="off", error=None)
                elif not hours:
                    self._set(bot, state="hours", error=None)
                else:
                    sent += self._tick_bot(bot, client, now)
            sent += self._months(now, hours)
            if sent:
                self.version += 1
            return sent

    def _tick_bot(self, bot, client, now):
        day = now[:10]
        if bot == vpngroups.BOT and vpnwinback.bot_silent(self.db, now):
            self._set(bot, state="idle", error=None)          # бот не отвечает: письма уйдут, когда он оживёт
            return 0
        _, cap = sending(self.db)
        gifts = self.days is not None and time.time() >= self._days_after       # нечем начислить — подарки ждут, остальные идут
        held = (() if gifts else tuple(vpndays.GIFTS)) + (vpngroups.MONTHS if self.days is None or self._months_down else ())
        if bot == vpngroups.BOT and vpnwinback.newyear_today(self.db, day):      # месяц сегодня предлагает письмо всем (vpnnewyear)
            held += vpngroups.MONTHS + (vpngroups.WEEK, vpngroups.LOST, vpngroups.PAST, vpngroups.TRIAL, vpngroups.FREE)
        mine = [g for g in campaign.ARMS if campaign.bot_of(g) == bot and g not in held]
        # Лимиты дня — отдельно покупателям (лимит вкладки), новичкам и большим группам VPN (winback.stream_limits); держатся, даже если
        # рассылку включили после выбора или лимит снизили.
        rows, capped, limits = [], False, stream_limits(cap, vpnwinback.saved_limits(self.db, day))
        big = tuple(vpngroups.QUOTA)
        special = campaign.FIRST_GROUPS + (campaign.CART, premiumgift.GROUP, vpngroups.HELP) + campaign.REF_GROUPS + big
        for groups, limit in (([g for g in mine if g not in special], cap),
                              ([g for g in mine if g in campaign.FIRST_GROUPS], NEWBIE_CAP),
                              ([g for g in mine if g == campaign.CART], CART_CAP),
                              ([g for g in mine if g == premiumgift.GROUP], premiumgift.CAP),
                              ([g for g in mine if g == vpngroups.HELP], vpnhelp.CAP),
                              ([g for g in mine if g in campaign.REF_GROUPS], REF_CAP + friendtest.CAP),
                              *(([g], limits[g]) for g in mine if g in big)):
            left = limit - self._sent_today(day, groups) if groups else 0
            if groups and left <= 0:
                capped = True
            if left > 0 and len(rows) < BATCH:
                rows += self._due(day, now, groups, min(BATCH - len(rows), left))
        if not rows:
            self._set(bot, state="cap" if capped else "idle", error=None)
            return 0
        active = campaign.variants(self.db)
        by_id = {v["id"]: v for v in active}
        learned = campaign.weights(self.db) or {}
        return self._send_rows(bot, client, rows, day, now, by_id, active, learned)

    def _sent_today(self, day, groups):
        marks = ",".join("?" * len(groups))
        return self.db.execute("SELECT COUNT(*) FROM winback WHERE day=? AND control=0 AND sent IS NOT NULL "
                               "AND reason IN (%s)" % marks, [day] + groups).fetchone()[0]

    def _due(self, day, now, groups, limit):
        """Кому пора писать: каждому — в его час (w.hour; старые выборы — в 17). Сначала те, чьё имя уже знаем;
        без имени — когда после выбора прошло NAME_WAIT (имя не пришло); помощь новичку VPN имени не ждёт (спросим сами). У групп GPT — только когда письма GPT-бота
        этому человеку уже прочитаны (иначе непроверенные занимали бы пачку и держали остальных). У групп GPT и VPN —
        не раньше чем через сутки (APART) после разового письма бота звёзд. Выбираем по дням, а неделя — от самого письма (_hold): писали
        ровно неделю назад, но позже этого часа, — письмо ждёт его, а не отменяется."""
        if limit <= 0:
            return []
        marks = ",".join("?" * len(groups))
        waited = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(_ts(now) - NAME_WAIT))
        letters_read = "(w.reason NOT LIKE 'gpt\\_%%' ESCAPE '\\' OR %s)" % gptjourney.CHECKED_SQL.replace("winback.", "w.")
        apart = "NOT (%s AND %s)" % (campaign.PROJECT_LETTER_SQL, ONEOFF_SQL)
        week = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(_ts(now) - REST_DAYS * 86400))
        return self.db.execute(
            ("SELECT w.user_id, w.reason, w.variant, w.params, p.name, w.at FROM winback w "
             "LEFT JOIN people p ON p.user_id=w.user_id WHERE w.day=? AND w.control=0 AND w.variant IS NOT NULL "
             "AND w.sent IS NULL AND COALESCE(w.tries,0)<? AND COALESCE(w.skipped,0)=0 "
             "AND CAST(COALESCE(w.hour, ?) AS INTEGER)<=? AND (p.name IS NOT NULL AND p.name<>'' OR w.at<=? OR w.reason='" + vpngroups.HELP + "') "
             "AND NOT EXISTS(SELECT 1 FROM winback q WHERE q.user_id=w.user_id AND q.sent>? AND q.sent<=?) "
             "AND %s AND %s AND w.reason IN (%s) ORDER BY (p.name IS NULL OR p.name=''), w.user_id LIMIT ?")
            % (letters_read, apart, marks),
            [day, MAX_TRIES, campaign.HOUR_DEFAULT, int(now[11:13]), waited, week, week[:10] + " 23:59:59", apart_since(now), apart_since(now)] + groups + [limit]).fetchall()

    def _settle_control(self, now):
        """Контроль, чей час настал: купил после выбора и до своего часа — не считаем (skipped=1), как и тех, кому
        не стали писать по той же причине (у групп VPN — и если письмо стало неправдой; у групп GPT — и если GPT-бот сам писал ему на этой неделе: тогда контроль
        ждёт, пока письма бота прочитают; и у групп GPT и VPN — если на сутках было разовое письмо бота звёзд); иначе —
        считаем (skipped=0). Так сравнение с контролем остаётся честным.
        Письма про друга покупка не отменяет — и их контроль считаем всегда."""
        refs = ",".join("'%s'" % g for g in campaign.REF_GROUPS)
        gpt, vpn = "reason LIKE 'gpt\\_%' ESCAPE '\\'", "reason LIKE 'vpn\\_%' ESCAPE '\\'"
        self.db.execute(
            "UPDATE winback SET skipped=CASE WHEN (reason NOT IN (" + refs + ") AND EXISTS("
            "SELECT 1 FROM orders o WHERE o.user_id=winback.user_id AND o.state=1 AND o.ts>winback.at AND o.ts<=?)) OR (" + gpt + " AND (EXISTS("
            "SELECT 1 FROM gpt_pays g WHERE g.user_id=winback.user_id AND g.ts>winback.at AND g.ts<=?) OR "
            + gptjourney.BOT_WROTE_SQL + ")) OR (" + vpn + " AND EXISTS(SELECT 1 FROM vpn_pays v WHERE "
            "v.user_id=winback.user_id AND v.ts>winback.at AND v.ts<=?)) OR (" + vpn + " AND " + vpnwinback.CHANGED_SQL
            + ") OR (" + (campaign.PROJECT_LETTER_SQL + " AND " + ONEOFF_SQL).replace("w.", "winback.") + ") THEN 1 ELSE 0 END "
            "WHERE day=? AND control=1 AND skipped IS NULL AND CAST(COALESCE(hour, ?) AS INTEGER)<=? "
            "AND (NOT " + gpt + " OR " + gptjourney.CHECKED_SQL + ")",
            (now[:19], now[:19], now[:19], now[:19], apart_since(now), apart_since(now), now[:10], campaign.HOUR_DEFAULT, int(now[11:13])))
        self.db.commit()

    def _hold(self, uid, at, now, reason=None):
        """Почему этому человеку сейчас писать нельзя (последняя проверка перед отправкой) или None:
        письмо про друга — купил только что («wait»): новая покупка ему не мешает, но минут десять человека не трогаем;
        остальные письма — уже купил после выбора — сам вернулся (у групп GPT и VPN — и в самом проекте); у групп GPT — письма GPT-бота
        этому человеку ещё не прочитали («wait») или бот сам писал ему на этой неделе («bot»); уже писали ему на этой
        неделе от любого бота — защита от повторов."""
        friend = reason in campaign.REF_GROUPS
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(_ts(now) - friendtest.WAIT_MIN * 60)) if friend else at
        if self.db.execute("SELECT 1 FROM orders WHERE user_id=? AND state=1 AND ts>? AND ts<=? LIMIT 1",
                           (uid, since, now[:19])).fetchone():
            return "wait" if friend else "bought"
        table = campaign.PROJECT_PAYS.get(campaign.bot_of(reason))
        if table and self.db.execute("SELECT 1 FROM " + table + " WHERE user_id=? AND ts>? AND ts<=? LIMIT 1",
                                     (uid, at, now[:19])).fetchone():
            return "bought"
        if campaign.bot_of(reason) == vpngroups.BOT and self.db.execute(
                "SELECT 1 FROM winback WHERE user_id=? AND reason=? AND at=? AND " + vpnwinback.CHANGED_SQL + " LIMIT 1",
                (uid, reason, at, now[:19])).fetchone():
            return "changed"
        if campaign.bot_of(reason) == gptgroups.BOT:
            if not gptjourney.checked(self.db, uid, now[:10]):
                return "wait"                     # письма GPT-бота этому человеку ещё не прочитали со входа
            if gptjourney.bot_letter(self.db, uid, now[:10]):
                return "bot"                      # GPT-бот сам писал ему на этой неделе
        week = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(_ts(now) - REST_DAYS * 86400))
        if self.db.execute("SELECT 1 FROM winback WHERE user_id=? AND sent IS NOT NULL AND sent>? LIMIT 1",
                           (uid, week)).fetchone():
            return "repeat"
        return None

    def _send_rows(self, bot, client, rows, day, now, by_id, active, learned):
        sent = 0
        for uid, reason, vid, params_json, name, at in rows:
            hold = self._hold(uid, at, now, reason)
            if hold in ("bought", "changed"):     # купил до своего часа или письмо уже неправда — не пишем и не считаем
                self.db.execute("UPDATE winback SET skipped=1 WHERE day=? AND user_id=?", (day, uid))
                self.db.commit()
                continue
            if hold == "wait":                    # только что купил или письма GPT-бота не прочитали — следующей пачкой
                continue
            if hold == "bot":                     # GPT-бот сам писал ему на этой неделе — не пишем и не считаем
                self.db.execute("UPDATE winback SET skipped=1, error=? WHERE day=? AND user_id=?",
                                ("GPT-бот сам писал ему на этой неделе", day, uid))
                self.db.commit()
                continue
            if hold == "repeat":                  # такого быть не должно — но лучше не написать, чем написать дважды
                self._fail(day, uid, "уже писали на этой неделе — не повторяем", MAX_TRIES)
                log.warning("рассылка: человеку уже писали на этой неделе — пропускаю (%s)", reason)
                continue
            params = json.loads(params_json) if params_json else {}
            name = campaign.clean_name(name) or params.get("имя") or self._vpn_name(bot, client, uid)
            if name:
                params = dict(params, имя=name)
            variant = by_id.get(vid)
            if variant is None:       # вариант выключили после выбора — берём действующий по тем же долям
                vid = campaign.variant_for(uid, day, reason, params, active, learned.get("variants"))
                variant = by_id.get(vid)
                if variant is not None:
                    self.db.execute("UPDATE winback SET variant=? WHERE day=? AND user_id=?", (vid, day, uid))
            self.db.commit()
            msg = message(variant, params, uid) if variant else None
            if msg is None:
                self._fail(day, uid, "нет подходящего текста", MAX_TRIES)
                continue
            try:
                if reason in vpndays.GIFTS:
                    gift = self._gift(bot, client, day, uid, reason, now)
                    if gift is None:
                        break
                    if not gift:
                        continue
                client.call(SEND, dict(msg, chat_id=uid))
            except TelegramError as exc:
                if exc.code == 401:
                    self._auth_failed(bot)
                    break
                if exc.code == 429:
                    self.stop_event.wait(min(WAIT_MAX, int(exc.retry_after or 5)))
                    break
                gone = blocked(exc)
                if gone:
                    self._mark(day, uid, now, 0, gone)
                    sent += 1
                    continue
                if exc.code == TIMEOUT:            # могло дойти: считаем отправленным, чтобы не прислать второй раз
                    self._mark(day, uid, now, None, exc.text)
                    sent += 1
                    self._set(bot, state="error", error=exc.text)
                    break
                if exc.code == 0:
                    self._fail(day, uid, exc.text, 1)
                    self._set(bot, state="error", error=exc.text)
                    break             # нет связи (до Telegram не дошли) — попробуем следующей пачкой
                # Отказ из-за самого сообщения: человеку не пишем снова этим днём, этому боту — пауза. А подарки — стоп до
                # перезапуска: дни начисляются раньше письма, и без него уходили бы впустую.
                if reason in vpndays.GIFTS:
                    self._days_after = float("inf")
                self._fail(day, uid, exc.text, MAX_TRIES)
                self._paused_until[bot] = time.time() + RETRY_BAD
                self._set(bot, state="error", error="Telegram отклонил сообщение %s: %s"
                          % (campaign.BOT_TITLES[bot], exc.text))
                log.warning("рассылка %s: Telegram отклонил сообщение (%s), пауза %d мин", bot, exc.code, RETRY_BAD // 60)
                break
            self._mark(day, uid, now, 1, None)
            sent += 1
        if sent:
            self._set(bot, state="sending", error=None)
        return sent

    def _gift(self, bot, client, day, uid, reason, now):
        """Сначала дни, потом письмо о них. True — дни есть, можно писать; False — этому человеку не пишем; None — начислить
        сейчас не вышло: подарки ждут, остальные письма идут. Заблокировал бота — узнаём до подарка (ошибка Telegram)."""
        try:
            client.call(PROBE, {"chat_id": uid, "action": "typing"})
        except TelegramError as exc:
            if exc.code == TIMEOUT:                # письма ещё не было — повторим, а не посчитаем отправленным
                raise TelegramError(0, exc.text) from None
            raise
        try:
            ok = vpndays.give(self.db, self.days, uid, reason, now, shift_of(self.db))
        except AuthError:
            self._key_refused(bot)
            return None
        except ApiError as exc:
            self._days_after = time.time() + RETRY_BAD
            if 400 <= exc.status < 500 and exc.status != 429:           # отказ именно ему: завтра — другим, его не мучаем
                self._fail(day, uid, "дни не начислились (%s)" % exc.status, MAX_TRIES)
            self._set(bot, state="error", error="дни VPN не начисляются (%s): подарки ждут" % exc.status)
            log.warning("рассылка: дни VPN не начислились (%s), подарки ждут %d мин", exc.status, RETRY_BAD // 60)
            return None
        if not ok:
            self._fail(day, uid, "дни в подарок ему уже не положены", MAX_TRIES)
        return ok

    def _key_refused(self, bot):
        """Повторять неверный ключ нельзя: ждём нового (перезапуск службы)."""
        self.days = None
        vpndays.set_open(self.db, False)
        self.db.commit()
        self._set(bot, state="error", error="ключ начисления дней не принят: подарки остановлены")
        log.error("рассылка: ключ начисления дней VPN не принят, подарки остановлены")

    def _months(self, now, awake):
        """Второй месяц тем, кто оплатил после письма о нём, и ответ «он включён». Возвращает, сколько ответов ушло."""
        bot = vpngroups.BOT
        client = self.clients.get(bot)
        if client is None:
            return 0
        if self.days is None:
            self._months_error = "второй месяц VPN: нечем начислить, а люди оплатили" if vpnmonth.due(self.db, now) else None
        elif time.time() >= self._months_after:
            self._months_error = self._give_months(bot, now)
        sent = 0
        if time.time() >= max(self._paused_until.get(bot, 0), self._tell_after):
            sent = self._tell_months(bot, client, now, awake)
        trouble = self._months_error or self._tell_error
        if trouble:                                # видно на странице, пока не исправится, а не до следующей пачки писем
            self._set(bot, state="error", error=trouble)
        return sent

    def _give_months(self, bot, now):
        """Начислить всем, кто ждёт. Возвращает, что не вышло, или None. Сбой на одном остальных не держит; подряд на
        DOWN_AFTER — не работает само начисление: ждём и новым ничего не обещаем."""
        trouble, failed, self._months_down = None, 0, False
        for uid in vpnmonth.due(self.db, now):
            if uid in self._over:
                trouble = trouble or OVER
                continue
            try:
                end = vpndays.credit(self.db, self.days, uid, vpnmonth.LABEL, vpnmonth.DAYS, now, shift_of(self.db))
            except AuthError:
                self._key_refused(bot)
                return "ключ начисления дней не принят: второй месяц не начисляется"
            except ApiError as exc:
                trouble = "второй месяц VPN не начисляется (%s): человек оплатил и ждёт" % exc.status
                log.error("рассылка: второй месяц VPN не начислился (%s)", exc.status)
                self._months_after = time.time() + RETRY_BAD
                if exc.status == 429:              # на сегодня всё: остальным — завтра
                    return trouble
                failed += 0 if 400 <= exc.status < 500 else 1               # 4xx — отказ именно этому человеку
                self._months_down = failed >= DOWN_AFTER
                if self._months_down:
                    return trouble
                continue
            failed = 0
            if end is None:
                self._over.add(uid)
                trouble = trouble or OVER
                log.error("рассылка: " + OVER)
        return trouble

    def _tell_months(self, bot, client, now, awake):
        """Ответ «второй месяц включён». Не принят Telegram — человек остаётся в очереди: повторим, и это видно на странице."""
        sent, refused = 0, 0
        self._tell_error = None
        for uid, until, name in vpnmonth.untold(self.db, now, awake):
            params = vpnmonth.params(until, name or self._vpn_name(bot, client, uid))
            try:
                msg = message(vpnmonth.letter(now), params, uid)
                msg = vpnmonth.with_subscription(msg) if vpnmonth.autopay(self.db, uid) else msg
                client.call(SEND, dict(msg, chat_id=uid))
            except TelegramError as exc:
                if exc.code == 401:
                    self._auth_failed(bot)
                    break
                if exc.code == 429:
                    self.stop_event.wait(min(WAIT_MAX, int(exc.retry_after or 5)))
                    break
                if exc.code == 0:                  # до Telegram не дошли — в следующий раз
                    break
                if not blocked(exc) and exc.code != TIMEOUT:
                    refused += 1
                    self._tell_after = time.time() + RETRY_BAD
                    self._tell_error = "второй месяц VPN начислен, но ответ людям Telegram не принял (%s)" % exc.code
                    log.error("рассылка: %s", self._tell_error)
                    if refused >= MAX_TRIES:       # дело в самом сообщении, а не в человеке
                        break
                    continue
            vpnmonth.told(self.db, uid, now)       # месяц уже есть; второй раз о нём не пишем
            sent += 1
        return sent

    def _vpn_name(self, bot, client, uid):
        """Имя человека VPN-бота, которого нет среди покупателей: вход его не отдаёт, спрашиваем Telegram (getChat).
        Не вышло — пишем без имени: что не так с ботом, покажет сама отправка."""
        if bot != vpngroups.BOT:
            return None
        try:
            return self._name(client, uid)
        except TelegramError:
            return None

    def _mark(self, day, uid, now, ok, error):
        """Отметка «отправлено» — сразу на диск: перезапуск посреди пачки не пошлёт этому человеку второй раз."""
        self.db.execute("UPDATE winback SET sent=?, ok=?, error=?, skipped=0 WHERE day=? AND user_id=?",
                        (now, ok, error, day, uid))
        self.db.commit()

    def _fail(self, day, uid, text, tries):
        self.db.execute("UPDATE winback SET tries=COALESCE(tries,0)+?, error=? WHERE day=? AND user_id=?",
                        (tries, text[:200], day, uid))
        self.db.commit()

    def test(self, chat_id, variant_id):
        """Пример варианта одному человеку (себе) прямо сейчас. Возвращает (текст ошибки или None, пояснение
        или None): сколько анимированных эмодзи ушло и сколько из них Telegram оставил в сообщении."""
        with self._lock:
            return self._test(chat_id, variant_id)

    def _test(self, chat_id, variant_id):
        row = self.db.execute("SELECT id, grp, text, button, product FROM wb_variants WHERE id=?",
                              (int(variant_id),)).fetchone()
        if not row:
            return "нет такого варианта", None
        variant = dict(zip(("id", "grp", "text", "button", "product"), row))
        bot = campaign.bot_of(variant["grp"])
        client = self.clients.get(bot)
        if client is None:                    # пробу шлёт тот же бот, что и рассылку этой группы
            return "нет токена: %s пока не может писать (install.sh bot-token %s)" % (campaign.BOT_TITLES[bot], bot), None
        example = example_for(variant)
        missing = sorted(p for p in campaign.placeholders(variant["text"]) if p != "имя" and not example.get(p))
        if missing:                           # иначе текст не собрать — и проба падала без объяснения
            return "в пробе нечем заполнить %s" % ", ".join("{%s}" % p for p in missing), None
        try:
            name = self._name(client, int(chat_id))
            msg = message(variant, dict(example, имя=name) if name else example, int(chat_id))
            sent = client.call(SEND, dict(msg, chat_id=int(chat_id)))
        except TelegramError as exc:
            if exc.code == 401:
                self._auth_failed(bot)
                return "токен %s не принят" % campaign.BOT_TITLES[bot], None
            if blocked(exc):
                return "%s не может вам написать: сначала откройте его и нажмите «Старт»" % campaign.BOT_TITLES[bot], None
            return exc.text, None
        return None, emoji_note(len(campaign.emoji_ids(msg)), sent)

    def _name(self, client, chat_id):
        """Имя для пробы — из профиля Telegram получателя (getChat); не вышло — из базы покупателей, как в рассылке."""
        try:
            name = campaign.clean_name((client.call("getChat", {"chat_id": chat_id}) or {}).get("first_name"))
        except TelegramError as exc:
            if exc.code == 401:
                raise
            name = None
        if name:
            return name
        row = self.db.execute("SELECT name FROM people WHERE user_id=?", (chat_id,)).fetchone()
        return campaign.clean_name(row[0]) if row else None
