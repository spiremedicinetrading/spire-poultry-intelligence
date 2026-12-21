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
   - prices.json is fetched network-first (never precached) so hourly
     price updates reach users on their next online load.
   - Install is staged and tolerant: the essential shell is cached
     first, demo.html follows in the background, and any single
     file failing cannot fail the whole install (see cacheOne).
   - On activate, every cache whose name is not the current version is
     deleted, so an old version can never serve stale files after an update.
   Cache name is tied to the app version: bump it with every release. */
var CACHE_NAME = 'spire-poultry-v12-20261221';
/* Essential shell: everything the app needs to open offline. demo.html
   (~7 MB) is deferred — see APP_SHELL_DEFERRED below. */
var APP_SHELL_ESSENTIAL = [
  './',
  'index.html',
  'manifest.json',
  'icon-192.png',
  'icon-512.png'
];
/* Deferred shell: large files cached in the background after the essential
   shell, so a slow or flaky link cannot block offline readiness. */
var APP_SHELL_DEFERRED = [
  'demo.html'
];
var APP_SHELL = APP_SHELL_ESSENTIAL.concat(APP_SHELL_DEFERRED);

/* Cache one file; a single failure (dropped connection, truncated ~7 MB
   download) resolves to null instead of rejecting, so one bad file can
   never fail the whole install. The file is re-fetched on demand later
   by the stale-while-revalidate fetch handler. */
function cacheOne(cache, url) {
  return cache.add(url).catch(function () { return null; });
}

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return Promise.all(APP_SHELL_ESSENTIAL.map(function (u) { return cacheOne(cache, u); }))
        .then(function () {
          /* demo.html downloads in the background; install does not wait. */
          APP_SHELL_DEFERRED.forEach(function (u) { cacheOne(cache, u); });
          return self.skipWaiting();
        });
    })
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
  /* V12 (market prices): prices.json changes hourly, so it is NOT in the
     install precache. Network-first with a cache fallback: online users
     always get the newest file, offline users get the last cached copy. */
  /* Broiler program updates frequently: network-first, never stale. */
  if (url.pathname.indexOf('broiler') > -1) {
    event.respondWith(
      fetch(event.request, { cache: 'no-store' }).then(function (resp) {
        if (resp && resp.ok) { var copy = resp.clone(); caches.open(CACHE_NAME).then(function (c) { c.put(event.request, copy); }); }
        return resp;
      }).catch(function () { return caches.match(event.request, { ignoreSearch: true }); })
    );
    return;
  }
  if (url.pathname === '/prices.json' || url.pathname.slice(-12) === '/prices.json') {
    event.respondWith(
      fetch(event.request).then(function (resp) {
        if (resp && resp.ok) {
          var copy = resp.clone();
          caches.open(CACHE_NAME).then(function (c) { c.put(event.request, copy); });
        }
        return resp;
      }).catch(function () { return caches.match(event.request, { ignoreSearch: true }); })
    );
    return;
  }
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
