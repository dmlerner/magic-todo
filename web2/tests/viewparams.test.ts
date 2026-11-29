// The address holds what was chosen on the spot (docs/design-ground-up-ui.md 4.1 rule 6).
// Run: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_SORT, readSort, setViewSorts, subscribeSort } from "../src/lib/sort.ts";
import { sectionSlug, viewParams } from "../src/lib/viewparams.ts";

const p = (s: string) => viewParams(new URLSearchParams(s));

test("sort, group, layout and section come from the address", () => {
  assert.deepEqual(p("sort=-created&group=status&layout=month&section=needs-you"),
    { sort: { key: "created", desc: true }, group: "status", layout: "month", section: "needs-you" });
  assert.deepEqual(p(""), { sort: null, group: null, layout: null, section: null });
});

test("sort=default is on purpose; unknown values are ignored", () => {
  assert.deepEqual(p("sort=default").sort, DEFAULT_SORT);
  assert.equal(p("group=colour&layout=year").group, null);
  assert.equal(p("layout=year").layout, null);
});

test("layout was `v` on the calendar: both are read, layout first", () => {
  assert.equal(p("v=week").layout, "week");
  assert.equal(p("v=week&layout=month").layout, "month");
});

test("section names are address-safe", () => {
  assert.equal(sectionSlug("Needs you"), "needs-you");
  assert.equal(sectionSlug("Questions (3)"), "questions-3");
});

// Under node there is no address, so a screen reads its choice from memory like a device-local one;
// the address path itself is covered by the browser tests (tests/test_web.py).
test("a view record's sort reaches subscribers", () => {
  let n = 0;
  const off = subscribeSort(() => n++);
  setViewSorts([{ slug: "ready", sort: "-created" }]);
  assert.equal(n, 1);
  off();
  assert.deepEqual(readSort("zz-none"), DEFAULT_SORT);
});
