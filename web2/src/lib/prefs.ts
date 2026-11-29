// Per-device view preferences (localStorage), shared by every component through one tiny store
// (todo q462). The rule they serve: show less by default, for focus. Keyboard hints are off until
// switched on in Settings; the desktop's columns are as wide as they were last dragged.
import { useSyncExternalStore } from "react";
import { asPadding, asWidth, DEFAULT_PADDING, DEFAULT_WIDTH, type Padding, type Width } from "./spacing";

const PREFIX = "mtd.pref.";
const subs = new Set<() => void>();
const mem = new Map<string, string>();

function read(key: string): string | null {
  try { return globalThis.localStorage?.getItem(PREFIX + key) ?? mem.get(key) ?? null; } catch { return mem.get(key) ?? null; }
}
function write(key: string, v: string | null) {
  if (v === null) mem.delete(key); else mem.set(key, v);
  try { if (v === null) globalThis.localStorage?.removeItem(PREFIX + key); else globalThis.localStorage?.setItem(PREFIX + key, v); } catch { /* private mode: memory only */ }
  subs.forEach((f) => f());
}
const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };

/** Keyboard hints (the key chips on the capture bar, search box and buttons, and the shortcut
 *  sheet in the empty detail pane). Off by default. */
export function useKeyHints(): [boolean, (on: boolean) => void] {
  const on = useSyncExternalStore(subscribe, () => read("keyhints") === "1");
  return [on, (v) => write("keyhints", v ? "1" : null)];
}

/** The task page's "Time and files" fold on a narrow detail (todo tr0s): closed by default, as last left on this device. */
export function useSideFold(): [boolean, (open: boolean) => void] {
  const on = useSyncExternalStore(subscribe, () => read("detail.side") === "1");
  return [on, (v) => write("detail.side", v ? "1" : null)];
}

/** The keep time last picked for a new incognito chat (minutes idle; "" = erase when I leave). */
export function useKeepPref(): [number | null, (k: number | null) => void] {
  const raw = useSyncExternalStore(subscribe, () => read("incognito.keep"));
  const n = Number(raw);
  return [raw && Number.isFinite(n) && n > 0 ? n : null, (k) => write("incognito.keep", k ? String(k) : null)];
}

/** Advance (docs/design-ground-up-ui.md 4.4, item 7): when a verb takes the open item out of its section, the
 *  next item opens ("next", the default) or the list comes back ("list"). Per device. */
export function useAdvance(): ["next" | "list", (v: "next" | "list") => void] {
  const v = useSyncExternalStore(subscribe, () => read("advance"));
  return [v === "list" ? "list" : "next", (x) => write("advance", x === "list" ? "list" : null)];
}

/** How wide the content grows and how much side padding it gets (todo 696d, lib/spacing.ts). Per device. */
export function useWidth(): [Width, (v: Width) => void] {
  const v = useSyncExternalStore(subscribe, () => read("width"));
  return [asWidth(v), (x) => write("width", x === DEFAULT_WIDTH ? null : x)];
}
export function usePadding(): [Padding, (v: Padding) => void] {
  const v = useSyncExternalStore(subscribe, () => read("padding"));
  return [asPadding(v), (x) => write("padding", x === DEFAULT_PADDING ? null : x)];
}

export type Pane = { key: string; def: number; min: number; max: number };
/** The desktop's resizable columns. */
export const SIDEBAR: Pane = { key: "w.sidebar", def: 252, min: 180, max: 400 };
export const DETAIL: Pane = { key: "w.detail", def: 520, min: 360, max: 1000 };

const clamp = (p: Pane, n: number) => Math.round(Math.min(p.max, Math.max(p.min, n)));

export function usePaneWidth(p: Pane): [number, (w: number | null) => void] {
  const raw = useSyncExternalStore(subscribe, () => read(p.key));
  const n = raw === null ? p.def : Number(raw);
  return [Number.isFinite(n) ? clamp(p, n) : p.def, (w) => write(p.key, w === null ? null : String(clamp(p, w)))];
}

/** A remembered on/off for this device (docs/design-declutter.md): `def` until it is changed. */
function useFlag(key: string, def: boolean): [boolean, (on: boolean) => void] {
  const raw = useSyncExternalStore(subscribe, () => read(key));
  return [raw === null ? def : raw === "1", (v) => write(key, v === def ? null : v ? "1" : "0")];
}

// The desktop sidebar / tablet rail fold is synced, not here: `useSidebarFolded` in lib/usePane.ts (`pane:sidebar` in
// ref_state, docs/design-panes.md F2).
/** The sidebar's "More" (the pins after the first few), its Lists and its Tags: open or folded. */
export const useNavMore = () => useFlag("side.more", false);
export const useNavLists = () => useFlag("side.lists", true);
export const useNavTags = () => useFlag("side.tags", false);

/** Which nodes of a folder tree are open (todo 84aj, data/foldertree.ts): `scope` names the tree ("side" for the
 *  sidebar and Browse, "projects"). Only what was toggled is kept, the rest is the `def` the caller gives. */
export function useTreeFolds(scope: string): [(id: string, def?: boolean) => boolean, (id: string, open: boolean) => void] {
  const key = `tree.${scope}`;
  const raw = useSyncExternalStore(subscribe, () => read(key));
  let m: Record<string, boolean> = {};
  try { m = raw ? JSON.parse(raw) : {}; } catch { /* a bad value: start over */ }
  return [(id, def = false) => m[id] ?? def, (id, open) => {
    let cur: Record<string, boolean> = {};
    try { cur = JSON.parse(read(key) ?? "{}"); } catch { /* as above */ }
    write(key, JSON.stringify({ ...cur, [id]: open }));
  }];
}
/** The sidebar's folder tree shows the folders and projects with nothing in them too. */
export const useTreeAll = () => useFlag("tree.all", false);

/** The detail pane hidden (`]`, or the button on its edge) for the item that is open: a key naming that item, so
 *  opening another one shows the pane again, and a reload with the same item keeps it hidden. It stays on this
 *  device (docs/design-panes.md F2): a momentary peek at the list, not a preference, and syncing it would collapse
 *  the pane under Alex on another desktop showing the same item. */
export function useDetailHidden(): [string | null, (item: string | null) => void] {
  const raw = useSyncExternalStore(subscribe, () => read("detail.hidden"));
  return [raw, (v) => write("detail.hidden", v)];
}

/** The list hidden beside an open item (todo hjw1: "all panes should be collapsable … to see just the chat"): the
 *  open task or chat takes the list's room too. `\`, or the button on the list's edge; a strip on the left brings
 *  it back. It holds while Alex steps through items or closes and opens another (reading chats one after
 *  another), and only applies while something is open: with nothing open the list shows. This device only, as
 *  the detail pane's hide is. */
export const useListHidden = () => useFlag("list.hidden", false);
export function listHidden(): boolean { return read("list.hidden") === "1"; }
export function setListHidden(on: boolean): void { write("list.hidden", on ? "1" : null); }

/** The detail pane's peek from the keyboard (keyboard.ts) without a hook. */
export function setDetailHidden(item: string | null): void { write("detail.hidden", item); }
export function detailHidden(): string | null { return read("detail.hidden"); }
