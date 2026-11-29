// Frecency (todo p87y): how often and how lately something was picked, like zoxide or a browser's
// address bar. Each pick adds 1 to a score that halves every two weeks, so a project picked daily
// last month fades behind one picked twice this week. Kept per device in localStorage under
// "mt.frecency.v1"; keys are "task:<id>", "list:<id>", "project:<path>", "cmd:<palette item>".
// Pure apart from the storage; `useFrecency()` (use-frecency.ts) re-renders on picks.

const KEY = "mt.frecency.v1";
export const HALF_LIFE_MS = 14 * 86_400_000;
const MAX_ENTRIES = 400; // the weakest go first past this

type Entry = [score: number, at: number];
type Store = { get(): string | null; set(v: string): void };

const mem: { v: string | null } = { v: null };
let storage: Store = {
  get: () => { try { return globalThis.localStorage?.getItem(KEY) ?? mem.v; } catch { return mem.v; } },
  set: (v) => { mem.v = v; try { globalThis.localStorage?.setItem(KEY, v); } catch { /* private mode: memory only */ } },
};
let cache: Record<string, Entry> | null = null;
let version = 0;
const listeners = new Set<() => void>();

/** For tests: swap the storage and forget what was loaded. */
export function _setStorage(s: Store) { storage = s; cache = null; }

function load(): Record<string, Entry> {
  if (cache) return cache;
  try { cache = JSON.parse(storage.get() ?? "{}") ?? {}; } catch { cache = {}; }
  return cache!;
}

const decayed = (e: Entry, now: number) => e[0] * Math.pow(0.5, Math.max(0, now - e[1]) / HALF_LIFE_MS);

/** The score of `key` now: 0 if never picked; about 1 per pick in the last couple of weeks. */
export function frecency(key: string, now = Date.now()): number {
  const e = load()[key];
  return e ? decayed(e, now) : 0;
}

/** Record that `key` was picked (`weight` picks' worth, at `now`). */
export function bump(key: string, now = Date.now(), weight = 1) {
  const all = load();
  const e = all[key];
  all[key] = [(e ? decayed(e, now) : 0) + weight, now];
  const keys = Object.keys(all);
  if (keys.length > MAX_ENTRIES) {
    keys.sort((a, b) => decayed(all[a], now) - decayed(all[b], now));
    for (const k of keys.slice(0, keys.length - MAX_ENTRIES)) delete all[k];
  }
  storage.set(JSON.stringify(all));
  version++;
  listeners.forEach((f) => f());
}

/** Score from a list of past times (e.g. when Claude ran in a folder), on the same scale. */
export function fromTimes(times: (string | number | null | undefined)[], now = Date.now()): number {
  let s = 0;
  for (const t of times) {
    const ms = typeof t === "number" ? t : t ? Date.parse(t) : NaN;
    if (!Number.isNaN(ms)) s += Math.pow(0.5, Math.max(0, now - ms) / HALF_LIFE_MS);
  }
  return s;
}

/** For useFrecency: called after every pick. */
export function subscribe(f: () => void) { listeners.add(f); return () => { listeners.delete(f); }; }
/** Changes with every pick. */
export const picks = () => version;
