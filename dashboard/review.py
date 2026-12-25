"""Еженедельный разбор рассылок возврата. Запускает Claude по расписанию через SSH (install.sh review-export /
review-propose); сам этот модуль никому ничего не пишет.

  export  → JSON в stdout: группы, их варианты и сроки с итогами за 60 дней, итог по группам за 30 дней,
            журнал. Только сводные цифры: ни имён, ни ID, ни сумм отдельных людей.
  propose ← JSON из stdin: {"notes": "что видно за неделю и что меняем",
                            "variants": [{"group": "rhythm", "product": "gift", "text": "...", "button": "...", "why": "..."}]}
            Новые варианты попадают «на проверку»: людям они уходят только после «Одобрить» во вкладке «Возвраты».
            Заметки разбора — в журнал вкладки.
"""
import argparse
import json
import sqlite3
import sys
import time

from . import campaign, insights, winback

NOTES_MAX = 2000
PER_GROUP = 2             # за один разбор — не больше стольких новых вариантов в группу


def _now(con):
    """Часы бота: как Store.now (сдвиг к серверу бота хранится в meta)."""
    row = con.execute("SELECT value FROM meta WHERE key='time_offset'").fetchone()
    try:
        offset = float(row[0]) if row else 3 * 3600
    except (TypeError, ValueError):
        offset = 3 * 3600
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + offset))


