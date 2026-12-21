"""Действия людей словами — для журнала «Что делал в ботах».

Подписи кнопок и кодов отдаёт /schema бота звёзд (labels: click, input, notice, app, game_steps, ui_names, ui_parts…).
Здесь — свои подписи на случай, когда бот их не отдал или не знает кода; подписи бота важнее своих.
Коды мини-приложения бота звёзд (kind = ui) приходят как «что:товар[:подробность]», например status:stars:paid.
"""
import re

STEAM_STEPS = {"visit": "зашёл", "new": "впервые запустил бота", "start": "запустил бота", "section": "открыл раздел",
               "region": "выбрал регион", "item": "выбрал товар", "invoice": "создал счёт", "login_ok": "ввёл логин Steam",
               "login_bad": "ошибся в логине Steam", "amount_bad": "ввёл неверную сумму", "region_empty": "пустой регион",
               "stock_sub": "подписался на поступление", "out_of_stock": "нет в наличии", "invoice_error": "ошибка счёта",
               "item_empty": "номинала нет в наличии", "back": "нажал «Назад»", "af_phone": "попросили номер", "af_phone_ok": "подтвердил номер",
               "af_phone_back": "отказался от номера"}
PRODUCT_NAMES = {"stars": "звёзды", "premium": "Premium", "gift": "подарок", "topup": "Gram", "steam": "Steam",
                 "playstation": "PlayStation", "appstore": "App Store", "roblox": "Roblox", "xbox": "Xbox",
                 "gplay": "Google Play", "nintendo": "Nintendo", "netflix": "Netflix", "spotify": "Spotify",
                 "gta": "GTA VI", "sales": "скидки", "wallet": "кошелёк"}
# Раздел игр бота звёзд (как game_steps в его /schema)
GAME_STEPS = {"section": "открыл раздел", "region": "выбрал регион", "region_empty": "пустой регион",
              "item": "выбрал товар", "item_empty": "товаров нет", "out_of_stock": "нет в наличии",
              "invoice": "счёт создан", "invoice_error": "счёт не создан", "login_ok": "логин Steam подошёл",
              "login_bad": "неверный логин Steam", "amount_bad": "неверная сумма Steam",
              "stock_sub": "подписался на поступление", "back": "«← Назад» в игре"}
# Части кодов мини-приложения (как ui_parts в /schema бота)
UI_PARTS = {"main": "главная", "order": "сохранённый заказ", "gift_link": "ссылка-подарок", "stars": "звёзды",
            "premium": "Premium", "gram": "Gram", "gifts": "подарки", "steam": "Steam", "cards": "гифт-карты",
            "gta": "GTA VI", "ps": "PlayStation", "app": "App Store", "xbox": "Xbox", "roblox": "Roblox",
            "nintendo": "Nintendo", "gplay": "Google Play", "netflix": "Netflix", "spotify": "Spotify", "sbp": "СБП",
            "ton": "TON", "usdt": "USDT", "wait": "ждёт оплату", "paid": "оплачен", "done": "выдан", "expired": "истёк",
            "failed": "не выдан", "card": "плашка", "rules": "правила", "prize": "приз", "channel": "канал",
            "phone": "номер", "bot": "в бота", "network": "нет сети", "error": "ошибка", "list_empty": "пустой список"}
OPENED = {"main": "открыл главную", "order": "открыл сохранённый заказ", "gift_link": "открыл ссылку-подарок"}
NAV = {"new_order": "нажал «Новая покупка»", "back": "нажал «Назад»", "pay_link": "открыл ссылку оплаты",
       "channel": "перешёл в канал", "invite": "нажал «Пригласить»", "copy_code": "скопировал код карты",
       "support": "открыл поддержку", "share_gift": "поделился картой", "activate": "нажал «Активировать»",
       "bot": "перешёл в бота", "buy_self": "нажал «Купить себе»"}
RAFFLE = {"card": "плашку", "rules": "правила", "prize": "приз"}
REFUSALS = {"no_amount": "не указана сумма", "no_recipient": "не указан получатель", "no_months": "не выбран срок",
            "no_voucher": "не выбран номинал", "no_region": "не выбран регион", "no_gift": "не выбран подарок",
            "no_account": "не указан аккаунт Steam", "no_edition": "не выбрано издание",
            "gram_no_username": "нет своего username", "network": "нет сети", "list_empty": "пустой список",
            "list_network": "список не загрузился, нет сети"}
PAY_METHODS = {"SBP": "СБП", "CARD": "карта", "USDT": "USDT", "TON": "TON", "STARS": "звёзды Telegram",
               "CRYPTO": "крипта"}
MESSAGES = {"PHOTO": "фото", "VIDEO": "видео", "STICKER": "стикер", "AUDIO": "аудио", "VOICE": "голосовое",
            "ANIMATION": "гифку", "DOCUMENT": "файл", "VIDEO_NOTE": "кружок", "TEXT": "текст"}
NOTICES = {"payments_off": "оплата выключена", "no_own_username": "нет своего username",
           "friend_no_username": "у друга нет username"}
FRIEND_PICKED = "friend_picked"           # бот звёзд: друга выбрали кнопкой «Выбрать друга» — friend_picked:товар
APP_CALLS = {"friend/prepare": "приготовил кнопку «Выбрать друга»", "friend/picked": "выбрал друга кнопкой"}     # пока бот не отдал свою подпись в /schema
_HTTP = re.compile(r"(list_)?http_(\d+)")
_REGION = re.compile(r"[A-Z]{2,3}")


