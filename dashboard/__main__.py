"""Запуск: python3 -m dashboard"""
import logging
import os
import signal
import sys

from .client import ApiClient
from .config import Config
from .green import GreenClient
from .people import People
from .store import Store
from .sync import Syncer
from .web import serve


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config = Config(root)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    problems = config.problems()
    if problems:
        for line in problems:
            print("Ошибка настройки: " + line, file=sys.stderr)
        return 2

    store = Store(config.db_path)
    green = GreenClient(config.green_url, config.green_key) if config.green_key else None
    syncer = Syncer(store, ApiClient(config.api_url, config.api_key), config.poll_seconds, green=green,
                    people=People(config.db_path))
    server = serve(config, store, syncer)
    syncer.start()

    def stop(*_):
        syncer.stop_event.set()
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
