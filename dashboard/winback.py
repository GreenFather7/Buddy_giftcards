"""Возвраты: каждый день выбираем покупателей ботов звёзд, Steam и Gram, которым пора напомнить о себе,
и считаем, помогло ли.

Группы бота звёзд (человек попадает в одну, по старшинству):
  premium      — свой Telegram Premium кончается в ближайшие 3 дня;
  premium_gift — свой Premium ещё долго: через 7, 14 или 30 дней после покупки предлагаем подарить Premium другу
                 (не позже чем за 10 дней до конца — потом очередь напоминания «Продлим?»);
  rhythm  — покупал 2+ раза и молчит дольше обычного (в 1,25, 1,5 или 2 раза; не меньше недели), меньше 60 дней;
  second  — купил один раз, прошло 10, 14 или 21 день (до 59);
  lapsing — молчит 60–89 дней (пишем с 60-го или с 75-го дня);
  dormant — не покупал 90 дней и больше (до 3 лет): пробуем вернуть раз в 30 или 60 дней.
Ботов Steam и Gram — по покупкам в них: steam_rhythm / gram_rhythm и steam_second / gram_second — как rhythm
и second; steam_away / gram_away — не покупал 60 дней и больше (до 3 лет), пробуем раз в 30 или 60 дней.
Пишет тот бот, где человек покупал. Если человек подходит сразу в нескольких ботах, берём одну, самую «тёплую»
группу (TIER): одному человеку — одно сообщение в неделю на все боты. Покупки смотрим по всем ботам сразу
(_elsewhere): купил где угодно за последние 3 дня — не пишем; «давно не покупали» — только если давно не покупал
нигде; Gram и игры, взятые раньше в боте звёзд, — если человек уже покупает в Gram- или Steam-боте, пишет тот бот.
Steam и карты бот звёзд продаёт и сам (товар games, {сервис}); раздел Gram в нём выключен — кнопка ведёт в Gram-бот.
У GPT-бота группы свои (gpt_…): по профилю каждого со входа GPT — заходы, отказы бота, остаток бесплатного, токены,
тариф — и оплатам GPT (gptwinback.py, тексты — gptgroups.py); правила «раз в неделю на все боты» и «только что купил» — общие.
У VPN-бота тоже свои (vpn_…): по оплатам VPN и журналу действий (vpnwinback.py, тексты — vpngroups.py).
Пока рассылка включена и людей больше лимита, первыми идут «тёплые» группы, «давно ушли» — на остаток.
Лимит в день — у каждого бота свой.

Когда писать: выбор — в 10:00, а пишет бот каждому в его час — когда этот человек обычно платит (по всем его
покупкам во всех ботах; campaign.send_hour), часть людей для сравнения — в 17:00. Купил после выбора и до своего
часа — не пишем. Перед каждой отправкой — последняя проверка: писали ли ему на этой неделе (sender._hold).
Тот же текст человеку второй раз не уходит, пока есть другой подходящий.
Срок у каждого человека свой и подбирается по итогам (campaign.py).
После 90 дней — своя группа и редкие попытки: сами почти не возвращаются, а частые сообщения ведут к блокировке.
Покупки в течение суток — одна покупка (человек оплатил два экрана подряд).

Не выбираем: админов, гостей сайта (им не написать в Telegram), тех, у кого свой Premium ещё надолго,
кого выбирали последние 7 дней, кого уже выбирали в эту же группу после последней покупки
и кому сообщение не дошло (заблокировал бота).

Сроки и тексты подбирает campaign.py: у каждой группы несколько сроков и вариантов текста, доли — по итогам.
Когда рассылка включена, людей в день — не больше лимита (остальные подождут до завтра, порядок случайный).

Контроль: 15% выбранных (по хешу дня и ID — при пересчёте ответ тот же) сообщение не получают.
Итог через 7 дней: доля купивших среди тех, кому писали, против контроля; разница — «сработала».
Покупка в любом из ботов — возврат: человек вернулся к нам (контроль считается так же).
Дни, когда бот никому не писал, — просто замер: сколько выбранных возвращаются сами.
"""
import hashlib
import json
import statistics
import zlib
from collections import defaultdict
from datetime import datetime, timedelta

from . import campaign, friendtest, gptgroups, gptwinback, premiumgift, reffriend, vpngroups, vpnhelp, vpnwinback
from .gptjourney import SCHEMA as JOURNEY_SCHEMA
from .gptpeople import SCHEMA as GPT_SCHEMA
from .live import SCHEMA as LIVE_SCHEMA
from .vpnactions import SCHEMA as VPN_ACTIONS_SCHEMA

FMT = "%Y-%m-%d %H:%M:%S"
PICK_HOUR = 10            # выбор раз в день после 10:00 по часам бота; пишем каждому в его час (campaign.HOURS)
CONTROL_PCT = 15
WINDOW_DAYS = 7           # покупка за столько дней после выбора — «вернулся»
REST_DAYS = 7             # одного человека выбираем не чаще
RESULT_DAYS = 30          # итоги — по выбранным за столько дней, у кого неделя уже прошла
GUEST_ID_BASE = 1 << 52   # гости сайта у бота звёзд — синтетические ID от этого числа
MONTH_DAYS = 30.4
RHYTHM_MIN = 7            # «пора пополнить» — не раньше недели паузы; сам срок (во сколько раз дольше обычного) — campaign.ARMS
LAPSING_FROM = 60         # с 60 дней — «давно не виделись»; когда именно писать — тоже campaign.ARMS
GIFT_QUIET = REST_DAYS + 3   # «подарить Premium» — не позже, чем за столько дней до конца своего Premium
GIVE_UP = 90              # с 90 дней — «давно ушли» (dormant)
USER_TABLES = {"stars": "users", "steam": "steam_users", "gram": "gram_users"}   # где у бота отмечены админы
FIRST_MAX_DAYS = 10       # новичок — запустил бота не раньше стольких дней назад (дальше почти не покупают)
NEWBIE_CAP = 600          # новичкам — свой лимит в день у каждого бота: им пишем сразу, а не в очереди за покупателями
REF_CAP = 300             # рефералке — свой лимит в день: она не про возврат, не отнимает места у покупателей
REF_EVERY_DAYS = 30       # про рефералку одному человеку — не чаще
REF_TRIES = 2             # попросили столько раз, а друг с тех пор не пришёл — дальше просим реже:
REF_SILENT_DAYS = 90      # раз в столько дней, чтобы не надоедать
REF_RECENT_DAYS = 14      # «пригласи друзей» — пока покупка свежая: не позже стольких дней после неё
REF_MIN_BALANCE = 1.0     # «уже приглашает» — когда на балансе есть что показать, USDT
CART_CAP = 400            # «бросил оплату» — свой лимит в день: писать надо в течение часов, а не в очереди
CART_MAX_HOURS = 48       # экран оплаты старше — уже не догоняем
CART_MIN_HOURS = 0.25     # раньше 15 минут после экрана — не трогаем (человек ещё может платить)
# Медведь за первую покупку — правила бота звёзд (first_gift.py, /api/agent/guide): контрольная группа бота —
# crc32(str(user_id)) % 100 < 50, медведя нет никогда; маржа: звёзд от 200 (меньше бывает low_margin) и Premium.
BEAR_HOLDOUT_PERCENT = 50
BEAR_MIN_STARS = 200
CART_HOURS = (10, 22)     # догоняем в течение дня: ночью не пишем, поздние — утром
DORMANT_MAX = 3 * 365     # старше — уже не пробуем
FEW = 30                  # меньше стольких в контроле — сравнение неточное

SCHEMA = """
CREATE TABLE IF NOT EXISTS winback(
  day TEXT NOT NULL, user_id INTEGER NOT NULL, reason TEXT NOT NULL, control INTEGER NOT NULL,
  at TEXT NOT NULL, qty INTEGER, sent TEXT, ok INTEGER,
  PRIMARY KEY(day, user_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS winback_user ON winback(user_id, at);
CREATE TABLE IF NOT EXISTS ref_pairs(owner INTEGER NOT NULL, ref INTEGER NOT NULL, PRIMARY KEY(owner, ref)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ref_pairs_ref ON ref_pairs(ref);
CREATE TABLE IF NOT EXISTS ref_balance(user_id INTEGER PRIMARY KEY, balance REAL, total REAL, status TEXT);
""" + campaign.SCHEMA + friendtest.SCHEMA + GPT_SCHEMA + JOURNEY_SCHEMA + LIVE_SCHEMA + VPN_ACTIONS_SCHEMA + vpnwinback.SCHEMA
DEFAULT_CAP = 800         # человек в день, кому пишем, когда рассылка включена (вкладка «Возвраты» меняет)
MONTHS_GEN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
              "ноября", "декабря")

