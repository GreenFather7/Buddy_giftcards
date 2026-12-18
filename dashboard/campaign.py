"""Умные рассылки возврата: что писать и когда — система подбирает сама и учится на итогах.

Варианты текста. У каждой группы возвратов (winback.GROUPS) несколько вариантов «текст + кнопка».
Новый вариант сначала «на проверке» (его предложил еженедельный разбор или вы) и уходит людям только после
«Одобрить» в приложении. Выключенные и отклонённые не уходят.

Кому какой. Каждый день перед выбором система смотрит итоги за последние LEARN_DAYS дней: доля купивших
за неделю среди тех, кому ушёл этот вариант. По ним — вероятность, что вариант лучший в своей группе
(выборка Томпсона), и от неё доля людей на завтра: лучший получает больше, но каждый — не меньше
VARIANT_FLOOR, чтобы новые успели себя показать. Вариант, который уверенно хуже (после OFF_MIN_SENT
отправок шанс быть лучшим меньше OFF_P_BEST), система выключает сама и пишет об этом в журнал.

Когда писать. У каждой группы несколько сроков (ARMS): написать раньше или позже. Срок человека выбирается
по хешу его ID и долям сроков. Сроки сравниваем по приросту к контролю (у раннего срока и без сообщения
возвращаются чаще), доли считаем так же, как у вариантов.

Всё детерминировано: случайность — от дня, при пересчёте ответ тот же.
"""
import hashlib
import json
import random
import re
from datetime import datetime, timedelta

FMT = "%Y-%m-%d %H:%M:%S"
LEARN_DAYS = 60            # учимся на выборах за столько дней (у кого неделя после выбора уже прошла)
WINDOW_DAYS = 7            # как в winback: покупка за неделю после выбора — «вернулся»
SAMPLES = 4000
VARIANT_FLOOR = 0.10       # каждому одобренному варианту — не меньше этой доли людей
ARM_FLOOR = 0.15           # и каждому сроку
OFF_MIN_SENT = 300         # раньше стольких отправок вариант не выключаем…
OFF_P_BEST = 0.02          # …и только если шанс, что он лучший, меньше этого
TEXT_MAX = 700
BUTTON_MAX = 40
PENDING_MAX = 3            # на проверке в группе — не больше стольких сразу
PLACEHOLDER = re.compile(r"\{([^{}]{1,20})\}")
BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
# Сообщение — Rich Message Telegram (sendRichMessage, Bot API 10.1+): текст и кнопка внутри одного сообщения.
# Кнопка — та же, что в меню бота звёзд (telegram_bot/callback_data.py и constans.py бота): сообщение уходит
# от имени бота, поэтому нажатие обрабатывает сам бот и сразу открывает раздел.
ACTIONS = {"premium": "premium", "premium_gift": "premium_gift", "rhythm": "stars", "second": "stars",
           "lapsing": "shop", "dormant": "shop", "first": "stars"}
# Новички: запустили бота и ничего не купили ни в одном из ботов — один раз, через 1 или 3 дня после запуска.
FIRST_GROUPS = ("first", "steam_first", "gram_first")
# Бросил оплату: открыл экран оплаты в боте звёзд и не оплатил (pay_screens) — через 2 или 24 часа, ровно про то,
# что выбирал. Видел обычную цену (не подписан на канал) — «с подпиской дешевле» и кнопка подписки на канал скидки.
CART = "cart"
CART_PRODUCTS = {"stars_regular": "звёзды по обычной цене", "stars": "звёзды по цене подписчика",
                 "premium": "Premium", "gift": "подарки", "bear": "первая покупка: медведь в подарок"}
# Первая покупка и медведь точно будет (правила бота first_gift.py: не в его контрольной группе, маржа покрывает) —
# говорим про подарок. Кнопка — раздел того, что выбирал (card): звёзды или Premium.
BEAR_HEAD = ("5967800016331346187", "🧸")      # медведь — анимированный значок бота звёзд
CART_ACTIONS = {"stars_regular": "MENU_BUY_SELF", "stars": "MENU_BUY_SELF", "premium": "MENU_BUY_PREMIUM",
                "gift": "GIFTS"}
CHANNEL_URL = "https://t.me/stars_buddy"    # канал «Звёзды • Buddy»: подписчикам звёзды дешевле (цена подписчика)
CHANNEL_BUTTON = "Подписаться на канал"
BUTTONS = {"premium": "MENU_BUY_PREMIUM",   # выбор срока Premium
           "premium_gift": "PREMIUM_GIFT",  # «Подарить» в разделе Premium: бот спросит ник друга, потом срок
           "stars": "MENU_BUY_SELF",        # сколько звёзд купить (с подсказкой прошлого заказа)
           "shop": "BACK"}                  # главное меню бота
# Рассылки трёх ботов. У групп ботов Steam и Gram ключ с приставкой бота (steam_rhythm, gram_second…): сообщение
# уходит от имени того бота, где человек покупал, и кнопка — из меню этого бота.
BOTS = ("stars", "steam", "gram")
BOT_TITLES = {"stars": "бот звёзд", "steam": "Steam-бот", "gram": "Gram-бот"}


def bot_of(group):
    """Бот группы: steam_… и gram_… — свои боты, остальные группы — бот звёзд."""
    head = str(group).split("_", 1)[0]
    return head if head in ("steam", "gram") else "stars"


# Steam-бот (BUDDY_STEAM: telegram_bot/callbacks.py, constans.py): кнопки разделов меню и их значки.
STEAM_ACTIONS = {"appstore": "apple_store", "steam": "steam_topup", "playstation": "ps_store", "roblox": "brc:roblox"}
STEAM_MENU = "BACK"                         # главное меню Steam-бота
STEAM_HEAD = {"appstore": ("5271715650216176150", "🍏"), "steam": ("5272011878405553291", "🎮"),
              "playstation": ("5271850198656658059", "🎮"), "roblox": ("5271490250332482041", "🎮")}
# Анимированные цветные значки сервисов — свой набор «Buddy — сервисы» (t.me/addemoji/BuddyServices_by_Buddy_steambot,
# владелец — хозяин ботов, исходники в previews/buddy-emoji): перед заголовком сообщений про игры и карты в обоих ботах,
# какой сервис человек пополнял, такой и значок. (Значки меню Steam-бота из набора Buddy_adaptive — одноцветные
# и без анимации, для рассылок не подходят.)
SERVICE_HEAD = dict(STEAM_HEAD, xbox=("5271553304747354624", "🎮"), nintendo=("5271751135235974124", "🎮"),
                    gplay=("5271681930427934435", "▶️"), netflix=("5271716805562377348", "🎬"),
                    spotify=("5271495425768071766", "🎧"))
# Gram-бот продаёт только Gram: любая кнопка — раздел покупки (MENU_BUY_TOPUP, справочник /api/agent/gram/guide).
GRAM_BUY = "MENU_BUY_TOPUP"
GRAM_HEAD = ("5305367315980781885", "💎")   # значок Gram, который выбрал владелец
BUTTON_STYLE = "success"                  # зелёная, как главные кнопки бота
# Анимированные эмодзи бота звёзд (constans.py и тексты бота). Обычный эмодзи в тексте рассылки уходит
# анимированным эмодзи бота — тем же, что в его сообщениях и меню. Пишем обычный — он же покажется там,
# где анимированный не виден (уведомления, старые приложения).
TEXT_EMOJI = {
    "⭐": "5435957248314579621",   # звезда у числа звёзд — как в «Повторить заказ» бота
    "👑": "5807868868886009920",   # Premium — как на кнопке Premium в меню; у группы premium — значок срока человека
    "🎁": "5280615440928758599",   # подарок — как в текстах бота
    "🔄": "5877410604225924969",   # повторить заказ
    "💎": "5771755323572359189",   # TON
    "🐻": "5967800016331346187",   # медведи
    "🎟": "5377599075237502153",   # билет розыгрыша
    "✅": "5260463209562776385",
    "⏳": "5451732530048802485",
}
EMOJI_RE = re.compile("(%s)️?" % "|".join(map(re.escape, TEXT_EMOJI)))
PREMIUM_EMOJI = TEXT_EMOJI["👑"]
# Premium на 3, 6 и 12 месяцев — свои значки из набора проекта (GiftsBuddy), как на кнопках сроков в боте.
PREMIUM_BY_MONTHS = {3: "5375455512894677387", 6: "5375081172135091610", 12: "5373294263876492320"}
STAR_ICON = "5958413064658228696"         # кнопка «Звёзды» в меню бота
MENU_ICON = "5960672896060756972"         # кнопка «Главное меню» бота
# Что человек купил последним в боте звёзд — от этого у групп rhythm и second текст и кнопка: звёзды, подарки или
# Gram (в боте — пополнение, раньше TON). Варианты с товаром уходят только тем, кто брал этот товар последним,
# и сравниваются только между собой. Остальные группы и варианты без товара — для всех.
PRODUCTS = {"stars": "звёзды", "gift": "подарки", "topup": "Gram", "games": "игры и карты"}
PRODUCT_GROUPS = ("rhythm", "second")
# В боте звёзд есть и свой раздел игр (Steam, App Store, PlayStation, Roblox и другие карты — заказы steam_orders):
# такие покупки — товар «games», в тексте {сервис} — что именно пополнял.
SERVICE_NAMES = {"steam": "Steam", "appstore": "App Store", "playstation": "PlayStation", "roblox": "Roblox",
                 "xbox": "Xbox", "gplay": "Google Play", "nintendo": "Nintendo", "netflix": "Netflix", "spotify": "Spotify"}
