#!/usr/bin/env bash
# Установка статистики Buddy на сервер, где уже работают другие проекты.
#
# Что делает:  ставит программу в свою папку /opt/buddy-stats, под своим пользователем
#              buddy-stats, отдельной службой buddy-stats. Слушает только 127.0.0.1.
# Чего НЕ делает: не трогает веб-сервер (nginx и др.), чужие папки, службы, порты, Docker.
#              Ничего не ставит из пакетов — нужен только уже имеющийся python3.
#
#   bash install.sh            установить или обновить (настройки и данные сохраняются)
#   bash install.sh secrets    ввести или сменить ключ API и пароль входа
#   bash install.sh green-key  ввести или сменить ключ статистики smartAIbot (раздел на странице)
#   bash install.sh days-key   ввести или сменить ключ начисления дней VPN (подарки в рассылках)
#   bash install.sh wallets АДРЕС [АДРЕС…]  кошельки TON, чей остаток USDT показать (без адресов — убрать)
#   bash install.sh status     состояние службы и последние строки журнала
#   bash install.sh remove     удалить всё, что поставил этот скрипт
set -euo pipefail

APP=buddy-stats
DIR=${BUDDY_DIR:-/opt/$APP}
UNIT=${BUDDY_UNIT_DIR:-/etc/systemd/system}/$APP.service
REPO=${BUDDY_REPO:-GreenFather7/Buddy_giftcards}
BRANCH=${BUDDY_BRANCH:-claude/quirky-feynman-eqtwjn}
SRC=${BUDDY_SRC:-}                # необязательно: готовый архив .tar.gz вместо загрузки с GitHub
TMP_DIR=""
MARK="$DIR/.installed-by-buddy-stats"
ENV_FILE="$DIR/.env"
PORTS="8787 8788 8789 8790 8791 8792 8793 8794 8795"

say()  { printf '%s\n' "$*"; }
fail() { printf 'ОШИБКА: %s\n' "$*" >&2; exit 1; }

need_root() { [ "$(id -u)" = 0 ] || fail "запустите от root"; }

ours_or_free() {
  # Ничего чужого не занимаем: папка и служба либо свободны, либо поставлены этим скриптом.
  if [ -e "$DIR" ] && [ ! -e "$MARK" ]; then fail "папка $DIR уже существует и создана не этим скриптом — ничего не меняю"; fi
  if [ -e "$UNIT" ] && ! grep -q "^# $APP: установлено deploy/install.sh" "$UNIT"; then
    fail "служба $UNIT уже существует и создана не этим скриптом — ничего не меняю"
  fi
  if id "$APP" >/dev/null 2>&1 && [ ! -e "$MARK" ]; then fail "пользователь $APP уже существует — ничего не меняю"; fi
}

check_system() {
  command -v systemctl >/dev/null || fail "нет systemd (systemctl) — этот скрипт рассчитан на него"
  command -v python3 >/dev/null || fail "нет python3"
  command -v tar >/dev/null || fail "нет tar"
  python3 - <<'PY' || fail "нужен Python 3.8+ со SQLite 3.24+"
import sqlite3, sys
sys.exit(0 if sys.version_info >= (3, 8) and sqlite3.sqlite_version_info >= (3, 24) else 1)
PY
  local base free_mb mem_mb
  base=$(dirname "$DIR"); mkdir -p "$base"
  free_mb=$(df -Pm "$base" | awk 'NR==2 {print $4}')
  [ "$free_mb" -ge 2048 ] || fail "мало места на диске: свободно ${free_mb} МБ, нужно хотя бы 2048 (данные займут около 500 МБ)"
  mem_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  [ "$mem_mb" -ge 600 ] || fail "мало свободной памяти: ${mem_mb} МБ, нужно хотя бы 600 (чтобы не мешать соседним проектам)"
  say "Проверки пройдены: диск ${free_mb} МБ свободно, память ${mem_mb} МБ доступно."
}

fetch_code() {
  local tmp=$1 url="https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH"
  if [ -n "$SRC" ]; then cp "$SRC" "$tmp/src.tar.gz"
  elif command -v curl >/dev/null; then curl -fsSL "$url" -o "$tmp/src.tar.gz"
  elif command -v wget >/dev/null; then wget -q "$url" -O "$tmp/src.tar.gz"
  else python3 -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$url" "$tmp/src.tar.gz"
  fi
  mkdir "$tmp/app"
  tar -xzf "$tmp/src.tar.gz" -C "$tmp/app" --strip-components=1 --no-same-owner
  [ -f "$tmp/app/dashboard/__main__.py" ] && [ -f "$tmp/app/static/index.html" ] || fail "в архиве нет программы"
  python3 -m compileall -q "$tmp/app/dashboard" >/dev/null || fail "код не проходит проверку Python"
  find "$tmp/app" -name __pycache__ -type d -prune -exec rm -rf {} +
}

