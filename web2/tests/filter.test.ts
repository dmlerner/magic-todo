// The filter bar's string helpers (web2/src/lib/filter.ts).
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { hasTerm, legacyQuery, looksMistyped, monthEnd, removeTerm, setKey, suggest, termValue, toggleTerm, toggleValue, weekEnd } from "../src/lib/filter.ts";
import { parse } from "../src/lib/query.ts";

test("old ?list= and ?tag= links become terms", () => {
  assert.equal(legacyQuery(null, "house", null), "list:house");
  assert.equal(legacyQuery("is:ready", "house", "fun"), "is:ready list:house #fun");
  assert.equal(legacyQuery(null, "my list", null), 'list:"my list"');
});

test("toggling terms", () => {
  assert.equal(toggleTerm("", "#fun"), "#fun");
  assert.equal(toggleTerm("list:house #fun", "#fun"), "list:house");
  assert.equal(toggleTerm("-#fun", "#fun", ["-#fun"]), "#fun");
  assert.ok(hasTerm("a  #fun", "#fun"));
  assert.equal(removeTerm("a b c", 1), "a c");
});

test("choices of one key merge into one term", () => {
  assert.equal(toggleValue("", "list", "house"), "list:house");
  assert.equal(toggleValue("list:house", "list", "coffee"), "list:house,coffee");
  assert.equal(toggleValue("list:house,coffee", "list", "house"), "list:coffee");
  assert.equal(toggleValue("list:coffee is:ready", "list", "coffee"), "is:ready");
  assert.equal(toggleValue("#fun", "tag", "car"), "#fun,car");
  assert.equal(toggleValue("x", "tag", "a b"), 'x #"a b"');
});

test("one When choice at a time", () => {
  assert.equal(setKey("list:house", "due", "due:<2w"), "list:house due:<2w");
  assert.equal(setKey("due:<2w list:house", "due", "due:none"), "list:house due:none");
  assert.equal(setKey("due:none", "due", "due:none"), "");
});

test("a typo is text and says so", () => {
  const [a, b, c, d] = parse('lst:house is:foo "list:house" plain');
  assert.ok(looksMistyped(a) && looksMistyped(b));
  assert.ok(!looksMistyped(c) && !looksMistyped(d));
  assert.equal(termValue("list:house -list:x", "list"), "house");
  assert.equal(termValue("list:a,b", "list"), null);
});

test("week and month ends", () => {
  assert.equal(weekEnd("2026-11-17"), "2026-11-22"); // Tuesday -> Sunday
  assert.equal(weekEnd("2026-11-22"), "2026-11-22");
  assert.equal(monthEnd("2026-11-17"), "2026-11-30");
  assert.equal(monthEnd("2028-02-03"), "2028-02-29");
});

test("completion: keys, then real values", () => {
  const d = { lists: ["house", "coffee"], tags: ["fun", "car"] };
  assert.deepEqual(suggest("list:house du", d).items.map((s) => s.insert), ["due:"]);
  assert.deepEqual(suggest("x l", d).items.map((s) => s.insert), ["list:"]);
  assert.equal(suggest("x l", d).from, 2);
  assert.deepEqual(suggest("list:h", d).items.map((s) => s.insert), ["list:house"]);
  assert.deepEqual(suggest("list:house,c", d).items.map((s) => s.insert), ["list:house,coffee"]);
  assert.deepEqual(suggest("#f", d).items.map((s) => s.insert), ["#fun"]);
  assert.deepEqual(suggest("-#c", d).items.map((s) => s.insert), ["-#car"]);
  assert.deepEqual(suggest("who:c", d).items.map((s) => s.insert), ["who:claude"]);
  assert.deepEqual(suggest('"list', d).items, []);
});