# Первые тексты групп (campaign._NOW): первая строка — заголовок-приветствие, ниже — текст; в фигурных скобках
# то, что подставится каждому своё ({имя} — из профиля; нет имени — обращение убирается), **так** — жирным,
# ⭐ 👑 🎁 🔄 — анимированные эмодзи бота. button — надпись кнопки внутри сообщения (кнопка — как в меню бота).
GROUPS = (
    {"key": "premium", "bot": "stars", "tier": 0, "title": "Кончается Premium",
     "who": "Брал Telegram Premium себе, скоро кончается: пишем за 1–3 дня до конца",
     "text": campaign._NOW["premium"],
     "button": "Продлить Premium"},
    {"key": "premium_gift", "bot": "stars", "tier": 1, "title": "Подарить Premium",
     "who": "Взял Telegram Premium себе: через 10 минут после покупки предлагаем подарить Premium другу. Купил ночью — "
            "утром, а кому уже писали на этой неделе — позже",
     "text": campaign._NOW["premium_gift"],
     "button": "Подарить Premium", "new": True},
    {"key": "rhythm", "bot": "stars", "tier": 2, "title": "Пора пополнить",
     "who": "Покупал 2 раза и больше, а сейчас молчит дольше своего обычного: не меньше недели и до 2 месяцев",
     "text": campaign._NOW["rhythm"],
     "button": "Повторить заказ"},
    {"key": "second", "bot": "stars", "tier": 3, "title": "Вторая покупка",
     "who": "Купил один раз, от 10 дней до 2 месяцев назад",
     "text": campaign._NOW["second"],
     "button": "Повторить заказ"},
    {"key": "lapsing", "bot": "stars", "tier": 4, "title": "Давно не виделись",
     "who": "Не покупал 2–3 месяца",
     "text": campaign._NOW["lapsing"],
     "button": "Открыть Buddy"},
    {"key": "dormant", "bot": "stars", "tier": 5, "title": "Давно ушли",
     "who": "Не покупал больше 3 месяцев: пробуем вернуть раз в месяц-два",
     "text": campaign._NOW["dormant"],
     "button": "Открыть Buddy", "new": True},
    {"key": "steam_rhythm", "bot": "steam", "tier": 2, "title": "Steam-бот: пора пополнить",
     "who": "Покупал в Steam-боте 2 раза и больше, а сейчас молчит дольше обычного: не меньше недели и до 2 месяцев",
     "text": campaign._NOW["steam_rhythm"],
     "button": "Открыть Buddy", "new": True},
    {"key": "steam_second", "bot": "steam", "tier": 3, "title": "Steam-бот: вторая покупка",
     "who": "Купил в Steam-боте один раз, от 10 дней до 2 месяцев назад",
     "text": campaign._NOW["steam_second"],
     "button": "Открыть Buddy", "new": True},
    {"key": "steam_away", "bot": "steam", "tier": 5, "title": "Steam-бот: давно не покупали",
     "who": "Не покупал в Steam-боте 2 месяца и больше: пробуем вернуть раз в месяц-два",
     "text": campaign._NOW["steam_away"],
     "button": "Открыть Buddy", "new": True},
    {"key": "gram_rhythm", "bot": "gram", "tier": 2, "title": "Gram-бот: пора пополнить",
     "who": "Покупал в Gram-боте 2 раза и больше, а сейчас молчит дольше обычного: не меньше недели и до 2 месяцев",
     "text": campaign._NOW["gram_rhythm"],
     "button": "Купить Gram", "new": True},
    {"key": "gram_second", "bot": "gram", "tier": 3, "title": "Gram-бот: вторая покупка",
     "who": "Купил в Gram-боте один раз, от 10 дней до 2 месяцев назад",
     "text": campaign._NOW["gram_second"],
     "button": "Купить Gram", "new": True},
    {"key": "gram_away", "bot": "gram", "tier": 5, "title": "Gram-бот: давно не покупали",
     "who": "Не покупал в Gram-боте 2 месяца и больше: пробуем вернуть раз в месяц-два",
     "text": campaign._NOW["gram_away"],
     "button": "Купить Gram", "new": True},
    {"key": "cart", "bot": "stars", "tier": 0, "title": "Бросил оплату",
     "who": "Открыл экран оплаты в боте звёзд и не оплатил: через 2 или 24 часа — про то, что выбирал; видел обычную "
            "цену — что с подпиской на канал дешевле",
     "text": campaign._NOW["cart"],
     "button": "Купить звёзды", "new": True},
    {"key": reffriend.GROUP, "bot": "stars", "tier": 7, "title": "Рефералка: посоветуйте другу",
     "who": "Покупал в боте звёзд за последние 3 месяца, раз в месяц (после двух писем без нового друга — "
            "раз в три месяца). Первыми — кто уже приводил друзей, потом кто сам "
            "пришёл от друга, потом новые покупатели. Постоянным покупателям звёзд до 10 января пишем только после "
            "покупки: проверяем, когда лучше просить. Письмо про то, "
            "что он брал: звёзды, Premium, подарки. Кнопка сразу открывает выбор друга, сообщение со ссылкой готово",
     "text": campaign._NOW[reffriend.GROUP],
     "button": reffriend.BUTTON, "new": True},
    {"key": "steam_friend", "bot": "steam", "tier": 7, "title": "Steam-бот: посоветуйте другу",
     "who": "Покупал в Steam-боте за последние 3 месяца не один раз или впервые за последний месяц, раз в месяц. Письмо про то, что "
            "он пополнял. Реферальной программы в этом боте нет, поэтому про 40% не пишем",
     "text": campaign._NOW["steam_friend"],
     "button": reffriend.BUTTON, "new": True},
    {"key": "gram_friend", "bot": "gram", "tier": 7, "title": "Gram-бот: посоветуйте другу",
     "who": "Покупал в Gram-боте за последние 3 месяца не один раз или впервые за последний месяц, раз в месяц. Реферальной "
            "программы в этом боте нет, поэтому про 40% не пишем",
     "text": campaign._NOW["gram_friend"],
     "button": reffriend.BUTTON, "new": True},
    {"key": "ref_invite", "bot": "stars", "tier": 7, "title": "Рефералка: пригласи друзей",
     "who": "Купил 2 раза и больше или дарит подарки другим, а друзей ещё не приглашал: через 1–3 дня после покупки, "
            "не чаще раза в месяц",
     "text": campaign._NOW["ref_invite"],
     "button": "Пригласить друзей", "new": True},
    {"key": "ref_active", "bot": "stars", "tier": 7, "title": "Рефералка: уже приглашает",
     "who": "Уже пригласил друзей и на реферальном балансе от 1 USDT: раз в месяц-два — сколько накопилось",
     "text": campaign._NOW["ref_active"],
     "button": "Мои рефералы", "new": True},
    {"key": "first", "bot": "stars", "tier": 6, "title": "Новички: первая покупка",
     "who": "Запустил бота звёзд и ничего не купил ни в одном из ботов: один раз, через 1–3 дня после запуска",
     "text": campaign._NOW["first"],
     "button": "Открыть Buddy", "new": True},
    {"key": "steam_first", "bot": "steam", "tier": 6, "title": "Steam-бот: новички",
     "who": "Запустил Steam-бот и ничего не купил ни в одном из ботов: один раз, через 1–3 дня после запуска",
     "text": campaign._NOW["steam_first"],
     "button": "Открыть Buddy", "new": True},
    {"key": "gram_first", "bot": "gram", "tier": 6, "title": "Gram-бот: новички",
     "who": "Запустил Gram-бот и ничего не купил ни в одном из ботов: один раз, через 1–3 дня после запуска",
     "text": campaign._NOW["gram_first"],
     "button": "Купить Gram", "new": True},
) + tuple(dict(g) for g in gptgroups.GROUPS + vpngroups.GROUPS)   # GPT- и VPN-бот: свои группы
PROJECTS = {gptgroups.BOT: gptwinback, vpngroups.BOT: vpnwinback}   # боты, чьи люди и оплаты — со входа проектов
KEYS = tuple(g["key"] for g in GROUPS)
TIER = {g["key"]: g["tier"] for g in GROUPS}       # чем меньше, тем «теплее»: при лимите и споре ботов — первыми


def _dt(ts):
    return datetime.strptime(ts[:19], FMT)


def _fmt(dt):
    return dt.strftime(FMT)


