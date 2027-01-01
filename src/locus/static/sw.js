// Locus Service Worker for PWA
const CACHE_NAME = 'locus-v2';
const PRECACHE_URLS = [
  '/static/css/tailwind.css',
  '/static/css/app.css',
  '/static/js/app.js',
  '/static/js/htmx.min.js',
  '/static/manifest.json',
  '/static/icons/icon.svg'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(PRECACHE_URLS).catch(() => {
        // precache failure shouldn't block install
      });
    })
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((cacheNames) => {
      return Promise.all(
        cacheNames.map((name) => {
          if (name !== CACHE_NAME) {
            return caches.delete(name);
          }
        })
      );
    })
  );
  self.clients.claim();
});

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    // malformed payload: show a generic notification instead of dropping it
  }
  event.waitUntil(
    self.registration.showNotification(data.title || 'Locus', {
      body: data.body || '',
      icon: '/static/icons/icon-192.png',
      badge: '/static/icons/icon-192.png',
      tag: data.tag || 'locus-homework',
      data: { url: data.url || '/homework' }
    })
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const target = new URL((event.notification.data && event.notification.data.url) || '/homework', self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if (client.url === target) return client.focus();
      }
      return self.clients.openWindow(target);
    })
  );
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith('/static/')) return;

  // HTML references versioned assets (?v=), so the browser can keep them
  // immutable: serve those from the SW cache first, everything else network-first.
  const versioned = Boolean(url.searchParams.get('v'));
  event.respondWith(
    caches.match(event.request).then((cached) => {
      if (versioned && cached) return cached;
      return fetch(event.request).then((response) => {
        if (response && response.status === 200) {
          const clone = response.clone();
          caches.open(CACHE_NAME).then(async (cache) => {
            if (versioned) {
              const keys = await cache.keys();
              await Promise.all(keys.filter((key) => {
                const keyUrl = new URL(key.url);
                return keyUrl.pathname === url.pathname
                  && keyUrl.searchParams.has('v')
                  && key.url !== event.request.url;
              }).map((key) => cache.delete(key)));
            }
            await cache.put(event.request, clone);
          });
        }
        return response;
      }).catch(() => cached || caches.match(event.request, { ignoreSearch: true }));
    })
  );
});
