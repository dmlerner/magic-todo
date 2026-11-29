// Keeping the app current. Two jobs: call `onList` whenever the server's task list changed, and
// pass on the runs API's live events (Claude steps and run records) as they happen.
//
// Transport: an EventSource on /api/events (README "The runs API"). Its `tasks` events say the
// list changed (refetch GET /api/tasks?all=true with If-None-Match: a 304 costs one indexed read),
// its `step` and `run` events go to `onEvent`. The browser reconnects a dropped stream by itself
// and sends Last-Event-ID, so the server resumes where it stopped; when the stream is closed for
// good (a 401, a proxy error) or the page was hidden, a new one is opened with ?since=<the last
// cursor>, so nothing is missed either way.
//
// One stream for all windows (docs/design-panes.md F8): the app's windows on one device (the main
// one and any popped out) share a single EventSource. The visible windows queue on a Web Lock
// (LOCK); the one holding it leads: it opens the stream and copies every event onto a
// BroadcastChannel (CHANNEL), with the stream's state ("up") and cursor. The others listen there and
// handle the events exactly as if they had their own stream, and keep the cursor, so whichever
// window leads next opens with ?since=<cursor> and nothing is missed. A leader that is hidden or
// closed lets go of the lock (the browser frees it on its own when a window dies) and the next
// visible window takes over. Each window still fetches the list itself (a 304 when nothing
// changed). Without BroadcastChannel or navigator.locks (an http:// page: locks need a secure
// context) every window opens its own stream, as before.
//
// Fallback: while the stream is down, or the last fetch failed, the list is polled every POLL_MS
// (and `onPoll` lets the store poll the runs too); while it is up, a slow SAFETY_MS poll stays as
// a net. A full fetch every
// FULL_MS catches the day rolling over (the ETag is the store revision, which midnight doesn't
// bump). Hidden pages close the stream and stop polling; coming back reopens it and fetches.
import { enc, request } from "./api";
import { withoutIncognito } from "./incognito";
import { offlineLog } from "./offlinelog";
import type { ApiTask } from "./map";

export const POLL_MS = 3000;
const SAFETY_MS = 60 * 1000;
const FULL_MS = 5 * 60 * 1000;
const REOPEN_MS = 15 * 1000; // after the browser gave up on a stream
const SNAPSHOT_KEY = "mt2.snapshot";
export const CHANNEL = "mt2.live";
export const LOCK = "mt2.live-leader";

export type ListReply = { version: string; today: string; tasks: ApiTask[] };
export type Snapshot = ListReply & { at: number };

export function loadSnapshot(): Snapshot | null {
  try {
    const s = JSON.parse(localStorage.getItem(SNAPSHOT_KEY) ?? "null");
    return s && Array.isArray(s.tasks) ? s : null;
  } catch {
    return null;
  }
}

export function saveSnapshot(s: Snapshot) {
  try { localStorage.setItem(SNAPSHOT_KEY, JSON.stringify({ ...s, tasks: withoutIncognito(s.tasks) })); } catch { /* full or blocked: offline copy is best-effort */ }
}

/** "sse": the event stream is open. "poll": it isn't (yet, or any more); the list is polled. */
export type Transport = "sse" | "poll";

export type LiveHandlers = {
  onList: (s: Snapshot) => void;
  onError: (e: unknown) => void;
  /** A `step` or `run` event (raw server JSON). */
  onEvent: (kind: "step" | "run", data: unknown) => void;
  /** The server's Claude settings (dispatch.json) changed: refetch them. */
  onSettings?: () => void;
  /** A saved view was made, changed or removed (here or by `todo view`): refetch them. */
  onViews?: () => void;
  /** A ref's state changed (Hide here, on another device or by `todo hide`): refetch GET /api/refs. */
  onRefs?: () => void;
  /** The transport changed. `fresh`: a stream opened without resuming (the store reloads runs). */
  onTransport: (t: Transport, fresh: boolean) => void;
  /** Every fallback poll while the stream is down. */
  onPoll: () => void;
};

/** `leading`: this window holds the one shared stream (true too when windows don't share). */
export type Sync = { kick: (force?: boolean) => Promise<void>; stop: () => void; transport: () => Transport; leading: () => boolean };

/** What the leading window says on CHANNEL. `ev`: one stream event; `up`: the stream's state; `ask`: a window wants `up`. */
type Wire =
  | { t: "ev"; kind: string; data: string; id: string }
  | { t: "up"; up: boolean; fresh: boolean; cursor: string | null }
  | { t: "ask" };