def export(con):
    now = _now(con)
    rep = winback.report(con, now)
    lab = rep["lab"]
    groups = []
    for g in rep["groups"]:
        mine = lab["groups"][g["key"]]
        groups.append({
            "group": g["key"], "title": g["title"], "who": g["who"], "bot": campaign.BOT_TITLES[g["bot"]],
            "products": campaign.products_for(g["key"]) or None,   # у кого бывают свои тексты: товар → как называется
            "joined": g.get("joined"),           # VPN: сколько подключились после письма — против контроля
            "result_30d": g["result"],            # вернула рассылка, купили бы и так, вхолостую — против контроля
            "variants": [{k: v.get(k) for k in ("id", "status", "source", "product", "text", "button", "why", "sent", "bought",
                                                "rate", "share", "p_best", "blocked_pct", "created")} for v in mine["variants"]],
            "timing": mine["arms"],
            "when_to_ask_test": g.get("test"),    # проверка «когда просить» (friendtest.py): свои группы и свой контроль
        })
    return {"now": now, "window_days": rep["window_days"], "control_pct": rep["control_pct"],
            "placeholders": {"{имя}": "имя из профиля Telegram (любая группа; нет имени — обращение убирается само)",
                             "{звёзды}": "сколько звёзд человек брал в прошлый раз, со словом в винительном падеже: «брали 500 звёзд», «на 21 звезду» (rhythm, second)",
                             "{дата}": "когда кончается Premium (premium) или подписка на VPN (vpn_soon): «3 января»; у vpn_past — когда пользовался: «в марте»",
                             "{gram}": "сколько Gram человек брал в прошлый раз: «25 Gram» (gram_rhythm, gram_second, gram_away)",
                             "{сервис}": "что человек пополнял в разделе игр бота звёзд: «Steam», «App Store», «Roblox» (rhythm и second, product games)",
                             "{тариф}": "тариф GPT-бота: «Plus» или «Pro» (gpt_plan, вместе с {дата} — когда кончается)",
                             "{покупка}": "что человек брал в GPT-боте последним: «200 токенов», «Plus на 30 дней», «5 видео» (gpt_rhythm, gpt_second)",
                             "{остаток}": "что осталось на балансе GPT-бота: «120 токенов», «3 видео», «120 токенов и 3 видео» (gpt_balance)"},
            "format": "Rich Message Telegram: первая строка — заголовок, только короткое приветствие «Привет, {имя}!»; ниже — одна-две короткие простые фразы до ~100 знаков "
                      "(каждая строка — абзац), **так** — жирным; эмодзи " + " ".join(campaign.TEXT_EMOJI)
                      + " приходят анимированными эмодзи бота звёзд; у premium, premium_gift, rhythm и second заголовок сам начинается со своей анимированной звезды — ⭐ в их текст не ставь (у rhythm и second она уберётся), в текст premium и premium_gift эмодзи не ставь; в сообщении один значок: есть эмодзи в тексте — кнопка без значка; "
                      "кнопка внутри сообщения — как в меню бота: premium открывает Premium, premium_gift — «Подарить Premium» (бот спросит ник друга), "
                      "rhythm и second — покупку звёзд, lapsing и dormant — главное меню. У rhythm и second товар topup — Gram: раздел Gram "
                      "в боте звёзд выключен, кнопка (кроме «Открыть Buddy») открывает отдельный Gram-бот; товар games — игры и карты "
                      "из раздела игр бота звёзд, кнопка — его главное меню. "
                      "Группы steam_… пишет Steam-бот (там только Steam, App Store, PlayStation, Roblox, Xbox, Google Play и другие карты — "
                      "звёзды, Premium и подарки в его текстах не упоминай): заголовок сам начинается со значка раздела, эмодзи в текст не ставь; "
                      "кнопка «Открыть Buddy» — его главное меню, другая надпись — раздел товара варианта (App Store, Steam, PlayStation, Roblox). "
                      "Группа cart — бросил оплату в боте звёзд: через 2 или 24 часа, {что} — что выбирал («500 звёзд», «Premium на 3 месяца»); "
                      "product stars_regular — видел обычную цену: текст про то, что с подпиской на канал дешевле (кнопка подписки на канал "
                      "ставится сама перед основной), stars — цена подписчика, premium, gift; bear — бот ещё не дарил человеку медведя, и медведь "
                      "точно будет (не его контрольная группа, заказ от 200 звёзд или Premium): текст про медведя в подарок за эту покупку; "
                      "среди них есть и те, кто уже покупал, — не писать «за первую покупку». "
                      "Группы ref_invite и ref_active — реферальная программа бота звёзд (40% прибыли с покупок приглашённых в USDT "
                      "на баланс, вывод в CryptoBot; за приглашённого — шанс выиграть в игре медведя или NFT-подарок): ref_invite — позвать приглашать "
                      "(product loyal — постоянные, opened — смотрели раздел, gifter — дарят другим), кнопка открывает раздел со ссылкой; "
                      "ref_active — уже приглашает, {баланс} — сколько на балансе; ref_friend — просим посоветовать нас одному другу, "
                      "который тоже берёт звёзды (product inviter — уже приводил друзей, came — сам пришёл от друга, fresh — первая покупка, "
                      "regular — покупал не один раз; {друзья} — «двух друзей» у inviter, {раз} — «5 раз» у regular, {где} — «где взять звёзды», "
                      "«где купить Premium»: по его последней покупке), steam_friend и gram_friend — то же от ботов Steam и Gram, там нет "
                      "реферальной программы: про 40% не писать. Тон тёплый: сначала спасибо с фактом о человеке, потом одна простая "
                      "просьба; кнопка сразу открывает выбор друга с готовым сообщением и ссылкой; мишку или другой "
                      "подарок другу не обещать: бот дарит его не всем. Успех этих групп — новый приглашённый за неделю, не покупка. "
                      "Группы first, steam_first, gram_first — новички: запустили бота и ничего не купили ни в одном из ботов, "
                      "пишем один раз через 1–3 дня; подстановка только {имя}; задача — первая покупка, без давления и обещаний скидок. "
                      "Группы gram_… пишет Gram-бот (продаёт только Gram, себе, от 1 до 100): заголовок начинается со значка Gram, "
                      "любая кнопка открывает покупку Gram. "
                      "Группы gpt_… пишет GPT-бот «ChatGPT Buddy» (отвечает на вопросы, рисует картинки, делает видео, музыку, работает "
                      "с голосом; бесплатно в неделю — сообщения в чате и одна картинка, обновляются по понедельникам; видео, музыка "
                      "и голос — за токены; продаёт токены, тарифы Plus и Pro на 30 дней и пакеты вроде «5 видео»). Про звёзды, "
                      "Premium, подарки и Gram в текстах GPT не пиши. Пиши про то, что бот умеет и что человек сам хотел "
                      "сделать (оживить своё фото, новое фото из своего, песня, видео, вопрос), с примером, что написать боту, "
                      "а не про токены; цены — в рублях (1 фото — 19 ₽, видео — от 67 ₽, песня — около 29 ₽); один значок "
                      "на сообщение — в начале заголовка («🎬 Привет, {имя}!»), в тексте значков нет; название бота не пиши — сообщение приходит от него самого. Кнопка — ссылка на бота (он получит /start и покажет своё меню): в тексте всегда скажи, "
                      "что прислать, а на кнопке — само действие («Создать фото», «Оживить фото»). "
                      "gpt_regular — заходят почти каждый день, бесплатного не хватало, но не платили (product regular_photo — "
                      "фото, regular_ask — вопросов): спасибо и предложение помочь, без цен; значок добавится сам (в тексте его нет), "
                      "кнопка сразу открывает тариф Plus; "
                      "gpt_limit — бот отказал 1–2 дня назад и человек не купил, product — в чём отказывал: image, video, music, voice, "
                      "chat; gpt_quiet — пользовался бесплатно и пропал на 1–2 недели (product hit — упирался в лимит: бесплатное "
                      "обновилось, plain — не упирался); gpt_first — новички (product used — пользовались, idle — зашли и ничего "
                      "не спросили); gpt_balance — остались токены или пакеты, а не заходит; gpt_plan — тариф кончается; "
                      "gpt_rhythm, gpt_second, gpt_away — покупатели GPT, как у ботов Steam и Gram. Успех групп GPT — покупка в GPT-боте "
                      "или в любом нашем боте за неделю. "
                      "Группы vpn_… пишет VPN-бот «VPN • Buddy» (только своим людям). Месяц на одно устройство — 100 ₽, автопродление "
                      "отключается в боте; других цен, скидок и бесплатных дней не обещай (3 дня бесплатно — только за друга, в vpn_invite, в vpn_lost (lost_friend), в vpn_free и vpn_setup (silent): они эти дни ещё не брали; Telegram-подарок (так и пиши, без названия) за первую покупку — только тем, кто ни разу не платил: vpn_trial, vpn_past, vpn_lost (lost_price) и vpn_cart (cart_first)), про обход блокировок и запреты не пиши "
                      "ничего (реклама VPN в России запрещена), название бота не пиши. Начинай с пользы для человека: что у него откроется "
                      "или перестанет открываться (соцсети, любимые приложения, видео, звонки — без названий; про «сайты» не пиши), а не с оплаты, и с хорошего (подарок, спасибо, приглашение), а не с потери: «закончилось», «выключился», «не успели» владельцу кажутся печальными. Значок перед приветствием добавляется сам, "
                      "в тексте значков нет. Кнопка открывает продление, у vpn_setup (silent), vpn_join и vpn_free — бота: он спросит, есть ли приложение, и включит 3 дня, у vpn_invite и vpn_lost (lost_friend) — сразу выбор друга с личной ссылкой. "
                      "vpn_cart — смотрел счёт или способы оплаты 1–2 дня назад и не заплатил (cart_first — ни разу не платил, cart_again — платил раньше; без product — всем); vpn_soon — пользуется, "
                      "подписка кончится через 3–5 дней, автопродления нет (product soon_many — платит не первый раз, там есть {раз}, "
                      "soon_once — первый срок, soon_holiday — срок выйдет 31 декабря – 10 января); vpn_back — подписка закончилась "
                      "(product outage — в дни, когда не работала оплата рублями, many — платил 2 раза и больше, там есть {раз}, "
                      "once — платил один раз); vpn_old — платил, срок вышел больше трёх месяцев назад; vpn_trial — подключался к VPN "
                      "в три бесплатных дня и не платил, дни уже кончились; vpn_past — то же, но прошло полтора месяца и больше; "
                      "vpn_join — бесплатные дни идут, а он к VPN ни разу не подключился; vpn_free — пришёл давно, а бесплатные дни "
                      "так и не взял; vpn_lost — бесплатные дни прошли, а он так и не подключился (lost_friend — половине предлагаем позвать "
                      "нового друга, 3 дня обоим; lost_price — половине месяц за деньги; доли не меняй); у vpn_join, vpn_free и vpn_lost смотри и joined: подключились ли после письма; vpn_setup — не дошёл до ключа (product silent — не ответил боту, noapp — нет приложения). "
                      "vpn_invite — платит и пользуется, зовём позвать друга: друг подключится по ссылке — 3 дня бесплатно и ему, и "
                      "человеку; кто именно привёл друга, не видно, поэтому итога по людям у этой группы нет (rate null). "
                      "Успех остальных групп VPN — оплата VPN или покупка в любом нашем боте за неделю",
            "limits": {"text_max": campaign.TEXT_MAX, "button_max": campaign.BUTTON_MAX, "per_group": PER_GROUP},
            "sending": lab["sending"], "total_30d": rep["total"], "progress": lab["progress"], "groups": groups,
            "safety": lab["safety"],     # повторы одному человеку (должно быть 0), тот же текст, без ответа Telegram
            "send_time": lab["hours"],   # своё время каждого против «всем в 17:00», прирост к контролю
            "what_works": _insights(con, now),   # почему платят, как возвращаются, что проверить (гипотезы)
            "journal": lab["journal"]}