# Раздел Gram в боте звёзд выключен с 26.11.2026 — Gram продаёт отдельный Gram-бот: кнопка «Gram» в сообщении
# бота звёзд открывает его (ссылкой; кнопка в меню бота звёзд вела бы в выключенный раздел).
GRAM_BOT_URL = "https://t.me/Gram_buddy_bot"
# В Steam-боте так же: App Store, Steam, PlayStation, Roblox; остальные карты (Google Play, Xbox…) — «другое».
STEAM_PRODUCTS = {"appstore": "App Store", "steam": "Steam", "playstation": "PlayStation", "roblox": "Roblox",
                  "other": "другие карты"}
STEAM_PRODUCT_GROUPS = ("steam_rhythm", "steam_second")
PRODUCT_LABELS = dict(PRODUCTS, **STEAM_PRODUCTS)


def products_for(group):
    """Товары, для которых у группы бывают свои тексты: {} — тексты группы для всех."""
    if group == CART:
        return CART_PRODUCTS
    return PRODUCTS if group in PRODUCT_GROUPS else STEAM_PRODUCTS if group in STEAM_PRODUCT_GROUPS else {}
PRODUCT_ACTIONS = {"gift": ("GIFTS", ("6032937473162614352", "🎁")),          # кнопка «Подарки» в меню бота
                   "topup": (GRAM_BOT_URL, ("5771755323572359189", "💎")),     # Gram — теперь отдельный бот (ссылка)
                   "games": ("BACK", ("5960672896060756972", "⭐"))}           # игры — из главного меню бота
# Значок перед заголовком: у Gram — тот, что выбрал владелец; у подарков — значок того подарка, что человек дарил
# (каталог бота telegram_bot/models.py: номер подарка = qty его заказа).
PRODUCT_HEAD = {"gift": ("6032937473162614352", "🎁"), "topup": ("5305367315980781885", "🎁")}
GIFT_ICONS = {   # номер подарка → (анимированный значок или None, обычный эмодзи)
    1: ("5379850840691476775", "🧸"), 2: ("5226661632259691727", "🧸"), 3: ("5289761157173775507", "🧸"),
    4: ("5345935030143196497", "🎁"), 5: ("5317000922096769303", "🧸"), 6: ("5359736160224586485", "🧸"),
    7: ("5393309541620291208", "🧸"), 8: ("5224628072619216265", "🎁"), 20: ("5447213743417105726", "🧸"),
    9: (None, "💝"), 10: (None, "🧸"), 11: (None, "🎁"), 12: (None, "🌹"), 13: (None, "🎂"), 14: (None, "💐"),
    15: (None, "🚀"), 16: (None, "🏆"), 17: (None, "💍"), 18: (None, "💎"), 19: (None, "🍾"),
}


def head_icon(product, gift=None):
    """Что поставить перед заголовком текста для товара: RichText-кусок (анимированный значок или эмодзи) или None."""
    if product == "gift":
        try:
            custom, plain = GIFT_ICONS.get(int(gift), (None, None))
        except (TypeError, ValueError):
            custom, plain = None, None
        if custom:
            return _emoji(custom, plain)
        if plain:
            return plain
    if product in PRODUCT_HEAD:
        return _emoji(*PRODUCT_HEAD[product])
    return None
PRODUCT_TEXTS = {   # тем, кто брал подарки или Gram, — напоминаем и про остальное, что есть в Buddy
    ("rhythm", "gift"): ("Привет, {имя}!\nВ прошлый раз вы дарили подарок. Подарим ещё один? А ещё в Buddy есть звёзды, "
                         "Gram, Premium, гифт-карты, App Store и Steam.", "Выбрать подарок"),
    ("second", "gift"): ("Привет, {имя}!\nВ прошлый раз вы дарили подарок. Кроме подарков, в Buddy есть звёзды, Gram, "
                         "Premium, гифт-карты, App Store и Steam.", "Открыть Buddy"),
    ("rhythm", "topup"): ("Привет, {имя}!\nВ прошлый раз вы пополняли Gram. Повторим? А ещё в Buddy есть звёзды, Premium, "
                          "подарки, гифт-карты, App Store и Steam.", "Пополнить Gram"),
    ("second", "topup"): ("Привет, {имя}!\nВ прошлый раз вы пополняли Gram. Кроме Gram, в Buddy есть звёзды, Premium, "
                          "подарки, гифт-карты, App Store и Steam.", "Открыть Buddy"),
    # Игры и карты в боте звёзд: {сервис} — что пополнял (Steam, App Store, Roblox…), кнопка — главное меню бота.
    ("rhythm", "games"): ("Привет, {имя}!\nВ прошлый раз вы пополняли {сервис}. Повторим? А ещё в Buddy есть звёзды, "
                          "Premium, подарки и другие карты.", "Открыть Buddy"),
    ("second", "games"): ("Привет, {имя}!\nВ прошлый раз вы пополняли {сервис}. Кроме игр и карт, в Buddy есть звёзды, "
                          "Premium и подарки.", "Открыть Buddy"),
    # Бросил оплату: ровно про то, что выбирал (видел обычную цену звёзд — текст группы, с каналом скидки).
    ("cart", "stars"): ("Привет, {имя}!\nВы выбирали **{что}**, но не оплатили. Оплатить можно за минуту.", "Купить звёзды"),
    ("cart", "premium"): ("Привет, {имя}!\nВы выбирали **{что}**, но не оплатили. Оформить можно за минуту.",
                          "Оформить Premium"),
    ("cart", "gift"): ("Привет, {имя}!\nВы выбирали подарок, но не оплатили. Выбрать и оплатить можно за минуту.",
                       "Выбрать подарок"),
    ("cart", "bear"): ("Привет, {имя}!\nВы выбирали **{что}**, но не оплатили. За первую покупку мы подарим вам медведя "
                       "в Telegram.", "Купить и получить медведя"),
    # Steam-бот: «пора пополнить» — повторить то же; «вторая покупка» — что ещё можно пополнить в этом боте.
    ("steam_rhythm", "appstore"): ("Привет, {имя}!\nВ прошлый раз вы пополняли App Store. Повторим?", "Пополнить App Store"),
    ("steam_rhythm", "steam"): ("Привет, {имя}!\nВ прошлый раз вы пополняли Steam. Повторим?", "Пополнить Steam"),
    ("steam_rhythm", "playstation"): ("Привет, {имя}!\nВ прошлый раз вы пополняли PlayStation. Повторим?",
                                      "Пополнить PlayStation"),
    ("steam_rhythm", "roblox"): ("Привет, {имя}!\nВ прошлый раз вы пополняли Roblox. Повторим?", "Пополнить Roblox"),
    ("steam_second", "appstore"): ("Привет, {имя}!\nВ прошлый раз вы пополняли App Store. Кроме App Store, в Buddy можно "
                                   "пополнить Steam, PlayStation, Roblox, Xbox и Google Play.", "Открыть Buddy"),
    ("steam_second", "steam"): ("Привет, {имя}!\nВ прошлый раз вы пополняли Steam. Кроме Steam, в Buddy можно "
                                "пополнить App Store, PlayStation, Roblox, Xbox и Google Play.", "Открыть Buddy"),
    ("steam_second", "playstation"): ("Привет, {имя}!\nВ прошлый раз вы пополняли PlayStation. Кроме PlayStation, в Buddy "
                                      "можно пополнить Steam, App Store, Roblox, Xbox и Google Play.", "Открыть Buddy"),
    ("steam_second", "roblox"): ("Привет, {имя}!\nВ прошлый раз вы пополняли Roblox. Кроме Roblox, в Buddy можно "
                                 "пополнить Steam, App Store, PlayStation, Xbox и Google Play.", "Открыть Buddy"),
}
# Прошлые версии этих текстов → нынешние (с надписью кнопки), пока они никому не уходили.
PRODUCT_EARLIER = {
    ("rhythm", "gift"): ("Привет, {имя}!\nВ прошлый раз вы дарили подарок. Подарим ещё один?",),
    ("second", "gift"): ("Привет, {имя}!\nСпасибо за первый подарок через Buddy! Следующий можно выбрать за минуту.",),
    ("rhythm", "topup"): ("Привет, {имя}!\nВ прошлый раз вы пополняли Gram. Повторим?",),
    ("second", "topup"): ("Привет, {имя}!\nСпасибо, что пополнили Gram через Buddy! В следующий раз это займёт минуту.",),
}


def last_product(product, bot="stars"):
    """Товар последней покупки для выбора текста: в боте звёзд — звёзды, подарки, Gram, Premium или «другое»;
    в Steam-боте — App Store, Steam, PlayStation, Roblox или «другое»."""
    if bot == "steam":
        return product if product in STEAM_PRODUCTS else "other"
    if product in SERVICE_NAMES:
        return "games"
    return product if product in PRODUCTS or product == "premium" else "other"


# Значки, которые выбрал владелец, — в начале заголовка. У рассылок Premium — своя звезда; у рассылок про звёзды
# (rhythm, second) — звезда «Купить ещё звёзды» бота (BUY_STAR_EMOJI_ID). Раз звезда уже в заголовке, ⭐ из их
# текста убираем (HEAD_ONLY): один значок дважды не ставим.
BUY_STAR = ("6005661956931850799", "⭐")
PREMIUM_STAR = ("6136464120779638846", "⭐")
HEAD_EMOJI = {"premium": PREMIUM_STAR, "premium_gift": PREMIUM_STAR, "rhythm": BUY_STAR, "second": BUY_STAR,
              "first": BUY_STAR}
