const CACHE_NAME = 'scout-events-v6';
const STATIC_ASSETS = [
  '/static/app.js',
  '/static/manifest.json',
  '/auth/login',
];

// Install: cache static shell
self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(STATIC_ASSETS))
  );
  self.skipWaiting();
});

// Activate: clean old caches
self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
    )
  );
  self.clients.claim();
});

// Fetch strategy:
// - Static assets (CSS CDN, images, JS): cache-first
// - Navigation & API: network-first with offline fallback
self.addEventListener('fetch', event => {
  const { request } = event;
  const url = new URL(request.url);

  // Skip non-GET and cross-origin (e.g. Tailwind CDN – browser handles those)
  if (request.method !== 'GET') return;
  if (url.origin !== self.location.origin) return;

  // Static files: cache-first
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(request).then(cached => cached || fetchAndCache(request))
    );
    return;
  }

  // Navigation: network-first, fall back to offline page
  event.respondWith(
    fetch(request)
      .then(response => {
        // Cache successful page loads for offline fallback
        if (response.ok && request.mode === 'navigate') {
          const clone = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(request, clone));
        }
        return response;
      })
      .catch(() => caches.match(request).then(cached => cached || offlinePage()))
  );
});

function fetchAndCache(request) {
  return fetch(request).then(response => {
    if (response.ok) {
      const clone = response.clone();
      caches.open(CACHE_NAME).then(cache => cache.put(request, clone));
    }
    return response;
  });
}

// Push notification handler
self.addEventListener('push', event => {
  let data = { title: 'Helm', body: 'New notification' };
  try { data = event.data ? event.data.json() : data; } catch (_) {}
  event.waitUntil(
    self.registration.showNotification(data.title || 'Helm', {
      body: data.body || '',
      icon: '/static/icons/icon-192.png',
      badge: '/static/icons/icon-192.png',
      tag: data.tag || 'helm-notification',
      data: { url: data.url || '/' },
    })
  );
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = event.notification.data?.url || '/';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
      for (const client of list) {
        if (client.url.includes(self.location.origin) && 'focus' in client) {
          client.navigate(url);
          return client.focus();
        }
      }
      return clients.openWindow(url);
    })
  );
});

function offlinePage() {
  return new Response(
    `<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Offline – Scout Events</title>
    <style>body{font-family:sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:100vh;background:#064e3b;color:white;text-align:center;padding:2rem}
    h1{font-size:2rem;margin-bottom:1rem}p{opacity:.8}button{margin-top:1.5rem;padding:.75rem 2rem;background:white;color:#064e3b;border:none;border-radius:.75rem;font-weight:600;font-size:1rem;cursor:pointer}</style>
    </head><body>
    <div style="font-size:4rem">⚓</div>
    <h1>You're Offline</h1>
    <p>Check your connection and try again.</p>
    <button onclick="location.reload()">Retry</button>
    </body></html>`,
    { headers: { 'Content-Type': 'text/html' } }
  );
}
