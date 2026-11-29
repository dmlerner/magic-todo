// Regex search mode (todo z83k): lib/regex.ts, and how the search boxes use it (fuzzy.ts rank, the
// Search screen's data/search.ts, the chat box's data/chatsearch.ts, query.ts toggleRegex).
// Run: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { hasRegex, queryRegex, regexPositions, regexSource } from "../src/lib/regex.ts";
import { fuzzyPositions, fuzzyScore, rank } from "../src/lib/fuzzy.ts";
import { badRegex, toggleRegex } from "../src/lib/query.ts";
import { localMatches } from "../src/data/chatsearch.ts";
import { marks, search, words } from "../src/data/search.ts";
import type { Task } from "../src/data/types.ts";

test("regex mode: a leading slash, an optional closing one, case ignored, bad patterns reported", () => {
  assert.equal(queryRegex("clean"), null);
  assert.equal(regexSource("/clean (a|b)/"), "clean (a|b)");
  assert.equal(regexSource("/still typ"), "still typ");
  assert.equal(regexSource("/ends in a slash\\//"), "ends in a slash\\/");
  assert.ok(queryRegex("/CLEAN/")!.re!.test("Clean toilets"));
  assert.deepEqual(queryRegex("/"), { re: null, error: null });
  assert.ok(queryRegex("/(oops/")!.error);
  assert.deepEqual([...regexPositions(/o+/i, "foo boo")], [1, 2, 5, 6]);
  assert.ok(hasRegex("list:house /x/") && hasRegex("-/x/") && !hasRegex("a/b"));
});

test("fuzzy ranking (palette, pickers) takes a regex instead of words", () => {
  const items = ["Clean toilets", "Call the clinic", "Clean sink", "magic-todo"];
  assert.deepEqual(rank(items, "/^cl(ean|inic)/", (x) => x), ["Clean toilets", "Clean sink"]);
  assert.deepEqual(rank(items, "/c.*l/", (x) => x), ["Clean toilets", "Call the clinic", "Clean sink"]);
  assert.deepEqual(rank(items, "/(bad/", (x) => x), []);
  assert.deepEqual(rank(items, "/", (x) => x), items);       // empty pattern: everything, in order
  assert.equal(fuzzyScore("/mtd/", "magic-todo"), 0);         // no scattered letters in regex mode
  assert.deepEqual([...fuzzyPositions("/t.i/", "Clean toilets")], [6, 7, 8]);
});

const task = (id: string, title: string, more: Partial<Task> = {}) => ({
  id, title, notes: "", parent: null, list: null, tags: [], due: null, status: "open", created: "2026-11-01T08:00:00",
  completed: null, archived: null, order: 0, ...more,
}) as unknown as Task;

test("Search screen: /regex/ words with spaces, mixed with plain words, negated, marked", () => {
  assert.deepEqual(words("/clean (toilet|sink)s?/ Brush -/x y/ #fun"), ["/clean (toilet|sink)s?", "brush", "-/x y", "#fun"]);
  const ts = [
    task("a", "Clean toilets", { notes: "use the brush" }), task("b", "Clean sinks"), task("c", "Buy brush"),
    task("d", "Clean the toilets later"),
  ];
  const ids = (q: string) => search(ts, [], q).open.map((h) => h.task.id).sort();
  assert.deepEqual(ids("/clean (toilet|sink)s?/"), ["a", "b"]);
  assert.deepEqual(ids("/clean (toilet|sink)s?/ brush"), ["a"]);
  assert.deepEqual(ids("/^clean/ -/sinks|later/"), ["a"]);
  assert.deepEqual(ids("/brush$/"), ["a", "c"]);
  assert.deepEqual(ids("/(bad/"), []);
  const hit = search(ts, [], "/the brush/").open[0];
  assert.equal(hit.task.id, "a");
  assert.deepEqual(hit.snippet, { label: "Notes", text: "use the brush" });
  assert.deepEqual(marks("use the brush", words("/b.u/")), [{ text: "use the ", hit: false }, { text: "bru", hit: true }, { text: "sh", hit: false }]);
});

test("chat box: a regex over titles first, then first messages", () => {
  const chat = (id: string, title: string, notes: string) => ({ id, title, notes, created: "2026-11-10T09:00:00", archived: null, chat: {} });
  const cs = [chat("a", "Dryer power", "how many kW does it pull?"), chat("b", "Toilets", "every 3 weeks please")];
  assert.deepEqual(localMatches(cs, "/\\d+ weeks/").map((h) => [h.task.id, h.line]), [["b", "every 3 weeks please"]]);
  assert.deepEqual(localMatches(cs, "/^(dryer|toilets)$/").map((h) => h.task.id), ["b"]);
  assert.deepEqual(localMatches(cs, "/(/"), []);
});

test("the .* button turns words into one regex and back, keeping other terms", () => {
  assert.equal(toggleRegex("clean toilets list:house"), "/clean toilets/ list:house");
  assert.equal(toggleRegex("/clean toilets/ list:house"), "clean toilets list:house");
  assert.equal(toggleRegex(""), "/");
  assert.equal(toggleRegex("list:house"), "list:house /");
  assert.equal(toggleRegex("a/b"), "/a\\/b/");
  assert.equal(toggleRegex("/a\\/b/"), "a/b");
  assert.equal(badRegex("list:house /(x/"), "Unterminated group");
  assert.equal(badRegex("/ok/"), null);
});
