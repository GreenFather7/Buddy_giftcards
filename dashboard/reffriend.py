"""«Посоветуйте другу»: просим довольных покупателей бота звёзд посоветовать нас одному другу, который тоже берёт звёзды.

Зовём всех, кто недавно покупал, но в день писем не больше winback.REF_CAP, поэтому очередь — по тому, кто приводит
чаще (замер 22.12.2026, купивших друзей на 1000 человек за месяц): кто уже приводил друзей — 29, кто сам пришёл
от друга — 24, кто только что купил впервые — 14, остальные — около 8.

Кнопка сразу открывает в Telegram выбор друга: сообщение с личной ссылкой уже готово. Награда пригласившему — та, что
в боте и так есть (40% прибыли с покупок друга). Мишку другу НЕ обещаем: бот дарит его за первую покупку только
каждому второму новому (контрольная группа first_gift), и пользы от него не видно: снова купили за неделю 14,0%
с мишкой и 15,4% без. Лучший момент просить — сразу после покупки (в первый час приходит 36% друзей), это
кнопка в самом боте; письмо — для тех, кто этот момент пропустил.
"""
import urllib.parse
from collections import defaultdict

GROUP = "ref_friend"
RECENT_DAYS = 90          # зовём тех, кто покупал за столько дней
FRESH_DAYS = 3            # «только что купил впервые»
MASS_FROM = 50            # привёл столько и больше — массовая раздача ссылки: такие друзья почти не покупают (1%)
# Порядок — очередь: кто приводит чаще, тот первый.
PRODUCTS = {"inviter": "уже приводили друзей", "came": "сами пришли от друга", "fresh": "только что купили впервые",
            "regular": "остальные покупатели"}
ORDER = tuple(PRODUCTS)
BUTTON = "Отправить другу"
BOT_LINK = "https://t.me/stars1?start=%d"      # личная ссылка бота звёзд: метка — Telegram ID пригласившего
SHARE_TEXT = "Беру звёзды в этом боте, удобно и быстро."   # это увидит друг
_END = " Вы получите 40% нашей прибыли с его покупок."
TEXTS = {
    "inviter": "Привет, {имя}!\nСпасибо, что приводите друзей! Есть ещё один, кто берёт звёзды? Посоветуйте Buddy и ему." + _END,
    "came": "Привет, {имя}!\nВ Buddy вас позвал друг. Понравилось? Посоветуйте нас тому, кто тоже берёт звёзды." + _END,
    "fresh": "Привет, {имя}!\nПонравилась первая покупка? Посоветуйте Buddy другу, который тоже берёт звёзды." + _END,
    "regular": "Привет, {имя}!\nНравится у нас? Посоветуйте Buddy другу, который тоже берёт звёзды." + _END,
}


def share_url(uid):
    """Ссылка кнопки: Telegram откроет выбор чата, а в сообщении уже будут слова и личная ссылка этого человека."""
    return "https://t.me/share/url?" + urllib.parse.urlencode({"url": BOT_LINK % int(uid), "text": SHARE_TEXT},
                                                              quote_via=urllib.parse.quote)


def circles(con):
    """Кто кого привёл, без массовых раздач: (кто приводил друзей, кого привёл друг, кто раздаёт ссылку массово)."""
    friends = defaultdict(list)
    for owner, ref in con.execute("SELECT owner, ref FROM ref_pairs"):
        friends[owner].append(ref)
    mass = {owner for owner, refs in friends.items() if len(refs) >= MASS_FROM}
    owners = set(friends) - mass
    return owners, {ref for owner in owners for ref in friends[owner]}, mass


def kind(uid, visits, age, owners, came):
    """Чей текст человеку; age — дней с последней покупки. Не покупал RECENT_DAYS дней — None."""
    if age > RECENT_DAYS:
        return None
    return "inviter" if uid in owners else "came" if uid in came \
        else "fresh" if visits == 1 and age <= FRESH_DAYS else "regular"


def rank(params):
    """Место в очереди дня: меньше — раньше."""
    product = (params or {}).get("товар")
    return ORDER.index(product) if product in ORDER else len(ORDER)
