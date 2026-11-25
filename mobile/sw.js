// The app shell, kept for when the PC cannot be reached. Only these files are cached; the sealed
// /r/ requests (POST) are never touched.
const CACHE = 'cuse-remote-1';
const SHELL = ['./', 'index.html', 'app.css', 'app.js', 'client.js', 'crypto.js', 'icon.svg', 'manifest.webmanifest',
  'vendor/noble-ciphers/salsa.js', 'vendor/noble-ciphers/_arx.js', 'vendor/noble-ciphers/_poly1305.js',
  'vendor/noble-ciphers/utils.js'];

self.addEventListener('install', (ev) => {
  ev.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (ev) => {
  ev.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (ev) => {
  const url = new URL(ev.request.url);
  if (ev.request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/r/')) return;
  // Network first, so an updated app shows at once; the cache when the PC is out of reach.
  ev.respondWith(fetch(ev.request).then((res) => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(ev.request, copy)); }
    return res;
  }).catch(() => caches.match(ev.request, { ignoreSearch: true })));
});
