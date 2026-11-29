// Refs and permalinks (docs/design-panes.md 3, 5, 6.1). Run: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { canPopOut, fmtRef, HIDEABLE_KINDS, homeOf, inside, insideLabel, linkable, parseRef, partRef, popFeatures, refPath, refUrl, sectionRef, splitInner, viewSlugOf } from "../src/lib/pane.ts";

test("parse and fmt round-trip, the id keeps its colons and slashes", () => {
  for (const s of ["task:ab12", "ticket:mtd:MTD-7ln4cv", "job:nightly-review", "doc:mtd:docs/chat.md", "view:This week", "pane:sidebar", "section:today/upkeep", "part:job/history"]) {
    const r = parseRef(s)!;
    assert.ok(r, s);
    assert.equal(fmtRef(r), s);
  }
  assert.deepEqual(parseRef("ticket:mtd:MTD-7ln4cv"), { kind: "ticket", id: "mtd:MTD-7ln4cv" });
});

test("bad refs are null", () => {
  for (const s of ["", "ab12", "nokind:x", "task:", ":x", "task:a\nb", "task:" + "x".repeat(301)]) assert.equal(parseRef(s), null, s);
  assert.ok(parseRef("task:" + "x".repeat(300)));
});

test("refPath percent-encodes the id but keeps / and : readable", () => {
  assert.equal(refPath({ kind: "task", id: "ab12" }), "/i/task/ab12");
  assert.equal(refPath({ kind: "doc", id: "mtd:docs/chat.md" }), "/i/doc/mtd:docs/chat.md");
  assert.equal(refPath({ kind: "view", id: "This week" }), "/i/view/This%20week");
  assert.equal(refPath({ kind: "doc", id: "mtd:a?b#c.md" }), "/i/doc/mtd:a%3Fb%23c.md");
  // as Python's quote(safe="/:") (magictodo/refs.py route), and nothing the Android app's Routes.hash refuses
  assert.equal(refPath({ kind: "view", id: "Errands (home)!*'" }), "/i/view/Errands%20%28home%29%21%2A%27");
  assert.equal(refUrl({ kind: "task", id: "ab12" }, "https://x.test"), "https://x.test/#/i/task/ab12");
});

test("homeOf: where each kind lives in a normal window", () => {
  assert.deepEqual(homeOf({ kind: "task", id: "ab12" }, {}), { screen: "all", task: "ab12", params: {} });
  assert.deepEqual(homeOf({ kind: "task", id: "ab12" }, { claude: true }), { screen: "claude", task: "ab12", params: {} });
  assert.deepEqual(homeOf({ kind: "run", id: "ab12-3" }, { claude: true }), { screen: "claude", task: "ab12", params: { run: "ab12-3" } });
  // the keys runner.py and jobrun.py make (F12): the task (or job) with ?run= so its transcript scrolls there
  assert.deepEqual(homeOf({ kind: "run", id: "ab12@new" }, { claude: true }), { screen: "claude", task: "ab12", params: { run: "ab12@new" } });
  assert.deepEqual(homeOf({ kind: "run", id: "ab12@2026-11-25T10:00:00.000+00:00" }), { screen: "all", task: "ab12", params: { run: "ab12@2026-11-25T10:00:00.000+00:00" } });
  assert.deepEqual(homeOf({ kind: "run", id: "job:nightly@2026-11-25T22:42:36-08:00#2" }),
    { screen: "claude", task: null, params: { pt: "job:nightly", run: "job:nightly@2026-11-25T22:42:36-08:00#2" } });
  assert.deepEqual(homeOf({ kind: "ticket", id: "mtd:MTD-7ln4cv" }), { screen: "claude", task: null, params: { pt: "mtd:MTD-7ln4cv" } });
  assert.deepEqual(homeOf({ kind: "job", id: "nightly-review" }), { screen: "claude", task: null, params: { pt: "job:nightly-review" } });
  assert.deepEqual(homeOf({ kind: "doc", id: "mtd:docs/chat.md" }), { screen: "projects", task: null, params: { doc: "mtd:docs/chat.md" } });
  assert.deepEqual(homeOf({ kind: "project", id: "mtd" }), { screen: "claude", task: null, params: { project: "mtd" } });
  assert.deepEqual(homeOf({ kind: "state", id: "mtd" }), { screen: "claude", task: null, params: { project: "mtd" } });
  assert.deepEqual(homeOf({ kind: "screen", id: "settings" }), { screen: "settings", task: null, params: {} });
  assert.equal(homeOf({ kind: "screen", id: "nonsense" }), null);
  assert.deepEqual(homeOf({ kind: "view", id: "today" }), { screen: "today", task: null, params: {} });
  assert.deepEqual(homeOf({ kind: "view", id: "tasks" }), { screen: "all", task: null, params: {} });
  assert.deepEqual(homeOf({ kind: "view", id: "calendar" }), { screen: "cal", task: null, params: {} });
  assert.deepEqual(homeOf({ kind: "view", id: "This week" }), { screen: "all", task: null, params: { view: "This week" } });
  assert.deepEqual(homeOf({ kind: "view", id: "x" }, { viewHref: "#/all?view=X%20y" }), { screen: "all", task: null, params: { view: "X y" } });
  assert.deepEqual(homeOf({ kind: "section", id: "today/upkeep" }), { screen: "today", task: null, params: { section: "upkeep" } });
  assert.equal(homeOf({ kind: "pane", id: "sidebar" }), null);
  assert.equal(homeOf({ kind: "part", id: "job/history" }), null);
});

