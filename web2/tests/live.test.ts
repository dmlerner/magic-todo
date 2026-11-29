// The list sync keeps fetching after the page was hidden (todo kz05). Run: see register.mjs.
import assert from "node:assert/strict";
import { test } from "node:test";

let visibility = "visible";
const listeners: Record<string, (() => void)[]> = {};
const on = (k: string, f: () => void) => { (listeners[k] ??= []).push(f); };
const off = (k: string, f: () => void) => { listeners[k] = (listeners[k] ?? []).filter((x) => x !== f); };
const fire = (k: string) => (listeners[k] ?? []).forEach((f) => f());
const g = globalThis as Record<string, unknown>;
g.document = { get visibilityState() { return visibility; }, addEventListener: on, removeEventListener: off };
g.window = { addEventListener: on, removeEventListener: off };
g.localStorage = { getItem: () => null, setItem: () => {} };
let fetches = 0;
g.fetch = async () => {
  fetches++;
  return new Response(JSON.stringify({ version: "1", today: "2026-11-18", tasks: [] }), { status: 200, headers: { ETag: '"1"' } });
};

const { startSync } = await import("../src/data/live.ts");
const tick = () => new Promise((r) => setTimeout(r, 0));

test("hidden, then visible again: the list is fetched (a kick while hidden used to stop the sync for good)", async () => {
  const sync = startSync({ onList: () => {}, onError: () => {}, onEvent: () => {}, onTransport: () => {}, onPoll: () => {} });
  try {
    await tick(); await tick();
    const first = fetches;
    assert.ok(first >= 1, "fetches on start");
    visibility = "hidden";
    fire("visibilitychange");
    await sync.kick(); // what the 3 s poll does while hidden: no fetch
    assert.equal(fetches, first);
    visibility = "visible";
    fire("visibilitychange");
    await tick(); await tick(); await tick();
    assert.ok(fetches > first, "coming back fetches the list");
    const before = fetches;
    await sync.kick();
    assert.ok(fetches > before, "and later kicks still fetch");
  } finally {
    sync.stop();
  }
});
