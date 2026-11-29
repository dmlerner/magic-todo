// Service worker for the v2 app (built from web2/sw.template.js by vite.config.ts; edit that).
// Keeps the app shell so the installed app opens at once, with or without the server. Shell files
// are stale-while-revalidate (MTD-94ue2k): the cached copy is served immediately and the network
// is asked in the background to refresh it, so a slow or reconnecting tailnet costs nothing. A
// stale page never lasts: a new build is a new worker (below), and the page reloads into it
// (src/sw-register.ts). The first load, with nothing cached yet, waits on the network; if that
// fails or tailscale serve answers 502/503/504 (the to-do server is down) there is nothing better
// to show. /api and /login are never touched: task data comes from the app's own saved list
// (src/data/live.ts), drawn at once on start.
//
// Each build has its own cache (CACHE has the build hash), so a new build is a new worker:
// it precaches its own files, takes over at once, and deletes every older cache, including
// v1's "mt-shell-v1". The page then reloads into the new build (src/sw-register.ts).
'use strict';

const BUILD = __BUILD__;
const CACHE = 'mt2-' + BUILD;
const SHELL = __SHELL__;

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE)
    .then((c) => c.addAll(SHELL.map((p) => new Request(p, { cache: 'reload' }))))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api') || url.pathname.startsWith('/login')) return;
  const key = req.mode === 'navigate' ? '/' : url.pathname;
  e.respondWith(caches.match(key, { cacheName: CACHE }).then((cached) => {
    // Always ask the network, and keep what it says for next time (even when the cache answers now).
    const net = fetch(req);
    e.waitUntil(net.then((r) => {
      if (!r.ok || r.type !== 'basic') return null;
      const copy = r.clone();
      return caches.open(CACHE).then((c) => c.put(key, copy));
    }).catch(() => {}));
    return cached || net;
  }));
});
