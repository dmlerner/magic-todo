// Unit tests for the fuzzy matcher and frecency store (todo p87y).
// Run: node --experimental-strip-types --test web2/tests/  (tests/test_web.py runs it too)
import assert from "node:assert/strict";
import { test } from "node:test";
import { fuzzyScore, fuzzyPositions, matchWord, rank, withBoost } from "../src/lib/fuzzy.ts";
import { _setStorage, bump, frecency, fromTimes, HALF_LIFE_MS } from "../src/lib/frecency.ts";

test("substrings rank by where they start", () => {
  assert.equal(matchWord("clean", "Clean toilets")!.score, 1);
  assert.equal(matchWord("toil", "Clean toilets")!.score, 0.9);
  assert.equal(matchWord("let", "Clean toilets")!.score, 0.75);
  assert.equal(matchWord("todo", "magicTodo")!.score, 0.9); // camelCase is a word start
});

test("scattered letters match, below any substring", () => {
  const m = matchWord("tlts", "Clean toilets")!;
  assert.ok(m && !m.exact && m.score > 0 && m.score < 0.75);
  assert.deepEqual(m.positions.map((p) => "Clean toilets"[p]).join(""), "tlts");
  assert.ok(fuzzyScore("cln tlts", "Clean toilets") > 0);
  assert.ok(fuzzyScore("mtd", "magic-todo") > 0);   // word starts
  assert.equal(fuzzyScore("xyz", "Clean toilets"), 0);
  assert.equal(matchWord("ct", "Clean toilets"), null); // two letters: substrings only
});

test("too spread out does not count", () => {
  assert.equal(matchWord("abc", "a" + " ".repeat(40) + "b" + " ".repeat(40) + "c"), null);
});

test("long text takes substrings only", () => {
  const long = "x".repeat(400) + " clean toilets";
  assert.ok(matchWord("toilets", long));
  assert.equal(matchWord("tlts", long), null);
});

test("word starts beat the middle of words", () => {
  assert.ok(fuzzyScore("mgt", "Magic todo") > fuzzyScore("mgt", "amalgamate"));
  assert.ok(fuzzyScore("mgtd", "magic-todo") > fuzzyScore("mgtd", "mxgxtxdx"));
});

test("every word must match, phrase bonus", () => {
  assert.equal(fuzzyScore("clean xyzzy", "Clean toilets"), 0);
  assert.ok(fuzzyScore("clean toilets", "Clean toilets") > fuzzyScore("toilets clean", "Clean toilets"));
});

test("positions mark what matched", () => {
  assert.deepEqual([...fuzzyPositions("toi", "Clean toilets")].sort((a, b) => a - b), [6, 7, 8]);
});

test("rank: best first, frecency lifts, empty query keeps order by boost", () => {
  const items = ["Clean toilets", "Call the plumber", "Clean the oven", "Taxes"];
  assert.deepEqual(rank(items, "clean", (x) => x), ["Clean toilets", "Clean the oven"]);
  const boost = (x: string) => (x === "Clean the oven" ? 8 : 0);
  assert.deepEqual(rank(items, "clean", (x) => x, boost), ["Clean the oven", "Clean toilets"]);
  assert.deepEqual(rank(items, "", (x) => x, boost, 2), ["Clean the oven", "Clean toilets"]);
  assert.ok(withBoost(0.4, 100) < 0.75); // frecency never lifts scattered letters over a substring
});

test("frecency halves every two weeks and survives a reload", () => {
  let saved: string | null = null;
  const store = { get: () => saved, set: (v: string) => { saved = v; } };
  _setStorage(store);
  const t0 = 1_800_000_000_000;
  bump("project:/a", t0);
  bump("project:/a", t0);
  assert.equal(frecency("project:/a", t0), 2);
  assert.ok(Math.abs(frecency("project:/a", t0 + HALF_LIFE_MS) - 1) < 1e-9);
  _setStorage(store); // reload from storage
  assert.equal(frecency("project:/a", t0), 2);
  assert.equal(frecency("project:/b", t0), 0);
  assert.ok(Math.abs(fromTimes([new Date(t0).toISOString(), t0 - HALF_LIFE_MS, null], t0) - 1.5) < 1e-9);
});

test("fast enough: 20,000 tasks per keystroke", () => {
  const words = ["clean", "toilets", "call", "plumber", "taxes", "magic", "todo", "polish", "widgets", "garden", "dentist", "review"];
  const titles = Array.from({ length: 20_000 }, (_, i) => `${words[i % 12]} ${words[(i * 7) % 12]} the ${words[(i * 5) % 12]} ${i}`);
  for (const q of ["c", "cl", "cln", "cln tlts", "polish widgets", "zzzz"]) {
    const t = performance.now();
    rank(titles, q, (x) => x, () => 0, 60);
    const ms = performance.now() - t;
    console.log(`  rank 20k titles "${q}": ${ms.toFixed(1)} ms`);
    assert.ok(ms < 250, `${q}: ${ms} ms`);
  }
});
