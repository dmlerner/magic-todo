// Per-ref state on the client (docs/design-panes.md 4.1, 6.3): the rows of GET /api/refs, kept on the device
// (`mtd.refs`) so the first paint is right, and the Hide / Unhide writes not yet sent (`mtd.refs.dirty`). The store
// (store.tsx) holds the slice; these are its pure parts, so node can test them (tests/refstate.test.ts).

/** One row of GET /api/refs (refs.resolve plus the table's own columns). The slice uses `ref`, `scope`, `hidden` and `state`. */
export type RefRow = {
  ref: string;
  /** '' every device; 'phone' | 'tablet' | 'desktop' for chrome. */
  scope?: string;
  hidden: boolean;
  kind?: string;
  id?: string;
  title?: string;
  exists?: boolean | null;
  status?: string;
  url?: string;
  route?: string;
  state?: Record<string, unknown>;
  /** When the row last changed (ISO, with offset). */
  updated?: string;
};
export type RefsReply = { rev?: string; refs: RefRow[] };

export const REFS_KEY = "mtd.refs";
export const DIRTY_KEY = "mtd.refs.dirty";

const read = <T,>(key: string, fallback: T, ok: (v: unknown) => boolean): T => {
  try { const v = JSON.parse(localStorage.getItem(key) ?? "null"); return ok(v) ? (v as T) : fallback; } catch { return fallback; }
};
const write = (key: string, v: unknown) => { try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* best-effort */ } };

export const loadRefs = (): RefRow[] | null => read<RefRow[] | null>(REFS_KEY, null, Array.isArray);
export const storeRefs = (rows: RefRow[]) => write(REFS_KEY, rows);

/** What one write sets on a ref (a field left out is left alone, as PUT /api/refs does). */
export type RefPatch = { hidden?: boolean; state?: Record<string, unknown> };
/** `ref` + scope -> what Alex chose and the server may not have yet (hidden and / or state). */
export type Dirty = Record<string, { ref: string; scope: string } & RefPatch>;
const dirtyKey = (ref: string, scope: string) => `${scope}|${ref}`;
const asPatch = (p: boolean | RefPatch): RefPatch => (typeof p === "boolean" ? { hidden: p } : p);
const eq = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
export const loadDirty = (): Dirty => read<Dirty>(DIRTY_KEY, {}, (v) => !!v && typeof v === "object" && !Array.isArray(v));
export const storeDirty = (d: Dirty) => write(DIRTY_KEY, d);
/** `p`: the hidden flag (Hide / Unhide), or a patch. A later write to the same ref and scope merges over an earlier one. */
export const markDirty = (d: Dirty, ref: string, scope: string, p: boolean | RefPatch): Dirty => {
  const k = dirtyKey(ref, scope);
  return { ...d, [k]: { ...(d[k] ?? {}), ref, scope, ...asPatch(p) } };
};
/** The server took `p`: drop each of its fields from the pending entry unless it changed again meanwhile. */
export const clearDirty = (d: Dirty, ref: string, scope: string, p: boolean | RefPatch): Dirty => {
  const k = dirtyKey(ref, scope);
  const cur = d[k];
  if (!cur) return d;
  const sent = asPatch(p);
  const left = { ...cur };
  if ("hidden" in sent && cur.hidden === sent.hidden) delete left.hidden;
  if ("state" in sent && eq(cur.state, sent.state)) delete left.state;
  if ("hidden" in left || "state" in left) return eq(left, cur) ? d : { ...d, [k]: left };
  const { [k]: _gone, ...rest } = d;
  return rest;
};

const same = (r: RefRow, ref: string, scope: string) => r.ref === ref && (r.scope ?? "") === scope;

export const isHiddenIn = (rows: RefRow[], ref: string, scope = ""): boolean => rows.some((r) => same(r, ref, scope) && r.hidden);

/** The `state` object of ref in scope (`{}` when it has none). */
export const stateIn = (rows: RefRow[], ref: string, scope = ""): Record<string, unknown> => rows.find((r) => same(r, ref, scope))?.state ?? {};

