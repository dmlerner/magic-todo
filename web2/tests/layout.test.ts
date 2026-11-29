// Remembered layout per ref (docs/design-panes.md F11): "Always open full screen" and a pop-out's size and place, in
// ref_state.state with scope = layout class. The pure parts: refstate.ts (the slice) and pane.ts (window names).
// Run: see register.mjs.
import assert from "node:assert/strict";
import { test } from "node:test";
import { applyDirty, clearDirty, markDirty, popGeomOf, rememberedPop, stateIn, withFull, withPop, withRef, type RefRow } from "../src/data/refstate.ts";
import { popFeatures, popName, popOrigin } from "../src/lib/pane.ts";

test("withRef sets state beside hidden, per scope; a default-only write adds no row", () => {
  let rows = withRef([], "task:a1", { state: { full: true } }, "desktop", "2026-11-25T00:00:00Z");
  assert.deepEqual(stateIn(rows, "task:a1", "desktop"), { full: true });
  assert.deepEqual(stateIn(rows, "task:a1", "tablet"), {});   // the desktop's choice never touches the tablet
  assert.deepEqual(stateIn(rows, "task:a1"), {});
  rows = withRef(rows, "task:a1", { hidden: true }, "desktop");
  assert.deepEqual(stateIn(rows, "task:a1", "desktop"), { full: true });   // hiding leaves the state alone
  assert.deepEqual(withRef([], "task:x", { state: {} }, "desktop"), []);
});

test("dirty patches merge, and clear field by field", () => {
  let d = markDirty({}, "task:a1", "desktop", { state: { full: true } });
  d = markDirty(d, "task:a1", "desktop", true);
  assert.deepEqual(d["desktop|task:a1"], { ref: "task:a1", scope: "desktop", state: { full: true }, hidden: true });
  const left = clearDirty(d, "task:a1", "desktop", { state: { full: true } });
  assert.deepEqual(left["desktop|task:a1"], { ref: "task:a1", scope: "desktop", hidden: true });   // hidden still pending
  assert.deepEqual(clearDirty(left, "task:a1", "desktop", true), {});
  assert.equal(clearDirty(d, "task:a1", "desktop", { state: { full: false } }), d);   // changed meanwhile: kept
  assert.deepEqual(stateIn(applyDirty([], d), "task:a1", "desktop"), { full: true });
});

test("withFull and withPop keep the other keys; withPop is null when nothing moved", () => {
  assert.deepEqual(withFull({ pop: { w: 600, h: 900 } }, true), { pop: { w: 600, h: 900 }, full: true });
  assert.deepEqual(withFull({ full: true, pop: { w: 600, h: 900 } }, false), { pop: { w: 600, h: 900 } });
  const g = { w: 600, h: 900, x: 10, y: 20 };
  assert.deepEqual(withPop({ full: true }, g), { full: true, pop: g });
  assert.equal(withPop({ pop: g }, { ...g }), null);
  assert.deepEqual(withPop({ pop: g }, { ...g, x: 11 }), { pop: { ...g, x: 11 } });
});

test("popGeomOf takes only a usable size", () => {
  assert.equal(popGeomOf({}), null);
  assert.equal(popGeomOf({ pop: { w: 100, h: 900 } }), null);
  assert.equal(popGeomOf({ pop: { w: "600", h: 900 } }), null);
  assert.deepEqual(popGeomOf({ pop: { w: 600.4, h: 900 } }), { w: 600, h: 900 });
  assert.deepEqual(popGeomOf({ pop: { w: 600, h: 900, x: -1200, y: 40 } }), { w: 600, h: 900, x: -1200, y: 40 });   // a second screen to the left
});

test("rememberedPop: its own window, else the newest of the same shape in this layout class", () => {
  const row = (ref: string, scope: string, pop: object, updated: string): RefRow => ({ ref, scope, hidden: false, state: { pop }, updated });
  const rows = [
    row("task:old", "desktop", { w: 500, h: 700 }, "2026-11-20T00:00:00Z"),
    row("task:new", "desktop", { w: 640, h: 980, x: 5, y: 6 }, "2026-11-24T00:00:00Z"),
    row("doc:mtd:a.md", "desktop", { w: 1300, h: 900 }, "2026-11-25T00:00:00Z"),
    row("task:tab", "tablet", { w: 700, h: 1000 }, "2026-11-25T00:00:00Z"),
  ];
  assert.deepEqual(rememberedPop(rows, "task:old", "desktop"), { w: 500, h: 700 });
  assert.deepEqual(rememberedPop(rows, "ticket:mtd:MTD-1", "desktop"), { w: 640, h: 980, x: 5, y: 6 });   // an item: the newest item window
  assert.deepEqual(rememberedPop(rows, "view:today", "desktop"), { w: 1300, h: 900 });   // a screen: the doc's wide one
  assert.deepEqual(rememberedPop(rows, "task:zz", "tablet"), { w: 700, h: 1000 });
  assert.equal(rememberedPop([], "task:zz", "desktop"), null);
});

test("popFeatures uses the remembered window, else the defaults", () => {
  assert.equal(popFeatures({ kind: "task", id: "a" }, { w: 640, h: 980, x: 5, y: -6 }), "popup=yes,width=640,height=980,left=5,top=-6");
  assert.equal(popFeatures({ kind: "task", id: "a" }, { w: 640, h: 980 }), "popup=yes,width=640,height=980");
  assert.equal(popFeatures({ kind: "task", id: "a" }, null), "popup=yes,width=560,height=860");
});

test("a pop-out's name carries the opener's layout class and its ref", () => {
  const n = popName("desktop", "doc:mtd:docs/a.md");
  assert.ok(n.startsWith("mtd-pop:"));
  assert.deepEqual(popOrigin(n), { scope: "desktop", ref: "doc:mtd:docs/a.md" });
  assert.equal(popOrigin("mtd-pop:task:ab12"), null);   // named before F11: nothing saved
  assert.equal(popOrigin("mtd-pop:phone|task:ab12"), null);
  assert.equal(popOrigin(""), null);
});
