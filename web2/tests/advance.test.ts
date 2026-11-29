// Position in the list and advance (docs/design-ground-up-ui.md 4.4, items 6 and 7). Run with the loader:
// node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { arm, ARM_MS, decide, positionIn, type ListCtx } from "../src/lib/advance.ts";

const ctx = (needs: string[], finished: string[] = ["f1", "f2"]): ListCtx => ({
  screen: "claude", title: "Claude", sections: [{ name: "Needs you", ids: needs }, { name: "Finished", ids: finished }],
});

test("position: label, place in its section, previous and next across the list", () => {
  const p = positionIn(ctx(["a", "b", "c"]), "c")!;
  assert.equal(p.label, "Claude, Needs you");
  assert.deepEqual([p.index, p.count, p.prev, p.next], [2, 3, "b", "f1"]);
  assert.equal(positionIn(ctx(["a"]), "zz"), null);
  const one: ListCtx = { screen: "today", title: "Today", sections: [{ name: "", ids: ["x", "y"] }] };
  assert.equal(positionIn(one, "y")!.label, "Today");
});

test("advance: the next item of the section once the item has left it", () => {
  const a = arm(ctx(["a", "b", "c"]), "b", 0)!;
  assert.deepEqual(decide(a, ctx(["a", "c"]), 10, "next"), { do: "open", id: "c" });
  // the last one: the one before it
  const last = arm(ctx(["a", "b", "c"]), "c", 0)!;
  assert.deepEqual(decide(last, ctx(["a", "b"]), 10, "next"), { do: "open", id: "b" });
  // the section is empty now: back to the list
  const only = arm(ctx(["a"]), "a", 0)!;
  assert.deepEqual(decide(only, ctx([]), 10, "next"), { do: "close" });
});

test("advance: an item that stays in its section stays open", () => {
  const a = arm(ctx(["a", "b"]), "a", 0)!;
  assert.deepEqual(decide(a, ctx(["a", "b"]), 10, "next"), { do: "wait" });
  assert.deepEqual(decide(a, ctx(["a", "b"]), ARM_MS + 1, "next"), { do: "stay" });
});

test("advance off (back to the list) and another screen", () => {
  const a = arm(ctx(["a", "b"]), "a", 0)!;
  assert.deepEqual(decide(a, ctx(["b"]), 10, "list"), { do: "close" });
  assert.deepEqual(decide(a, { ...ctx(["b"]), screen: "today" }, 10, "next"), { do: "stay" });
  assert.equal(arm(ctx(["a"]), "zz", 0), null);
});
