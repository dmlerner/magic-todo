// Windows on one device share one /api/events stream (docs/design-panes.md F8). Two startSync
// calls in one process stand in for two windows: a fake EventSource and Web Lock, node's own
// BroadcastChannel. Run: see register.mjs.
import assert from "node:assert/strict";
import { test } from "node:test";

const listeners: Record<string, (() => void)[]> = {};
const on = (k: string, f: () => void) => { (listeners[k] ??= []).push(f); };
const off = (k: string, f: () => void) => { listeners[k] = (listeners[k] ?? []).filter((x) => x !== f); };
const g = globalThis as Record<string, unknown>;
g.document = { visibilityState: "visible", addEventListener: on, removeEventListener: off };
g.window = { addEventListener: on, removeEventListener: off };
g.localStorage = { getItem: () => null, setItem: () => {} };
g.fetch = async () => new Response(JSON.stringify({ version: "1", today: "2026-11-25", tasks: [] }), { status: 200, headers: { ETag: '"1"' } });

class FakeES {
  static CLOSED = 2;
  static all: FakeES[] = [];
  readyState = 1;
  closed = false;
  onerror: (() => void) | null = null;
  ls: Record<string, ((e: unknown) => void)[]> = {};
  url: string;
  constructor(url: string) { this.url = url; FakeES.all.push(this); }
  addEventListener(k: string, f: (e: unknown) => void) { (this.ls[k] ??= []).push(f); }
  close() { this.closed = true; }
  emit(kind: string, data: unknown, id: string) {
    for (const f of this.ls[kind] ?? []) f({ data: JSON.stringify(data), lastEventId: id });
  }
}
g.EventSource = FakeES;

// One exclusive lock, granted in request order; an abort drops a waiter.
type Waiter = { cb: () => Promise<void>; resolve: () => void; reject: (e: unknown) => void };
const queue: Waiter[] = [];
let held = false;
const pump = () => {
  if (held || !queue.length) return;
  held = true;
  const w = queue.shift()!;
  void w.cb().then(() => { held = false; w.resolve(); pump(); });
};
const fakeLocks = {
  request(_name: string, opts: { signal?: AbortSignal }, cb: () => Promise<void>) {
    return new Promise<void>((resolve, reject) => {
      const w = { cb, resolve, reject };
      opts.signal?.addEventListener("abort", () => {
        const i = queue.indexOf(w);
        if (i >= 0) { queue.splice(i, 1); reject(new Error("AbortError")); }
      });
      queue.push(w);
      pump();
    });
  },
};
Object.defineProperty(globalThis, "navigator", { value: { locks: fakeLocks }, configurable: true, writable: true });

const { startSync } = await import("../src/data/live.ts");
const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 5)); };

function win() {
  const seen = { events: [] as unknown[], transport: [] as [string, boolean][] };
  const sync = startSync({
    onList: () => {}, onError: () => {}, onPoll: () => {},
    onEvent: (_k, d) => seen.events.push(d),
    onTransport: (t, fresh) => seen.transport.push([t, fresh]),
  });
  return { sync, seen };
}
const open = () => FakeES.all.filter((e) => !e.closed);

test("two windows: one stream; the follower gets its events; it takes over, resuming, when the leader closes", async () => {
  FakeES.all = [];
  const a = win();
  await settle();
  const b = win();
  await settle();
  try {
    assert.equal(open().length, 1, "one stream for both");
    assert.equal(a.sync.leading(), true);
    assert.equal(b.sync.leading(), false);
    const es = open()[0];
    assert.equal(es.url, "/api/events");

    es.emit("hello", {}, "c1");
    await settle();
    assert.equal(a.sync.transport(), "sse");
    assert.equal(b.sync.transport(), "sse", "the follower hears the stream is up");
    assert.deepEqual(b.seen.transport.at(-1), ["sse", true], "its first up is fresh (the store loads runs)");

    es.emit("step", { id: 7 }, "c2");
    await settle();
    assert.deepEqual(a.seen.events, [{ id: 7 }]);
    assert.deepEqual(b.seen.events, [{ id: 7 }], "the follower handles the leader's event");

    a.sync.stop();
    await settle();
    assert.equal(b.sync.leading(), true, "the follower leads now");
    assert.equal(open().length, 1, "and holds the one stream");
    const next = open()[0];
    assert.notEqual(next, es);
    assert.equal(next.url, "/api/events?since=c2", "resuming from the last event either window saw");
    assert.equal(b.sync.transport(), "poll", "polls until the new stream says hello");
    next.emit("hello", {}, "c2");
    await settle();
    assert.equal(b.sync.transport(), "sse");
    assert.deepEqual(b.seen.transport.at(-1), ["sse", false], "a resumed stream is not fresh");
  } finally {
    a.sync.stop();
    b.sync.stop();
    await settle();
  }
});

test("a window that joins late learns the stream is already up", async () => {
  FakeES.all = [];
  const a = win();
  await settle();
  open()[0].emit("hello", {}, "c9");
  await settle();
  const b = win();
  await settle();
  try {
    assert.equal(open().length, 1);
    assert.equal(b.sync.transport(), "sse");
  } finally {
    a.sync.stop();
    b.sync.stop();
    await settle();
  }
});

test("without Web Locks (an http:// page) each window keeps its own stream", async () => {
  FakeES.all = [];
  (globalThis as { navigator: unknown }).navigator = {};
  const a = win();
  const b = win();
  await settle();
  try {
    assert.equal(open().length, 2);
    assert.equal(a.sync.leading(), true);
    assert.equal(b.sync.leading(), true);
  } finally {
    a.sync.stop();
    b.sync.stop();
    (globalThis as { navigator: unknown }).navigator = { locks: fakeLocks };
  }
});