HEAD_ONLY = {"rhythm": "⭐", "second": "⭐"}
NAME_MAX = 24
NAME_OK = re.compile(r"[^\W\d_]", re.U)  # в имени должна быть хоть одна буква
NAME_SAFE = re.compile(r"[^\w\s'’-]", re.U)
KNOWN = ("звёзды", "дата", "имя", "gram", "сервис", "что")
OWN_PLACEHOLDER = {"дата": ("premium",), "звёзды": ("rhythm", "second"),   # чья подстановка: у других групп её нет
                   "сервис": ("rhythm", "second"), "gram": ("gram_rhythm", "gram_second", "gram_away"),
                   "что": ("cart",)}
OWN_WHERE = {"дата": "у группы «Кончается Premium»", "звёзды": "у групп «Пора пополнить» и «Вторая покупка» бота звёзд",
             "сервис": "у групп «Пора пополнить» и «Вторая покупка» бота звёзд (для игр и карт)",
             "gram": "у групп Gram-бота", "что": "у группы «Бросил оплату»"}

# Сроки по группам: (метка, значение). premium — за сколько дней до конца Premium; premium_gift — дней после
# покупки своего Premium; rhythm — во сколько раз пауза длиннее обычной; second — дней после единственной
# покупки; lapsing — дней без покупок; dormant и away — раз в сколько дней пробовать вернуть.
ARMS = {
    "premium": (("3", 3), ("1", 1)),
    "premium_gift": (("7", 7), ("14", 14), ("30", 30)),
    "rhythm": (("1.25", 1.25), ("1.5", 1.5), ("2", 2.0)),
    "second": (("10", 10), ("14", 14), ("21", 21)),
    "lapsing": (("60", 60), ("75", 75)),
    "dormant": (("30", 30), ("60", 60)),          # раз в сколько дней пробовать вернуть тех, кто ушёл давно
}
CLASSIC = {"premium": "3", "premium_gift": "14", "rhythm": "1.5", "second": "14", "lapsing": "60",
           "dormant": "60"}   # без подбора
ARM_TITLES = {"premium": "за {} дн. до конца Premium", "premium_gift": "через {} дн. после покупки Premium",
              "rhythm": "пауза в {} раза дольше обычной", "second": "через {} дн. после покупки",
              "lapsing": "на {}-й день без покупок", "dormant": "раз в {} дней"}
# У ботов Steam и Gram групп три: пора пополнить, вторая покупка и «давно не покупали» (от 2 месяцев, раз в 30
# или 60 дней) — покупателей у них меньше, 2–3 месяца и «давно ушли» не делим. Сроки — как у тех же групп звёзд.
for _bot in ("steam", "gram"):
    for _base, _like in (("rhythm", "rhythm"), ("second", "second"), ("away", "dormant")):
        ARMS[_bot + "_" + _base] = ARMS[_like]
        CLASSIC[_bot + "_" + _base] = CLASSIC[_like]
        ARM_TITLES[_bot + "_" + _base] = ARM_TITLES[_like]
# Часов после брошенного экрана оплаты. 15 минут — вместо напоминания самого бота «Осталось N минут» (его
# отключают): если бот этому экрану всё же напомнил, ранний срок не используем (не два напоминания подряд).
ARMS[CART] = (("0.25", 0.25), ("2", 2), ("24", 24))
CLASSIC[CART] = "2"
ARM_TITLES[CART] = "через {} ч после брошенной оплаты"
ARM_NAMES = {(CART, "0.25"): "через 15 мин после брошенной оплаты"}   # где «0,25 ч» читается хуже
# Новички: через сколько дней после первого запуска бота написать (покупают почти только в первые сутки).
for _key in FIRST_GROUPS:
    ARMS[_key] = (("1", 1), ("3", 3))
    CLASSIC[_key] = "1"
    ARM_TITLES[_key] = "через {} дн. после первого запуска бота"

SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_variants(
  id INTEGER PRIMARY KEY, grp TEXT NOT NULL, text TEXT NOT NULL, button TEXT NOT NULL,
  status TEXT NOT NULL, source TEXT NOT NULL, why TEXT, created TEXT NOT NULL, decided TEXT, product TEXT);
