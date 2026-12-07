/* SPIRE Poultry Intelligence — service worker (V12).
   Offline support: after the first online load, the app shell is cached on
   the device and the app opens and works with NO network. Strategy is
   stale-while-revalidate for same-origin GET requests: serve the cached
   copy instantly, refresh the cache in the background when online.
   - Only same-origin GET requests are ever cached. The Google Apps Script
     registration POST is a cross-origin POST: it is never intercepted and
     never cached (the page code retries it when back online).
   - The worker file itself is never cached here; the browser revalidates it
     on every load, so the next published version replaces this worker.
   - On activate, every cache whose name is not the current version is
     deleted, so an old version can never serve stale files after an update.
   Cache name is tied to the app version: bump it with every release. */
var CACHE_NAME = 'spire-poultry-v12';
var APP_SHELL = [
  './',
  'index.html',
  'demo.html',
  'manifest.json',
  'icon-192.png',
  'icon-512.png'
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(function (cache) { return cache.addAll(APP_SHELL); })
      .then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return k !== CACHE_NAME; }).map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (event) {
  if (event.request.method !== 'GET') return;
  var url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return; /* never cache third-party hosts */
  if (url.pathname === '/sw.js' || url.pathname.slice(-6) === '/sw.js') return; /* revalidate the worker itself */
  event.respondWith(
    caches.match(event.request, { ignoreSearch: true }).then(function (cached) {
      var network = fetch(event.request).then(function (resp) {
        if (resp && resp.ok) {
          var copy = resp.clone();
          caches.open(CACHE_NAME).then(function (c) { c.put(event.request, copy); });
        }
        return resp;
      }).catch(function () { return cached; });
      return cached || network;
    })
  );
});
