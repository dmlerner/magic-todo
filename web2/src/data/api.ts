// The server's JSON API (README "Server"). Same origin: the app is served by the server at /,
// and the `magictodo` cookie (set by /login?token=...) authenticates every call.

import { track } from "@/lib/metrics";
import { routeOf } from "@/lib/route";
import { offlineLog } from "./offlinelog";

export class ApiError extends Error {
  status: number;
  candidates: { id: string; title: string }[];
  constructor(status: number, message: string, candidates: { id: string; title: string }[] = []) {
    super(message);
    this.status = status;
    this.candidates = candidates;
  }
}

/** The server can't be reached: no network, or tailscale serve answering 502/503/504 because the
 *  to-do server behind it is down. */
export class OfflineError extends Error {}

const GATEWAY_DOWN = new Set([502, 503, 504]);

type Listener = (kind: "unauthorised" | "offline" | "online") => void;
const listeners = new Set<Listener>();
export const onConnection = (f: Listener) => { listeners.add(f); return () => { listeners.delete(f); }; };
const emit = (k: Parameters<Listener>[0]) => listeners.forEach((f) => f(k));

/** `event`: the id of the (last) event a write made (X-Todo-Event), for Undo through
 *  /events/{id}/revert; `events`: all of them, oldest first (an edit with a new parent makes two). */
export type Reply<T> = { status: number; data: T | null; etag: string | null; event: string | null; events: string[] };

/** `op`: the outbox's id for a queued write (X-Todo-Op); the server applies each op id once. */
export async function request<T>(method: string, path: string, opts: { body?: unknown; etag?: string | null; timeoutMs?: number; op?: string; keepalive?: boolean } = {}): Promise<Reply<T>> {
  const t0 = performance.now();
  const route = `${method} /api${routeOf(path)}`;
  const timed = (status?: number | string) => {
    try {
      const ms = Math.round(performance.now() - t0);
      if (typeof status === "string" || (status ?? 0) >= 500) track("api", "error", { route, ...(typeof status === "string" ? { err: status } : { status }), ms });
      else if (ms > 1500) track("api", "slow", { route, ms });
    } catch { /* best effort */ }
  };
  const headers: Record<string, string> = { Accept: "application/json" };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (opts.op) headers["X-Todo-Op"] = opts.op;
  if (opts.etag) headers["If-None-Match"] = opts.etag;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), opts.timeoutMs ?? 15000);
  // A hidden page's timers and sockets are throttled or frozen by the browser, so a timeout while the page was
  // hidden at any point says nothing about the network (MTD-gylepr: five 52-133 s "timeouts" with the server
  // answering in under 5 s). Such a failure still throws, but neither logs a spell nor flips the app Offline;
  // coming back visible kicks a fresh fetch.
  let wasHidden = typeof document !== "undefined" && document.visibilityState === "hidden";
  const onVis = () => { if (document.visibilityState === "hidden") wasHidden = true; };
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", onVis);
  let r: Response;
  try {
    r = await fetch(`/api${path}`, {
      method, headers, credentials: "same-origin", cache: "no-store", signal: ctl.signal, keepalive: opts.keepalive,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
    });
  } catch (e) {
    const kind = (e as Error)?.name === "AbortError" ? "timeout" : "network";
    timed(kind);
    if (kind === "timeout" && wasHidden) throw new OfflineError("Request paused while the page was in the background");
    offlineLog.noteFailure({ method, path, failure: kind, via: "fetch" });
    emit("offline");
    throw new OfflineError("Can't reach the server");
  } finally {
    clearTimeout(timer);
    if (typeof document !== "undefined") document.removeEventListener("visibilitychange", onVis);
  }
  timed(r.status);
  if (GATEWAY_DOWN.has(r.status)) {
    offlineLog.noteFailure({ method, path, failure: `http ${r.status}`, via: "fetch" });
    emit("offline");
    throw new OfflineError(`The server is down (${r.status})`);
  }
  offlineLog.noteOk();
  emit("online");
  if (r.status === 401) {
    emit("unauthorised");
    throw new ApiError(401, "Not signed in");
  }
  if (r.status === 304) return { status: 304, data: null, etag: r.headers.get("ETag"), event: null, events: [] };
  let data: unknown = null;
  try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) {
    const d = (data ?? {}) as { error?: string; candidates?: { id: string; title: string }[] };
    throw new ApiError(r.status, d.error ?? `HTTP ${r.status}`, d.candidates ?? []);
  }
  const events = (r.headers.get("X-Todo-Event") ?? "").split(",").filter(Boolean);
  return { status: r.status, data: data as T, etag: r.headers.get("ETag"), event: events[events.length - 1] ?? null, events };
}

export const get = async <T>(path: string) => (await request<T>("GET", path)).data as T;
export const post = async <T>(path: string, body?: unknown) => (await request<T>("POST", path, { body: body ?? {} })).data as T;
export const patch = async <T>(path: string, body: unknown) => (await request<T>("PATCH", path, { body })).data as T;
export const put = async <T>(path: string, body: unknown) => (await request<T>("PUT", path, { body })).data as T;

export const del = async <T>(path: string) => (await request<T>("DELETE", path)).data as T;

export const enc = encodeURIComponent;
