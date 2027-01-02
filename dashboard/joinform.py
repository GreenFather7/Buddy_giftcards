"""Анкета «Хочу стать партнёром»: письмо бота звёзд с кнопкой, страница внутри Telegram и заявка владельцу.

Кнопка письма открывает static/join.html прямо в Telegram (Mini App). Кто её открыл, говорит сам Telegram: страница
присылает подписанную им строку initData, подпись проверяется токеном бота. Открыта анкета только тем, кому ушло
письмо (join_people), остальным — «анкета по приглашению»: пока идёт проба, её видит только тот, кому письмо прислали.

Заявка лежит в базе, а карточка приходит тому, кто звал (boss). Процент партнёру бот пока считает общий, 40%:
свои условия ставит разработчик бота, здесь только заявки.
"""
import hashlib
import hmac
import json
import logging
import re
import sqlite3
import threading
import time
import urllib.parse

from . import campaign, reffriend

log = logging.getLogger("joinform")

PAGE = "https://crl.buddygpt.ru/stats/join.html"
TEXT = ("Привет, {имя}!\nВы один из самых активных у нас, спасибо!\n"
        "Приглашаем вас стать партнёром Buddy на особых условиях. Вы приводите людей, а мы отдаём вам **50% прибыли "
        "с каждой их покупки** вместо обычных 40%, это около 14 ₽ со 100 звёзд.\n"
        "Есть канал, чат или много знакомых? Посчитайте, сколько заработаете, и оставьте заявку: там три коротких вопроса.")
BUTTON = "Хочу стать партнёром"
HEAD = ("5472212780952066876", "🤑")      # утка под дождём из денег, набор TgDuckX
SIZES = {"s": "до 1 000", "m": "1–10 тысяч", "l": "10–100 тысяч", "xl": "больше 100 тысяч"}

PLACE_MAX, HOW_MAX, INIT_MAX = 200, 500, 3000
FRESH = 86400                 # сколько действует подпись Telegram: страница открыта дольше суток — открыть заново
WAIT, TRIES_MAX = 10, 20      # заявку можно исправить, но не чаще раза в 10 секунд и не больше 20 раз
SPACES = re.compile(r"\s+")
CHANNEL = re.compile(r"(?:https?://)?(?:t\.me/|telegram\.me/|@)([A-Za-z][A-Za-z0-9_]{3,31})/?")

SCHEMA = """
CREATE TABLE IF NOT EXISTS join_people(
  user_id INTEGER PRIMARY KEY, boss INTEGER NOT NULL, invited INTEGER NOT NULL,
  asked INTEGER, tries INTEGER NOT NULL DEFAULT 0, name TEXT, username TEXT, place TEXT, size TEXT, how TEXT)"""


class Refused(Exception):
    """Отказ с кодом ответа и словами для человека."""

    def __init__(self, status, text):
        super().__init__(text)
        self.status, self.text = status, text


def _now(now):
    return int(time.time() if now is None else now)