CREATE TABLE IF NOT EXISTS wb_journal(at TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS wb_journal_at ON wb_journal(at);
"""
VARIANT_COLUMNS = {"product": "TEXT"}   # для старых баз: у варианта — товар (NULL — для всех)
WINBACK_COLUMNS = {"arm": "TEXT", "variant": "INTEGER", "params": "TEXT", "error": "TEXT", "tries": "INTEGER",
                   "fresh": "INTEGER", "hour": "TEXT", "hour_arm": "TEXT", "skipped": "INTEGER"}
# Время отправки — у каждого своё: в тот час, когда он обычно платит (по всем его покупкам во всех ботах), — значит,
# в это время он, скорее всего, свободен. Чтобы видеть, что это работает, часть людей (не меньше ARM_FLOOR) получает
# сообщение «как раньше», в 17:00; доли «своё время» / «в 17:00» система пересчитывает сама по приросту к контролю
# (у контроля тоже есть свой час). Купил после выбора и до своего часа — не пишем и не считаем ни там, ни там
# (skipped=1): он и так вернулся. Старые выборы без часа — как раньше, 17.
HOURS = (("own", "в своё время: когда обычно платит"), ("17", "всем в 17:00, как раньше"))
HOUR_DEFAULT = "17"
HOUR_START = {"own": 0.85, "17": 0.15}     # пока итогов нет: почти всем — своё время, остальным — для сравнения
HOUR_MIN_SENT = 300                        # меньше стольких закрытых отправок — доли не трогаем
QUIET_FROM, QUIET_UNTIL = 23, 10           # ночью не пишем: позднюю «свою» покупку ловим в 22:00, раннюю — в 10:00


def send_hour(hours, last_hour=None):
    """Свой час человека: в какой час он чаще всего платил (соседние часы помогают: 20 и 21 — одна привычка),
    при равенстве — час последней покупки; ночью не пишем (QUIET_FROM…QUIET_UNTIL). hours — {час: покупок}."""
    if not hours:
        return int(HOUR_DEFAULT)
    score = {h: hours.get(h, 0) + 0.5 * (hours.get((h - 1) % 24, 0) + hours.get((h + 1) % 24, 0)) for h in range(24)}
    best = max(score.values())
    tops = [h for h in range(24) if score[h] == best and hours.get(h)]
    h = last_hour if last_hour in tops else (tops[0] if tops else max(hours, key=hours.get))
    if h >= QUIET_FROM or h < 2:
        return QUIET_FROM - 1
    return max(h, QUIET_UNTIL)
OFF_MIN_GAP = 0.005        # и только если он хуже лучшего хотя бы на полпроцента — мелкую разницу не трогаем
# Тексты без {звёзды} — для тех, у кого прошлая покупка была не звёздами (иначе им нечего подставить).
# Появляются «на проверке».
GENERIC = {
    "rhythm": ("Привет, {имя}!\nЗвёзды закончились? Пополнить можно за минуту.",
               "Купить звёзды"),
    "second": ("Привет, {имя}!\nСпасибо, что выбрали Buddy! Кроме звёзд, у нас есть Gram, Premium, подарки, Steam и гифт-карты.",
               "Открыть Buddy"),
}
# Первые тексты групп. Коротко и просто: заголовок — только приветствие «Привет, {имя}!», ниже одна-две
# короткие фразы, у каждой группы своя: Premium — когда кончается; пора пополнить — сколько брал; вторая
# покупка — спасибо; давно не виделись — что ещё есть в Buddy, кроме звёзд; давно ушли — «Buddy на месте» со всеми продуктами. Те же, что в winback.GROUPS.
_NOW = {
    "premium": "Привет, {имя}!\nВаш Premium закончится **{дата}**. Продлим?",
    "rhythm": "Привет, {имя}!\nВ прошлый раз вы брали **{звёзды}**. Повторим?",
    "second": "Привет, {имя}!\nСпасибо за первую покупку! Повторить заказ на **{звёзды}** можно одной кнопкой.",
    "lapsing": "Привет, {имя}!\nКроме звёзд, в Buddy есть Gram, Premium, подарки, Steam и гифт-карты. Покупать их можно так же быстро, как звёзды.",
    "dormant": "Привет, {имя}!\nДавно вас не было. Если понадобятся звёзды, Gram, Premium, подарки, Steam или гифт-карты, Buddy на месте.",
    # У кого свой Premium ещё долго: предложить подарить его другу (кнопка «Подарить» раздела Premium).
    "premium_gift": "Привет, {имя}!\nPremium можно подарить другу или близким. Нужен только их ник в Telegram.",
    # Steam-бот: у групп «пора пополнить» и «вторая покупка» это текст для «других карт» (Google Play, Xbox…),
    # у App Store, Steam, PlayStation и Roblox свои (PRODUCT_TEXTS).
    "steam_rhythm": "Привет, {имя}!\nВ прошлый раз вы брали подарочную карту. Повторим?",
    "steam_second": "Привет, {имя}!\nКроме подарочных карт, в Buddy можно пополнить Steam, App Store, PlayStation "
                    "и Roblox.",
    "steam_away": "Привет, {имя}!\nДавно вас не было. Если понадобится пополнить Steam, App Store, PlayStation или Roblox, "
                  "Buddy на месте.",
    "gram_rhythm": "Привет, {имя}!\nВ прошлый раз вы брали **{gram}**. Повторим?",
    "gram_second": "Привет, {имя}!\nНужно ещё Gram? Купить можно за минуту, прямо в Telegram.",
    "gram_away": "Привет, {имя}!\nДавно вас не было. Если понадобится Gram, Buddy на месте.",
    # Новички: заходили в бота и ничего не купили — что здесь есть и что это быстро.
    "first": "Привет, {имя}!\nВы заглядывали в Buddy. Звёзды, Premium и подарки здесь можно купить за минуту.",
    "steam_first": "Привет, {имя}!\nВы заглядывали в Buddy. Пополнить Steam, App Store, PlayStation или Roblox можно "
                   "прямо здесь.",
    "gram_first": "Привет, {имя}!\nВы заглядывали в Buddy. Gram можно купить прямо здесь, от 1 до 100 за раз.",
    # Бросил оплату, видел обычную цену: с подпиской на канал дешевле (кнопка подписки — сама, см. rich_message).
    "cart": "Привет, {имя}!\nВы выбирали **{что}**, но не оплатили. Подпишитесь на наш канал, и звёзды будут дешевле.",
}
# Ещё варианты новых групп сразу на проверку: сравнивать есть с чем с первого дня.
EXTRA = {
    "premium_gift": (("Привет, {имя}!\nКому из друзей пригодился бы Premium? Подарить его можно прямо в Buddy.",
                      "Подарить Premium", "второй текст: вопрос вместо подсказки"),),
    "first": (("Привет, {имя}!\nНужны звёзды? В Buddy их можно купить за минуту, прямо в Telegram.",
               "Купить звёзды", "второй текст: сразу про звёзды, кнопка — покупка звёзд"),),
}
# Прошлые версии первых текстов → нынешние, пока они никому не уходили.
_EARLIER = {
    _NOW["premium"]: (
        "Ваш Telegram Premium закончится {дата}. Продлить можно за минуту, как в прошлый раз.",
        "Ваш Telegram Premium закончится **{дата}**. Продлить можно за минуту, как в прошлый раз.",
        "{имя}, ваш Telegram Premium закончится **{дата}**. Продлить можно за минуту, как в прошлый раз.",
        "Привет, {имя}!\nВаш Telegram Premium 👑 закончится **{дата}**. Продлить можно за минуту, как в прошлый раз.",
        "Привет, {имя}!\nВаш Telegram Premium закончится **{дата}**. Продлить можно за минуту, как в прошлый раз.",
        "{имя}, Premium заканчивается {дата}\nПродлите заранее, и эмодзи-статус, расшифровка голосовых и другие возможности Premium останутся с вами.",
    ),
    _NOW["rhythm"]: (
        "Привет! Звёзды ещё остались? 😉 Повторить прошлый заказ — {звёзды} ⭐ — можно в одно касание.",
        "Привет! Звёзды ещё остались? 😉 Повторить прошлый заказ — **{звёзды} ⭐** — можно в одно касание.",
        "Привет, {имя}! Звёзды ещё остались? 😉 Повторить прошлый заказ — **{звёзды} ⭐** — можно в одно касание.",
        "Привет, {имя}!\nЗвёзды ещё остались? 😉 Повторить прошлый заказ 🔄 — **{звёзды} ⭐** — можно в одно касание.",
        "Привет, {имя}!\nЗвёзды ещё остались? 😉 Повторить прошлый заказ 🔄 — **{звёзды}** — можно в одно касание.",
        "Привет, {имя}!\nЗвёзды ещё остались? 😉 Повторить прошлый заказ на **{звёзды}** можно в одно касание.",
        "{имя}, пора пополнить звёзды?\nВ прошлый раз вы брали **{звёзды}**. Повторим?",
    ),
    _NOW["second"]: (
        "Спасибо, что выбрали нас! Когда снова понадобятся звёзды — {звёзды} ⭐ в одно касание, как в прошлый раз.",
        "Спасибо, что выбрали нас! Когда снова понадобятся звёзды — **{звёзды} ⭐** в одно касание, как в прошлый раз.",
        "{имя}, спасибо, что выбрали нас! Когда снова понадобятся звёзды — **{звёзды} ⭐** в одно касание, как в прошлый раз.",
        "{имя}, спасибо, что выбрали нас!\nКогда снова понадобятся звёзды — **{звёзды} ⭐** в одно касание, как в прошлый раз.",
        "{имя}, спасибо, что выбрали нас!\nКогда снова понадобятся звёзды — **{звёзды}** в одно касание, как в прошлый раз.",
        "{имя}, спасибо, что выбрали нас!\nКогда снова понадобятся звёзды, повторить заказ на **{звёзды}** можно в одно касание.",
        "{имя}, спасибо за первую покупку!\nСледующий заказ на **{звёзды}** можно повторить одной кнопкой.",
    ),
    _NOW["lapsing"]: (
        "Привет, {имя}!\nВ Buddy теперь есть Premium, подарки, Gram и Steam.",
        "Давно не виделись! Звёзды, Premium и подарки — всё так же быстро, в пару касаний.",
        "**Давно не виделись!** Звёзды, Premium и подарки — всё так же быстро, в пару касаний.",
        "{имя}, **давно не виделись!** Звёзды, Premium и подарки — всё так же быстро, в пару касаний.",
        "{имя}, давно не виделись!\nЗвёзды ⭐, Premium 👑 и подарки 🎁 — **всё так же быстро**, в пару касаний.",
        "{имя}, давно не виделись!\nЗвёзды ⭐, Premium 👑 и подарки 🎁 у нас по-прежнему **быстро и в пару касаний**.",
        "{имя}, в Buddy теперь не только звёзды\nМожно купить Premium, подарки и Gram, а ещё пополнить Steam.",
    ),
    _NOW["dormant"]: (
        "Привет, {имя}!\nДавно вас не было. Buddy на месте, если понадобятся звёзды.",
        "Давно вас не было! 👋 **Звёзды, Premium и подарки** — по-прежнему быстро и в пару касаний. Заглянете?",
        "{имя}, давно вас не было! 👋 **Звёзды, Premium и подарки** — по-прежнему быстро и в пару касаний. Заглянете?",
        "{имя}, давно вас не было! 👋\n**Звёзды ⭐, Premium 👑 и подарки 🎁** — по-прежнему быстро и в пару касаний. Заглянете?",
        "{имя}, давно вас не было! 👋\n**Звёзды ⭐, Premium 👑 и подарки 🎁** у нас по-прежнему быстро и в пару касаний. Заглянете?",
        "{имя}, давно не заходили\nЕсли снова понадобятся звёзды или Premium, Buddy на месте.",
    ),
    GENERIC["rhythm"][0]: (
        "Привет! Звёзды ещё остались? 😉 Пополнить можно в одно касание — как в прошлый раз.",
        "Привет! **Звёзды ещё остались?** 😉 Пополнить можно в одно касание — как в прошлый раз.",
        "Привет, {имя}! **Звёзды ещё остались?** 😉 Пополнить можно в одно касание — как в прошлый раз.",
        "Привет, {имя}!\n**Звёзды ⭐ ещё остались?** Пополнить можно в одно касание — как в прошлый раз.",
        "Привет, {имя}!\n**Звёзды ещё остались?** Пополнить можно в одно касание — как в прошлый раз.",
        "Привет, {имя}!\n**Звёзды ещё остались?** Пополнить можно в одно касание, как в прошлый раз.",
        "{имя}, звёзды ещё остались?\nЕсли закончились, пополнить можно за минуту.",
    ),
    GENERIC["second"][0]: (
        "Привет, {имя}!\nСпасибо, что выбрали Buddy! Звёзды можно купить за минуту.",
        "Спасибо, что выбрали нас! Когда снова понадобятся звёзды — всё так же быстро, в пару касаний.",
        "Спасибо, что выбрали нас! Когда снова понадобятся звёзды — **всё так же быстро**, в пару касаний.",
        "{имя}, спасибо, что выбрали нас! Когда снова понадобятся звёзды — **всё так же быстро**, в пару касаний.",
        "{имя}, спасибо, что выбрали нас!\nКогда снова понадобятся звёзды ⭐ — **всё так же быстро**, в пару касаний.",
        "{имя}, спасибо, что выбрали нас!\nКогда снова понадобятся звёзды — **всё так же быстро**, в пару касаний.",
        "{имя}, спасибо, что выбрали нас!\nКогда снова понадобятся звёзды, купить их можно **так же быстро**, в пару касаний.",
        "{имя}, спасибо, что выбрали Buddy!\nКогда понадобятся звёзды, купить их можно за минуту.",
    ),
}
PLAIN_BEFORE = {old: new for new, olds in _EARLIER.items() for old in olds}
# Надписи кнопок прошлых версий → нынешние (у первых текстов, пока они никому не уходили).
BUTTON_BEFORE = {"Открыть магазин": "Открыть Buddy"}


def unit(uid, salt):
    """Число от 0 до 1 из ID и «соли» — одинаковое при каждом пересчёте."""
    digest = hashlib.sha256(("%s:%s" % (salt, uid)).encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2 ** 64


def by_weight(u, weights):
    """Ключ, на который выпадает u при этих долях (словарь ключ → доля; порядок ключей — как в словаре)."""
    total = sum(weights.values())
    if total <= 0:
        return None
    acc = 0.0
    for key, w in weights.items():
        acc += w / total
        if u < acc:
            return key
    return list(weights)[-1]


def placeholders(text):
    return set(PLACEHOLDER.findall(text))


def clean_name(name):
    """Имя для обращения: первое слово имени из профиля, без эмодзи и значков («Дмитрий Мартынов» → «Дмитрий»);
    нет букв — None (обращаемся без имени)."""
    if not isinstance(name, str):
        return None
    words = [w for w in NAME_SAFE.sub("", name).split() if NAME_OK.search(w)]
    return words[0][:NAME_MAX] if words else None


def _without_name(text):
    """Имени нет — убираем обращение аккуратно: «{имя}, привет» → «Привет», «Привет, {имя}!» → «Привет!»."""
    if text.startswith("{имя}"):
        rest = re.sub(r"^\{имя\}[,!]?[ \t]*", "", text)
        return rest[:1].upper() + rest[1:]
    return re.sub(r",?[ \t]*\{имя\}", "", text)


def fill(text, params):
    """Текст с подставленными значениями; None — если чего-то не хватает этому человеку
    (кроме имени: без него обращение просто убирается)."""
    params = params or {}
    if "{имя}" in text and not params.get("имя"):
        text = _without_name(text)
    need = placeholders(text)
    if any(not params.get(name) for name in need):
        return None
    return PLACEHOLDER.sub(lambda m: str(params[m.group(1)]), text)


def _emoji(emoji_id, alt):
    return {"type": "custom_emoji", "custom_emoji_id": emoji_id, "alternative_text": alt}


def premium_icon(months):
    """Значок Premium человека: срок 3, 6 или 12 месяцев — свой, иначе общий значок Premium бота."""
    try:
        return PREMIUM_BY_MONTHS.get(int(months), PREMIUM_EMOJI)
    except (TypeError, ValueError):
        return PREMIUM_EMOJI


def _emojis(text, table):
    """Обычный текст; ⭐ 👑 🎁 🔄 и др. — анимированными эмодзи бота (table: эмодзи → номер анимированного)."""
    out, pos = [], 0
    for m in EMOJI_RE.finditer(text):
        if m.start() > pos:
            out.append(text[pos:m.start()])
        char = m.group(1)
        out.append(_emoji(table[char], char))
        pos = m.end()
    if pos < len(text):
        out.append(text[pos:])
    return out


def rich_text(line, table=None):
    """Строка в RichText: как есть, **так** — жирным, эмодзи — анимированными эмодзи бота (table — какими;
    по умолчанию TEXT_EMOJI). Разметку строят только эти правила (это не HTML): ни имя из профиля, ни текст
    варианта не могут добавить свою."""
    table = table or TEXT_EMOJI
    parts, pos = [], 0
    for m in BOLD.finditer(line):
        parts += _emojis(line[pos:m.start()], table)
        parts.append({"type": "bold", "text": _emojis(m.group(1), table)})
        pos = m.end()
    return parts + _emojis(line[pos:], table)


def emoji_ids(rich):
    """Номера анимированных эмодзи в RichText, блоках или целом сообщении (как ушло или как вернул Telegram)."""
    if isinstance(rich, dict):
        found = [rich["custom_emoji_id"]] if rich.get("type") == "custom_emoji" and rich.get("custom_emoji_id") else []
        return found + [i for value in rich.values() for i in emoji_ids(value)]
    if isinstance(rich, list):
        return [i for item in rich for i in emoji_ids(item)]
    return []


def bot_callback(bot, label, product=None):
    """Кнопка ботов Steam и Gram: раздел товара человека; «Открыть Buddy» и «другие карты» — главное меню."""
    if bot == "gram":
        return GRAM_BUY
    if label.strip() == "Открыть Buddy":
        return STEAM_MENU
    return STEAM_ACTIONS.get(product, STEAM_MENU)


def button(group, label, premium=PREMIUM_EMOJI, bare=False, product=None):
    """Кнопка внутри сообщения — как в меню бота: нажатие сразу открывает раздел (Premium, звёзды или меню).
    Значок — как у той же кнопки в боте: Premium, «Повторить», «Звёзды», «Главное меню». bare — без значка:
    в сообщении один значок, и если анимированный эмодзи уже есть в тексте, на кнопке его не ставим.
    У ботов Steam и Gram кнопка всегда без значка: значок товара — в заголовке."""
    bot = bot_of(group)
    if bot != "stars":
        return {"text": label, "style": BUTTON_STYLE, "callback_data": bot_callback(bot, label, product)}
    if group == CART and label.strip() != "Открыть Buddy":
        return {"text": label, "style": BUTTON_STYLE, "callback_data": CART_ACTIONS.get(product, "MENU_BUY_SELF")}
    action = ACTIONS.get(group, "shop")
    if label.strip() == "Открыть Buddy":           # кнопка про все продукты — главное меню бота
        action, product = "shop", None
    callback = PRODUCT_ACTIONS[product][0] if product in PRODUCT_ACTIONS else BUTTONS[action]
    # Раздел другого бота (Gram) — ссылкой на него; раздел этого бота — callback, как кнопка его меню.
    target = {"url": callback} if callback.startswith("https://") else {"callback_data": callback}
    if bare:
        return dict({"text": label, "style": BUTTON_STYLE}, **target)
    if product in PRODUCT_ACTIONS:
        icon = _emoji(*PRODUCT_ACTIONS[product][1])
    elif action in ("premium", "premium_gift"):
        icon = _emoji(premium, "👑")
    elif action == "stars":
        icon = _emoji(TEXT_EMOJI["🔄"], "🔄") if label.lower().startswith("повтор") else _emoji(STAR_ICON, "⭐")
    else:
        icon = _emoji(MENU_ICON, "⭐")
    return dict({"text": [icon, " " + label], "style": BUTTON_STYLE}, **target)


HEADING_SIZE = 2                          # заголовок-приветствие: 1 — самый крупный, 6 — самый мелкий


def service_icon(product, card):
    """Значок сервиса перед заголовком: по товару варианта (App Store, Steam…), а у «других карт» и игр бота
    звёзд — по тому, что человек пополнял (card: steam, appstore, gplay…)."""
    key = product if product in SERVICE_HEAD else card
    return _emoji(*SERVICE_HEAD[key]) if key in SERVICE_HEAD else None


def rich_message(text, group, label, months=None, product=None, gift=None, card=None):
    """InputRichMessage: первая строка — заголовок («Привет, Аня!»), если строк больше одной; остальные —
    абзацы; в конце — кнопка раздела в самом сообщении. У группы со своим значком (HEAD_EMOJI) он стоит
    в начале заголовка, а такой же эмодзи из текста убирается (HEAD_ONLY). Анимированный эмодзи есть в тексте
    (или в заголовке) — кнопка без значка. months — срок Premium человека: от него значок 👑 в тексте и на кнопке."""
    premium = premium_icon(months)
    table = dict(TEXT_EMOJI, **{"👑": premium})
    bot = bot_of(group)
    if bot == "steam" or product == "games":   # значок сервиса: App Store, Steam, PlayStation, Roblox, Google Play…
        head = service_icon(product, card)
    elif group == CART:                         # бросил оплату: медведь, звезда, звезда Premium или значок подарка
        head = _emoji(*BEAR_HEAD) if product == "bear" else head_icon("gift", gift) if product == "gift" else \
            _emoji(*(PREMIUM_STAR if product == "premium" else BUY_STAR))
    elif bot == "gram":
        head = _emoji(*GRAM_HEAD)
    else:
        head = head_icon(product, gift) if product in PRODUCT_ACTIONS else \
            (_emoji(*HEAD_EMOJI[group]) if group in HEAD_EMOJI else None)
    if group in HEAD_ONLY and product not in PRODUCT_ACTIONS:
        text = re.sub("[ \t]*%s\ufe0f?" % re.escape(HEAD_ONLY[group]), "", text)
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    blocks = [{"type": "paragraph", "text": rich_text(line, table)} for line in lines]
    if len(blocks) > 1:
        blocks[0] = {"type": "heading", "text": rich_text(lines[0], table), "size": HEADING_SIZE}
    if head and blocks:
        blocks[0] = dict(blocks[0], text=[head, " "] + blocks[0]["text"])
    buttons = [button(group, label, premium, bare=bool(head or emoji_ids(blocks)), product=product)]
    if group == CART and product == "bear" and label.strip() != "Открыть Buddy":   # раздел того, что выбирал
        buttons[0] = dict(buttons[0], callback_data=CART_ACTIONS.get(card, "MENU_BUY_SELF"))
    if group == CART and product == "stars_regular":     # сначала подписаться (звёзды дешевле), потом купить заново
        buttons.insert(0, {"text": CHANNEL_BUTTON, "style": "primary", "url": CHANNEL_URL})
    blocks.append({"type": "buttons", "buttons": buttons})
    return {"blocks": blocks, "skip_entity_detection": True}


def check_variant(group, text, button):
    """Причина, по которой вариант принять нельзя (None — можно)."""
    if group not in ARMS:
        return "нет такой группы"
    if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
        return "текст пустой или длиннее %d знаков" % TEXT_MAX
    if not isinstance(button, str) or not button.strip() or len(button) > BUTTON_MAX:
        return "надпись кнопки пустая или длиннее %d знаков" % BUTTON_MAX
    if "*" in button or "{" in button:
        return "на кнопке не нужны ** и подстановки"
    unknown = placeholders(text) - set(KNOWN)
    if unknown:
        return "непонятные подстановки: " + ", ".join("{%s}" % u for u in sorted(unknown))
    for name in sorted(placeholders(text) & set(OWN_PLACEHOLDER)):
        if group not in OWN_PLACEHOLDER[name]:
            return "{%s} есть только %s" % (name, OWN_WHERE[name])
    return None


# ---- варианты ----

def seed(db, groups, now):
    """Первые варианты — тексты групп из winback.GROUPS (если вариантов у группы ещё нет)."""
    for old, new in PLAIN_BEFORE.items():
        db.execute("UPDATE wb_variants SET text=? WHERE source='base' AND text=? AND id NOT IN "
                   "(SELECT variant FROM winback WHERE variant IS NOT NULL AND sent IS NOT NULL)", (new, old))
    for grp, (text, label) in GENERIC.items():
        db.execute("UPDATE wb_variants SET button=? WHERE source='base' AND grp=? AND text=? AND button<>? AND id NOT IN "
                   "(SELECT variant FROM winback WHERE variant IS NOT NULL AND sent IS NOT NULL)", (label, grp, text, label))
    for old, new in BUTTON_BEFORE.items():
        db.execute("UPDATE wb_variants SET button=? WHERE source='base' AND button=? AND id NOT IN "
                   "(SELECT variant FROM winback WHERE variant IS NOT NULL AND sent IS NOT NULL)", (new, old))
    for g in groups:
        if not db.execute("SELECT 1 FROM wb_variants WHERE grp=? LIMIT 1", (g["key"],)).fetchone():
            if g.get("new"):                 # новая группа — её первый текст ждёт «Одобрить», как любой новый
                db.execute("INSERT INTO wb_variants(grp,text,button,status,source,why,created) "
                           "VALUES(?,?,?,'pending','base','первый текст новой группы',?)", (g["key"], g["text"], g["button"], now))
                for text, label, why in EXTRA.get(g["key"], ()):
                    db.execute("INSERT INTO wb_variants(grp,text,button,status,source,why,created) "
                               "VALUES(?,?,?,'pending','base',?,?)", (g["key"], text, label, why, now))
                continue
            db.execute("INSERT INTO wb_variants(grp,text,button,status,source,why,created,decided) "
                       "VALUES(?,?,?,'active','base','первый текст группы',?,?)", (g["key"], g["text"], g["button"], now, now))
            if g["key"] in GENERIC:
                db.execute("INSERT INTO wb_variants(grp,text,button,status,source,why,created) VALUES(?,?,?,'pending','base',?,?)",
                           (g["key"], GENERIC[g["key"]][0], GENERIC[g["key"]][1],
                            "без {звёзды}: для тех, кто в прошлый раз брал не звёзды — иначе им писать нечем", now))
    # Тексты про звёзды — «для звёзд»; для тех, кто брал последним подарки или Gram, — свои (ждут «Одобрить»).
    db.execute("UPDATE wb_variants SET product='stars' WHERE source='base' AND product IS NULL AND grp IN (%s)"
               % ",".join("?" * len(PRODUCT_GROUPS)), PRODUCT_GROUPS)
    db.execute("UPDATE wb_variants SET product='stars_regular' WHERE source='base' AND product IS NULL AND grp=?", (CART,))
    # У Steam-бота первый текст групп «пора пополнить» и «вторая покупка» — для «других карт».
    db.execute("UPDATE wb_variants SET product='other' WHERE source='base' AND product IS NULL AND grp IN (%s)"
               % ",".join("?" * len(STEAM_PRODUCT_GROUPS)), STEAM_PRODUCT_GROUPS)
    for (grp, product), (text, label) in PRODUCT_TEXTS.items():
        for old in PRODUCT_EARLIER.get((grp, product), ()):
            db.execute("UPDATE wb_variants SET text=?, button=? WHERE grp=? AND product=? AND source='base' AND text=? "
                       "AND id NOT IN (SELECT variant FROM winback WHERE variant IS NOT NULL AND sent IS NOT NULL)",
                       (text, label, grp, product, old))
        if not db.execute("SELECT 1 FROM wb_variants WHERE grp=? AND product=? LIMIT 1", (grp, product)).fetchone():
            db.execute("INSERT INTO wb_variants(grp,text,button,status,source,why,created,product) "
                       "VALUES(?,?,?,'pending','base',?,?,?)",
                       (grp, text, label, ("бросил оплату: " + CART_PRODUCTS[product]) if grp == CART
                        else "для тех, кто в последний раз брал " + PRODUCT_LABELS[product], now, product))


def variants(db, statuses=("active",)):
    marks = ",".join("?" * len(statuses))
    return [dict(zip(("id", "grp", "text", "button", "status", "source", "why", "created", "decided", "product"), r))
            for r in db.execute("SELECT id, grp, text, button, status, source, why, created, decided, product FROM wb_variants "
                                "WHERE status IN (%s) ORDER BY id" % marks, statuses)]


def propose(db, group, text, button, why, source, now, product=None):
    """Новый вариант на проверку (product — для кого: в группах rhythm и second звёзды, подарки или Gram; в steam_rhythm
    и steam_second — App Store, Steam, PlayStation, Roblox или другие карты). Возвращает номер или бросает ValueError."""
    problem = check_variant(group, text, button)
    if problem:
        raise ValueError(problem)
    allowed = products_for(group)
    if allowed:
        product = product or next(iter(allowed))
        if product not in allowed:
            raise ValueError("товар — один из: " + ", ".join(allowed))
    elif product:
        raise ValueError("товар указывают только у групп " + ", ".join(PRODUCT_GROUPS + STEAM_PRODUCT_GROUPS))
    waiting = db.execute("SELECT COUNT(*) FROM wb_variants WHERE grp=? AND COALESCE(product,'')=? AND status='pending'",
                         (group, product or "")).fetchone()[0]
    if waiting >= PENDING_MAX:
        raise ValueError("в группе уже %d варианта на проверке" % waiting)
    cur = db.execute("INSERT INTO wb_variants(grp,text,button,status,source,why,created,product) "
                     "VALUES(?,?,?,'pending',?,?,?,?)",
                     (group, text.strip(), button.strip(), source, (why or "")[:500], now, product or None))
    return cur.lastrowid


def decide(db, variant_id, action, now):
    """Одобрить, отклонить, выключить или снова включить вариант. Последний действующий в группе не выключаем."""
    row = db.execute("SELECT grp, status FROM wb_variants WHERE id=?", (int(variant_id),)).fetchone()
    if not row:
        raise ValueError("нет такого варианта")
    group, status = row
    moves = {"approve": ("pending", "active"), "reject": ("pending", "rejected"),
             "off": ("active", "off"), "on": ("off", "active")}
    if action not in moves or moves[action][0] != status:
        raise ValueError("так с этим вариантом нельзя")
    if action == "off" and db.execute("SELECT COUNT(*) FROM wb_variants WHERE grp=? AND status='active'",
                                      (group,)).fetchone()[0] <= 1:
        raise ValueError("это последний действующий вариант группы")
    db.execute("UPDATE wb_variants SET status=?, decided=? WHERE id=?", (moves[action][1], now, int(variant_id)))
    note(db, now, "decision", "Вариант №%d: %s" % (int(variant_id), {"approve": "одобрен", "reject": "отклонён",
                                                                    "off": "выключен вручную", "on": "снова включён"}[action]))


def note(db, now, kind, text):
    db.execute("INSERT INTO wb_journal(at,kind,text) VALUES(?,?,?)", (now, kind, text))


def journal(db, limit=12):
    return [dict(zip(("at", "kind", "text"), r)) for r in
            db.execute("SELECT at, kind, text FROM wb_journal ORDER BY at DESC, rowid DESC LIMIT ?", (limit,))]


# ---- итоги для обучения ----

def outcomes(db, now, days=LEARN_DAYS):
    """Закрытые выборы (неделя прошла) за days дней в дни, когда рассылка шла:
    [(группа, контроль, срок, вариант, отправлено, купил, ₽, свежий, когда выбран)]."""
    t = datetime.strptime(now[:19], FMT)
    since, closed = (t - timedelta(days=days)).strftime(FMT), (t - timedelta(days=WINDOW_DAYS)).strftime(FMT)
    rows = db.execute(
        "SELECT w.day, w.reason, w.control, w.arm, w.variant, w.sent IS NOT NULL, COUNT(o.ts), COALESCE(SUM(o.rub),0), "
        "w.fresh, w.at FROM winback w LEFT JOIN orders o ON o.user_id=w.user_id AND o.state=1 AND o.ts>w.at "
        "AND o.ts<=datetime(w.at, ?) WHERE w.at>=? AND w.at<? AND COALESCE(w.skipped,0)=0 GROUP BY w.day, w.user_id",
        ("+%d days" % WINDOW_DAYS, since, closed)).fetchall()
    sending = {r[0] for r in rows if r[5]}
    return [(reason, control, arm, variant, sent, 1 if bought else 0, rub, fresh, at)
            for day, reason, control, arm, variant, sent, bought, rub, fresh, at in rows if day in sending]


def hour_outcomes(db, now, days=LEARN_DAYS):
    """Закрытые выборы по способу выбрать время: {"own" | "17": [отправлено, купили, контроль, купили в контроле]}.
    Только дни, когда рассылка шла, без пропущенных (купил до своего часа)."""
    t = datetime.strptime(now[:19], FMT)
    since, closed = (t - timedelta(days=days)).strftime(FMT), (t - timedelta(days=WINDOW_DAYS)).strftime(FMT)
    rows = db.execute(
        "SELECT w.day, w.hour_arm, w.control, w.sent IS NOT NULL, COUNT(o.ts) FROM winback w LEFT JOIN orders o "
        "ON o.user_id=w.user_id AND o.state=1 AND o.ts>w.at AND o.ts<=datetime(w.at, ?) "
        "WHERE w.at>=? AND w.at<? AND w.hour_arm IS NOT NULL AND COALESCE(w.skipped,0)=0 GROUP BY w.day, w.user_id",
        ("+%d days" % WINDOW_DAYS, since, closed)).fetchall()
    sending = {r[0] for r in rows if r[3]}
    stats = {label: [0, 0, 0, 0] for label, _ in HOURS}
    for day, arm, control, sent, bought in rows:
        s = stats.get(arm)
        if s is None or day not in sending:
            continue
        if control:
            s[2], s[3] = s[2] + 1, s[3] + (1 if bought else 0)
        elif sent:
            s[0], s[1] = s[0] + 1, s[1] + (1 if bought else 0)
    return stats


def hour_for(uid, day, hour_weights, own_hour):
    """Когда писать человеку в этот день: (способ, час). «own» — его свой час (send_hour), «17» — как раньше.
    Доли способов — по итогам (learn), пока итогов нет — HOUR_START."""
    weights = {k: v for k, v in (hour_weights or {}).items() if k in dict(HOURS)} or dict(HOUR_START)
    label = by_weight(unit(uid, "hour:" + day), weights) or HOUR_DEFAULT
    if label == "own" and own_hour is not None:
        return label, int(own_hour)
    return HOUR_DEFAULT, int(HOUR_DEFAULT)


PRIOR = 20                 # «вес» общего среднего группы: у новичка без данных — как у среднего, а не что угодно


def _prior(pairs):
    """Общая доля купивших по группе как начальное мнение: (альфа, бета) из PRIOR воображаемых людей."""
    n = sum(p[0] for p in pairs)
    rate = (sum(p[1] for p in pairs) + 1) / (n + 2)
    return 1 + rate * PRIOR, 1 + (1 - rate) * PRIOR


def _beta(rnd, wins, n, prior):
    return rnd.betavariate(prior[0] + wins, prior[1] + n - wins)


def p_best(stats, rnd, lift=False):
    """Шанс каждого быть лучшим: stats — ключ → (n, купили) или при lift ключ → (n, купили, n контроля, купили в контроле).
    Начальное мнение — среднее по всем ключам: без данных вариант не выглядит ни лучшим, ни худшим."""
    keys = list(stats)
    if not keys:
        return {}
    sent_prior = _prior([stats[k][:2] for k in keys])
    control_prior = _prior([stats[k][2:4] for k in keys]) if lift else None
    wins = dict.fromkeys(keys, 0)
    for _ in range(SAMPLES):
        best, best_val = None, None
        for k in keys:
            s = stats[k]
            val = _beta(rnd, s[1], s[0], sent_prior) - (_beta(rnd, s[3], s[2], control_prior) if lift else 0)
            if best_val is None or val > best_val:
                best, best_val = k, val
        wins[best] += 1
    return {k: wins[k] / SAMPLES for k in keys}


def shares(p, floor):
    """Доли из шансов быть лучшим: каждому не меньше floor, остальное — по шансам."""
    keys = list(p)
    if not keys:
        return {}
    if floor * len(keys) >= 1:
        return {k: 1 / len(keys) for k in keys}
    return {k: round(floor + (1 - floor * len(keys)) * p[k], 4) for k in keys}


def _learn_pool(db, now, rnd, g, rows, mine, product):
    """Доли и шансы вариантов одной группы и одного товара; уверенно худший выключает (последний остаётся)."""
    stats = {v["id"]: [0, 0] for v in mine}
    since = {v["id"]: v["decided"] or "" for v in mine}   # включили заново — судим только по тому, что после
    for reason, control, arm, variant, sent, bought, _, _, at in rows:
        if reason == g["key"] and not control and sent and variant in stats and at >= since[variant]:
            stats[variant][0] += 1
            stats[variant][1] += bought
    p = p_best({k: tuple(v) for k, v in stats.items()}, rnd) if stats else {}
    lead = max(stats, key=lambda k: (stats[k][1] / stats[k][0]) if stats[k][0] else 0, default=None)
    for vid in list(stats):
        n, b = stats[vid]
        ln, lb = stats[lead] if lead is not None else (0, 0)
        if (vid != lead and n >= OFF_MIN_SENT and ln >= OFF_MIN_SENT and p.get(vid, 1) < OFF_P_BEST
                and len(stats) > 1 and lb / ln - b / n >= OFF_MIN_GAP):
            db.execute("UPDATE wb_variants SET status='off', decided=? WHERE id=?", (now, vid))
            note(db, now, "auto", "Выключил вариант №%d (%s%s): вернул %.1f%% из %d, у лучшего №%d — %.1f%% из %d."
                 % (vid, g["title"], ", " + PRODUCT_LABELS[product] if product in PRODUCT_LABELS else "", 100 * b / n, n,
                    lead, 100 * lb / ln, ln))
            del stats[vid]
            p = p_best({k: tuple(v) for k, v in stats.items()}, rnd)
    return shares(p, VARIANT_FLOOR), p


def learn(db, now, groups):
    """Пересчитывает доли вариантов и сроков на сегодня; уверенно худшие варианты выключает.
    Возвращает {"variants": {группа: {id: доля}}, "arms": {группа: {срок: доля}}, "p": ...} и пишет в meta."""
    rnd = random.Random("learn:" + now[:10])
    rows = outcomes(db, now)
    active = variants(db)
    out = {"variants": {}, "arms": {}, "p_variant": {}, "p_arm": {}, "at": now}
    for g in groups:
        key = g["key"]
        out["variants"][key], out["p_variant"][key] = {}, {}
        pools = {}
        for v in active:                        # тексты для звёзд, подарков и Gram сравниваем только между собой
            if v["grp"] == key:
                pools.setdefault(v.get("product") or "", []).append(v)
        for product, mine in pools.items():
            shares_, p = _learn_pool(db, now, rnd, g, rows, mine, product)
            out["variants"][key].update({str(k): v for k, v in shares_.items()})
            out["p_variant"][key].update({str(k): round(v, 3) for k, v in p.items()})
        arm_stats = {label: [0, 0, 0, 0] for label, _ in ARMS[key]}
        for reason, control, arm, variant, sent, bought, _, fresh, _ in rows:
            if reason != key or arm not in arm_stats or not fresh:   # сроки — только по тем, кто только что дошёл
                continue
            s = arm_stats[arm]
            if control:
                s[2] += 1
                s[3] += bought
            elif sent:
                s[0] += 1
                s[1] += bought
        pa = p_best({k: tuple(v) for k, v in arm_stats.items()}, rnd, lift=True)
        out["arms"][key] = shares(pa, ARM_FLOOR)
        out["p_arm"][key] = {k: round(v, 3) for k, v in pa.items()}
    # Час отправки — общий для всех групп и ботов (так данных больше): прирост к контролю того же часа.
    hour_stats = hour_outcomes(db, now)
    ph = p_best({k: tuple(v) for k, v in hour_stats.items()}, rnd, lift=True)
    enough = sum(v[0] for v in hour_stats.values()) >= HOUR_MIN_SENT   # мало итогов — стартовые доли, не 50 на 50
    out["hours"] = shares(ph, ARM_FLOOR) if enough else dict(HOUR_START)
    out["p_hour"] = {k: round(v, 3) for k, v in ph.items()} if enough else {}
    db.execute("INSERT INTO meta(key,value) VALUES('wb_weights',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (json.dumps(out),))
    return out


def weights(db):
    row = db.execute("SELECT value FROM meta WHERE key='wb_weights'").fetchone()
    try:
        return json.loads(row[0]) if row else None
    except (TypeError, ValueError):
        return None


def arm_for(uid, group, arm_weights):
    """Срок человека в группе: (метка, значение). Без долей — прежний срок (CLASSIC)."""
    table = dict(ARMS[group])
    if not arm_weights or group not in arm_weights:
        return CLASSIC[group], table[CLASSIC[group]]
    label = by_weight(unit(uid, "arm:" + group), {k: v for k, v in arm_weights[group].items() if k in table})
    return (label, table[label]) if label else (CLASSIC[group], table[CLASSIC[group]])


def variant_for(uid, day, group, params, candidates, variant_weights, seen=()):
    """Вариант текста человеку на этот день: только те, где хватает подстановок; по долям вариантов.
    seen — варианты, которые этому человеку уже уходили: есть другой подходящий — отдаём другой, а не тот же текст."""
    bought = (params or {}).get("товар") or "stars"     # выборы до учёта товара — как раньше, про звёзды
    fit = [v for v in candidates if v["grp"] == group and v.get("product") in (None, bought)
           and fill(v["text"], params) is not None]
    if not fit:
        return None
    fresh_texts = [v for v in fit if v["id"] not in seen]
    fit = fresh_texts or fit
    w = (variant_weights or {}).get(group) or {}
    pool = {v["id"]: w.get(str(v["id"]), 1.0 / len(fit)) or 0.0001 for v in fit}
    return by_weight(unit(uid, "var:" + day), pool)


# ---- прогресс: становится ли рассылка лучше ----

PROGRESS_WEEKS = 16
PROGRESS_MIN_SENT = 50     # меньше стольких отправок за неделю — неделю не показываем (цифра случайная)
PROGRESS_MIN_CONTROL = 10
PROGRESS_POOL = 4          # «начало» и «сейчас» — по стольким неделям вместе, чтобы не прыгало


def _per100(n, b, cn, cb):
    return (b / n - cb / cn) * 100 if n and cn else None


def progress(db, now):
    """Главный показатель по неделям выбора: сколько человек на 100 сообщений рассылка вернула сверх тех,
    кто купил бы и так (против контроля той же недели), и рублей сверх на одно сообщение.
    «Сейчас» и «начало» — последние и первые недели вместе; change — на сколько процентов стало лучше."""
    weeks = {}
    for _, control, _, _, sent, bought, rub, _, at in outcomes(db, now, days=PROGRESS_WEEKS * 7 + WINDOW_DAYS):
        day = datetime.strptime(at[:10], "%Y-%m-%d")
        w = weeks.setdefault((day - timedelta(days=day.weekday())).strftime("%Y-%m-%d"), [0, 0, 0, 0, 0.0, 0.0])
        if control:
            w[2], w[3], w[5] = w[2] + 1, w[3] + bought, w[5] + rub
        elif sent:
            w[0], w[1], w[4] = w[0] + 1, w[1] + bought, w[4] + rub
    series = []
    for week in sorted(weeks):
        n, b, cn, cb, r, cr = weeks[week]
        if n < PROGRESS_MIN_SENT or cn < PROGRESS_MIN_CONTROL:
            continue
        series.append({"week": week, "sent": n, "rate": _rate(b, n), "control_rate": _rate(cb, cn),
                       "per100": round(_per100(n, b, cn, cb), 2), "rub_per_msg": round(r / n - cr / cn, 1),
                       "raw": (n, b, cn, cb)})
    out = {"weeks": [{k: v for k, v in w.items() if k != "raw"} for w in series], "now": None, "start": None,
           "change": None, "delta": None}
    if not series:
        return out
    pool = max(1, min(PROGRESS_POOL, len(series) // 2))

    def pooled(part):
        n, b, cn, cb = (sum(w["raw"][i] for w in part) for i in range(4))
        return round(_per100(n, b, cn, cb), 2)
    out["now"] = pooled(series[-pool:])
    if len(series) >= 2:
        out["start"] = pooled(series[:pool])
        out["delta"] = round(out["now"] - out["start"], 2)
        if out["start"] > 0:
            out["change"] = round((out["now"] - out["start"]) / out["start"] * 100)
    return out


OVERALL_MIN_SENT = 100    # меньше стольких закрытых отправок — уровень не ставим (цифра случайная)
LEVELS = ((0, "bad"), (1, "weak"), (3, "good"))   # человек на 100 сообщений сверх контроля: до 0 — не помогает…


def overall(db, now):
    """Общий итог всех рассылок за всё время: сколько писали, сколько купили за неделю после сообщения против
    тех, кому не писали (контроль), сколько людей и рублей рассылка вернула сверх них и уровень работы."""
    n = b = cn = cb = 0
    r = cr = 0.0
    for _, control, _, _, sent, bought, rub, _, _ in outcomes(db, now, days=3650):
        if control:
            cn, cb, cr = cn + 1, cb + bought, cr + rub
        elif sent:
            n, b, r = n + 1, b + bought, r + rub
    t = datetime.strptime(now[:19], FMT)
    sent_all, waiting = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(sent > ?), 0) FROM winback WHERE control=0 AND ok=1 AND sent IS NOT NULL",
        ((t - timedelta(days=WINDOW_DAYS)).strftime(FMT),)).fetchone()
    per100 = _per100(n, b, cn, cb)
    level = None
    if per100 is not None and n >= OVERALL_MIN_SENT:
        level = next((name for top, name in LEVELS if per100 <= top), "great")
    return {"sent": sent_all, "closed": n, "rate": _rate(b, n), "control": cn, "control_rate": _rate(cb, cn),
            "per100": None if per100 is None else round(per100, 2),
            "returned": None if per100 is None else max(0, round(per100 * n / 100)),
            "extra_rub": round(r - cr / cn * n) if n and cn else None, "waiting": waiting, "level": level}


# ---- для вкладки «Возвраты» ----

def _rate(bought, n):
    return round(100 * bought / n, 2) if n else None


SAFETY_DAYS = 7           # «повтор» — два сообщения одному человеку за столько дней (от любых ботов)
SAME_TEXT_DAYS = 60


def safety(db, now):
    """Проверка, что рассылка не делает глупостей (смотрит каждый день разбор и вкладка): повторы одному человеку
    за день и за неделю (должно быть 0), тот же текст тому же человеку за 60 дней, сообщения без ответа Telegram
    (могли дойти — повторно не шлём), кого не стали писать, потому что купил до своего часа."""
    t = datetime.strptime(now[:19], FMT)
    week = (t - timedelta(days=SAFETY_DAYS)).strftime(FMT)
    long_ago = (t - timedelta(days=SAME_TEXT_DAYS)).strftime(FMT)
    one = lambda sql, *args: db.execute(sql, args).fetchone()[0] or 0   # noqa: E731
    out = {
        "repeats_day": one("SELECT COUNT(*) FROM (SELECT user_id FROM winback WHERE sent IS NOT NULL AND sent>=? "
                           "GROUP BY user_id, substr(sent,1,10) HAVING COUNT(*)>1)", long_ago),
        "repeats_week": one("SELECT COUNT(DISTINCT a.user_id) FROM winback a JOIN winback b ON b.user_id=a.user_id "
                            "AND b.day>a.day AND b.sent IS NOT NULL AND julianday(b.sent)-julianday(a.sent)<? "
                            "WHERE a.sent IS NOT NULL AND a.sent>=?", SAFETY_DAYS, long_ago),
        "same_text": one("SELECT COUNT(*) FROM (SELECT user_id FROM winback WHERE sent IS NOT NULL AND ok=1 AND sent>=? "
                         "AND variant IS NOT NULL GROUP BY user_id, variant HAVING COUNT(*)>1)", long_ago),
        "unknown": one("SELECT COUNT(*) FROM winback WHERE sent IS NOT NULL AND ok IS NULL AND sent>=?", week),
        "skipped": one("SELECT COUNT(*) FROM winback WHERE skipped=1 AND at>=?", week),
    }
    out["ok"] = out["repeats_day"] == 0 and out["repeats_week"] == 0
    return out


def hours_report(db, now, learned):
    """Когда отправлять: по каждому часу — сколько писали и купили против контроля того же часа, доля на сегодня."""
    stats = hour_outcomes(db, now)
    share = (learned or {}).get("hours") or {}
    chance = (learned or {}).get("p_hour") or {}
    out = []
    for label, title in HOURS:
        n, b, cn, cb = stats[label]
        out.append({"label": label, "title": title, "share": share.get(label, HOUR_START.get(label)),
                    "p_best": chance.get(label),
                    "sent": n, "bought": b, "rate": _rate(b, n), "control": cn, "control_rate": _rate(cb, cn),
                    "lift": round(_rate(b, n) - _rate(cb, cn), 2) if n and cn else None})
    return out


def lab(db, now, groups, sending_state, last_day):
    """Варианты и сроки по группам с итогами, доли на сегодня, как идёт рассылка сегодня и журнал."""
    rows = outcomes(db, now)
    learned = weights(db) or {}
    all_variants = variants(db, ("active", "pending", "off"))
    on, cap = sending_state
    today = now[:10]
    since = (datetime.strptime(now[:19], FMT) - timedelta(days=LEARN_DAYS)).strftime(FMT)
    # Сколько заблокировали бота после сообщения варианта (видно сразу, не ждём неделю) — главный риск рассылок.
    blocks = {v: (n, b or 0) for v, n, b in db.execute(
        "SELECT variant, COUNT(*), SUM(ok=0) FROM winback WHERE sent IS NOT NULL AND variant IS NOT NULL AND at>=? "
        "GROUP BY variant", (since,))}
    out = {"groups": {}, "journal": journal(db), "learned_at": learned.get("at"), "progress": progress(db, now),
           "overall": overall(db, now), "safety": safety(db, now), "hours": hours_report(db, now, learned)}
    for g in groups:
        key = g["key"]
        vstats, astats = {}, {label: [0, 0, 0, 0, 0.0] for label, _ in ARMS[key]}
        for reason, control, arm, variant, sent, bought, rub, fresh, _ in rows:
            if reason != key:
                continue
            if not control and sent and variant is not None:
                s = vstats.setdefault(variant, [0, 0, 0.0])
                s[0] += 1
                s[1] += bought
                s[2] += rub
            a = astats.get(arm) if fresh else None
            if a is None:
                continue
            if control:
                a[2] += 1
                a[3] += bought
            elif sent:
                a[0] += 1
                a[1] += bought
                a[4] += rub
        share = (learned.get("variants") or {}).get(key) or {}
        chance = (learned.get("p_variant") or {}).get(key) or {}
        out["groups"][key] = {
            "variants": [dict(v, sent=vstats.get(v["id"], [0])[0], bought=vstats.get(v["id"], [0, 0])[1],
                              rub=round(vstats.get(v["id"], [0, 0, 0])[2]), rate=_rate(*reversed(vstats.get(v["id"], [0, 0])[:2])),
                              share=share.get(str(v["id"])) if v["status"] == "active" else None,
                              blocked=blocks.get(v["id"], (0, 0))[1],
                              blocked_pct=_rate(blocks.get(v["id"], (0, 0))[1], blocks.get(v["id"], (0, 0))[0]),
                              p_best=chance.get(str(v["id"])) if v["status"] == "active" else None)
                         for v in all_variants if v["grp"] == key],
            "arms": [{"label": label, "title": ARM_NAMES.get((key, label)) or ARM_TITLES[key].format(label.replace(".", ",")),
                      "share": ((learned.get("arms") or {}).get(key) or {}).get(label),
                      "sent": astats[label][0], "bought": astats[label][1], "rate": _rate(astats[label][1], astats[label][0]),
                      "control": astats[label][2], "control_rate": _rate(astats[label][3], astats[label][2]),
                      "lift": (round(_rate(astats[label][1], astats[label][0]) - _rate(astats[label][3], astats[label][2]), 2)
                               if astats[label][0] and astats[label][2] else None)}
                     for label, _ in ARMS[key]],
        }
    day = last_day or today
    q = db.execute("SELECT SUM(control=0 AND variant IS NOT NULL AND sent IS NULL), SUM(sent IS NOT NULL), SUM(ok=1), "
                   "SUM(ok=0), SUM(error IS NOT NULL AND sent IS NULL) FROM winback WHERE day=?", (day,)).fetchone()
    out["sending"] = {"on": on, "cap": cap, "day": day, "queued": q[0] or 0, "sent": q[1] or 0, "delivered": q[2] or 0,
                      "blocked": q[3] or 0, "failed": q[4] or 0}
    return out
