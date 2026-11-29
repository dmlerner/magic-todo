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

const BUILD = "9f63145350d8";
const CACHE = 'mt2-' + BUILD;
const SHELL = [
  "/",
  "/assets/KaTeX_AMS-Regular-BQhdFMY1.woff2",
  "/assets/KaTeX_Caligraphic-Bold-Dq_IR9rO.woff2",
  "/assets/KaTeX_Caligraphic-Regular-Di6jR-x-.woff2",
  "/assets/KaTeX_Fraktur-Bold-CL6g_b3V.woff2",
  "/assets/KaTeX_Fraktur-Regular-CTYiF6lA.woff2",
  "/assets/KaTeX_Main-Bold-Cx986IdX.woff2",
  "/assets/KaTeX_Main-BoldItalic-DxDJ3AOS.woff2",
  "/assets/KaTeX_Main-Italic-NWA7e6Wa.woff2",
  "/assets/KaTeX_Main-Regular-B22Nviop.woff2",
  "/assets/KaTeX_Math-BoldItalic-CZnvNsCZ.woff2",
  "/assets/KaTeX_Math-Italic-t53AETM-.woff2",
  "/assets/KaTeX_SansSerif-Bold-D1sUS0GD.woff2",
  "/assets/KaTeX_SansSerif-Italic-C3H0VqGB.woff2",
  "/assets/KaTeX_SansSerif-Regular-DDBCnlJ7.woff2",
  "/assets/KaTeX_Script-Regular-D3wIWfF6.woff2",
  "/assets/KaTeX_Size1-Regular-mCD8mA8B.woff2",
  "/assets/KaTeX_Size2-Regular-Dy4dx90m.woff2",
  "/assets/KaTeX_Size4-Regular-Dl5lxZxV.woff2",
  "/assets/KaTeX_Typewriter-Regular-CO6r4hn1.woff2",
  "/assets/app.css",
  "/assets/app.js",
  "/assets/inter-cyrillic-ext-wght-normal-BOeWTOD4.woff2",
  "/assets/inter-cyrillic-wght-normal-DqGufNeO.woff2",
  "/assets/inter-greek-ext-wght-normal-DlzME5K_.woff2",
  "/assets/inter-greek-wght-normal-CkhJZR-_.woff2",
  "/assets/inter-latin-ext-wght-normal-DO1Apj_S.woff2",
  "/assets/inter-latin-wght-normal-Dx4kXJAl.woff2",
  "/assets/inter-vietnamese-wght-normal-CBcvBZtf.woff2",
  "/assets/jetbrains-mono-cyrillic-wght-normal-D73BlboJ.woff2",
  "/assets/jetbrains-mono-greek-wght-normal-Bw9x6K1M.woff2",
  "/assets/jetbrains-mono-latin-ext-wght-normal-DBQx-q_a.woff2",
  "/assets/jetbrains-mono-latin-wght-normal-B9CIFXIH.woff2",
  "/assets/jetbrains-mono-vietnamese-wght-normal-Bt-aOZkq.woff2",
  "/assets/math-plugins.js",
  "/assets/screenshot-lib.js",
  "/icon.svg",
  "/icons/apple-touch-icon.png",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
  "/icons/icon-maskable.svg",
  "/icons/icon.svg",
  "/manifest.json"
];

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