free_port() {
  local port
  for port in $PORTS; do
    if python3 -c 'import socket, sys; s = socket.socket(); s.bind(("127.0.0.1", int(sys.argv[1])))' "$port" 2>/dev/null; then
      echo "$port"; return
    fi
  done
  fail "порты 8787–8795 на 127.0.0.1 заняты"
}

env_get() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | head -n 1 || true; }

write_env() {   # ключ, пароль, порт; прочие строки .env (например, ключ smartAIbot) остаются как были
  local old_umask; old_umask=$(umask); umask 077
  {
    printf 'BUDDY_API_KEY=%s\nDASH_PASSWORD=%s\nDASH_HOST=127.0.0.1\nDASH_PORT=%s\nDASH_DB=%s\n' \
      "$1" "$2" "$3" "$DIR/data/buddy.db"
    if [ -f "$ENV_FILE" ]; then grep -vE '^(BUDDY_API_KEY|DASH_PASSWORD|DASH_HOST|DASH_PORT|DASH_DB)=' "$ENV_FILE" || true; fi
  } > "$ENV_FILE.new"
  umask "$old_umask"
  chown root:"$APP" "$ENV_FILE.new"; chmod 640 "$ENV_FILE.new"
  mv "$ENV_FILE.new" "$ENV_FILE"
}

ask_secrets() {
  [ -t 0 ] || fail "ключ и пароль вводятся с клавиатуры: запустите в терминале сервера «bash $DIR/app/deploy/install.sh secrets»"
  local key pass pass2 port
  say ""
  say "Ключ API статистики бота (начинается с bdy_). При вводе не отображается."
  read -rsp "Ключ: " key; echo
  case "$key" in ""|*[[:space:]]*) fail "ключ пустой или с пробелами";; esac
  case "$key" in bdy_*) ;; *) say "Внимание: ключ не начинается с bdy_ — проверьте, тот ли это ключ.";; esac
  say "Придумайте пароль для входа в статистику (не короче 10 знаков). При вводе не отображается."
  read -rsp "Пароль: " pass; echo
  read -rsp "Пароль ещё раз: " pass2; echo
  [ "$pass" = "$pass2" ] || fail "пароли не совпали"
  [ "${#pass}" -ge 10 ] || fail "пароль короче 10 знаков"
  case "$pass" in [[:space:]]*|*[[:space:]]|\"*|\'*) fail "пароль не должен начинаться с пробела или кавычки и кончаться пробелом";; esac
  port=$(env_get DASH_PORT); [ -n "$port" ] || port=$(free_port)
  write_env "$key" "$pass" "$port"
  say "Настройки записаны в $ENV_FILE (читать может только root и служба)."
}

write_unit() {
  cat > "$UNIT.new" <<EOF
# $APP: установлено deploy/install.sh
[Unit]
Description=Buddy statistics dashboard (read-only)
After=network-online.target
Wants=network-online.target

[Service]
User=$APP
Group=$APP
WorkingDirectory=$DIR/app
ExecStart=$(command -v python3) -m dashboard
Environment=PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
Restart=on-failure
RestartSec=15
# Не мешать соседним проектам: низкий приоритет и потолок памяти.
Nice=10
CPUWeight=50
MemoryMax=1G
TasksMax=256
# Доступ только к своей папке с данными; даже захватив процесс, на сервере ничего не изменить.
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$DIR/data
CapabilityBoundingSet=
RestrictSUIDSGID=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictNamespaces=yes
RestrictRealtime=yes
LockPersonality=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM

[Install]
WantedBy=multi-user.target
EOF
  mv "$UNIT.new" "$UNIT"
}

wait_up() {
  local port=$1 i
  for i in $(seq 1 30); do
    if python3 - "$port" <<'PY' 2>/dev/null
import sys, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
opener.open("http://127.0.0.1:%s/api/session" % sys.argv[1], timeout=3).read()
PY
    then return 0; fi
    sleep 1
  done
  return 1
}

start_service() {
  local port; port=$(env_get DASH_PORT)
  systemctl daemon-reload
  systemctl enable "$APP" >/dev/null 2>&1 || true
  systemctl restart "$APP"
  if wait_up "$port"; then
    say ""
    say "Готово: статистика работает на http://127.0.0.1:$port (только внутри сервера)."
    say "Первая загрузка истории оплат идёт несколько минут в фоне."
    say "Журнал:   journalctl -u $APP -n 50"
    say "Осталось открыть её наружу по HTTPS — см. раздел «Адрес с HTTPS» в README (deploy/nginx-location.conf)."
  else
    systemctl --no-pager --lines=25 status "$APP" || true
    fail "служба не ответила за 30 секунд — см. журнал выше. Соседние проекты не затронуты."
  fi
}