def rub_text(value):
    return "{:,.0f}".format(value or 0).replace(",", "\u00a0") + " ₽"     # тысячи — неразрывным пробелом


def _sub(lab, key):
    value = lab.get(key)
    return value if isinstance(value, dict) else {}


def _refusal(code):
    if code in REFUSALS:
        return REFUSALS[code]
    found = _HTTP.fullmatch(code)
    if found:
        return ("список не загрузился, " if found.group(1) else "") + "ошибка сервера " + found.group(2)
    return code


def ui_text(detail, lab):
    """Код мини-приложения словами: status:stars:paid → «статус заказа: оплачен (звёзды)»."""
    names = dict(UI_PARTS, **_sub(lab, "ui_parts"))
    kind, _, rest = (detail or "").partition(":")
    args = rest.split(":") if rest else []
    name = lambda part: names.get(part, part)   # noqa: E731
    what = " (%s)" % name(args[0]) if args else ""
    if args:
        one = {"section": "открыл раздел «%s»" % name(args[0]), "choice": "выбрал покупку: " + name(args[0]),
               "service": "выбрал карты " + name(args[0]), "open": OPENED.get(args[0], "открыл: " + name(args[0])),
               "raffle": "розыгрыш: открыл " + RAFFLE.get(args[0], name(args[0])),
               "nav": NAV.get(args[0], "переход: " + name(args[0]))}
        if kind in one:
            return one[kind]
    if len(args) > 1:
        two = {"method": "выбрал способ оплаты: ", "pay": "нажал «Оплатить»: ", "status": "статус заказа: "}
        if kind in two:
            return two[kind] + name(args[1]) + what
        if kind == "refusal":
            return "отказ: " + _refusal(args[1]) + what
    head = _sub(lab, "ui_names").get(kind, kind)
    return head + (": " + ", ".join(name(a) for a in args) if args else "")


def input_text(detail, sub):
    """Ввод в боте звёзд: подпись из /schema, а выбор друга кнопкой — friend_picked:stars → «…: звёзды»."""
    if detail in sub:
        return sub[detail]
    head, _, product = (detail or "").partition(":")
    if head == FRIEND_PICKED:
        return "выбрал друга кнопкой «Выбрать друга»" + (": " + PRODUCT_NAMES.get(product, product) if product else "")
    return "ввёл текст"


def pay_screen_text(detail):
    """Экран оплаты: stars:SBP+CARD+USDT → «звёзды (СБП, карта, USDT)»."""
    product, _, methods = (detail or "").partition(":")
    if not methods:
        return PRODUCT_NAMES.get(product, product)
    return "%s (%s)" % (PRODUCT_NAMES.get(product, product),
                        ", ".join(PAY_METHODS.get(m, m) for m in methods.split("+") if m))


def _game_bits(detail):
    """Подробности шага игр бота звёзд из detail: appstore:TR → «App Store, TR»; steam:500 → «Steam, 500 ₽»."""
    parts = (detail or "").split(":")
    if parts[0] not in PRODUCT_NAMES:
        return []
    bits = [PRODUCT_NAMES[parts[0]]]
    if len(parts) > 1 and _REGION.fullmatch(parts[1]):
        bits.append(parts[1])
    elif len(parts) > 1 and parts[0] == "steam":           # у Steam — сумма пополнения или цена счёта в рублях
        try:
            bits.append(rub_text(float(parts[1])))
        except ValueError:
            pass
    return bits


def _steam(kind, pname, region, amount):
    text = STEAM_STEPS.get(kind, kind or "")
    extra = [p for p in (pname, region, rub_text(amount) if amount else None) if p]
    return text + (": " + ", ".join(extra) if extra else "")


def describe(row, lab):
    """Что сделал человек — словами: «нажал «Premium»», «Steam: выбрал товар, Турция, 1 500 ₽»."""
    bot, kind, detail, product, region, amount = row
    pname = PRODUCT_NAMES.get(product or "", product or "")
    if bot == "steam":
        return _steam(kind, pname, region, amount)
    sub = _sub(lab, kind)
    if kind == "start":
        return sub.get(detail or "", "запустил бота")
    if kind == "click":
        label = sub.get(detail or "")
        return "нажал кнопку" if not label else "нажал " + label if label.startswith("«") else "нажал: " + label
    simple = {"pay_shown": lambda: "открыл экран оплаты" + (": " + pay_screen_text(detail) if detail else ""),
              "notice": lambda: "бот отказал: " + (sub.get(detail or "") or NOTICES.get(detail or "", detail or "")),
              "input": lambda: input_text(detail, sub),
              "app": lambda: "мини-приложение: " + (sub.get(detail or "") or APP_CALLS.get(detail or "", detail or "")),
              "ui": lambda: ui_text(detail, lab),
              "msg": lambda: "прислал " + MESSAGES.get(str(detail or "").rsplit(".", 1)[-1], "сообщение"),
              "contact": lambda: "поделился номером",
              "cmd": lambda: "команда" + (" " + str(detail) if detail else "")}
    if kind in simple:
        return simple[kind]()
    steps = dict(GAME_STEPS, **_sub(lab, "game_steps"))
    if kind in steps:
        bits = [pname] if pname else _game_bits(detail)
        return "игры: " + steps[kind] + (": " + ", ".join(bits) if bits else "")
    if kind == "bonus":
        if (detail or "").startswith("raffle_tickets:"):
            return "билетов в розыгрыше: " + detail.split(":", 1)[1]
        return sub.get(detail or "", "бонус")
    return (kind or "") + (" " + str(detail) if detail else "")
