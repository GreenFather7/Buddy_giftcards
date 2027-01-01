"""Запуск: python3 -m dashboard"""
import logging
import os
import signal
import sqlite3
import sys

from . import campaign, winback
from .client import ApiClient
from .config import Config
from .events import Events
from .green import GreenClient
from .joinform import JoinForm
from .keepclient import KeepClient
from .live import Live, LiveClient
from .newyear import NewYear
from .oneoff import Oneoff
from .paybot import PayBot, PayClient
from .people import People
from .raffle import Raffle
from .sender import BotClient, Sender
from .store import Store
from .sync import Syncer
from .todaygift import TodayGift
from .vpnnewyear import VpnNewYear
from .vpndays import DaysClient
from .wallet import Wallet, parse as parse_wallets
from .web import serve


def seed_texts(store):
    """Тексты рассылок из кода — сразу при запуске: новые тексты после обновления видны во вкладке «Возвраты»,
    не дожидаясь выбора людей в 10:00. Людям уходят только одобренные."""
    try:
        campaign.seed(store.db, winback.GROUPS, store.now())
        store.db.commit()
    except sqlite3.Error:
        logging.getLogger(__name__).exception("тексты рассылок не обновились — обновятся при выборе людей")
        store.db.rollback()


def open_wallet(text):
    """Остаток USDT на кошельках из настройки. Нет адресов или в них опечатка — без него, остальное работает."""
    try:
        wallets = parse_wallets(text)
    except ValueError as exc:
        logging.getLogger(__name__).error("USDT_WALLETS: %s — баланс не показываем", exc)
        return None
    return Wallet(wallets) if wallets else None


def main():
    root =os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config = Config(root)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    problems = config.problems()
    if problems:
        for line in problems:
            print("Ошибка настройки: " + line, file=sys.stderr)
        return 2

    store = Store(config.db_path)
    seed_texts(store)
    green =GreenClient(config.green_url, config.green_key) if config.green_key else None
    syncer = Syncer(store, ApiClient(config.api_url, config.api_key), config.poll_seconds, green=green,
                    people=People(config.db_path))
    syncer.events = Events(store, syncer.client)   # действия людей в ботах: разделы, экраны оплаты, где остановился
    # Проекты smartAIbot и BuddyVPN: свои потоки, свой ключ; сбой входа не мешает оплатам ботов
    syncer.live = Live(config.db_path, LiveClient(config.live_url, config.live_key)) if config.live_key else None
    syncer.pay = PayBot(config.db_path, PayClient(config.pay_url, config.pay_key)) if config.pay_key else None
    # Рассылки возврата от имени ботов звёзд, Steam и Gram: каждый — только со своим токеном и только когда
    # рассылка включена во вкладке «Возвраты»
    clients = {bot: BotClient(token) for bot, token in config.bot_tokens.items() if token}
    days = DaysClient(config.days_url, config.days_key) if config.days_key else None     # дни VPN в подарок
    syncer.sender = Sender(config.db_path, clients, store.now, days) if clients else None
    # Разовое письмо всем от бота звёзд: уходит только после «Одобрить» во вкладке «Возвраты»
    syncer.oneoff = Oneoff(config.db_path, KeepClient(config.bot_tokens["stars"]), store.now) if "stars" in clients else None
    # Новогоднее письмо GPT-бота на 31 декабря — тоже только после «Одобрить»
    syncer.newyear = NewYear(config.db_path, KeepClient(config.bot_tokens["gpt"]), store.now) if "gpt" in clients else None
    # Новогоднее письмо VPN-бота — всем его людям, 31 декабря
    syncer.vpnyear = VpnNewYear(config.db_path, KeepClient(config.bot_tokens["vpn"]), store.now) if "vpn" in clients else None
    # За час до розыгрыша NFT — тем, кому не хватает билета (проверка на неделю, половине людей)
    syncer.raffle = (Raffle(config.db_path, clients["stars"], ApiClient(config.api_url, config.api_key), store.now)
                     if "stars" in clients else None)
    # Подарок дня и его эмодзи — боту звёзд по адресу /api/gift, для сообщения «Звёзды отправлены»
    syncer.gift = TodayGift(clients["stars"], ApiClient(config.api_url, config.api_key)) if "stars" in clients else None
    # Анкета «Хочу стать партнёром»: открыта только тем, кому ушло письмо с приглашением
    syncer.join = JoinForm(config.db_path, clients["stars"], config.bot_tokens["stars"]) if "stars" in clients else None
    syncer.wallet = open_wallet(config.usdt_wallets)
    server = serve(config, store, syncer)
    syncer.start()
    if syncer.live:
        syncer.live.start()
    if syncer.pay:
        syncer.pay.start()
    if syncer.sender:
        syncer.sender.start()
    if syncer.oneoff:
        syncer.oneoff.start()
    if syncer.newyear:
        syncer.newyear.start()
    if syncer.vpnyear:
        syncer.vpnyear.start()
    if syncer.raffle:
        syncer.raffle.start()
    if syncer.gift:
        syncer.gift.start()
    if syncer.wallet:
        syncer.wallet.start()

    def stop(*_):
        syncer.stop_event.set()
        if syncer.live:
            syncer.live.stop_event.set()
        if syncer.pay:
            syncer.pay.stop_event.set()
        if syncer.sender:
            syncer.sender.stop_event.set()
        if syncer.oneoff:
            syncer.oneoff.stop_event.set()
        if syncer.newyear:
            syncer.newyear.stop_event.set()
        if syncer.vpnyear:
            syncer.vpnyear.stop_event.set()
        if syncer.raffle:
            syncer.raffle.stop_event.set()
        if syncer.gift:
            syncer.gift.stop_event.set()
        if syncer.wallet:
            syncer.wallet.stop_event.set()
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    logging.info("Дашборд: http://%s:%s  (пароль %s)", config.host, config.port,
                 "задан" if config.password else "не задан, доступ только с этого компьютера")
    if not store.ready:
        logging.info("Первая загрузка истории займёт несколько минут — страница покажет прогресс")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        syncer.stop_event.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
