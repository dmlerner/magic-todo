// The find line's text (UI 13, lib/find.ts): words and #tags are searched for, key terms are hard limits.
import assert from "node:assert/strict";
import { test } from "node:test";
import { splitFind } from "../src/lib/find.ts";

test("words and #tags are the search, key terms the limits", () => {
  const f = splitFind("dentist #phone list:health due:<2w");
  assert.equal(f.words, "dentist #phone");
  assert.deepEqual(f.limits.map((t) => t.key), ["list", "due"]);
});

test("plain words are kept as typed, with no limits", () => {
  assert.deepEqual(splitFind("clean toilets"), { words: "clean toilets", limits: [] });
  assert.deepEqual(splitFind(""), { words: "", limits: [] });
});

test("a regex word is a word", () => {
  const f = splitFind("/(dent|clean)\\w*/ is:any");
  assert.equal(f.words, "/(dent|clean)\\w*/");
  assert.equal(f.limits.length, 1);
});

// --- Go rows (UI 14) ---
import { goMatches, type GoTarget } from "../src/lib/find.ts";

const PLACES: GoTarget[] = [
  { kind: "view", name: "Ready", href: "#/ready" },
  { kind: "view", name: "Recently added", href: "#/recent" },
  { kind: "list", name: "house", href: "#/all?q=list%3Ahouse" },
  { kind: "list", name: "Reading", href: "#/all?q=list%3Areading" },
  { kind: "tag", name: "fun", href: "#/all?q=%23fun" },
  { kind: "tag", name: "ready-made", href: "#/all?q=%23ready-made" },
];

test("go: views, lists and tags whose names match come first, best first", () => {
  assert.deepEqual(goMatches("rea", PLACES).map((p) => p.name), ["Ready", "Reading", "ready-made"]);
  assert.deepEqual(goMatches("ready", PLACES).map((p) => p.name), ["Ready", "ready-made"]);
  assert.deepEqual(goMatches("added", PLACES).map((p) => p.name), ["Recently added"]);
  assert.deepEqual(goMatches("hous", PLACES).map((p) => p.kind), ["list"]);
});

test("go: a #word names tags only; one letter, key terms and regexes name nothing", () => {
  assert.deepEqual(goMatches("#fu", PLACES).map((p) => p.name), ["fun"]);
  assert.deepEqual(goMatches("#rea", PLACES).map((p) => p.name), ["ready-made"]);
  assert.deepEqual(goMatches("r", PLACES), []);
  assert.deepEqual(goMatches("rea list:house", PLACES), []);
  assert.deepEqual(goMatches("/rea/", PLACES), []);
  assert.deepEqual(goMatches("toilets", PLACES), []);
});
