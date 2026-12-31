"""Баланс USDT на своих кошельках в сети TON и сколько там TON на комиссии — тихая строка в углу главного экрана.

Адреса — в настройке USDT_WALLETS (install.sh wallets), в код не вписываем: он лежит в открытом репозитории.
Раз в 15 секунд два запроса к открытому TON Center (USDT и TON) сразу по всем кошелькам, без ключа. Только чтение: адрес
открытый, распоряжаться деньгами по нему нельзя. Сервис не ответил — остаётся прошлая цифра и её возраст.
На страницу полные адреса не отдаём, только последние четыре знака.
"""
import base64
import binascii
import json
import logging
import re
import threading
import time
import typing
import urllib.parse
import urllib.request

log = logging.getLogger("wallet")

API = "https://toncenter.com/api/v3/jetton/wallets"
TON_API = "https://toncenter.com/api/v3/accountStates"
USDT = "0:B113A994B5024A16719F69139328EB759596C38A25F59028B146FECDC3621DFE"    # выпуск USDT от Tether в TON
UNIT = 10 ** 6                # у USDT шесть знаков после запятой
TON_UNIT = 10 ** 9            # у TON девять
EVERY = 15                    # с кошелька платят каждые пару минут; без ключа сервис разрешает запрос в секунду
PAUSE = 1.5                   # между запросами USDT и TON
RETRY = 60                    # не ответил или попросил реже — ждём дольше обычного
TON_KEEP = 3600               # TON не обновлялся дольше — не показываем: старая цифра успокоит зря
TIMEOUT = 20
MAX_BYTES = 1 << 20
ADDRESS = re.compile(r"^[A-Za-z0-9_-]{48}$")
AMOUNT = re.compile(r"^[0-9]{1,30}$")


class Address(typing.NamedTuple):
    text: str       # как в настройке
    raw: str        # как отвечает сервис: «0:» и 64 знака
    name: str       # как показываем: «…» и последние четыре знака


def crc16(data):
    """Контрольная сумма адреса TON (CRC-16/XMODEM)."""
    value = 0
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            value = (value << 1 ^ 0x1021 if value & 0x8000 else value << 1) & 0xFFFF
    return value


def _address(text):
    if not ADDRESS.match(text):
        raise ValueError("не похоже на адрес TON")
    try:
        data = base64.urlsafe_b64decode(text)
    except binascii.Error:
        raise ValueError("не похоже на адрес TON")
    if crc16(data[:34]) != int.from_bytes(data[34:], "big"):
        raise ValueError("опечатка в адресе TON: не сходится контрольная сумма")
    chain = int.from_bytes(data[1:2], "big", signed=True)
    return Address(text, "%d:%s" % (chain, data[2:34].hex().upper()), "…" + text[-4:])


def parse(text):
    """Адреса из настройки (через запятую или пробел), без повторов. Неверный — ValueError."""
    found = {}
    for part in re.split(r"[,\s]+", text or ""):
        if part:
            item = _address(part)
            found.setdefault(item.raw, item)
    return tuple(found.values())


def balances(answer, wallets):
    """Остатки в миллионных долях USDT, в порядке настройки. Кошелька нет в ответе — ошибка, а не ноль."""
    rows = answer.get("jetton_wallets") if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        raise ValueError("в ответе нет списка кошельков")
    found = {str(row.get("owner")).upper(): str(row.get("balance")) for row in rows
             if isinstance(row, dict) and str(row.get("jetton")).upper() == USDT}
    out = tuple(found.get(item.raw, "") for item in wallets)
    if not all(AMOUNT.match(value) for value in out):
        raise ValueError("в ответе нет остатка по одному из кошельков")
    return tuple(int(value) for value in out)


def tons(answer, wallets):
    """Остатки TON в миллиардных долях, в порядке настройки. По кошельку нет ответа — None, а не ноль."""
    rows = answer.get("accounts") if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        raise ValueError("в ответе нет списка счетов")
    found = {str(row.get("address")).upper(): str(row.get("balance")) for row in rows if isinstance(row, dict)}
    values = (found.get(item.raw, "") for item in wallets)
    return tuple(int(value) if AMOUNT.match(value) else None for value in values)


def fetch_json(url):
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "stats/1.0"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:
        return json.loads(resp.read(MAX_BYTES))


class Wallet:
    def __init__(self, wallets, fetch=fetch_json):
        self.wallets = wallets
        self.fetch = fetch
        self.saved = None                  # (остатки USDT, когда получены)
        self.saved_ton = None              # (остатки TON, когда получены)
        self.stop_event = threading.Event()
        self.url = API + "?" + urllib.parse.urlencode(
            [("owner_address", item.text) for item in wallets] + [("jetton_address", USDT), ("limit", 50)])
        self.ton_url = TON_API + "?" + urllib.parse.urlencode(
            [("address", item.text) for item in wallets] + [("include_boc", "false")])

    def start(self):
        threading.Thread(target=self._run, name="wallet", daemon=True).start()

    def _run(self):
        while not self.stop_event.is_set():
            self.stop_event.wait(self.step())

    def step(self):
        """Одна попытка; возвращает, через сколько секунд следующая."""
        try:
            self.refresh()
            self.stop_event.wait(PAUSE)
            self.refresh_ton()
            return EVERY
        except Exception as exc:  # фоновый поток не должен умирать; адреса из запроса в журнал не пишем
            log.warning("баланс кошельков не обновился: %s", exc)
            return RETRY

    def refresh(self, now=None):
        found = balances(self.fetch(self.url), self.wallets)
        self.saved = (found, time.time() if now is None else now)

    def refresh_ton(self, now=None):
        found = tons(self.fetch(self.ton_url), self.wallets)
        self.saved_ton = (found, time.time() if now is None else now)

    def _tons(self, now):
        """Остатки TON для страницы: не узнали или узнали давно — None."""
        found, at = self.saved_ton or ((), 0)
        if not found or now - at > TON_KEEP:
            return [None] * len(self.wallets)
        return [None if value is None else round(value / TON_UNIT, 2) for value in found]

    def state(self, now=None):
        """Для страницы: всего, по кошелькам и сколько секунд назад узнали. Ещё не узнали — None."""
        if self.saved is None:
            return None
        found, at = self.saved
        now = time.time() if now is None else now
        return {"usdt": round(sum(found) / UNIT, 2), "age": max(0, round(now - at)),
                "rows": [{"name": item.name, "usdt": round(value / UNIT, 2), "ton": ton}
                         for item, value, ton in zip(self.wallets, found, self._tons(now))]}