def in_control(day, user_id):
    """Попал ли человек в контроль в этот день: стабильно при пересчёте, около CONTROL_PCT процентов."""
    digest = hashlib.sha256(("%s:%s" % (day, user_id)).encode()).digest()
    return int.from_bytes(digest[:4], "big") % 100 < CONTROL_PCT


def _history(con, bot="stars"):
    """Покупки одного бота по людям: начала покупок (сутки — одна), последняя, сколько в последней (у бота звёзд —
    звёзд в последней покупке звёзд, у Gram-бота — Gram), свой Premium и что куплено последним (для текста:
    campaign.last_product), какой подарок дарил и что пополнял в разделе игр бота звёзд (Steam, App Store…)."""
    visits, last, amount, premium, kind, gift, service = defaultdict(list), {}, {}, {}, {}, {}, {}
    rows = con.execute(
        "SELECT user_id, ts, product, qty, self FROM orders WHERE state=1 AND bot=? AND user_id>0 AND user_id<? "
        "AND user_id NOT IN (SELECT user_id FROM %s WHERE is_admin=1) ORDER BY ts" % USER_TABLES[bot],
        (bot, GUEST_ID_BASE))
    for uid, ts, product, qty, self_ in rows:
        when = _dt(ts)
        if not visits[uid] or when - visits[uid][-1] >= timedelta(days=1):
            visits[uid].append(when)
        last[uid] = when
        kind[uid] = campaign.last_product(product, bot)
        if bot == "gram":
            if qty:
                amount[uid] = qty
            continue
        if product == "gift" and qty:
            gift[uid] = qty                               # номер подарка в каталоге бота — его значок в заголовке
        if product == "stars" and qty:
            amount[uid] = qty
        if product == "premium" and bot == "stars":
            premium[uid] = (when, qty or 0, self_ == 1)
        if bot == "steam" or product in campaign.SERVICE_NAMES:
            service[uid] = product                        # что пополнял: steam, appstore, gplay… — значок и {сервис}
    return visits, last, amount, premium, kind, gift, service


def _picks_so_far(con, today=None, sending_on=False):
    """Прошлые выборы по людям: [(группа, когда)] и кому какой бот не может писать: {(человек, бот)} — заблокировал
    этого бота (другие боты ему писать могут).

    Когда рассылка включена, не считаются прошлые выборы, которым ничего не ушло: замер до включения,
    не хватило лимита или часов. Этим людям ещё не писали — их можно выбрать снова. Контроль дней рассылки
    считается: он — часть сравнения. Пока рассылка выключена, считается всё (иначе одних и тех же
    выбирали бы каждый день).
    """
    past, blocked = defaultdict(list), set()
    sent_days = ({d for (d,) in con.execute("SELECT DISTINCT day FROM winback WHERE sent IS NOT NULL")}
                 if sending_on else set())
    for uid, day, reason, at, ok, control, sent in con.execute(
            "SELECT user_id, day, reason, at, ok, control, sent FROM winback"):
        if ok == 0:
            blocked.add((uid, campaign.bot_of(reason)))
        if sending_on and day != today and not sent and not (control and day in sent_days):
            continue
        past[uid].append((reason, _dt(at)))
    return past, blocked


NONE = (None, None, None, None, False)
FRESH_DAYS = 2            # человек «только что дошёл до своего срока» — сроки сравниваем только на таких


def _date_ru(dt):
    return "%d %s" % (dt.day, MONTHS_GEN[dt.month - 1])


def _own_premium(now, own, arm):
    """Свой Premium ещё действует: «Кончается Premium» за 1–3 дня до конца, раньше — один раз «Подарить Premium»
    (кого не позвали сразу после покупки, — через 3 дня и не позже чем за GIFT_QUIET дней до конца), иначе — никого."""
    end = own[0] + timedelta(days=MONTH_DAYS * own[1])
    label, ahead = arm("premium")
    if now <= end <= now + timedelta(days=ahead):
        left = (end - now).total_seconds() / 86400
        return "premium", own[0], label, {"дата": _date_ru(end), "месяцев": own[1]}, ahead - left < FRESH_DAYS
    if end - now < timedelta(days=GIFT_QUIET):
        return NONE                         # скоро напомним продлить — до этого не пишем
    label = campaign.CLASSIC["premium_gift"]             # сразу, через 10 минут, пишет assign_gift; здесь — кого не застали
    after = dict(campaign.ARMS["premium_gift"])[label]
    age = (now - own[0]).total_seconds() / 86400
    if age < after:
        return NONE
    return "premium_gift", own[0], label, {"месяцев": own[1]}, age - after < FRESH_DAYS


def _reason_bot(now, visits, last, arm, bot):
    """Группа покупателя ботов Steam и Gram: пора пополнить, вторая покупка или «давно не покупали»."""
    pause = (now - last).total_seconds() / 86400
    if pause >= LAPSING_FROM:
        if pause > DORMANT_MAX:
            return NONE
        label, every = arm(bot + "_away")   # раз в столько дней: «уже выбирали» — только за последние every дней
        return bot + "_away", now - timedelta(days=every), label, {}, True
    if len(visits) == 1:
        label, start = arm(bot + "_second")
        return (bot + "_second", last, label, {}, pause - start < FRESH_DAYS) if pause >= start else NONE
    usual = statistics.median((b - a).total_seconds() / 86400 for a, b in zip(visits, visits[1:]))
    label, factor = arm(bot + "_rhythm")
    start = max(factor * usual, RHYTHM_MIN)
    return (bot + "_rhythm", last, label, {}, pause - start < FRESH_DAYS) if pause >= start else NONE


def _reason(now, visits, last, premium, arm, bot="stars"):
    """Группа человека сейчас (или None), с какого момента считать «уже выбирали в эту группу», его срок
    и что подставить в текст, и «свежий» ли он (дошёл до срока меньше FRESH_DAYS назад, а не ждал с прошлых дней).
    arm(группа) → (метка срока, значение) — у каждого свой срок (campaign.arm_for)."""
    if bot != "stars":
        return _reason_bot(now, visits, last, arm, bot)
    own = premium if premium and premium[2] and premium[1] else None
    if own and own[0] + timedelta(days=MONTH_DAYS * own[1]) >= now:
        return _own_premium(now, own, arm)  # свой Premium ещё действует — других напоминаний не шлём
    pause = (now - last).total_seconds() / 86400
    if pause >= GIVE_UP:
        if pause > DORMANT_MAX:
            return NONE
        label, every = arm("dormant")       # раз в столько дней: «уже выбирали» — только за последние every дней
        return "dormant", now - timedelta(days=every), label, {}, True
    if pause >= LAPSING_FROM:
        label, start = arm("lapsing")
        return ("lapsing", last, label, {}, pause - start < FRESH_DAYS) if pause >= start else NONE
    if len(visits) == 1:
        label, start = arm("second")
        return ("second", last, label, {}, pause - start < FRESH_DAYS) if pause >= start else NONE
    usual = statistics.median((b - a).total_seconds() / 86400 for a, b in zip(visits, visits[1:]))
    label, factor = arm("rhythm")
    start = max(factor * usual, RHYTHM_MIN)
    return ("rhythm", last, label, {}, pause - start < FRESH_DAYS) if pause >= start else NONE


def _stars_word(n):
    """Слово после числа — в винительном падеже, как в текстах: «брали 500 звёзд», «заказ на 21 звезду»."""
    tail, last = n % 100, n % 10
    return "звёзд" if 11 <= tail <= 14 or last == 0 or last >= 5 else "звезду" if last == 1 else "звезды"


def _stars_text(qty):
    """Для {звёзды}: число со словом — «1 500 звёзд», «21 звезду» (значок звезды — в заголовке сообщения)."""
    return "{:,}".format(qty).replace(",", "\u00a0") + "\u00a0" + _stars_word(qty) if qty else None


def _gram_text(qty):
    """Для {gram}: «25 Gram» — сколько человек брал в последний раз в Gram-боте."""
    return "{:,}".format(qty).replace(",", " ") + " Gram" if qty else None


def _params(bot, reason, qty, kind, gift, service=None):
    """Что подставить в текст и по чему выбрать вариант: товар последней покупки, звёзды или Gram, подарок,
    что пополнял в разделе игр бота звёзд."""
    params = {}
    if bot == "stars":
        if reason not in ("premium", "premium_gift") and _stars_text(qty):
            params["звёзды"] = _stars_text(qty)
        if kind == "gift" and gift:
            params["подарок"] = gift                      # какой подарок дарил — его значок перед заголовком
        if kind == "games" and service in campaign.SERVICE_NAMES:
            params["сервис"] = campaign.SERVICE_NAMES[service]
            params["карта"] = service                     # его значок — перед заголовком
    if bot == "steam" and service:
        params["карта"] = service
    if bot == "gram" and _gram_text(qty):
        params["gram"] = _gram_text(qty)
    if bot != "gram":
        params["товар"] = kind                            # что брал последним: от этого текст и кнопка
    return params


