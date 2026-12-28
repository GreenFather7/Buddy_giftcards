"""Какой NFT-подарок разыгрывается сейчас и номер его эмодзи — для бота звёзд (адрес /api/gift, без входа).

Бот ставит этот эмодзи в капсулу «Посмотреть подарок» под сообщением «Звёзды отправлены». Сразу после розыгрыша в 20:00
бот выбирает следующий подарок, поэтому спрашиваем его API раз в минуту. Наружу уходит только то, что и так видно всем
в канале: ссылка на подарок и номер эмодзи. Не нашли эмодзи — emoji_id пустой, бот поставит обычный 🎁.
"""
import logging
import threading
import time

from . import prizeicon

log = logging.getLogger("todaygift")

EVERY = 60
AGAIN = 600                      # эмодзи не нашли или нет связи — ищем снова через 10 минут
NOTHING = {"url": None, "emoji_id": None}


class TodayGift:
    def __init__(self, client, api, find=prizeicon.find, clock=time.time):
        """client — sender.BotClient бота звёзд; api — client.ApiClient (только чтение)."""
        self.client, self.api, self._find, self._clock = client, api, find, clock
        self.stop_event = threading.Event()
        self.now = dict(NOTHING)         # ответ целиком: подменяем новым словарём, не правим
        self._look_at = 0

    def start(self):
        threading.Thread(target=self._run, name="todaygift", daemon=True).start()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:     # фоновый поток не должен умирать; прошлый ответ остаётся
                log.warning("подарок дня не узнали (%s)", type(exc).__name__)
            self.stop_event.wait(EVERY)

    def tick(self):
        settings = self.api.get("/settings")
        gift = ((settings.get("raffle") or {}).get("gift") or {}) if isinstance(settings, dict) else {}
        url = gift.get("url") if prizeicon.parse(gift.get("url")) else None
        if url != self.now["url"]:
            self.now, self._look_at = {"url": url, "emoji_id": None}, 0
        if not url or self.now["emoji_id"] or self._clock() < self._look_at:
            return
        self._look_at = self._clock() + AGAIN
        icon = self._find(self.client, url)
        self.now = {"url": url, "emoji_id": icon}
        log.info("подарок дня %s, эмодзи %s", url, icon or "не нашли")