/** The slice after a write: the row is set (or added), `updated` stamped with `at`. A row back at the default stays
 *  until the next fetch (the server deletes it); nothing is added for a write that sets only defaults. */
export function withRef(rows: RefRow[], ref: string, p: RefPatch, scope = "", at = new Date().toISOString()): RefRow[] {
  const i = rows.findIndex((r) => same(r, ref, scope));
  if (i < 0) {
    const row: RefRow = { ref, scope, hidden: !!p.hidden, state: p.state ?? {}, updated: at };
    return row.hidden || Object.keys(row.state!).length ? [row, ...rows] : rows;
  }
  return rows.map((r, j) => (j === i ? { ...r, ...p, updated: at } : r));
}

/** The slice after Hide / Unhide. */
export function withHidden(rows: RefRow[], ref: string, hidden: boolean, scope = "", at = new Date().toISOString()): RefRow[] {
  return withRef(rows, ref, { hidden }, scope, at);
}

/** The server's list with the writes it has not taken yet laid over it (last write wins). */
export function applyDirty(rows: RefRow[], dirty: Dirty): RefRow[] {
  return Object.values(dirty).reduce((acc, { ref, scope, ...p }) => withRef(acc, ref, p, scope), rows);
}

// --- remembered layout (docs/design-panes.md F11): state.full and state.pop, scope = layout class --------------

/** A popped-out window's last size (its inner size, as `window.open` takes it) and screen position. */
export type PopGeom = { w: number; h: number; x?: number; y?: number };
const WIDE_KINDS = ["doc", "view", "screen"];
const wide = (ref: string) => WIDE_KINDS.includes(ref.slice(0, ref.indexOf(":")));
const num = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** `state.pop` when it is a usable size (a window at least 240 px each way). */
export function popGeomOf(state: Record<string, unknown> | undefined): PopGeom | null {
  const p = state?.pop as Record<string, unknown> | undefined;
  if (!p || !num(p.w) || !num(p.h) || p.w < 240 || p.h < 240) return null;
  return { w: Math.round(p.w), h: Math.round(p.h), ...(num(p.x) && num(p.y) ? { x: Math.round(p.x), y: Math.round(p.y) } : {}) };
}

/** Where to open ref's pop-out: its own last window in this layout class; else the newest window of the same shape
 *  (an item's tall narrow one, or a doc's / screen's wide one) popped out from this layout class, so a size Alex set
 *  once carries to the next thing he pops out; else null (pane.ts's default). */
export function rememberedPop(rows: RefRow[], ref: string, scope: string): PopGeom | null {
  const own = popGeomOf(stateIn(rows, ref, scope));
  if (own) return own;
  const like = rows
    .filter((r) => (r.scope ?? "") === scope && r.ref !== ref && wide(r.ref) === wide(ref) && popGeomOf(r.state))
    .sort((a, b) => (b.updated ?? "").localeCompare(a.updated ?? ""));
  return like.length ? popGeomOf(like[0].state) : null;
}

/** ref's state with `full` (always open full screen) set or dropped. */
export const withFull = (state: Record<string, unknown>, on: boolean): Record<string, unknown> => {
  const { full: _f, ...rest } = state;
  return on ? { ...rest, full: true } : rest;
};

/** ref's state with this window's geometry as `pop`; null when it is what is stored already (nothing to write). */
export function withPop(state: Record<string, unknown>, g: PopGeom): Record<string, unknown> | null {
  const cur = popGeomOf(state);
  if (cur && cur.w === g.w && cur.h === g.h && cur.x === g.x && cur.y === g.y) return null;
  return { ...state, pop: g };
}

/** The ids of the hidden `task:` refs (scope ''). */
export function hiddenTaskIds(rows: RefRow[]): Set<string> {
  const out = new Set<string>();
  for (const r of rows) if (r.hidden && (r.scope ?? "") === "" && r.ref.startsWith("task:")) out.add(r.ref.slice(5));
  return out;
}