def visitor(init, token, now=None):
    """Кто открыл страницу: {id, name, username} из строки initData. Подпись чужая или старая — None."""
    if not isinstance(init, str) or not init or len(init) > INIT_MAX:
        return None
    try:
        pairs = urllib.parse.parse_qsl(init, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    fields = dict(pairs)
    sign = fields.pop("hash", "")
    if len(fields) + 1 != len(pairs):                # одно поле дважды: что именно подписано, непонятно
        return None
    text = "\n".join("%s=%s" % item for item in sorted(fields.items()))
    key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    good = hmac.new(key, text.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good.encode("ascii"), sign.encode("utf-8")):
        return None
    try:
        signed, user = int(fields["auth_date"]), json.loads(fields["user"])
        uid = user["id"]
    except (KeyError, ValueError, TypeError):
        return None
    if not isinstance(uid, int) or isinstance(uid, bool) or not -300 <= _now(now) - signed <= FRESH:
        return None
    return {"id": uid, "name": _line(user.get("first_name"), 64), "username": _line(user.get("username"), 32)}


def _line(text, limit):
    """Одна строка без лишних пробелов, не длиннее limit."""
    return SPACES.sub(" ", text).strip()[:limit] if isinstance(text, str) else ""


def answers(body):
    """Ответы из анкеты: (где люди, сколько их, как будет звать). Не хватает ответа — Refused с подсказкой."""
    place, how, size = _line(body.get("place"), PLACE_MAX), _line(body.get("how"), HOW_MAX), body.get("size")
    if len(place) < 3:
        raise Refused(400, "Напишите, где ваши люди")
    if not isinstance(size, str) or size not in SIZES:
        raise Refused(400, "Выберите, сколько там людей")
    return place, size, how


def message(name):
    """Письмо для sendRichMessage: утка с деньгами в заголовке, текст и кнопка, которая открывает анкету."""
    text = campaign.fill(TEXT, {"имя": name} if name else {})
    rich = campaign.rich_message(text, reffriend.GROUP, BUTTON, product="inviter")
    body = [block for block in rich["blocks"] if block["type"] != "buttons"]
    body[0] = dict(body[0], text=[campaign._emoji(*HEAD) if isinstance(part, dict) and part["type"] == "custom_emoji" else part
                                  for part in body[0]["text"]])
    button = {"text": BUTTON, "style": campaign.BUTTON_STYLE, "web_app": {"url": PAGE}}
    return {"rich_message": dict(rich, blocks=body + [{"type": "buttons", "buttons": [button]}])}


def channel_url(place):
    """Ссылка на канал из ответа — только на t.me; всё остальное остаётся просто текстом."""
    found = CHANNEL.fullmatch(place)
    return "https://t.me/" + found.group(1) if found else None


def card(row):
    """Заявка для владельца. Ответы — обычным текстом: разметку и ссылки человек сюда не вставит."""
    def line(title, value):
        return {"type": "paragraph", "text": [{"type": "bold", "text": title + ": "}, value]}
    who = row["name"] or "Без имени"
    blocks = [{"type": "heading", "size": campaign.HEADING_SIZE + 1,
               "text": [campaign._emoji(*reffriend.ICONS["inviter"]), " Новая заявка в партнёры"]},
              line("Кто", who + (" @" + row["username"] if row["username"] else "")),
              line("Где люди", row["place"]), line("Сколько", SIZES[row["size"]])]
    if row["how"]:
        blocks.append(line("Как будет звать", row["how"]))
    chat = "https://t.me/" + row["username"] if row["username"] else "tg://user?id=%d" % row["user_id"]
    buttons = [{"text": "Написать", "style": campaign.BUTTON_STYLE, "url": chat}]
    if channel_url(row["place"]):
        buttons.append({"text": "Открыть канал", "style": "primary", "url": channel_url(row["place"])})
    return {"rich_message": {"blocks": blocks + [{"type": "buttons", "buttons": buttons}], "skip_entity_detection": True}}


class JoinForm:
    """Приглашённые и их заявки — в той же базе, через своё соединение. client — бот звёзд, token — его же."""

    def __init__(self, db_path, client, token):
        self._db = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute(SCHEMA)
        self._db.commit()
        self._lock = threading.Lock()
        self._client, self._token = client, token

    def close(self):
        self._db.close()

    def invite(self, uid, name, boss, now=None):
        """Прислать письмо и открыть человеку анкету. Не отправилось — исключение, анкета остаётся закрытой."""
        self._client.call("sendRichMessage", dict(message(name), chat_id=uid))
        with self._lock, self._db:
            self._db.execute("INSERT INTO join_people(user_id, boss, invited) VALUES(?,?,?) "
                             "ON CONFLICT(user_id) DO UPDATE SET boss=excluded.boss, invited=excluded.invited",
                             (uid, boss, _now(now)))
            self._db.commit()

    def handle(self, body, now=None):
        """Запрос страницы: без ответов — кто пришёл, с ответами — заявка. Отказ — Refused."""
        now = _now(now)
        who = visitor(body.get("init"), self._token, now)
        if who is None:
            raise Refused(401, "Откройте анкету ещё раз кнопкой из письма")
        with self._lock:
            row = self._db.execute("SELECT * FROM join_people WHERE user_id=?", (who["id"],)).fetchone()
        if row is None:
            raise Refused(403, "Эта анкета открывается по приглашению из письма")
        if body.get("send") is not True:
            return {"ok": True, "name": who["name"], "sent": row["asked"] is not None}
        place, size, how = answers(body)
        with self._lock, self._db:                   # проверка и запись одним действием: двойное нажатие — одна заявка
            saved = self._db.execute(
                "UPDATE join_people SET asked=?, tries=tries+1, name=?, username=?, place=?, size=?, how=? "
                "WHERE user_id=? AND tries<? AND COALESCE(asked,0)<=?",
                (now, who["name"], who["username"], place, size, how, who["id"], TRIES_MAX, now - WAIT)).rowcount
            self._db.commit()
            row = self._db.execute("SELECT * FROM join_people WHERE user_id=?", (who["id"],)).fetchone()
        if not saved:
            raise Refused(429, "Заявка уже у нас")
        try:
            self._client.call("sendRichMessage", dict(card(row), chat_id=row["boss"]))
        except Exception as exc:                     # заявка уже в базе: человеку это не ошибка
            log.warning("заявка в партнёры сохранена, но карточка не отправилась: %s", exc)
        return {"ok": True, "name": who["name"], "sent": True}