cmd_install() {
  need_root; ours_or_free; check_system
  TMP_DIR=$(mktemp -d); trap 'rm -rf "$TMP_DIR"' EXIT
  local tmp=$TMP_DIR
  say "Загружаю программу…"
  fetch_code "$tmp"

  id "$APP" >/dev/null 2>&1 || useradd --system --user-group --home-dir "$DIR" --no-create-home --shell /usr/sbin/nologin "$APP"
  mkdir -p "$DIR" "$DIR/data"
  touch "$MARK"
  chown root:"$APP" "$DIR"; chmod 750 "$DIR"
  chown "$APP":"$APP" "$DIR/data"; chmod 700 "$DIR/data"

  # Новый код ставится рядом и подменяется одним переименованием; прошлая версия остаётся в app.old.
  rm -rf "$DIR/app.new"
  cp -R "$tmp/app" "$DIR/app.new"
  chown -R root:"$APP" "$DIR/app.new"; chmod -R u=rwX,g=rX,o= "$DIR/app.new"
  ln -s ../.env "$DIR/app.new/.env"          # настройки лежат вне кода и переживают обновление
  if [ -d "$DIR/app" ]; then rm -rf "$DIR/app.old"; mv "$DIR/app" "$DIR/app.old"; fi
  mv "$DIR/app.new" "$DIR/app"
  write_unit
  say "Программа установлена в $DIR."

  if [ -z "$(env_get BUDDY_API_KEY)" ] || [ -z "$(env_get DASH_PASSWORD)" ]; then
    if [ -t 0 ]; then ask_secrets
    else
      systemctl daemon-reload
      say ""
      say "Осталось ввести ключ API и пароль входа. Выполните в терминале сервера:"
      say "    bash $DIR/app/deploy/install.sh secrets"
      return 0
    fi
  fi
  start_service
}

cmd_secrets() {
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  ask_secrets
  start_service
}

set_env() {   # ИМЯ ЗНАЧЕНИЕ: заменяет или добавляет одну строку .env, остальные не трогает
  local old_umask; old_umask=$(umask); umask 077
  {
    if [ -f "$ENV_FILE" ]; then grep -v "^$1=" "$ENV_FILE" || true; fi
    printf '%s=%s\n' "$1" "$2"
  } > "$ENV_FILE.new"
  umask "$old_umask"
  chown root:"$APP" "$ENV_FILE.new"; chmod 640 "$ENV_FILE.new"
  mv "$ENV_FILE.new" "$ENV_FILE"
}

cmd_green_key() {
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  local key
  say "Ключ статистики smartAIbot. Вставьте его один раз и сразу нажмите Enter (на экране он не появится)."
  read -rsp "Ключ: " key; echo
  case "$key" in ""|*[[:space:]]*) fail "ключ пустой или с пробелами — ничего не изменено";; esac
  set_env GREEN_METRICS_KEY "$key"
  start_service
  say "Раздел smartAIbot появится на странице в течение минуты."
}

cmd_live_key() {
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  local key
  say "Ключ живых данных smartAIbot и BuddyVPN. Вставьте его один раз и сразу нажмите Enter (на экране он не появится)."
  read -rsp "Ключ: " key; echo
  case "$key" in ""|*[[:space:]]*) fail "ключ пустой или с пробелами — ничего не изменено";; esac
  set_env GREEN_LIVE_KEY "$key"
  start_service
  say "Вкладка «Проекты» появится на странице в течение минуты."
}

cmd_days_key() {   # пишущий ключ: им начисляем дни VPN в подарок
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  local key
  say "Ключ начисления дней VPN. Вставьте его один раз и сразу нажмите Enter (на экране он не появится)."
  say "Сами по себе дни никому не уйдут: только вместе с письмом, которое вы одобрите."
  read -rsp "Ключ: " key || [ -n "$key" ]; echo
  case "$key" in ""|*[[:space:]]*) fail "ключ пустой или с пробелами — ничего не изменено";; esac
  printf '%s' "$key" | grep -Eq '^[A-Za-z0-9._~+/=-]{20,}$' || fail "не похоже на ключ — ничего не изменено"
  set_env VPN_DAYS_KEY "$key"
  start_service
  say "Ключ начисления дней сохранён."
}

