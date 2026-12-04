const CACHE_NAME = 'smart-schedule-v1';

self.addEventListener('install', (event) => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(clients.claim());
});

self.addEventListener('fetch', (event) => {
  // Always network-first so mobile and desktop stay strictly in sync
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
