const CACHE = 'trendbaby-v1';
const STATIC = ['/manifest.json', '/medya/apple-touch-icon.png', '/medya/icon-512.png', '/fonts/fonts.css'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(STATIC)).catch(() => {}));
  self.skipWaiting();
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
  );
  self.clients.claim();
});

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const u = new URL(req.url);
  if (u.origin !== self.location.origin) return;
  // Font ve ikonlar: cache-first
  if (u.pathname.startsWith('/fonts/') || u.pathname.startsWith('/medya/icon') || u.pathname.startsWith('/medya/apple-touch')) {
    e.respondWith(
      caches.match(req).then(hit => hit || fetch(req).then(res => {
        if (res.ok) { const cl = res.clone(); caches.open(CACHE).then(c => c.put(req, cl)); }
        return res;
      }))
    );
    return;
  }
  // Sayfalar ve fiyat verileri: her zaman network-first (güncel fiyat), çevrimdışında cache
  e.respondWith(
    fetch(req).then(res => {
      if (res.ok && (req.mode === 'navigate' || u.pathname === '/manifest.json')) {
        const cl = res.clone();
        caches.open(CACHE).then(c => c.put(req, cl));
      }
      return res;
    }).catch(() => caches.match(req))
  );
});
