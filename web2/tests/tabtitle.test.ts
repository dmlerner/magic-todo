// The browser tab's title (todo pfhq): the open item beats the screen, which beats the route's own name.
// Run with the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { FALLBACK, ITEM, SCREEN, titleOf } from "../src/lib/tabtitle.ts";

test("no claim: the app's name", () => {
  assert.equal(titleOf([]), "Magic to-do");
  assert.equal(titleOf([{ name: "  ", rank: SCREEN, n: 1 }]), "Magic to-do");
});

test("the open item wins over the screen and the route, whatever the order", () => {
  const cs = [{ name: "Clean toilets", rank: ITEM, n: 1 }, { name: "Today", rank: SCREEN, n: 2 }, { name: "Today", rank: FALLBACK, n: 3 }];
  assert.equal(titleOf(cs), "Clean toilets – Magic to-do");
  assert.equal(titleOf(cs.slice(1)), "Today – Magic to-do");
  assert.equal(titleOf(cs.slice(2)), "Today – Magic to-do");
});

test("same rank: the newest claim (a doc opened over a task)", () => {
  assert.equal(titleOf([{ name: "Task", rank: ITEM, n: 1 }, { name: "design.md", rank: ITEM, n: 2 }]), "design.md – Magic to-do");
});

test("one line, trimmed, and a long title is cut with an ellipsis", () => {
  assert.equal(titleOf([{ name: "  Buy\nmilk  ", rank: ITEM, n: 1 }]), "Buy milk – Magic to-do");
  const t = titleOf([{ name: "x".repeat(200), rank: ITEM, n: 1 }]);
  assert.ok(t.startsWith("x".repeat(79) + "…"), t);
});