JUST_BOUGHT_DAYS = 3      # купил в любом боте за столько дней — ничего не пишем (кроме «Кончается Premium»)
AWAY_GROUPS = ("lapsing", "dormant", "steam_away", "gram_away")
OWN_BOT = {"topup": "gram", "games": "steam"}   # товары бота звёзд, у которых есть свой бот


def _elsewhere(now, reason, last_any, bot, kind, uid, histories):
    """Человек покупает и в других ботах — этому боту ему не писать: купил где угодно только что; «давно не покупали»,
    а в другом боте покупал меньше LAPSING_FROM дней назад; в боте звёзд брал Gram или игры, а сам покупает
    в Gram- или Steam-боте — ему пишет тот бот, где он покупает сейчас."""
    days = (now - last_any).total_seconds() / 86400
    if reason != "premium" and days < JUST_BOUGHT_DAYS:
        return True
    if reason in AWAY_GROUPS and days < LAPSING_FROM:
        return True
    own = OWN_BOT.get(kind) if bot == "stars" else None
    return own is not None and uid in histories[own][0]


def pick(con, now, arm_weights=None, sending_on=False, allow=None):
    """Кого выбрать сейчас: [(user_id, группа, qty, срок, подстановки, свежий)]; qty — звёзд в последней покупке
    звёзд, месяцев Premium или Gram в последней покупке Gram-бота. arm_weights — доли сроков (campaign.learn);
    без них — прежние сроки. Человек, который подходит в нескольких ботах, — один раз, в самой «тёплой» группе
    из тех, что разрешает allow(uid, группа, подстановки) (есть токен бота и одобренный текст)."""
    t = _dt(now)
    past, blocked = _picks_so_far(con, now[:10], sending_on)
    histories = {bot: _history(con, bot) for bot in campaign.ORDER_BOTS}
    last_any = {}                                         # последняя покупка человека в любом из ботов
    for visits, last, *_ in histories.values():
        for uid, when in last.items():
            last_any[uid] = max(when, last_any.get(uid, when))
    best = {}
    for bot in campaign.ORDER_BOTS:
        visits, last, amount, premium, kind, gift, service = histories[bot]
        for uid in visits:
            if (uid, bot) in blocked:
                continue
            mine = past.get(uid, ())
            if any((t.date() - at.date()).days < REST_DAYS for _, at in mine):   # по дням: поздний выбор вчера не сдвигает
                continue
            reason, since, arm, params, fresh = _reason(
                t, visits[uid], last[uid], premium.get(uid),
                lambda group, uid=uid: campaign.arm_for(uid, group, arm_weights), bot)
            if reason is None or any(r == reason and at > since for r, at in mine):
                continue
            if _elsewhere(t, reason, last_any[uid], bot, kind[uid], uid, histories):
                continue
            qty = premium[uid][1] if reason in ("premium", "premium_gift") else amount.get(uid)
            params = dict(params, **_params(bot, reason, qty, kind[uid], gift.get(uid), service.get(uid)))
            if allow is not None and not allow(uid, reason, params):
                continue
            if uid not in best or TIER[reason] < TIER[best[uid][1]]:
                best[uid] = (uid, reason, qty, arm, params, fresh)
    # «Постоянным» про Plus — с REGULAR_FROM и когда одобрен хоть один их текст; до этого они — в группах, как все.
    regular = now[:10] >= gptgroups.REGULAR_FROM and any(
        allow is None or allow(0, gptgroups.REGULAR, {"товар": product}) for product in gptgroups.REGULARS)
    gpt = [item for item in gptwinback.picks(con, t, past, blocked, arm_weights, last_any, regular)
           if allow is None or allow(item[0], item[1], item[4])]
    vpn = [item for item in vpnwinback.picks(con, t, past, blocked, arm_weights, last_any)
           if allow is None or allow(item[0], item[1], item[4])]
    for item in vpn:                              # VPN-бот: тот же спор групп, «позовите друга» — ниже всех
        if item[1] != vpngroups.INVITE and (item[0] not in best or TIER[item[1]] < TIER[best[item[0]][1]]):
            best[item[0]] = item
    for item in gpt:                              # GPT-бот: тот же спор групп по старшинству, новички — ниже
        if item[1] not in campaign.FIRST_GROUPS and (item[0] not in best or TIER[item[1]] < TIER[best[item[0]][1]]):
            best[item[0]] = item
    for item in _newcomers(con, t, last_any, past, blocked, arm_weights, allow):
        best.setdefault(item[0], item)            # кто хоть раз покупал — уже выше, новичок — только без покупок
    for item in gpt:
        if item[1] in campaign.FIRST_GROUPS:
            best.setdefault(item[0], item)
    for item in _friends(con, t, histories, past, blocked, arm_weights, allow):
        best.setdefault(item[0], item)
    for item in _referrals(con, t, histories["stars"], past, blocked, arm_weights, allow):
        best.setdefault(item[0], item)            # рефералка — только кому сегодня не пишем про покупки
    for item in vpn:
        if item[1] == vpngroups.INVITE:
            best.setdefault(item[0], item)
    return list(best.values())


def _silent(con, uid=None):
    """Кого про друга уже просили REF_TRIES раза и больше, а новый друг после этих писем не пришёл. У ботов Steam и Gram
    не видно, кто кого привёл, — там два письма и есть предел. uid — проверить только одного."""
    refs = ",".join("'%s'" % g for g in campaign.REF_GROUPS)
    return {u for (u,) in con.execute(
        "SELECT w.user_id FROM winback w WHERE w.reason IN (" + refs + ") AND w.sent IS NOT NULL AND w.ok=1"
        + ("" if uid is None else " AND w.user_id=?") + " AND w.sent>COALESCE((SELECT MAX(u.reg) FROM ref_pairs p "
        "JOIN users u ON u.user_id=p.ref WHERE p.owner=w.user_id), '') GROUP BY w.user_id HAVING COUNT(*)>=?",
        (REF_TRIES,) if uid is None else (uid, REF_TRIES))}


def _friends(con, t, histories, past, blocked, arm_weights, allow):
    """«Посоветуйте другу» (reffriend.py): недавние покупатели ботов звёзд, Steam и Gram; письмо — про то, что человек
    брал последним, пишет тот бот, где покупал (подходит нескольким — бот звёзд: там есть 40%). Про друзей одному
    человеку — не чаще раза в REF_EVERY_DAYS на все боты, а если два письма ничего не дали (_silent) — в REF_SILENT_DAYS."""
    owners, came, mass = reffriend.circles(con)
    orders = reffriend.orders_count(con)
    tested, silent = friendtest.running(con, t), _silent(con)
    out, taken = [], set()
    for group, bot in reffriend.GROUPS.items():
        visits, last, _, _, kind, _, service = histories[bot]
        for uid in visits:
            if uid in taken or uid in mass or (uid, bot) in blocked:
                continue
            mine = past.get(uid, ())
            if any((t.date() - at.date()).days < REST_DAYS for _, at in mine) or \
                    any(r in campaign.REF_GROUPS and (t - at).days < (REF_SILENT_DAYS if uid in silent else REF_EVERY_DAYS)
                    for r, at in mine):
                continue
            age = (t - last[uid]).total_seconds() / 86400
            label, after = campaign.arm_for(uid, group, arm_weights)
            if uid in tested:                    # проверка «когда просить»: этому — на следующий день, другому уже писали
                label, bought = tested[uid]
                if label != friendtest.NEXT_DAY or bought.date() >= t.date():
                    continue
                after = 0
            item = reffriend.what(bot, kind[uid], service.get(uid))
            known = (owners, came) if bot == "stars" else ()
            facts = reffriend.letter(uid, orders.get(uid, 0), age, item, *known) if age >= after else None
            if facts and bot == "stars" and uid not in tested and friendtest.waits(facts, _fmt(t)):
                continue
            if facts and (allow is None or allow(uid, group, facts)):
                taken.add(uid)
                out.append((uid, group, None, label, facts, age - after < FRESH_DAYS))
    return out