def _insights(con, now):
    """Связи из журнала действий: разрезы оплат, пути возврата и гипотезы — разбор превращает их в тексты-проверки."""
    try:
        rep = insights.report(con, now)
    except Exception:  # журнала экранов оплаты нет — разбор работает и без него
        return None
    return {"drivers": rep["drivers"], "comebacks": {k: v for k, v in rep["comebacks"].items() if k != "cases"},
            "hypotheses": rep["hypotheses"]}


def propose(con, data):
    """Принимает предложения разбора. Возвращает {"added": [...], "skipped": [...]}."""
    if not isinstance(data, dict):
        raise ValueError("ожидается объект JSON")
    now = _now(con)
    added, skipped, per = [], [], {}
    for item in (data.get("variants") or [])[:20]:
        group = item.get("group") if isinstance(item, dict) else None
        if per.get(group, 0) >= PER_GROUP:
            skipped.append({"group": group, "why": "за один разбор — не больше %d в группу" % PER_GROUP})
            continue
        try:
            vid = campaign.propose(con, group, item.get("text"), item.get("button"), item.get("why"), "claude", now,
                                   item.get("product"))
        except (ValueError, AttributeError) as exc:
            skipped.append({"group": group, "why": str(exc)})
            continue
        per[group] = per.get(group, 0) + 1
        added.append(vid)
    notes = data.get("notes")
    if isinstance(notes, str) and notes.strip():
        campaign.note(con, now, "review", notes.strip()[:NOTES_MAX])
    con.commit()
    return {"added": added, "skipped": skipped}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Разбор рассылок возврата")
    parser.add_argument("action", choices=("export", "propose"))
    parser.add_argument("--db", required=True)
    args = parser.parse_args(argv)
    con = sqlite3.connect(args.db, timeout=60)
    try:
        if args.action == "export":
            out = export(con)
        else:
            out = propose(con, json.load(sys.stdin))
    finally:
        con.close()
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
