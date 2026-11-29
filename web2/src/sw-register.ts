// The service worker (public/sw.js, its file list filled in at build time) lets the installed app
// open at once, without waiting for the server: it serves the cached build and refreshes it in the
// background (stale-while-revalidate). So the page on screen can be one build behind. A new worker
// (any new build) installs, takes over at once, and this page reloads into the new build: at once
// when the page has only just loaded and nothing is typed, otherwise the next time the app is hidden
// (never while Alex is looking at it or typing).
const JUST_LOADED_MS = 10_000;

export function registerServiceWorker() {
  if (!("serviceWorker" in navigator) || import.meta.env.DEV) return;
  const hadController = !!navigator.serviceWorker.controller;
  let reloaded = false;
  const reload = () => {
    if (reloaded) return;
    const el = document.activeElement as HTMLInputElement | HTMLTextAreaElement | null;
    const typing = !!el && /^(INPUT|TEXTAREA)$/.test(el.tagName) && !!el.value;
    const fresh = performance.now() < JUST_LOADED_MS;
    if (document.visibilityState === "visible" && (typing || !fresh)) {
      document.addEventListener("visibilitychange", reload, { once: true });
      return;
    }
    reloaded = true;
    location.reload();
  };
  // The first install (no controller yet) needs no reload: this page already is the current build.
  navigator.serviceWorker.addEventListener("controllerchange", () => { if (hadController) reload(); });
  navigator.serviceWorker.register("/sw.js").then((reg) => {
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") reg.update().catch(() => {}); });
  }).catch(() => {});
}
