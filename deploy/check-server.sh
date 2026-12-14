#!/usr/bin/env bash
# Осмотр сервера перед установкой статистики.
#
# Только читает: ничего не ставит, не меняет и не перезапускает.
# Печатает короткий отчёт без паролей и ключей: длинные строки, похожие на ключи,
# и логины в адресах заменяются на ***. Отчёт можно показать тому, кто помогает с установкой.
#
#   bash check-server.sh              общий осмотр
#   bash check-server.sh мой.домен    ещё и что сейчас отвечает на этом домене

set -u
export LC_ALL=C

ETC="${CHECK_ETC:-/etc}"
DOMAIN="${1:-}"
case "$DOMAIN" in *[!A-Za-z0-9.-]*) DOMAIN="" ;; esac

say() { printf '\n== %s ==\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }
# Прячет логин:пароль в адресах, токены ботов и любые длинные строки без пробелов и точек.
mask() {
  sed -E 's#(://)[^/@[:space:]]+@#\1***@#g; s#[0-9]{6,}:[A-Za-z0-9_-]{20,}#***#g; s#[A-Za-z0-9_-]{24,}#***#g'
}

say "Система"
( . /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-неизвестная система}" )
echo "ядро $(uname -r), $(uname -m), процессоров: $(nproc 2>/dev/null || echo '?')"
uptime 2>/dev/null | sed 's/^ *//'

say "Память и место"
free -m 2>/dev/null | awk 'NR == 1 || /^Mem|^Swap/'
df -h / /opt 2>/dev/null | awk '!seen[$0]++'

say "Python"
if have python3; then
  python3 -c 'import sys, sqlite3; print("python", sys.version.split()[0] + ",", "sqlite", sqlite3.sqlite_version)'
else
  echo "python3 не найден"
fi
have systemctl && systemctl --version 2>/dev/null | head -1

say "Кто слушает порты"
if have ss; then
  ss -ltnpH 2>/dev/null | awk '{
    prog = "?"
    if (match($0, /users:\(\("[^"]+"/)) prog = substr($0, RSTART + 9, RLENGTH - 10)
    print $4, prog
  }' | sort -u | head -60
  busy=" $(ss -ltnH 2>/dev/null | awk '{ print $4 }' | sed -E 's/.*:([0-9]+)$/\1/' | sort -un | tr '\n' ' ')"
  free_ports=""
  for port in 8787 8788 8789 8790 8791 8792 8793 8794 8795; do
    case "$busy" in *" $port "*) ;; *) free_ports="$free_ports $port" ;; esac
  done
  echo "свободные порты для статистики (8787-8795):${free_ports:- нет}"
else
  echo "команды ss нет"
fi

say "Веб-серверы"
found=""
for name in nginx apache2 httpd caddy traefik haproxy; do
  state=""
  have systemctl && state="$(systemctl is-active "$name" 2>/dev/null)"
  if have "$name" || [ "$state" = "active" ]; then
    echo "$name: ${state:-установлен}"
    found=1
  fi
done
[ -n "$found" ] || echo "не найдены (возможно, работают в Docker)"
have nginx && nginx -v 2>&1 | head -1

say "Docker"
if have docker; then
  containers="$(docker ps --format '{{.Names}} | {{.Image}} | {{.Ports}}' 2>/dev/null | mask | cut -c1-160 | head -40)"
  echo "${containers:-работающих контейнеров нет (или docker не отвечает)}"
else
  echo "docker не установлен"
fi

say "Сайты в nginx"
for file in "$ETC"/nginx/nginx.conf "$ETC"/nginx/conf.d/*.conf "$ETC"/nginx/sites-enabled/*; do
  [ -f "$file" ] || continue
  lines="$(grep -nE '^[[:space:]]*(server_name|listen|location|proxy_pass|fastcgi_pass|uwsgi_pass|root|alias|include|ssl_certificate|return)[[:space:]]' "$file" | mask | cut -c1-160)"
  [ -n "$lines" ] || continue
  echo "--- $file"
  echo "$lines"
done | head -220
[ -d "$ETC/nginx" ] || echo "каталога $ETC/nginx нет"

if [ -f "$ETC/caddy/Caddyfile" ]; then
  say "Сайты в Caddy"
  grep -nE '^[^[:space:]#].*\{[[:space:]]*$|reverse_proxy|^[[:space:]]*root[[:space:]]' "$ETC/caddy/Caddyfile" | mask | cut -c1-160 | head -60
fi

say "Сертификаты Let's Encrypt"
if [ -d "$ETC/letsencrypt/live" ]; then
  find "$ETC/letsencrypt/live" -mindepth 1 -maxdepth 1 -type d -exec basename {} \; 2>/dev/null | sort | head -40
else
  echo "каталога $ETC/letsencrypt/live нет"
fi

if [ -n "$DOMAIN" ]; then
  say "Домен $DOMAIN"
  grep -rlF "$DOMAIN" "$ETC/nginx" "$ETC/caddy" "$ETC/apache2" "$ETC/httpd" "$ETC/traefik" 2>/dev/null \
    | head -10 | sed 's/^/упоминается в: /'
  if have curl; then
    for path in / /stats/; do
      code="$(curl -s -o /dev/null -m 8 -w '%{http_code}' "https://$DOMAIN$path" 2>/dev/null)"
      echo "https://$DOMAIN$path -> ${code:-нет ответа}"
    done
  fi
fi

say "Следы прежней установки статистики"
left=""
[ -e /opt/buddy-stats ] && { echo "каталог /opt/buddy-stats уже есть"; left=1; }
[ -e /etc/systemd/system/buddy-stats.service ] && { echo "сервис buddy-stats уже есть"; left=1; }
id buddy-stats >/dev/null 2>&1 && { echo "пользователь buddy-stats уже есть"; left=1; }
[ -n "$left" ] || echo "нет"

say "Доступ к GitHub (нужен установщику)"
if have curl; then
  code="$(curl -s -o /dev/null -m 8 -w '%{http_code}' https://codeload.github.com/ 2>/dev/null)"
  echo "codeload.github.com -> ${code:-нет ответа}"
else
  echo "curl не установлен"
fi

printf '\nКонец отчёта. На сервере ничего не изменено.\n'
