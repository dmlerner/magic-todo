// Unit tests for the offline spell recorder (docs/offline-log.md). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { CAP, createRecorder, KEY } from "../src/data/offlinelog.ts";

const mem = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) }; };
function make(session = "s1", storage = mem(), t0 = Date.parse("2026-11-25T10:00:00Z")) {
  let t = t0, n = 0;
  const r = createRecorder({ storage, now: () => new Date(t), rand: () => `id${++n}`, session,
    env: () => ({ online: false, visibility: "hidden", build: "b1", ua: "UA" }) });
  return { r, storage, tick: (ms: number) => { t += ms; } };
}

test("a spell records the first failed request, the device state and when it ended", () => {
  const { r, tick } = make();
  r.noteFailure({ method: "GET", path: "/tasks?all=true&token=x", failure: "timeout", via: "fetch" });
  tick(2000);
  r.noteFailure({ method: "POST", path: "/capture", failure: "network", via: "fetch" }); // not the first: ignored
  const s = r.open()!;
  assert.deepEqual([s.method, s.path, s.failure, s.started, s.online, s.visibility, s.build, s.ended], ["GET", "/tasks", "timeout", "2026-11-25T10:00:00.000Z", false, "hidden", "b1", null]);
  assert.equal(r.open(), null, "one open spell per session");
  tick(20000);
  assert.equal(r.close()!.ended, "2026-11-25T10:00:22.000Z");
  assert.equal(r.close(), null);
});

test("noteOk forgets an earlier failure; a spell with no failure noted says unknown", () => {
  const { r } = make();
  r.noteFailure({ method: "GET", path: "/events", failure: "stream", via: "sse" });
  r.noteOk();
  assert.equal(r.open()!.failure, "unknown");
});

test("only finished spells, and orphans of a closed page, are ready to upload; an accepted one is dropped", () => {
  const { r, storage } = make("s1");
  r.open();
  assert.equal(r.ready().length, 0, "still open in this page");
  assert.equal(r.openNow().length, 1);
  r.close();
  r.open();
  const ready = r.ready();
  assert.equal(ready.length, 1);
  const later = make("s2", storage).r; // the page reloaded: s1's open spell is an orphan
  assert.equal(later.ready().length, 2);
  later.drop(ready.map((s) => s.id));
  assert.equal(later.all().length, 1);
});

test("an open copy sent when the page was hidden is not sent twice", () => {
  const { r } = make();
  const s = r.open()!;
  r.markOpenSent([s.id]);
  assert.equal(r.openNow().length, 0);
});

test("the log keeps the newest 50", () => {
  const { r } = make();
  for (let i = 0; i < CAP + 5; i++) { r.open(); r.close(); }
  const all = r.all();
  assert.equal(all.length, CAP);
  assert.equal(all[CAP - 1].id, `id${CAP + 5}`);
});

test("a full or broken store never throws", () => {
  const bad = { getItem: () => "not json", setItem: () => { throw new Error("quota"); } };
  const { r } = make("s1", bad as never);
  assert.doesNotThrow(() => { r.open(); r.close(); r.drop(["x"]); });
  assert.ok(KEY);
});