cmd_pay_key() {
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  local key
  say "Ключ API бота Buddy Pay. Вставьте его один раз и сразу нажмите Enter (на экране он не появится)."
  read -rsp "Ключ: " key || [ -n "$key" ]; echo
  case "$key" in ""|*[[:space:]]*) fail "ключ пустой или с пробелами — ничего не изменено";; esac
  set_env BUDDY_PAY_KEY "$key"
  start_service
  say "Ключ сохранён. Данные Buddy Pay появятся на странице, когда раздел будет готов."
}

cmd_wallets() {   # адреса TON открытые, поэтому — параметрами, а не скрытым вводом
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  local list; list=$(IFS=,; printf '%s' "$*")
  (cd "$DIR/app" && PYTHONDONTWRITEBYTECODE=1 python3 -c 'import sys; from dashboard.wallet import parse; parse(sys.argv[1])' "$list" 2>/dev/null) \
    || fail "в адресах опечатка — ничего не изменено"
  set_env USDT_WALLETS "$list"
  start_service
  say "Кошельков: $#. Остаток USDT появится в углу главного экрана в течение минуты."
}

cmd_bot_token() {
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  local which="${1:-stars}" var title key
  case "$which" in
    stars) var=STARS_BOT_TOKEN; title="бота звёзд" ;;
    steam) var=STEAM_BOT_TOKEN; title="Steam-бота" ;;
    gram)  var=GRAM_BOT_TOKEN;  title="Gram-бота" ;;
    gpt)   var=GPT_BOT_TOKEN;   title="GPT-бота (ChatGPT Buddy)" ;;
    vpn)   var=VPN_BOT_TOKEN;   title="VPN-бота (VPN • Buddy)" ;;
    *) fail "какой бот: stars, steam, gram, gpt или vpn (например: install.sh bot-token vpn)" ;;
  esac
  say "Токен $title (у @BotFather) — для рассылок возврата его покупателям. Вставьте его один раз и сразу нажмите Enter (на экране он не появится)."
  say "Рассылка сама не начнётся: её включают кнопкой во вкладке «Возвраты», а тексты — кнопкой «Одобрить»."
  read -rsp "Токен: " key || [ -n "$key" ]; echo
  case "$key" in ""|*[[:space:]]*) fail "токен пустой или с пробелами — ничего не изменено";; esac
  printf '%s' "$key" | grep -Eq '^[0-9]{5,}:[A-Za-z0-9_-]{30,}$' || fail "не похоже на токен бота — ничего не изменено"
  set_env "$var" "$key"
  start_service
  say "Токен $title сохранён."
}

# Еженедельный разбор рассылок (его по расписанию запускает Claude через SSH): итоги без имён и ID — и
# новые варианты текстов «на проверку». Работает от имени службы, чтобы не менять владельца файлов базы.
review_run() {
  need_root
  [ -e "$MARK" ] || fail "сначала установите: bash install.sh"
  local db; db=$(env_get DASH_DB); db=${db:-$DIR/data/buddy.db}
  cd "$DIR/app" && runuser -u "$APP" -- env PYTHONDONTWRITEBYTECODE=1 python3 -m dashboard.review "$1" --db "$db"
}

cmd_status() {
  systemctl --no-pager --lines=15 status "$APP" || true
  say "Порт: $(env_get DASH_PORT)"
}

cmd_remove() {
  need_root
  [ -e "$MARK" ] || fail "в $DIR нет установки этого скрипта — ничего не удаляю"
  [ -t 0 ] || fail "удаление подтверждается с клавиатуры"
  local answer
  read -rp "Удалить службу $APP, пользователя $APP и папку $DIR со всеми данными? Введите «удалить»: " answer
  [ "$answer" = "удалить" ] || fail "отменено"
  systemctl disable --now "$APP" >/dev/null 2>&1 || true
  if grep -q "^# $APP: установлено deploy/install.sh" "$UNIT" 2>/dev/null; then rm -f "$UNIT"; fi
  systemctl daemon-reload
  rm -rf "$DIR"
  userdel "$APP" >/dev/null 2>&1 || true
  say "Удалено. Если добавляли блок в nginx — уберите его отдельно."
}

case "${1:-install}" in
  install) cmd_install ;;
  secrets) cmd_secrets ;;
  green-key) cmd_green_key ;;
  live-key) cmd_live_key ;;
  days-key) cmd_days_key ;;
  pay-key) cmd_pay_key ;;
  bot-token) cmd_bot_token "${2:-stars}" ;;
  wallets) shift; cmd_wallets "$@" ;;
  review-export) review_run export ;;
  review-propose) review_run propose ;;
  status)  cmd_status ;;
  remove)  cmd_remove ;;
  *) fail "неизвестная команда: $1 (install, secrets, green-key, live-key, days-key, pay-key, bot-token, wallets, review-export, review-propose, status, remove)" ;;
esac