def _referrals(con, t, history, past, blocked, arm_weights, allow):
    """Прежняя рефералка бота звёзд — кому не пишем «Посоветуйте другу» (_friends). «Пригласи друзей» — кто купил 2 раза и больше или дарит подарки другим, а друзей ещё не
    приглашал: через 1 или 3 дня после покупки (не позже REF_RECENT_DAYS); текст — для смотревших реферальный раздел,
    для дарящих или постоянных. «Уже приглашает» — есть приглашённые и на балансе от REF_MIN_BALANCE USDT: раз в 30
    или 60 дней. Про рефералку одному человеку — не чаще раза в REF_EVERY_DAYS (или REF_SILENT_DAYS, см. _friends)."""
    visits, last = history[0], history[1]
    owners = {u for (u,) in con.execute("SELECT DISTINCT owner FROM ref_pairs")}
    balance = dict(con.execute("SELECT user_id, balance FROM ref_balance WHERE balance IS NOT NULL"))
    gifters = {u for (u,) in con.execute("SELECT DISTINCT user_id FROM orders WHERE bot='stars' AND state=1 AND self=0")}
    try:
        opened = {u for (u,) in con.execute("SELECT DISTINCT user_id FROM events WHERE bot='stars' AND kind='click' "
                                            "AND detail IN ('MENU_REFERRAL','MY_REFERRALS')")}
    except Exception:  # журнала действий нет — без этого признака
        opened = set()
    # Новая рассылка началась (одобрен хоть один её текст) — прежнюю «Пригласи друзей» постоянным и дарящим не шлём:
    # они приводят хуже всех (967 писем — 8 друзей). Остаются те, кто сам смотрел реферальный раздел.
    tested, silent = friendtest.running(con, t), _silent(con)
    started = allow is not None and any(allow(0, reffriend.GROUP, {"товар": p, "друзья": "друга", "раз": "2 раза", "где": "где взять звёзды"})
                                        for p in reffriend.ORDER)
    out = []
    for uid in visits:
        if (uid, "stars") in blocked or uid in tested:
            continue
        mine = past.get(uid, ())
        if any((t.date() - at.date()).days < REST_DAYS for _, at in mine) or \
                any(r in campaign.REF_GROUPS and (t - at).days < (REF_SILENT_DAYS if uid in silent else REF_EVERY_DAYS)
                    for r, at in mine):
            continue
        age = (t - last[uid]).total_seconds() / 86400
        if uid in owners:
            money = balance.get(uid) or 0
            if money < REF_MIN_BALANCE:
                continue
            label, every = campaign.arm_for(uid, "ref_active", arm_weights)
            if any(r == "ref_active" and (t - at).days < every for r, at in mine):
                continue
            item = (uid, "ref_active", None, label, {"баланс": "%s USDT" % ("{:.2f}".format(money)).replace(".", ",")}, True)
        else:
            if len(visits[uid]) < 2 and uid not in gifters:
                continue
            label, after = campaign.arm_for(uid, "ref_invite", arm_weights)
            if age < after or age > REF_RECENT_DAYS:
                continue
            kind = "opened" if uid in opened else "gifter" if uid in gifters else "loyal"
            if started and kind != "opened":
                continue
            item = (uid, "ref_invite", None, label, {"товар": kind}, age - after < FRESH_DAYS)
        if allow is not None and not allow(item[0], item[1], item[4]):
            continue
        out.append(item)
    return out


def _newcomers(con, t, last_any, past, blocked, arm_weights, allow):
    """Новички каждого бота: запустили его за последние FIRST_MAX_DAYS дней и ничего не купили ни в одном из ботов.
    Пишем один раз (через 1 или 3 дня после запуска — срок подбирается), свежий запуск — первым."""
    since = _fmt(t - timedelta(days=FIRST_MAX_DAYS))
    out = []
    for bot in campaign.ORDER_BOTS:
        group = "first" if bot == "stars" else bot + "_first"
        for uid, reg in con.execute("SELECT user_id, MIN(reg) FROM %s WHERE reg>=? AND is_admin=0 AND user_id>0 "
                                    "AND user_id<? GROUP BY user_id" % USER_TABLES[bot], (since, GUEST_ID_BASE)):
            if uid in last_any or (uid, bot) in blocked:
                continue
            mine = past.get(uid, ())
            if any(r in campaign.FIRST_GROUPS for r, _ in mine) or \
                    any((t.date() - at.date()).days < REST_DAYS for _, at in mine):
                continue
            label, after = campaign.arm_for(uid, group, arm_weights)
            age = (t - _reg_dt(reg)).total_seconds() / 86400
            if age < after:
                continue
            params = {"карта": "steam"} if bot == "steam" else {}   # значок Steam перед заголовком
            if allow is not None and not allow(uid, group, params):
                continue
            out.append((uid, group, None, label, params, age - after < FRESH_DAYS))
    return out


def start_hours(con, picks):
    """Свой час новичков: когда он запускал бота (покупок нет — по ним часа не узнать)."""
    out = {}
    for bot in campaign.ORDER_BOTS:
        group = "first" if bot == "stars" else bot + "_first"
        uids = [p[0] for p in picks if p[1] == group]
        for chunk in _chunks(uids):
            for uid, reg in con.execute("SELECT user_id, MIN(reg) FROM %s WHERE user_id IN (%s) GROUP BY user_id"
                                        % (USER_TABLES[bot], ",".join("?" * len(chunk))), chunk):
                out[uid] = campaign.send_hour({_reg_dt(reg).hour: 1})
    return out


def _reg_dt(reg):
    """Когда запустил бота: в базе бывает и одна дата, без времени."""
    reg = str(reg or "")
    return _dt(reg if len(reg) >= 19 else reg[:10] + " 12:00:00")


def _chunks(ids, size=500):
    ids = list(ids)
    for start in range(0, len(ids), size):
        yield ids[start:start + size]


def usual_hours(con, uids):
    """Свой час каждого: когда он обычно платит — по всем его покупкам во всех ботах (campaign.send_hour)."""
    counts, last = defaultdict(lambda: defaultdict(int)), {}
    for chunk in _chunks(uids):
        for uid, ts in con.execute("SELECT user_id, ts FROM orders WHERE state=1 AND user_id IN (%s) ORDER BY ts"
                                   % ",".join("?" * len(chunk)), chunk):
            hour = int(ts[11:13])
            counts[uid][hour] += 1
            last[uid] = hour
    return {uid: campaign.send_hour(dict(c), last.get(uid)) for uid, c in counts.items()}


def seen_variants(con, uids):
    """Какие тексты кому уже уходили: {человек: {номер варианта}}."""
    out = defaultdict(set)
    for chunk in _chunks(uids):
        for uid, vid in con.execute("SELECT user_id, variant FROM winback WHERE sent IS NOT NULL AND variant IS NOT NULL "
                                    "AND user_id IN (%s)" % ",".join("?" * len(chunk)), chunk):
            out[uid].add(vid)
    return out


def sending(db):
    """Включена ли рассылка и сколько человек в день: (вкл, лимит)."""
    meta = dict(db.execute("SELECT key, value FROM meta WHERE key IN ('wb_send','wb_cap')").fetchall())
    try:
        cap = max(1, int(meta.get("wb_cap") or DEFAULT_CAP))
    except ValueError:
        cap = DEFAULT_CAP
    return meta.get("wb_send") == "on", cap


def queue_key(item, day):
    """Очередь дня: сначала «тёплые» группы; у новичков — кто только что дошёл до своего срока, у «Посоветуйте другу» —
    кто приводит чаще (reffriend.ORDER), у «второго месяца» VPN — кто уже платил; внутри — случайный порядок дня: лимит отрезает без перекоса, контроль — вместе."""
    uid, reason, _, arm, params, fresh = item
    first = (0 if fresh else 1) if reason in campaign.FIRST_GROUPS else reffriend.rank(params) if reason in reffriend.GROUPS else 1
    if reason == vpngroups.MONTH:                 # заходят в пять раз чаще тех, кто только пробовал (письма 24–30.12.2026)
        first = 0 if (params or {}).get("товар") == "month_paid" else 1
    if reason == vpngroups.MONTH_NEW:             # кто пришёл недавно — раньше
        first = (params or {}).get("очередь", 0)
    if arm == friendtest.NEXT_DAY:                # проверка «когда просить»: им обещан именно следующий день
        first = -1
    return TIER[reason], KEYS.index(reason), first, campaign.unit(uid, "order:" + day)


def stream_limits(cap, big=None):
    """Сколько писем в день каждому потоку одного бота: новичкам, рефералке и большим группам VPN — свои лимиты, они не
    стоят в очереди за покупателями; остальным вместе — cap. big — лимиты больших групп на сегодня (растут, см.
    vpnwinback.big_limits); владелец снизил общий лимит — и им не больше него."""
    top = cap if cap < DEFAULT_CAP else float("inf")
    return dict({"first": NEWBIE_CAP, "ref": REF_CAP}, **{g: min(top, n) for g, n in {**vpngroups.QUOTA, **(big or {})}.items()})


