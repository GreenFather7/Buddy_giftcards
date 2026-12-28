"""Анимированный эмодзи именно того подарка, который разыгрывают сегодня, — для капсулы «Посмотреть подарок».

У Telegram каждый вид (модель) коллекционного подарка уже есть эмодзи: набор «<Подарок>Skins», например LightSwordSkins.
Какой из них наш, бот прямо не говорит, поэтому сравниваем рисунок: Fragment (сервис Telegram) отдаёт анимацию
подарка целиком, и в ней сам предмет — отдельная часть «G» с теми же слоями, что у эмодзи. Совпали все слои — это он.
"""
import gzip
import http.client
import json
import re
import urllib.request

FRAGMENT = "https://nft.fragment.com/gift/%s.lottie.json"
LINK = re.compile(r"https://t\.me/nft/([A-Za-z0-9]{1,64})-(\d{1,9})")
PART = "G"                       # часть анимации с самим предметом (фон и узор — отдельно)
FILE_MAX = 4 * 1024 * 1024
TIMEOUT = 15


def parse(url):
    """Ссылка на подарок → (имя набора подарка, номер); не похоже на подарок — None."""
    found = LINK.fullmatch(url) if isinstance(url, str) else None
    return found.groups() if found else None


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "stats/1.0"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:
        return resp.read(FILE_MAX + 1)


def drawing(layers):
    """Рисунок: набор фигур всех слоёв. Пусто — сравнивать нечего."""
    return frozenset(json.dumps(layer["shapes"], sort_keys=True) for layer in layers or [] if layer.get("shapes"))


def _prize(raw):
    parts = {part.get("id"): part for part in json.loads(raw).get("assets") or []}
    return drawing((parts.get(PART) or {}).get("layers"))


def find(client, url, fetch=fetch):
    """Номер эмодзи подарка или None: набора нет, рисунок не совпал. client — sender.BotClient бота звёзд.
    Сбой связи — исключение: спросим позже."""
    gift = parse(url)
    if not gift:
        return None
    try:
        want = _prize(fetch(FRAGMENT % ("%s-%s" % gift).lower()))
    except (ValueError, AttributeError, http.client.HTTPException):
        return None
    if not want:
        return None
    for sticker in (client.call("getStickerSet", {"name": gift[0] + "Skins"}) or {}).get("stickers") or []:
        if not sticker.get("custom_emoji_id") or not sticker.get("is_animated"):
            continue
        try:
            layers = json.loads(gzip.decompress(client.file(sticker["file_id"]))).get("layers")
        except (ValueError, OSError, EOFError):        # битый файл одного эмодзи остальным не мешает
            continue
        if drawing(layers) == want:
            return sticker["custom_emoji_id"]
    return None
