// The offline log (docs/offline-log.md): one "spell" for every time the app showed its Offline bar,
// kept on the device (localStorage, newest 50) and uploaded to POST /api/offline-events when the server
// answers again. The server's daily job judges each spell (bug or not) and the Settings screen lists them.
// Best effort and silent: nothing here may break the app. No imports from the app (node tests load it).

export type Spell = {
  id: string;
  started: string; // ISO: the first failed request since the last good one, else when the bar showed
  ended: string | null; // null while offline, and for a spell the page closed on
  method: string; // the request that failed first
  path: string; // without its query string
  failure: string; // "network" | "timeout" | "http 502" | "stream" ...
  via: "fetch" | "sse";
  online: boolean; // navigator.onLine when the bar showed
  visibility: string; // document.visibilityState then
  build: string;
  ua: string;
  session: string; // the page load that made it: another session's open spell is an orphan
  sent_open?: boolean; // an open copy went up when the page was hidden
};

export type Failure = { at: string; method: string; path: string; failure: string; via: "fetch" | "sse" };
export type Env = { online: boolean; visibility: string; build: string; ua: string };
type Store = Pick<Storage, "getItem" | "setItem">;

export const KEY = "mt2.offline-log";
export const CAP = 50;

export type Recorder = ReturnType<typeof createRecorder>;

export function createRecorder(o: { storage: Store | null; now: () => Date; rand: () => string; env: () => Env; session: string }) {
  let first: Failure | null = null; // the earliest failure since the last good request
  const load = (): Spell[] => {
    try { const v = JSON.parse(o.storage?.getItem(KEY) ?? "[]"); return Array.isArray(v) ? v : []; } catch { return []; }
  };
  const save = (s: Spell[]) => { try { o.storage?.setItem(KEY, JSON.stringify(s.slice(-CAP))); } catch { /* full or blocked */ } };
  const iso = () => o.now().toISOString();

  return {
    /** A request (or the event stream) failed. Only the first since the last good one is kept. */
    noteFailure(f: Omit<Failure, "at">) {
      if (!first) first = { ...f, path: f.path.split("?")[0].slice(0, 120), at: iso() };
    },
    /** A request got through. */
    noteOk() { first = null; },
    /** The Offline bar shows: start a spell unless one is open in this session. */
    open(): Spell | null {
      const all = load();
      if (all.some((s) => s.ended === null && s.session === o.session)) return null;
      const f = first, e = o.env();
      const s: Spell = {
        id: o.rand(), started: f?.at ?? iso(), ended: null,
        method: f?.method ?? "GET", path: f?.path ?? "", failure: f?.failure ?? "unknown", via: f?.via ?? "fetch",
        online: e.online, visibility: e.visibility, build: e.build, ua: e.ua.slice(0, 200), session: o.session,
      };
      save([...all, s]);
      return s;
    },
    /** Back online: close this session's open spell. */
    close(): Spell | null {
      const all = load();
      const i = all.findIndex((s) => s.ended === null && s.session === o.session);
      if (i < 0) return null;
      all[i] = { ...all[i], ended: iso() };
      save(all);
      return all[i];
    },
    /** What is ready to upload: finished spells, and open ones left by a page that has gone away. */
    ready(): Spell[] { return load().filter((s) => s.ended !== null || s.session !== o.session); },
    /** Open spells of this session, for the copy sent when the page is hidden (not yet sent). */
    openNow(): Spell[] { return load().filter((s) => s.ended === null && s.session === o.session && !s.sent_open); },
    markOpenSent(ids: string[]) { save(load().map((s) => (ids.includes(s.id) ? { ...s, sent_open: true } : s))); },
    /** The server took these: drop them. */
    drop(ids: string[]) { if (ids.length) save(load().filter((s) => !ids.includes(s.id))); },
    all: load,
  };
}

const wire = (s: Spell) => { const { session: _s, sent_open: _o, ...rest } = s; return rest; };

const hasWindow = typeof window !== "undefined" && typeof document !== "undefined";
const rand = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);

export const offlineLog = createRecorder({
  storage: hasWindow ? (() => { try { return window.localStorage; } catch { return null; } })() : null,
  now: () => new Date(),
  rand,
  session: rand(),
  env: () => ({
    online: typeof navigator === "undefined" ? true : navigator.onLine,
    visibility: typeof document === "undefined" ? "visible" : document.visibilityState,
    build: typeof __BUILD__ === "string" ? __BUILD__ : "",
    ua: typeof navigator === "undefined" ? "" : navigator.userAgent,
  }),
});

let flushing = false;
/** Upload what is ready; drop what the server accepted. Call when the server answers. */
export async function flushOfflineLog(): Promise<void> {
  if (flushing) return;
  const spells = offlineLog.ready();
  if (!spells.length) return;
  flushing = true;
  try {
    const r = await fetch("/api/offline-events", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ events: spells.map(wire) }),
    });
    if (!r.ok) return;
    const d = (await r.json()) as { accepted?: string[]; rejected?: (string | null)[] };
    offlineLog.drop([...(d.accepted ?? []), ...(d.rejected ?? []).filter((x): x is string => !!x)]);
  } catch { /* still offline: the next flush retries */ } finally { flushing = false; }
}

/** The page is going away or hidden while offline: send the open spell as it is (`ended: null`). */
export function beaconOpenSpells(): void {
  const open = offlineLog.openNow();
  if (!open.length || typeof navigator === "undefined" || !navigator.sendBeacon) return;
  try {
    const body = new Blob([JSON.stringify({ events: open.map(wire) })], { type: "application/json" });
    if (navigator.sendBeacon("/api/offline-events", body)) offlineLog.markOpenSent(open.map((s) => s.id));
  } catch { /* best effort */ }
}

if (hasWindow) {
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") beaconOpenSpells(); });
  window.addEventListener("pagehide", beaconOpenSpells);
}