def _stream(reason):
    if reason in vpngroups.QUOTA:
        return reason
    return "first" if reason in campaign.FIRST_GROUPS else "ref" if reason in campaign.REF_GROUPS else ""


def _trim(picks, limits):
    """Больших групп VPN — вдвое больше дневной части (запас на контроль), а не всех подходящих: дальше каждому
    считается его час и текст."""
    seen, out = defaultdict(int), []
    for item in picks:
        seen[item[1]] += 1
        if item[1] not in vpngroups.QUOTA or seen[item[1]] <= 2 * limits[item[1]]:
            out.append(item)
    return out


def assign(db, now, bots=None):
    """Раз в день после PICK_HOUR: пересчитывает доли сроков и вариантов (campaign.learn), выбирает людей,
    каждому вне контроля — вариант текста. Когда рассылка включена — не больше лимита человек от каждого бота
    (остальные завтра). bots — боты, которым есть чем писать (задан токен); группы других не выбираем, чтобы
    не копить контроль без писем. None — все. Возвращает, сколько записал (0 — рано или уже выбрали)."""
    day = now[:10]
    campaign.seed(db, GROUPS, now)          # первые варианты — сразу, чтобы вкладка их показывала и до выбора
    if int(now[11:13]) < PICK_HOUR:
        db.commit()
        return 0
    if db.execute("SELECT value FROM meta WHERE key='winback_day'").fetchone() == (day,):
        db.commit()
        return 0
    db.commit()                             # отбор идёт секунд двадцать: базу на это время не держим — её ждут оплаты
    learned = campaign.learn(db, now, GROUPS)
    db.commit()
    on, cap = sending(db)
    active = campaign.variants(db)

    def usable(uid, reason, params):
        """Боту есть чем писать: задан токен, а пока рассылка включена — есть одобренный текст под этого человека."""
        if bots is not None and campaign.bot_of(reason) not in bots:
            return False
        return not on or campaign.variant_for(uid, day, reason, params, active, learned["variants"]) is not None
    picks = pick(db, now, learned["arms"], on, usable)
    big = vpnwinback.big_limits(db, day)
    limits = stream_limits(cap, big)
    if on:
        picks.sort(key=lambda p: queue_key(p, day))
        picks = _trim(picks, limits)
    uids = [p[0] for p in picks]
    hours, seen = usual_hours(db, uids), seen_variants(db, uids)
    hours.update(start_hours(db, picks))
    for bot, source in PROJECTS.items():
        hours.update(source.hours(db, [p[0] for p in picks if campaign.bot_of(p[1]) == bot]))
    rows, treated = [], defaultdict(int)
    for uid, reason, qty, arm, params, fresh in picks:
        bot = campaign.bot_of(reason)
        control = int(arm not in friendtest.ARMS and in_control(day, uid))   # у проверки «когда просить» контроль свой
        stream = _stream(reason)
        if on and treated[(bot, stream)] >= limits.get(stream, cap):
            continue
        # Пока рассылка выключена — только замер: вариант не нужен. Включена — человеку нужен текст, который
        # к нему подходит (хватает подстановок); нет такого — не выбираем ни его, ни его «контрольного двойника».
        # Текст, который ему уже уходил, — только если другого подходящего нет.
        variant = campaign.variant_for(uid, day, reason, params, active, learned["variants"],
                                       seen.get(uid, ())) if on else None
        if on and variant is None:
            continue
        hour_arm, hour = campaign.hour_for(uid, day, learned.get("hours"), hours.get(uid))
        treated[(bot, stream)] += 0 if control else 1
        rows.append((day, uid, reason, control, now, qty, arm, None if control else variant,
                     json.dumps(params, ensure_ascii=False) if params else None, int(bool(fresh)), str(hour), hour_arm))
    db.executemany("INSERT OR IGNORE INTO winback(day,user_id,reason,control,at,qty,arm,variant,params,fresh,hour,hour_arm) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    vpnwinback.save_limits(db, day, big)
    db.execute("INSERT INTO meta(key,value) VALUES('winback_day',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (day,))
    db.commit()
    return len(rows)


def _cart_what(product, stars, months):
    """Что выбирал — для {что}: «500 звёзд», «Premium на 3 месяца», «подарок»."""
    if product == "stars" and stars:
        return _stars_text(stars)
    if product == "premium" and months:
        return "Premium на год" if months == 12 else "Premium на %d %s" % (months, "месяца" if months in (3, 4) else "месяцев")
    return "подарок" if product == "gift" else None


def _events_until(db):
    """До какого времени дошёл наш журнал действий бота звёзд (по индексу времени, без обхода всего журнала)."""
    # +bot: иначе SQLite идёт по первичному ключу (bot, id) и перебирает весь журнал бота звёзд
    row = db.execute("SELECT ts FROM events WHERE +bot='stars' ORDER BY ts DESC LIMIT 1").fetchone()
    return row[0] if row else ""


def _bear_sure(db, uid, product, stars, seen_until=None):
    """Получит ли человек медведя за эту покупку: бот ещё не дарил ему медведя (нет first_gift:sent; медведь — с 29.11,
    журнал — с 29.10, а first_gift:sent не чистится), не контрольная группа бота и маржи заказа точно хватает
    (звёзд от BEAR_MIN_STARS или Premium). Покупал в боте звёзд позже, чем дошёл наш журнал, — мог получить медведя,
    которого мы ещё не видим: не обещаем."""
    if zlib.crc32(str(uid).encode()) % 100 < BEAR_HOLDOUT_PERCENT:
        return False
    if not (product == "premium" or (product == "stars" and (stars or 0) >= BEAR_MIN_STARS)):
        return False
    if db.execute("SELECT 1 FROM events WHERE user_id=? AND +bot='stars' AND kind='bonus' "
                  "AND detail IN ('first_gift:sent','first_gift:holdout') LIMIT 1", (uid,)).fetchone():
        return False
    seen_until = _events_until(db) if seen_until is None else seen_until
    return db.execute("SELECT 1 FROM orders WHERE user_id=? AND state=1 AND bot='stars' AND ts>? LIMIT 1",
                      (uid, seen_until)).fetchone() is None


def assign_carts(db, now, bots=None):
    """В течение дня (CART_HOURS): кто бросил оплату в боте звёзд — через свой срок (2 или 24 часа после экрана)
    один раз на экран, если с тех пор ничего не купил ни в одном из ботов. Пишем сразу (час — сейчас), контроль — 15%,
    лимит — свой (CART_CAP). Возвращает, сколько записал."""
    h = int(now[11:13])
    if (bots is not None and "stars" not in bots) or not CART_HOURS[0] <= h < CART_HOURS[1]:
        return 0
    on, _ = sending(db)
    if not on or not db.execute("SELECT 1 FROM sqlite_master WHERE name='pay_screens'").fetchone():
        return 0
    t, day = _dt(now), now[:10]
    done = db.execute("SELECT COUNT(*) FROM winback WHERE day=? AND reason=? AND control=0",
                      (day, campaign.CART)).fetchone()[0]
    if done >= CART_CAP:
        return 0
    learned = campaign.weights(db) or {}
    active = campaign.variants(db)
    past, blocked = _picks_so_far(db, day, True)
    today = {uid for (uid,) in db.execute("SELECT user_id FROM winback WHERE day=?", (day,))}
    # Последний экран человека — брошенный (после него не было оплаченного экрана) и не старше CART_MAX_HOURS.
    screens = db.execute(
        "SELECT p.user_id, p.ts, p.product, p.stars, p.months, p.gift_id, p.price_kind, p.reminded FROM pay_screens p "
        "WHERE COALESCE(p.paid,0)=0 AND p.ts>=? AND p.ts<=? AND p.user_id>0 AND p.user_id<? "
        "AND p.ts=(SELECT MAX(q.ts) FROM pay_screens q WHERE q.user_id=p.user_id) "
        "AND NOT EXISTS(SELECT 1 FROM orders o WHERE o.user_id=p.user_id AND o.state=1 AND o.ts>p.ts) "
        "AND p.user_id NOT IN (SELECT user_id FROM users WHERE is_admin=1) ORDER BY p.ts DESC",
        (_fmt(t - timedelta(hours=CART_MAX_HOURS)), _fmt(t - timedelta(hours=CART_MIN_HOURS)), GUEST_ID_BASE)).fetchall()
    rows, treated, seen_until = [], done, _events_until(db)
    for uid, ts, product, stars, months, gift_id, price_kind, reminded in screens:
        if treated >= CART_CAP:
            break
        if uid in today or (uid, "stars") in blocked:
            continue
        mine = past.get(uid, ())
        if any((t.date() - at.date()).days < REST_DAYS for _, at in mine) or \
                any(r == campaign.CART and at > _dt(ts) for r, at in mine):
            continue
        label, delay = campaign.arm_for(uid, campaign.CART, learned.get("arms"))
        if delay < 1 and reminded:                       # бот уже напомнил сам — не второе напоминание подряд
            label, delay = campaign.CLASSIC[campaign.CART], dict(campaign.ARMS[campaign.CART])[campaign.CLASSIC[campaign.CART]]
        age = (t - _dt(ts)).total_seconds() / 3600
        what = _cart_what(product, stars, months)
        if age < delay or not what:
            continue
        kind = "stars_regular" if product == "stars" and price_kind == "regular" else product
        params = {"что": what, "товар": kind}
        if product == "gift" and gift_id:
            params["подарок"] = gift_id
        if _bear_sure(db, uid, product, stars, seen_until):          # медведя ещё не дарили и он точно будет — говорим про него
            bear = dict(params, товар="bear", карта=product)
            if campaign.variant_for(uid, day, campaign.CART, bear, active, learned.get("variants")) is not None:
                params = bear
        control = int(in_control(day, uid))
        variant = None if control else campaign.variant_for(uid, day, campaign.CART, params, active,
                                                            learned.get("variants"))
        if not control and variant is None:
            continue
        treated += 0 if control else 1
        today.add(uid)
        rows.append((day, uid, campaign.CART, control, now, stars or months, label, variant,
                     json.dumps(params, ensure_ascii=False), int(age - delay < 2), str(h), None))
    db.executemany("INSERT OR IGNORE INTO winback(day,user_id,reason,control,at,qty,arm,variant,params,fresh,hour,hour_arm) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.commit()
    return len(rows)


def assign_gift(db, now, bots=None):
    """В течение дня: кто взял Premium себе 10 минут назад (ночью — утром) — «Подарить Premium» (premiumgift.py). Контроль —
    обычный, 15%. Возвращает, скольким пишем."""
    if not premiumgift.is_open(now) or (bots is not None and "stars" not in bots) or not sending(db)[0]:
        return 0
    t, day = _dt(now), now[:10]
    found = [b for b in premiumgift.buyers(db, t, GUEST_ID_BASE) if _may_write(db, t, b[0], REST_DAYS)]
    if not found:
        return 0
    active, learned = campaign.variants(db), campaign.weights(db) or {}
    rows = []
    for uid, months in found:
        params = dict({"месяцев": months}, **_params("stars", premiumgift.GROUP, months, "premium", None))
        variant = campaign.variant_for(uid, day, premiumgift.GROUP, params, active, learned.get("variants"))
        if variant is None:
            continue
        control = int(in_control(day, uid))
        rows.append((day, uid, premiumgift.GROUP, control, now, months, premiumgift.ARM, None if control else variant,
                     json.dumps(params, ensure_ascii=False), 1, str(int(now[11:13])), None))
    db.executemany("INSERT OR IGNORE INTO winback(day,user_id,reason,control,at,qty,arm,variant,params,fresh,hour,hour_arm) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.commit()
    return sum(1 for r in rows if not r[3])


def assign_help(db, now, bots=None):
    """В течение дня: новичок VPN-бота дошёл до «Готово» и 15 минут ничего не нажимает (ночью — утром) — письмо с его
    ключом (vpnhelp.py). Контроль — обычный, 15%. Возвращает, скольким пишем."""
    if not vpnhelp.is_open(now) or (bots is not None and vpngroups.BOT not in bots) or not sending(db)[0]:
        return 0
    active = [v for v in campaign.variants(db) if v["grp"] == vpngroups.HELP]
    if not active or vpnwinback.own_mail(db):
        return 0
    t, day, learned = _dt(now), now[:10], campaign.weights(db) or {}
    label = campaign.CLASSIC[vpngroups.HELP]
    rows = []
    for uid in vpnhelp.waiting(db, t):
        if not _may_write(db, t, uid, REST_DAYS, vpngroups.BOT):
            continue
        control = int(in_control(day, uid))
        variant = None if control else campaign.variant_for(uid, day, vpngroups.HELP, {}, active, learned.get("variants"))
        rows.append((day, uid, vpngroups.HELP, control, now, None, label, variant, None, 1, str(int(now[11:13])), None))
    db.executemany("INSERT OR IGNORE INTO winback(day,user_id,reason,control,at,qty,arm,variant,params,fresh,hour,hour_arm) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.commit()
    return sum(1 for r in rows if not r[3])


def assign_after(db, now, bots=None):
    """В течение дня: кто купил в боте звёзд 10 минут назад и кого можно просить посоветовать нас — в проверку «когда
    просить» (friendtest.py). Одной половине пишем сейчас, другой — на следующий день (assign). Правила те же: не чаще
    раза в неделю, про друзей — раза в месяц. Возвращает, скольким пишем сейчас."""
    if not friendtest.is_open(now) or (bots is not None and "stars" not in bots) or not sending(db)[0]:
        return 0
    t, day = _dt(now), now[:10]
    found = [b for b in friendtest.buyers(db, t, GUEST_ID_BASE) if _may_write(db, t, b[0], REF_SILENT_DAYS if _silent(db, b[0]) else REF_EVERY_DAYS)]
    done = db.execute("SELECT COUNT(*) FROM winback WHERE day=? AND arm=?", (day, friendtest.NOW)).fetchone()[0]
    if not found or done >= friendtest.CAP:
        return 0
    owners, came, mass = reffriend.circles(db)
    orders = reffriend.orders_count(db)
    active, learned = campaign.variants(db), campaign.weights(db) or {}
    rows, people = [], []
    for uid, ts, product in found:
        item = reffriend.what("stars", campaign.last_product(product), product if product in campaign.SERVICE_NAMES else None)
        params = reffriend.letter(uid, orders.get(uid, 0), 0, item, owners, came)
        variant = campaign.variant_for(uid, day, reffriend.GROUP, params, active, learned.get("variants")) if params else None
        if uid in mass or variant is None:
            continue
        arm = friendtest.arm_of(uid)
        people.append((uid, ts, arm, now))
        if arm == friendtest.NOW:
            rows.append((day, uid, reffriend.GROUP, 0, now, None, arm, variant, json.dumps(params, ensure_ascii=False), 1,
                         str(int(now[11:13])), None))
    db.executemany("INSERT OR IGNORE INTO friend_test(user_id,at,arm,added) VALUES(?,?,?,?)", people)
    db.executemany("INSERT OR IGNORE INTO winback(day,user_id,reason,control,at,qty,arm,variant,params,fresh,hour,hour_arm) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.commit()
    return len(rows)


def _may_write(db, t, uid, friend_rest, bot="stars"):
    """Можно ли сейчас писать этому человеку: сегодня не выбран, на этой неделе не писали, этого бота не заблокировал.
    friend_rest — столько дней молчим после письма про друга (для новой просьбы о друге — месяц или три).
    Неделя — от самого письма, как при отправке (sender._hold)."""
    ago = lambda days: _fmt(t - timedelta(days=days))   # noqa: E731
    for reason, at, day, ok, written in db.execute(
            "SELECT reason, COALESCE(sent, at), day, ok, sent IS NOT NULL OR control=1 FROM winback WHERE user_id=?", (uid,)):
        if day == _fmt(t)[:10] or (ok == 0 and campaign.bot_of(reason) == bot):
            return False
        if written and at > ago(friend_rest if reason in campaign.REF_GROUPS else REST_DAYS):
            return False
    return True


def outcome(send, bought, rub, control, control_bought, control_rub):
    """Итог группы: сколько купили благодаря сообщению, сколько купили бы и так, сколько писали вхолостую."""
    out = {"send": send, "bought": bought, "rub": round(rub), "control": control,
           "control_bought": control_bought, "control_rub": round(control_rub),
           "extra": None, "extra_rub": None, "anyway": None, "idle": send - bought, "few": control < FEW}
    if send and control:
        extra = round((bought / send - control_bought / control) * send)
        out.update(extra=extra, extra_rub=round((rub / send - control_rub / control) * send),
                   anyway=bought - max(0, min(extra, bought)))
    return out


def report(con, now):
    """Для вкладки «Возвраты»: последний выбор, итоги по группам за RESULT_DAYS и замер дней без рассылки."""
    t = _dt(now)
    since, closed = _fmt(t - timedelta(days=RESULT_DAYS + WINDOW_DAYS)), _fmt(t - timedelta(days=WINDOW_DAYS))
    last_day = (con.execute("SELECT MAX(day) FROM winback").fetchone() or (None,))[0]
    win = "+%d days" % WINDOW_DAYS
    rows = con.execute(
        "SELECT w.day, w.reason, w.control, w.sent IS NOT NULL, w.ok, w.at, w.arm, " + campaign.SUCCESS_SQL + ", "
        + campaign.RUB_SQL + " FROM winback w WHERE (w.at>=? OR w.day=?) AND COALESCE(w.skipped,0)=0",
        (win, win, win, since, last_day or "")).fetchall()
    sent_days = {r[0] for r in rows if r[3]}
    acc = {k: {"last": [0, 0], "waiting": 0, "res": [0, 0, 0.0, 0, 0, 0.0], "base": [0, 0], "delivered": 0}
           for k in KEYS}
    for day, reason, control, sent, ok, at, arm, bought, rub in rows:
        a = acc.get(reason)
        if a is None:
            continue
        if day == last_day:
            a["last"][1 if control else 0] += 1
        if at < since or arm in friendtest.ARMS:      # проверка «когда просить» считается отдельно (friendtest.report)
            continue
        if at >= closed:
            a["waiting"] += 1
        elif day in sent_days:
            if not control and not sent:     # не дошла очередь (лимит, часы) — не писали, не считаем
                continue
            i = 3 if control else 0
            a["res"][i] += 1
            a["res"][i + 1] += 1 if bought else 0
            a["res"][i + 2] += rub
            a["delivered"] += 1 if ok == 1 else 0
        else:
            a["base"][0] += 1
            a["base"][1] += 1 if bought else 0
    groups = []
    ready = {bot: _meta_json(con, bot + "_ready") or {} for bot in PROJECTS}
    own_mail, joined = vpnwinback.own_mail(con), vpnwinback.joined(con, now)
    arrived = reffriend.arrived(con)              # у ботов Steam и Gram — сколько друзей пришло по ссылке из письма
    for g in GROUPS:
        a = acc[g["key"]]
        res = outcome(*a["res"]) if a["res"][0] or a["res"][3] else None
        if res:
            res["delivered"] = a["delivered"]
        known = ready.get(g["bot"])
        extra = {"ready": (known.get("groups") or {}).get(g["key"], 0), "ready_at": known.get("at")} if known else {}
        if g["key"] in arrived:
            extra, res = {"arrived": arrived[g["key"]]}, None
        if g["key"] == reffriend.GROUP:
            extra = {"test": friendtest.report(con, now)}
        if g["key"] == vpngroups.INVITE:
            extra, res = dict(extra, friends=vpnwinback.friends_per_day(con, now)), None
        if g["key"] in joined:
            extra = dict(extra, joined=joined[g["key"]])
        if own_mail and g["key"] in vpngroups.UNPAID:
            extra = dict(extra, own_mail=True)    # этим людям сейчас пишет сам VPN-бот — наши письма им молчат
        groups.append(dict(g, last={"send": a["last"][0], "control": a["last"][1]}, waiting=a["waiting"], result=res,
                           baseline={"n": a["base"][0], "bought": a["base"][1]} if a["base"][0] else None, **extra))
    buys = [k for k in KEYS if k not in campaign.REF_GROUPS]    # у писем про друзей успех — друг, а не покупка
    sums = [sum(acc[k]["res"][i] for k in buys) for i in range(6)]
    total = outcome(*sums) if sums[0] or sums[3] else None
    if total:
        total["delivered"] = sum(acc[k]["delivered"] for k in buys)
    sent_ever = con.execute("SELECT 1 FROM winback WHERE sent IS NOT NULL LIMIT 1").fetchone() is not None
    return {"now": now, "last_day": last_day, "pick_hour": PICK_HOUR, "control_pct": CONTROL_PCT,
            "window_days": WINDOW_DAYS, "result_days": RESULT_DAYS, "sending": sent_ever,
            "groups": groups, "total": total, "lab": campaign.lab(con, now, GROUPS, sending(con), last_day)}


def _meta_json(con, key):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    try:
        return json.loads(row[0]) if row else None
    except (TypeError, ValueError):
        return None


def ready_now(db, now, bot=gptgroups.BOT):
    """Сколько людей GPT- или VPN-бота подходят в каждую его группу прямо сейчас (без лимита дня и токена бота): для
    вкладки «Возвраты» — видно, на кого будет рассылка, ещё до её включения. Пишет в meta gpt_ready или vpn_ready;
    транзакцию закрывает вызывающий."""
    on, _ = sending(db)
    past, blocked = _picks_so_far(db, now[:10], on)
    counts = defaultdict(int)
    for item in PROJECTS[bot].picks(db, _dt(now), past, blocked, (campaign.weights(db) or {}).get("arms")):
        counts[item[1]] += 1
    out = {"at": now, "groups": dict(counts)}
    db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (bot + "_ready", json.dumps(out)))
    return out


# ---- кто купил после нашего сообщения: пометки для ленты и карточки покупателя ----

# Сколько часов после письма покупка — скорее всего из-за него. Замер 22.12.2026 против тех, кому не писали: брошенная
# оплата за сутки — 6,3% против 2,6%; остальные письма за час — 0,30% против 0,07%, а за сутки разницы уже нет.
MARK_HOURS, MARK_CART_HOURS = 1, 24


def _mark_until(reason, sent):
    """До какого времени покупку в ботах звёзд, Steam и Gram помечаем «после рассылки». None — не помечаем: письма про
    друга зовут не покупать, а письма GPT и VPN — про другой проект."""
    if reason in campaign.REF_GROUPS or campaign.bot_of(reason) in campaign.PROJECT_PAYS:
        return None
    return _fmt(_dt(sent) + timedelta(hours=MARK_CART_HOURS if reason == campaign.CART else MARK_HOURS))


def mark_returns(con, rows):
    """Оплатам, которые скорее всего случились из-за нашего письма (_mark_until), — пометка wb: {"group", "title", "sent"}.
    Раньше помечали всю неделю — при 1500 писем в день метку получала каждая третья покупка, и почти все зря.
    Сколько людей рассылка вернула на самом деле, видно по сравнению с контролем во вкладке «Возвраты»."""
    uids = sorted({int(r["user_id"]) for r in rows if str(r.get("user_id") or "").isdigit()})
    if not uids:
        return rows
    sends = defaultdict(list)
    for start in range(0, len(uids), 500):
        chunk = uids[start:start + 500]
        for uid, sent, reason in con.execute(
                "SELECT user_id, sent, reason FROM winback WHERE ok=1 AND control=0 AND sent IS NOT NULL "
                "AND user_id IN (%s)" % ",".join("?" * len(chunk)), chunk):
            sends[str(uid)].append((sent, reason))
    if not sends:
        return rows
    titles = {g["key"]: g["title"] for g in GROUPS}
    out = []
    for row in rows:
        ts, mark = str(row.get("ts") or ""), None
        for sent, reason in sorted(sends.get(str(row.get("user_id")), ()), reverse=True):
            until = _mark_until(reason, sent)
            if until and sent <= ts <= until:
                mark = {"group": reason, "title": titles.get(reason, reason), "sent": sent}
                break
        out.append(dict(row, wb=mark) if mark else row)
    return out


PROJECT_NAMES = {gptgroups.BOT: "GPT", vpngroups.BOT: "VPN"}


def person_messages(con, user_id, now, limit=20):
    """Сообщения рассылки этому человеку: группа, когда ушло, дошло ли и купил ли за неделю после (и на сколько);
    over — неделя прошла. Письму GPT или VPN (project) засчитываем только оплаты самого проекта."""
    titles = {g["key"]: g["title"] for g in GROUPS}
    out = []
    for reason, sent, ok in con.execute(
            "SELECT reason, sent, ok FROM winback WHERE user_id=? AND control=0 AND sent IS NOT NULL "
            "ORDER BY sent DESC LIMIT ?", (int(user_id), limit)).fetchall():
        until = _fmt(_dt(sent) + timedelta(days=WINDOW_DAYS))
        bot = campaign.bot_of(reason)
        source = campaign.PROJECT_PAYS.get(bot)
        bought, rub = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(rub), 0) FROM " + (source or "orders") + " WHERE user_id=? AND ts>? AND ts<=?"
            + ("" if source else " AND state=1"), (int(user_id), sent, until)).fetchone()
        out.append({"group": reason, "title": titles.get(reason, reason), "sent": sent, "delivered": ok == 1,
                    "bought": bought, "rub": round(rub or 0), "project": PROJECT_NAMES.get(bot), "over": now > until})
    return out
