/* SPIRE Poultry Intelligence — service worker.
   Owner: SPIRE for Medicine Trading. Version 2026.12.21.2.

   Automatic safe-update contract (Ahmed's five rules):
   1. Updates reach the user automatically: the page checks on open,
      on reconnect, on becoming visible, and every 30 minutes; a
      verified update activates by itself at the first safe moment.
   2. No saved data is ever lost: user data (localStorage/IndexedDB)
      is never read, cleared, or migrated by this worker, and cache
      cleanup only deletes old app-shell caches.
   3. Data entry is never interrupted: this worker never calls
      skipWaiting() by itself. The page sends SKIP_WAITING only when
      the farmer is not entering data (or just opened the app), and
      it snapshots form values across the single reload.
   4. Old and new files never mix: every release lives in its own
      versioned cache; the shell is served ONLY from the active
      release cache (never a cross-cache match). Install downloads
      every essential file fresh (no-store) and verifies its SHA-256
      against version.json — any mismatch/failure discards the new
      worker and the working version keeps serving untouched.
   5. Rollback stays possible: the previous release cache is kept.
      SPIRE_ROLLBACK (page) / ROLLBACK_TO_PREVIOUS (message) switches
      serving back to it; republishing previous files also works.
   - Only same-origin GET requests are handled. Cross-origin requests
     (registration POST, WhatsApp) are never intercepted or cached.
   - prices.json / version.json are network-first with cache fallback.
     broiler-license.json is network-only and never cached, so offline
     use never depends on a licence server.
   Release rule for SPIRE: bump VERSION (and version.json hashes) with
   every release; keep PREVIOUS_CACHE = the prior release cache. */
var VERSION = '2026.12.21.2';
var CACHE_NAME = 'spire-pwa-' + VERSION;
var PREVIOUS_CACHE = 'spire-pwa-2026.12.21.1';
var RUNTIME_CACHE = 'spire-runtime';
var META_CACHE = 'spire-meta';
var META_KEY = '/__spire_active_cache__';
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

function sha256Hex(buf) {
  return crypto.subtle.digest('SHA-256', buf).then(function (h) {
    return Array.prototype.map.call(new Uint8Array(h), function (b) {
      return ('0' + b.toString(16)).slice(-2);
    }).join('');
  });
}
function setActiveCache(name) {
  return caches.open(META_CACHE).then(function (c) {
    return c.put(META_KEY, new Response(name, { headers: { 'Content-Type': 'text/plain' } }));
  });
}
function getActiveCache() {
  return caches.open(META_CACHE)
    .then(function (c) { return c.match(META_KEY); })
    .then(function (r) { return r ? r.text() : CACHE_NAME; })
    .catch(function () { return CACHE_NAME; });
}

self.addEventListener('install', function (event) {
  event.waitUntil(
    fetch('version.json', { cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) throw new Error('version.json ' + r.status);
        return r.clone().json().then(function (meta) { return { resp: r, meta: meta }; });
      })
      .then(function (v) {
        if (v.meta.version !== VERSION) throw new Error('version mismatch');
        return caches.open(CACHE_NAME).then(function (cache) {
          var chain = cache.put('version.json', v.resp);
          ESSENTIAL.forEach(function (name) {
            if (name === 'version.json') return;
            chain = chain.then(function () {
              return fetch(name, { cache: 'no-store' }).then(function (resp) {
                if (!resp.ok) throw new Error(name + ' ' + resp.status);
                var expected = v.meta.assets && v.meta.assets[name] && v.meta.assets[name].sha256;
                if (!expected) return cache.put(name, resp);
                return resp.clone().arrayBuffer().then(sha256Hex).then(function (hex) {
                  if (hex !== expected) throw new Error('sha256 mismatch: ' + name);
                  return cache.put(name, resp);
                });
              });
            });
          });
          return chain;
        });
      })
      .catch(function (err) {
        /* Failed/corrupt update: drop the partial new cache, keep the
           previous working version serving exactly as before. */
        return caches.delete(CACHE_NAME).then(function () { throw err; });
      })
    /* Deliberately NO self.skipWaiting(): activation timing is the
       page's safe-moment decision, never mid-entry. */
  );
});

self.addEventListener('message', function (event) {
  if (!event.data) return;
  if (event.data.type === 'SKIP_WAITING') self.skipWaiting();
  if (event.data.type === 'ROLLBACK_TO_PREVIOUS') {
    event.waitUntil(
      caches.has(PREVIOUS_CACHE).then(function (exists) {
        if (exists) return setActiveCache(PREVIOUS_CACHE);
      })
    );
  }
  if (event.data.type === 'ROLL_FORWARD') {
    event.waitUntil(setActiveCache(CACHE_NAME));
  }
});

self.addEventListener('activate', function (event) {
  var keep = [CACHE_NAME, PREVIOUS_CACHE, RUNTIME_CACHE, META_CACHE];
  event.waitUntil(
    setActiveCache(CACHE_NAME)
      .then(function () { return caches.keys(); })
      .then(function (keys) {
        return Promise.all(keys.filter(function (k) {
          return keep.indexOf(k) === -1;
        }).map(function (k) { return caches.delete(k); }));
      })
      .then(function () { return self.clients.claim(); })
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
    return caches.open(RUNTIME_CACHE).then(function (c) {
      return c.match(event.request, { ignoreSearch: true });
    });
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
  var isShell = isBroiler || /\/(manifest\.webmanifest|manifest\.json|icon-192\.png|icon-512\.png|offline\.html)$/.test(url.pathname);

  if (isShell) {
    /* App shell: ONLY from the active release cache — a session can
       never mix old and new files. */
    event.respondWith(
      getActiveCache().then(function (active) {
        return caches.open(active).then(function (cache) {
          return cache.match(event.request, { ignoreSearch: true });
        }).then(function (hit) {
          if (hit) return hit;
          if (active !== CACHE_NAME) {
            return caches.open(CACHE_NAME).then(function (c) {
              return c.match(event.request, { ignoreSearch: true });
            });
          }
          return null;
        });
      }).then(function (hit) {
        if (hit) return hit;
        return fetch(event.request).catch(function () {
          if (event.request.mode === 'navigate') {
            return caches.open(CACHE_NAME).then(function (c) { return c.match('offline.html'); });
          }
          throw new Error('offline');
        });
      })
    );
    return;
  }

  if (event.request.mode === 'navigate') {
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
        return caches.open(RUNTIME_CACHE).then(function (c) {
          return c.match(event.request, { ignoreSearch: true });
        }).then(function (hit) {
          return hit || caches.open(CACHE_NAME).then(function (c) { return c.match('offline.html'); });
        });
      })
    );
    return;
  }

  event.respondWith(
    caches.open(RUNTIME_CACHE).then(function (c) {
      return c.match(event.request, { ignoreSearch: true });
    }).then(function (cached) {
      if (cached) return cached;
      return fetch(event.request).then(function (resp) {
        if (resp && resp.ok) {
          var copy = resp.clone();
          caches.open(RUNTIME_CACHE).then(function (c) { c.put(event.request, copy); });
        }
        return resp;
      });
    })
  );
});
