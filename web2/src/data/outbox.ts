// The outbox: task writes waiting to reach the server (MTD-khk7q7, README "Offline").
//
// Every task write the app can make without the server (tick, undo, snooze, edit, archive, move to
// another parent, add, capture) goes through here: it is stored on the device first (IndexedDB,
// so it survives a reload or a closed app), shown at once from its optimistic patch, and sent in
// order whenever the server can be reached. Each op carries an id the server remembers
// (X-Todo-Op), so sending it again after a lost answer never applies it twice. Writes that need
// the server's answer (drag order, settings, tickets) don't come here. A chat message does (todo xs4j):
// a new chat ("chat", with the id the app gave it) and a message in a chat that has a session
// ("reply"); their answers are not tasks (the store reads them by kind). Incognito chats and messages
// with files still need the server.
import type { ApiTask } from "./map";
import type { Step } from "./types";

export type OpKind = "done" | "undo" | "snooze" | "unsnooze" | "edit" | "archive" | "unarchive" | "move" | "add" | "capture" | "chat" | "reply";

export type QueuedOp = {
  /** X-Todo-Op: unique per write. */
  op: string;
  /** Sending order. */
  seq: number;
  kind: OpKind;
  method: "POST" | "PATCH";
  path: string;
  body: Record<string, unknown>;
  /** The task it changes (or makes). */
  task: string;
  /** What it is, for "couldn't apply" notices: `Tick “Clean toilets”`. */
  label: string;
  /** Shown until the server answers: fields to lay over the task... */
  patch?: Partial<ApiTask>;
  /** ...or the whole new task (add, capture). */
  create?: ApiTask;
  /** When it was made on the device (local wall-clock). */
  queued: string;
  /** The server refused this create (a 4xx): kept here, not sent again until Retry, and shown with this reason.
   *  A create is never dropped on refusal (todo: phone create 4e68, 2026-11-28). */
  failed?: string;
};

const CREATES = new Set<OpKind>(["add", "capture", "chat"]);
export const isCreate = (o: QueuedOp) => CREATES.has(o.kind);

/** The next op to send: the oldest that hasn't been refused, skipping writes to a task whose create was refused
 *  (the server doesn't have it, so they would only be refused too). */
export function nextOp(queue: QueuedOp[]): QueuedOp | undefined {
  const dead = new Set(queue.filter((o) => o.failed && isCreate(o)).map((o) => o.task));
  return queue.find((o) => !o.failed && !dead.has(o.task));
}

/** Ops that have waited on the device for more than `afterMs` without being sent (and weren't refused). */
export function stalledOps(queue: QueuedOp[], nowMs: number, afterMs: number): QueuedOp[] {
  return queue.filter((o) => {
    if (o.failed) return false;
    const t = Date.parse(o.queued);
    return Number.isFinite(t) && nowMs - t > afterMs;
  });
}

/** The refused creates, as the bar shows them. */
export const refusedOps = (queue: QueuedOp[]) => queue.filter((o) => o.failed);

const DB = "mt2";
const STORE = "outbox";
let dbp: Promise<IDBDatabase | null> | null = null;
let fallback: QueuedOp[] = []; // no IndexedDB (private window): memory only, still sent while open

function open(): Promise<IDBDatabase | null> {
  if (dbp) return dbp;
  dbp = new Promise((resolve) => {
    try {
      const req = indexedDB.open(DB, 1);
      req.onupgradeneeded = () => { req.result.createObjectStore(STORE, { keyPath: "op" }); };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
      req.onblocked = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
  // Ask the browser not to evict this origin's storage under pressure (best effort).
  void navigator.storage?.persist?.().catch(() => false);
  return dbp;
}

function tx<T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T> | void): Promise<T | undefined> {
  return open().then((db) => new Promise<T | undefined>((resolve, reject) => {
    if (!db) return resolve(undefined);
    const t = db.transaction(STORE, mode);
    const r = fn(t.objectStore(STORE));
    t.oncomplete = () => resolve(r ? r.result : undefined);
    t.onerror = () => reject(t.error);
    t.onabort = () => reject(t.error);
  }));
}

export async function loadOps(): Promise<QueuedOp[]> {
  const db = await open();
  if (!db) return [...fallback];
  const all = (await tx<QueuedOp[]>("readonly", (s) => s.getAll() as IDBRequest<QueuedOp[]>)) ?? [];
  return all.sort((a, b) => a.seq - b.seq);
}

export async function putOp(op: QueuedOp): Promise<void> {
  const db = await open();
  if (!db) { fallback = [...fallback.filter((x) => x.op !== op.op), op]; return; }
  await tx("readwrite", (s) => s.put(op));
}

export async function deleteOp(op: string): Promise<void> {
  const db = await open();
  if (!db) { fallback = fallback.filter((x) => x.op !== op); return; }
  await tx("readwrite", (s) => s.delete(op));
}

export function newOpId(): string {
  const a = new Uint8Array(12);
  crypto.getRandomValues(a);
  return "op-" + Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** A task id in the server's shape (model.new_id: 4 chars of this alphabet), not in `taken`. The
 *  server keeps it unless another task got it meanwhile; then it answers with a new one. */
const ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz";
export function newTaskId(taken: (id: string) => boolean): string {
  for (;;) {
    const a = new Uint8Array(4);
    crypto.getRandomValues(a);
    const id = Array.from(a, (b) => ID_ALPHABET[b % 32]).join("");
    if (!taken(id)) return id;
  }
}

/** The task list as the server will have it once the queue is sent: the creates added, the
 *  patches laid over, in order. */
export function applyOps(tasks: ApiTask[], ops: QueuedOp[]): ApiTask[] {
  if (!ops.length) return tasks;
  const out = [...tasks];
  const at = new Map(out.map((t, i) => [t.id, i]));
  for (const o of ops) {
    if (o.create && !at.has(o.create.id)) { at.set(o.create.id, out.length); out.push(o.create); continue; }
    const i = at.get(o.task);
    if (i !== undefined && o.patch) out[i] = { ...out[i], ...o.patch };
  }
  return out;
}

/** After the server gave a task made offline another id: point the later ops at it. */
export function remapOp(o: QueuedOp, from: string, to: string): QueuedOp {
  const swap = (v: unknown): unknown => (v === from ? to : Array.isArray(v) ? v.map(swap) : v);
  const body = Object.fromEntries(Object.entries(o.body).map(([k, v]) => [k, swap(v)]));
  const path = o.path.split("/").map((seg) => (decodeURIComponent(seg) === from ? encodeURIComponent(to) : seg)).join("/");
  const patch = o.patch && "parent" in o.patch && o.patch.parent === from ? { ...o.patch, parent: to } : o.patch;
  return { ...o, body, path, patch, task: o.task === from ? to : o.task };
}

/** The queued ops whose message step isn't in `steps` yet (todo mbag). The server writes a chat
 *  message's step, with its op id, before it answers the POST, and the step can arrive over the
 *  event stream first: from then on the server's copy is the one shown, never both. */
export function unarrived(ops: QueuedOp[], steps: Step[] | undefined): QueuedOp[] {
  if (!steps?.length || !ops.length) return ops;
  const seen = new Set(steps.map((s) => s.data.op).filter(Boolean));
  return seen.size ? ops.filter((o) => !seen.has(o.op)) : ops;
}
