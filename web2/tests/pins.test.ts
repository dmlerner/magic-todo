// Navigation from pins (docs/design-ground-up-ui.md 4.2): the pinned list is the one source of the bar, the rail, the
// sidebar and the chords. Run with the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { BAR_PINS, chordMap, pinsOf } from "../src/lib/pinlist.ts";

const v = (name: string, o: object = {}) => ({ name, query: "", layout: "list", sort: "", pinned: true, position: 0, updated: "", slug: "", key: "", icon: "", sections: [], group: "", header: "", badge: "", builtin: false, ...o }) as never;

test("before the server answers the pins are the eleven built-ins, in the order of today's navigation", () => {
  assert.deepEqual(pinsOf([]).map((p) => p.name), ["Today", "Tasks", "Claude", "Chats", "Calendar", "Ready", "Blocked", "Recently added", "History", "Files", "Catch up"]);
  assert.equal(BAR_PINS, 4);
});

test("pins are the pinned views by position; unpinning or dragging changes the list", () => {
  const all = [v("A", { position: 2 }), v("B", { position: 1 }), v("C", { position: 3, pinned: false })];
  assert.deepEqual(pinsOf(all).map((p) => p.name), ["B", "A"]);
});

test("chords: a view's own letter, else its place 1 to 9; reserved letters are never taken", () => {
  const pins = [v("Today", { key: "t", position: 1 }), v("Notes", { key: "p", position: 2 }), v("Claude", { key: "c", position: 3 }), v("Dup", { key: "t", position: 4 })];
  const m = chordMap(pins);
  assert.equal(m.get("t")?.name, "Today");
  assert.equal(m.get("p"), undefined, "p is up to the parent");
  assert.equal(m.get("2")?.name, "Notes");
  assert.equal(m.get("c")?.name, "Claude");
  assert.equal(m.get("4")?.name, "Dup");
  assert.equal(m.get("1")?.name, "Today");
  // moving Claude first makes g 1 open it
  assert.equal(chordMap([pins[2], pins[0]]).get("1")?.name, "Claude");
});
