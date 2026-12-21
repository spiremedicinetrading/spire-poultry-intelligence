/* SPIRE Poultry Intelligence — service worker.
   Owner: SPIRE for Medicine Trading. Version 2026.12.21.1.

   Safe-update contract:
   - A new worker downloads its essential shell into a NEW versioned
     cache with cache.addAll(): if any essential file fails, install
     fails and the previous working version keeps serving untouched.
   - The new worker then WAITS. It never calls skipWaiting() by itself,
     so an update can never interrupt data entry or mix old/new assets
     in a live session. The page offers the update; only the farmer's
     tap posts SKIP_WAITING, after which the page reloads once.
   - Activation keeps the current cache, the previous release cache
     (rollback), and the runtime cache. It deletes only older caches.
   - User data (localStorage / IndexedDB) is never read, cleared, or
     migrated by this worker. Cache cleanup cannot delete farm data.
   - Only same-origin GET requests are handled. Cross-origin requests
     (registration POST, WhatsApp) are never intercepted or cached.
   - prices.json / version.json are network-first with cache fallback.
     broiler-license.json is network-only and never cached, so offline
     use never depends on a licence server.
   Release rule for SPIRE: bump VERSION (and version.json) with every
   release; keep PREVIOUS_CACHE pointing at the prior release cache. */
var VERSION = '2026.12.21.1';
var CACHE_NAME = 'spire-pwa-' + VERSION;
var PREVIOUS_CACHE = 'spire-poultry-v12-20261221';
var RUNTIME_CACHE = 'spire-runtime';
var ESSENTIAL = [
  'broiler-2026.html',
  'broiler.html',
  'manifest.webmanifest',
  'manifest.json',
  'icon-192.png',
  'icon-512.png',
  'offline.html',
  'version.json'
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      /* Atomic enough for safety: one failed essential file rejects
         install, the waiting worker is discarded, old version stays. */
      return cache.addAll(ESSENTIAL);
    })
    /* Deliberately NO self.skipWaiting() here. */
  );
});

self.addEventListener('message', function (event) {
  if (event.data && event.data.type === 'SKIP_WAITING') self.skipWaiting();
});

self.addEventListener('activate', function (event) {
  var keep = [CACHE_NAME, PREVIOUS_CACHE, RUNTIME_CACHE];
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) {
        return keep.indexOf(k) === -1;
      }).map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
  );
});

function networkFirst(event, cacheFallback) {
  return fetch(event.request, { cache: 'no-store' }).then(function (resp) {
    if (resp && resp.ok && cacheFallback) {
      var copy = resp.clone();
      caches.open(RUNTIME_CACHE).then(function (c) { c.put(event.request, copy); });
    }
    return resp;
  }).catch(function () {
    if (!cacheFallback) throw new Error('offline');
    return caches.match(event.request, { ignoreSearch: true });
  });
}

self.addEventListener('fetch', function (event) {
  if (event.request.method !== 'GET') return;
  var url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (/\/sw\.js$/.test(url.pathname)) return; /* worker revalidates itself */

  if (/\/broiler-license\.json$/.test(url.pathname)) {
    event.respondWith(fetch(event.request, { cache: 'no-store' }));
    return;
  }
  if (/\/(prices|version)\.json$/.test(url.pathname)) {
    event.respondWith(networkFirst(event, true));
    return;
  }

  var isBroiler = /\/(broiler-2026|broiler)\.html$/.test(url.pathname);
  if (event.request.mode === 'navigate' && !isBroiler) {
    /* Main app / other pages: fresh online, cached or offline page
       when offline. Their data storage is untouched either way. */
    event.respondWith(
      fetch(event.request).then(function (resp) {
        if (resp && resp.ok) {
          var copy = resp.clone();
          caches.open(RUNTIME_CACHE).then(function (c) { c.put(event.request, copy); });
        }
        return resp;
      }).catch(function () {
        return caches.match(event.request, { ignoreSearch: true })
          .then(function (hit) { return hit || caches.match('offline.html'); });
      })
    );
    return;
  }

  /* App shell (incl. broiler pages): cache-first from the versioned
     cache, so a session never mixes releases. New releases arrive
     only through the safe-update flow above. */
  event.respondWith(
    caches.match(event.request, { ignoreSearch: true }).then(function (cached) {
      if (cached) return cached;
      return fetch(event.request).then(function (resp) {
        if (resp && resp.ok) {
          var copy = resp.clone();
          caches.open(RUNTIME_CACHE).then(function (c) { c.put(event.request, copy); });
        }
        return resp;
      }).catch(function () {
        if (event.request.mode === 'navigate') return caches.match('offline.html');
        throw new Error('offline');
      });
    })
  );
});
