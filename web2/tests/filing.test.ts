// Add inherits the view (web2/src/lib/filing.ts, UI 16).
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { chipLabel, filingOf, typedTerms, viewChips } from "../src/lib/filing.ts";

const TODAY = "2026-11-18";   // a Wednesday

test("a view's filing terms come along; who: and the rest never do", () => {
  const cs = viewChips("who:me list:house #cleaning p:high due:fri is:active -#upkeep created:<1d", TODAY);
  assert.deepEqual(cs.map((c) => [c.key, c.value]), [["list", "house"], ["tag", "cleaning"], ["p", "high"], ["due", "2026-11-20"]]);
  assert.deepEqual(viewChips("who:housekeeper due:overdue,today is:active", TODAY), []);
  assert.deepEqual(viewChips("due:+1d..+7d list:a,b every:3w p:none", TODAY), []);
  assert.deepEqual(viewChips("", TODAY), []);
  assert.deepEqual(viewChips("under:Party", TODAY).map((c) => c.value), ["Party"]);
});

test("one chip per list, every tag", () => {
  assert.deepEqual(filingOf(viewChips("#a #b tag:c list:x", TODAY)), { list: "x", tags: ["a", "b", "c"], priority: null, due: null, parent: null, every: null });
});

test("typed terms are explicit words, taken out of the title", () => {
  const r = typedTerms("Book the plumber #house due:fri p:high every:3w", TODAY);
  assert.equal(r.text, "Book the plumber");
  assert.deepEqual(filingOf(r.chips), { list: null, tags: ["house"], priority: "high", due: "2026-11-20", parent: null, every: "3w" });
  assert.equal(typedTerms("move list:house stuff", TODAY).text, "move stuff");
});

test("nothing is guessed", () => {
  for (const s of ["call mom tomorrow", "Ticket #4471, two shirts", "due:someday", "p:urgent fix", "ratio 3:1", "a#b c"]) {
    const r = typedTerms(s + " and more", TODAY);
    assert.equal(r.chips.length, 0, s);
    assert.equal(r.text, s + " and more");
  }
});

test("only terms typed: the text stays whole; a kept raw stays a word; notes keep their lines", () => {
  assert.deepEqual(typedTerms("#house", TODAY), { text: "#house", chips: [] });
  const k = typedTerms("Read #fun book", TODAY, new Set(["#fun"]));
  assert.equal(k.text, "Read #fun book");
  assert.equal(k.chips.length, 0);
  assert.equal(typedTerms("Title #x\nsecond line\n\nthird", TODAY).text, "Title\nsecond line\n\nthird");
});

test("chip words", () => {
  const [l, t, p, d] = viewChips("list:house #fun p:high due:today", TODAY);
  assert.deepEqual([l, t, p, d].map((c) => chipLabel(c, TODAY)), ["House", "#fun", "Important", "Due Today"]);
});
