"""Настройки дашборда: читаются из переменных окружения и файла .env."""
import os


def load_env_file(path):
    """Подхватывает KEY=VALUE из .env, не перезаписывая уже заданные переменные."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            os.environ.setdefault(key, value)


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


PASSWORD_MIN = 10       # как требует install.sh: короткий пароль, вписанный в .env руками, не принимаем


class Config:
    def __init__(self, root):
        load_env_file(os.path.join(root, ".env"))
        env = os.environ
        self.root = root
        self.api_url = env.get("BUDDY_API_URL", "https://stars.buddygpt.ru/api/agent").rstrip("/")
        self.api_key = env.get("BUDDY_API_KEY", "").strip()
        # Статистика smartAIbot (необязательно): адрес входа и ключ. Без ключа раздел на странице скрыт.
        self.green_url = env.get("GREEN_METRICS_URL", "https://si.buddygpt.ru/api/green-metrics/mcp").strip()
        self.green_key = env.get("GREEN_METRICS_KEY", "").strip()
        # Живые данные проектов smartAIbot и BuddyVPN (необязательно). Без ключа вкладка «Проекты» их не показывает.
        self.live_url = env.get("GREEN_LIVE_URL", "https://si.buddygpt.ru/api/green-metrics/live").strip()
        self.live_key = env.get("GREEN_LIVE_KEY", "").strip()
        # Дни VPN в подарок (необязательно): метод VPN-бота и отдельный пишущий ключ. Без ключа подарки не выбираем и не шлём.
        self.days_url = env.get("VPN_DAYS_URL", "https://bot.buddygpt.ru/api/green/grant-days").strip()
        self.days_key = env.get("VPN_DAYS_KEY", "").strip()
        # Buddy Pay (PRO в музыкальных ботах): сводка его входа для аналитика. Без ключа карточки нет.
        self.pay_url = env.get("BUDDY_PAY_URL", "https://buddygpt.ru/buddypaybot/api/agent").strip()
        self.pay_key = env.get("BUDDY_PAY_KEY", "").strip()
        # Токены ботов — для рассылок возврата (необязательно): бот без токена не пишет своим покупателям.
        self.bot_token = env.get("STARS_BOT_TOKEN", "").strip()
        self.bot_tokens = {"stars": self.bot_token, "steam": env.get("STEAM_BOT_TOKEN", "").strip(),
                           "gram": env.get("GRAM_BOT_TOKEN", "").strip(), "gpt": env.get("GPT_BOT_TOKEN", "").strip(),
                           "vpn": env.get("VPN_BOT_TOKEN", "").strip()}
        # Кошельки TON, чей остаток USDT показать в углу главного экрана (необязательно): адреса через запятую.
        self.usdt_wallets = env.get("USDT_WALLETS", "").strip()
        self.host = env.get("DASH_HOST", "127.0.0.1").strip()
        self.port = _int("DASH_PORT", 8080)
        self.password = env.get("DASH_PASSWORD", "")
        self.db_path = env.get("DASH_DB", os.path.join(root, "data", "buddy.db"))
        # Как часто забирать новые оплаты, секунд.
        self.poll_seconds = max(10, _int("DASH_POLL_SECONDS", 30))
        self.static_dir = os.path.join(root, "static")

    def problems(self):
        """Причины, по которым запускаться нельзя (пустой список — всё в порядке)."""
        out = []
        if not self.api_key:
            out.append("Не задан ключ API: добавьте BUDDY_API_KEY в файл .env")
        local = self.host in ("127.0.0.1", "localhost", "::1")
        if self.password and len(self.password) < PASSWORD_MIN:
            out.append("Пароль входа короче %d знаков: задайте подлиннее (install.sh secrets)" % PASSWORD_MIN)
        if not local and not self.password:
            out.append(
                "Дашборд открыт наружу (DASH_HOST=%s), но пароль не задан: "
                "добавьте DASH_PASSWORD в файл .env" % self.host
            )
        return out
