// Usage metrics (todo v9wm): screen views, opened tasks and the app coming to the foreground, sent in
// batches to POST /api/metrics (the server's metrics.db, app_events table; `todo metrics app` reports
// them). Best effort: a lost batch is never retried and never shown. The server adds the device.

type AppEvent = { kind: string; name: string; data?: Record<string, unknown>; ts: string };

const queue: AppEvent[] = [];
let timer: ReturnType<typeof setTimeout> | null = null;
const FLUSH_MS = 10_000;

function flush(beacon = false) {
  if (timer) { clearTimeout(timer); timer = null; }
  if (!queue.length) return;
  const body = JSON.stringify({ events: queue.splice(0, queue.length) });
  if (beacon && navigator.sendBeacon) {
    navigator.sendBeacon("/api/metrics", new Blob([body], { type: "application/json" }));
    return;
  }
  fetch("/api/metrics", { method: "POST", body, keepalive: true, credentials: "same-origin",
    headers: { "Content-Type": "application/json" } }).catch(() => {});
}

export function track(kind: string, name: string, data?: Record<string, unknown>) {
  queue.push({ kind, name, ts: new Date().toISOString(), ...(data ? { data } : {}) });
  if (queue.length >= 50) flush();
  else if (!timer) timer = setTimeout(() => flush(), FLUSH_MS);
}

let screen = "";
let visibleMs = 0; // visible time on the current screen before the last (re)show
let shownSince: number | null = Date.now();
function dwellNow() {
  return Math.round((visibleMs + (shownSince ? Date.now() - shownSince : 0)) / 1000);
}
/** The screen now in front: emits `dwell <previous screen>` with the seconds it was visible. */
export function setScreen(name: string) {
  try {
    if (name === screen) return;
    if (screen) track("dwell", screen, { s: dwellNow() });
    screen = name;
    visibleMs = 0;
    shownSince = document.visibilityState === "visible" ? Date.now() : null;
  } catch { /* best effort */ }
}
export const currentScreen = () => screen;

let firstData = false;
/** Once per page load: the task list has arrived (from the network, or only the stored copy). */
export function trackFirstData(cached: boolean) {
  if (firstData) return;
  firstData = true;
  track("perf", "first-data", { ms: Math.round(performance.now()), cached });
}

// Named controls keep their name; anything else inside a task row or card is its test id or "task-row" (its text is a title, which
// would make every row its own entry); badge counts are dropped from text ("12Claude" -> "Claude").
const tapName = (el: Element) => {
  const named = el.getAttribute("data-track") || el.getAttribute("aria-label") || el.getAttribute("title");
  if (named) return named.slice(0, 40);
  if (el.closest("[role=row], [data-task]")) return el.getAttribute("data-testid") || "task-row";
  return (el.textContent ?? "").replace(/\s+/g, " ").replace(/^\d+\s*|\s*\d+$/g, "").trim().slice(0, 40);
};

let started = false;
/** Once: the app's foreground/background changes (with how long it was in front) and the window size. */
export function startTracking() {
  if (started) return;
  started = true;
  let shownAt = Date.now();
  track("app", "open", { w: window.innerWidth, h: window.innerHeight,
    standalone: window.matchMedia?.("(display-mode: standalone)").matches ?? false });
  const seen = new Set<string>();
  const err = (msg: unknown, src?: string, line?: number) => {
    try {
      const m = String(msg ?? "").slice(0, 200);
      if (!m || seen.has(m)) return;
      seen.add(m);
      track("error", "js", { msg: m, src: (src ?? "").slice(0, 120), line });
    } catch { /* best effort */ }
  };
  window.addEventListener("error", (e) => err(e.message, e.filename, e.lineno));
  window.addEventListener("unhandledrejection", (e) => {
    const r = e.reason as { message?: string } | undefined;
    err(r?.message ?? r);
  });
  document.addEventListener("click", (e) => {
    try {
      const el = (e.target as Element | null)?.closest?.("button, a, [role=button], [role=menuitem], [role=tab], [data-track]");
      if (!el) return;
      const name = tapName(el);
      if (name) track("tap", name, { screen });
    } catch { /* best effort */ }
  }, true);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      if (shownSince) { visibleMs += Date.now() - shownSince; shownSince = null; }
      track("dwell", screen || "?", { s: Math.round(visibleMs / 1000) });
      visibleMs = 0;
      track("app", "hidden", { shown_s: Math.round((Date.now() - shownAt) / 1000) });
      flush(true);
    } else {
      shownAt = Date.now();
      shownSince = Date.now();
      track("app", "visible");
    }
  });
}
