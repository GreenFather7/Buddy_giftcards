/* Оболочка приложения: страница открывается сразу и без сети показывает «нет связи».
   Данные (api/…) никогда не кешируются — только свежие с сервера. */
const CACHE = 'buddy-shell-v136';
const SHELL = ['./', 'style.css', 'weekday.js', 'weekcard.js', 'land.js', 'wall.js', 'replay.js', 'logos.js', 'ai.js', 'gptstats.js', 'vpnacts.js', 'project.js', 'projects.js', 'campaign.js', 'oneoff.js', 'newyear.js', 'raffle.js', 'winback.js', 'sound.js', 'partners.js', 'widget.js', 'people.js', 'wallet.js', 'app.js', 'manifest.webmanifest', 'icons/icon.svg', 'icons/icon-192.png', 'icons/stars.svg', 'icons/premium.svg', 'icons/gram.svg', 'icons/usdt-ton.svg', 'icons/ton.svg'];
const ROOT = new URL('./', self.location).pathname;

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith(ROOT + 'api/')) return;
  // Сначала сеть (обновления приходят сразу), без сети — сохранённая копия.
  event.respondWith(fetch(req).then((resp) => {
    if (resp.ok) {
      const copy = resp.clone();
      caches.open(CACHE).then((cache) => cache.put(req, copy));
    }
    return resp;
  }).catch(() => caches.match(req, { ignoreSearch: true })
    .then((hit) => hit || (req.mode === 'navigate' ? caches.match('./') : Response.error()))));
});