test("canPopOut: not the phone layout, not an Android WebView", () => {
  const chrome = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36";
  const webview = "Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP1A; wv) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36";
  assert.equal(canPopOut("desktop", chrome), true);
  assert.equal(canPopOut("tablet", chrome), true);
  assert.equal(canPopOut("phone", chrome), false);
  assert.equal(canPopOut("tablet", webview), false);
});

test("popFeatures: a narrow window for an item, a wide one for a doc or a screen", () => {
  assert.equal(popFeatures({ kind: "task", id: "ab12" }), "popup=yes,width=560,height=860");
  assert.equal(popFeatures({ kind: "doc", id: "mtd:a.md" }), "popup=yes,width=1100,height=800");
  assert.equal(popFeatures({ kind: "screen", id: "settings" }), "popup=yes,width=1100,height=800");
});

test("viewSlugOf names the built-in view of a screen", () => {
  assert.equal(viewSlugOf("all"), "tasks");
  assert.equal(viewSlugOf("today"), "today");
  assert.equal(viewSlugOf("cal"), "calendar");
  assert.equal(viewSlugOf("settings"), null);
});

test("sections and parts (F1): their refs, homes, labels, and what they can do", () => {
  assert.equal(fmtRef(sectionRef("today", "upkeep")), "section:today/upkeep");
  assert.equal(fmtRef(partRef("job", "history")), "part:job/history");
  assert.deepEqual(splitInner("This / that/someday"), ["This / that", "someday"]);
  // a saved view's name may hold "/": the section slug is the last segment
  assert.deepEqual(homeOf(sectionRef("This / that", "someday")), { screen: "all", task: null, params: { view: "This / that", section: "someday" } });
  assert.deepEqual(homeOf(sectionRef("tasks", "home")), { screen: "all", task: null, params: { section: "home" } });
  assert.equal(homeOf({ kind: "section", id: "today" }), null);
  assert.equal(homeOf(partRef("task", "notes")), null);
  assert.ok(HIDEABLE_KINDS.includes("section") && HIDEABLE_KINDS.includes("part"));
  assert.ok(inside("section") && inside("part") && !inside("task"));
  assert.ok(linkable("section") && !linkable("part") && !linkable("pane"));
  assert.equal(insideLabel(sectionRef("today", "next-up")), "Next up, on Today");
  assert.equal(insideLabel(sectionRef("today", "upkeep"), { view: "Today", section: "Chores" }), "Chores, on Today");
  assert.equal(insideLabel(partRef("claude", "files")), "Files, in Claude's tasks");
});