const EVENTS = ["step", "run", "settings", "views", "refs", "tasks"] as const;

const bare = (v: string | null | undefined) => (v ?? "").replace(/^W\//, "").replace(/"/g, "");

const lockManager = (): LockManager | null => {
  const n = (globalThis as { navigator?: Navigator }).navigator;
  return n?.locks && typeof n.locks.request === "function" ? n.locks : null;
};

export function startSync(h: LiveHandlers): Sync {
  let etag: string | null = null;
  let lastFull = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let inflight: Promise<void> | null = null;
  let again = false;
  let stopped = false;
  let failing = false; // the last fetch failed: poll fast even if the stream looks open

  let es: EventSource | null = null;
  let up = false;
  let cursor: string | null = null;
  let resumed = false;
  let reopen: ReturnType<typeof setTimeout> | null = null;

  // Sharing (see the top). `chan` null: this window keeps its own stream.
  const locks = lockManager();
  const chan = locks && typeof BroadcastChannel !== "undefined" && typeof EventSource !== "undefined" ? new BroadcastChannel(CHANNEL) : null;
  let leading = false;
  let waiting: AbortController | null = null; // queued on the lock
  let release: (() => void) | null = null; // lets go of the lock
  let joined = false; // a follower has seen the stream up once (its first `up` is fresh)

  const visible = () => document.visibilityState === "visible";
  const post = (m: Wire) => { try { chan?.postMessage(m); } catch { /* closed */ } };

  const fetchList = async (force: boolean) => {
    const full = force || Date.now() - lastFull > FULL_MS;
    const r = await request<ListReply>("GET", "/tasks?all=true", { etag: full ? null : etag, timeoutMs: 10000 });
    if (r.status === 304 || !r.data) return;
    etag = r.etag;
    lastFull = Date.now();
    const snap = { ...r.data, at: Date.now() };
    saveSnapshot(snap);
    h.onList(snap);
  };

  const schedule = () => {
    if (timer) clearTimeout(timer);
    if (stopped) return;
    const slow = up && !failing;
    timer = setTimeout(() => { if (!slow) h.onPoll(); void kick(); }, slow ? SAFETY_MS : POLL_MS);
  };

  async function kick(force = false): Promise<void> {
    if (stopped) return;
    if (inflight) { again = true; return inflight; } // a change landed mid-fetch: fetch once more after
    inflight = (async () => {
      // Yield first. Hidden, nothing below awaits, so the body (and its `finally`, which clears
      // `inflight`) would run before this assignment: `inflight` kept a settled promise and every
      // later kick returned it, so the list was never fetched again until a reload (todo kz05).
      await null;
      try {
        if (visible() || force) await fetchList(force);
        failing = false;
      } catch (e) {
        failing = true;
        h.onError(e);
      } finally {
        inflight = null;
        if (again) { again = false; void kick(); } else schedule();
        ensureStream();
      }
    })();
    return inflight;
  }

  const setUp = (v: boolean, fresh = false) => {
    if (v === up && !fresh) return;
    up = v;
    if (leading) post({ t: "up", up: v, fresh, cursor });
    if (stopped) return;
    h.onTransport(v ? "sse" : "poll", fresh);
    schedule();
  };

  const closeStream = () => {
    es?.close();
    es = null;
    setUp(false);
  };

  /** One stream event, from this window's stream or the leader's. */
  const handle = (kind: string, data: string, id: string) => {
    if (id) cursor = id;
    const json = () => { try { return JSON.parse(data); } catch { return null; } };
    if (kind === "step" || kind === "run") {
      const d = json();
      if (d) h.onEvent(kind, d);
    } else if (kind === "settings") h.onSettings?.();
    else if (kind === "views") h.onViews?.();
    else if (kind === "refs") h.onRefs?.();
    else if (kind === "tasks") {
      const d = json();
      if (!d || bare(d.version) !== bare(etag)) void kick();
    }
  };

  function openStream() {
    if (stopped || es || reopen || typeof EventSource === "undefined" || !visible()) return;
    if (chan && !leading) return;
    resumed = !!cursor;
    const src = new EventSource(`/api/events${cursor ? `?since=${enc(cursor)}` : ""}`);
    es = src;
    src.addEventListener("hello", (e) => {
      const ev = e as MessageEvent;
      if (ev.lastEventId) cursor = ev.lastEventId;
      // A browser reconnect resumes (Last-Event-ID); a stream opened without a cursor starts now.
      setUp(true, !resumed);
      resumed = true;
      // Always fetch (a 304 when nothing changed): it also tells the app it is back online.
      void kick();
    });
    for (const kind of EVENTS) {
      src.addEventListener(kind, (e) => {
        if (es !== src) return;
        const ev = e as MessageEvent;
        const data = typeof ev.data === "string" ? ev.data : "";
        handle(kind, data, ev.lastEventId);
        if (chan) post({ t: "ev", kind, data, id: ev.lastEventId });
      });
    }
    src.onerror = () => {
      if (es !== src) return;
      offlineLog.noteFailure({ method: "GET", path: "/events", failure: "stream", via: "sse" });
      // CONNECTING: the browser retries by itself (with Last-Event-ID). CLOSED: it gave up (an
      // HTTP error such as 401 or a 502 from the proxy); open a new one later. Either way, poll
      // meanwhile: the poll is also what notices offline or signed out.
      if (src.readyState === EventSource.CLOSED) {
        es = null;
        reopen = setTimeout(() => { reopen = null; openStream(); }, REOPEN_MS);
      }
      setUp(false);
      void kick();
    };
  }

  /** Make sure events flow: open this window's stream, or (sharing) queue for the lead. */
  function ensureStream() {
    if (stopped || !visible()) return;
    if (!chan || leading) return openStream();
    if (waiting || !locks) return;
    const ac = new AbortController();
    waiting = ac;
    locks.request(LOCK, { signal: ac.signal }, () => new Promise<void>((done) => {
      if (waiting === ac) waiting = null;
      if (stopped || !visible() || ac.signal.aborted) { done(); return; }
      leading = true;
      release = () => {
        release = null;
        if (reopen) { clearTimeout(reopen); reopen = null; }
        closeStream(); // tells the others the stream is down until the next leader's is up
        leading = false;
        done();
      };
      // The last leader may have died without a word: what this window and the others believed is stale.
      const was = up;
      setUp(false);
      if (!was) post({ t: "up", up: false, fresh: false, cursor });
      openStream();
    })).catch(() => { if (waiting === ac) waiting = null; }); // aborted
  }

  /** Stop leading or queueing (hidden, closing, stopped). */
  const stepDown = () => {
    waiting?.abort();
    waiting = null;
    release?.();
  };

  if (chan) {
    chan.onmessage = (e: MessageEvent<Wire>) => {
      const m = e.data;
      if (stopped || !m || typeof m !== "object") return;
      if (m.t === "ask") { if (leading) post({ t: "up", up, fresh: false, cursor }); return; }
      if (leading) return; // only one window leads; ignore a stray message from the last one
      if (m.t === "ev") handle(m.kind, m.data, m.id);
      else if (m.t === "up") {
        if (m.cursor) cursor = m.cursor;
        const was = up;
        const fresh = m.up && (m.fresh || !joined);
        if (m.up) joined = true;
        setUp(m.up, fresh);
        if (m.up && !was) void kick();
      }
    };
  }

  const askLeader = () => { if (chan && !leading) post({ t: "ask" }); };

  const onVisible = () => {
    if (visible()) { void kick(); ensureStream(); askLeader(); }
    else if (chan) { stepDown(); if (!leading) setUp(false); }
    else closeStream();
  };
  const onOnline = () => { void kick(); ensureStream(); askLeader(); };
  // The network went away: an open stream may not notice for a while, a fetch fails at once.
  const onOffline = () => { closeStream(); void kick(); };
  const onPageHide = () => stepDown();
  document.addEventListener("visibilitychange", onVisible);
  window.addEventListener("online", onOnline);
  window.addEventListener("offline", onOffline);
  window.addEventListener("focus", onOnline);
  if (chan) window.addEventListener("pagehide", onPageHide);
  askLeader();
  void kick(true);

  return {
    kick,
    transport: () => (up ? "sse" : "poll"),
    leading: () => !chan || leading,
    stop: () => {
      stopped = true;
      stepDown();
      if (timer) clearTimeout(timer);
      if (reopen) clearTimeout(reopen);
      es?.close();
      es = null;
      chan?.close();
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("focus", onOnline);
      window.removeEventListener("pagehide", onPageHide);
    },
  };
}
