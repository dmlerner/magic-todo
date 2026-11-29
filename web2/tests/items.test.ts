// The engine for changes, tickets, questions and jobs (web2/src/lib/items.ts, UI 17).
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { evaluateItems, itemTerms, kindsOf, matchItem, selectItems, type Item } from "../src/lib/items.ts";
import { parse } from "../src/lib/query.ts";

const TODAY = "2026-11-18";
const changes: Item[] = [
  { kind: "change", id: "e1", title: "Clean toilets", words: "Done · Clean toilets", time: "2026-11-18T09:00:00", by: "me" },
  { kind: "change", id: "e2", title: "Write the report", words: "Given to Claude", time: "2026-11-18T08:00:00", by: "claude" },
  { kind: "change", id: "e3", title: "Buy milk", words: "Snoozed until Thu Nov 19", time: "2026-11-17T20:00:00", by: "me" },
];
const history = { slug: "history", name: "History", query: "kind:change by:me", group: "day", sections: [] };

test("History: the record's by:me, grouped by day, newest first", () => {
  const r = evaluateItems(history, changes, { today: TODAY });
  assert.deepEqual(r.sections.map((s) => [s.name, s.rows.map((x) => x.id)]), [["2026-11-18", ["e1"]], ["2026-11-17", ["e3"]]]);
  assert.equal(r.total, 2);
});

test("a typed by: replaces the record's; by:me,claude is everyone", () => {
  const ids = (q: string) => evaluateItems(history, changes, { today: TODAY, typed: parse(q) }).sections.flatMap((s) => s.rows.map((x) => x.id));
  assert.deepEqual(ids("by:claude"), ["e2"]);
  assert.deepEqual(ids("by:me,claude"), ["e1", "e2", "e3"]);
  assert.deepEqual(itemTerms("kind:change by:me", parse("by:claude")).map((t) => t.raw), ["kind:change", "by:claude"]);
});

test("find: words over the title and the line, scattered letters, regex; task-only terms find nothing", () => {
  const ids = (q: string) => evaluateItems(history, changes, { today: TODAY, typed: parse(`by:me,claude ${q}`) }).sections.flatMap((s) => s.rows.map((x) => x.id));
  assert.deepEqual(ids("toilets"), ["e1"]);
  assert.deepEqual(ids("tlts"), ["e1"]);
  assert.deepEqual(ids("claude"), ["e2"]);
  assert.deepEqual(ids("/milk|report/"), ["e2", "e3"]);
  assert.deepEqual(ids("created:yesterday"), ["e3"]);
  assert.deepEqual(ids("list:house"), []);
  assert.deepEqual(ids("-list:house"), ["e1", "e2", "e3"]);
});

test("questions and tickets: kind:ticket is:question, project:, open", () => {
  const items: Item[] = [
    { kind: "ticket", id: "mtd:1", title: "Ask Alex: which colour?", time: "2026-11-18T01:00:00", project: "magic-todo", question: true, open: true },
    { kind: "ticket", id: "mtd:2", title: "Build the thing", time: "2026-11-18T02:00:00", project: "magic-todo", open: true },
    { kind: "ticket", id: "w:3", title: "Ask Alex: watch face?", time: "2026-11-18T03:00:00", project: "dense-watch", question: true, open: true },
    { kind: "ticket", id: "mtd:4", title: "Old", time: "2026-11-10T03:00:00", project: "magic-todo", open: false },
  ];
  assert.deepEqual(selectItems("kind:ticket is:question", items, [], TODAY).map((x) => x.id), ["mtd:1", "w:3"]);
  assert.deepEqual(selectItems("kind:ticket is:question", items, parse("project:magic-todo"), TODAY).map((x) => x.id), ["mtd:1"]);
  assert.deepEqual(selectItems("kind:ticket is:open", items, parse("project:magic-todo"), TODAY).map((x) => x.id), ["mtd:1", "mtd:2"]);
  assert.deepEqual(selectItems("kind:ticket is:question", items, parse("is:running"), TODAY).map((x) => x.id), []);
  const v = { slug: "x", name: "X", query: "kind:ticket", group: "", sections: [{ name: "Questions", query: "is:question", cap: 1 }, { name: "Tickets", query: "is:open", cap: 0 }] };
  const r = evaluateItems(v, items, { today: TODAY });
  assert.deepEqual(r.sections.map((s) => [s.name, s.rows.map((x) => x.id), s.shown.length]), [["Questions", ["w:3", "mtd:1"], 1], ["Tickets", ["mtd:2"], 1]]);
  const f = evaluateItems(v, items, { today: TODAY, section: "questions" });
  assert.equal(f.focused, "questions");
  assert.equal(f.sections[0].shown.length, 2);
});

test("jobs: kind:job, is:failed, is:open", () => {
  const jobs: Item[] = [
    { kind: "job", id: "price", title: "price", time: "2026-11-18T01:00:00", open: true, failed: true },
    { kind: "job", id: "sweep", title: "sweep", time: "2026-11-18T02:00:00", open: false },
  ];
  assert.deepEqual(selectItems("kind:job is:failed", jobs, [], TODAY).map((x) => x.id), ["price"]);
  assert.deepEqual(selectItems("kind:job -is:open", jobs, [], TODAY).map((x) => x.id), ["sweep"]);
  assert.equal(matchItem(parse("kind:change"), jobs[0], TODAY), false);
  assert.deepEqual(kindsOf("kind:change by:me"), ["change"]);
  assert.deepEqual(kindsOf("who:me"), []);
});

test("files (UI 17b): kind:file, newest first, words read the path and where it is filed, created:", () => {
  const files: Item[] = [
    { kind: "file", id: "1", title: "Violin cases", words: "personal/music/violin-cases.md Research violin cases", time: "2026-11-16T10:00:00" },
    { kind: "file", id: "2", title: "Weekly report", words: "https://x.test/r weekly-review", time: "2026-11-18T07:00:00" },
  ];
  const view = { slug: "files", name: "Files", query: "kind:file", group: "", sections: [] };
  const ids = (q = "") => evaluateItems(view, [...files, ...changes], { today: TODAY, typed: parse(q) }).sections.flatMap((s) => s.rows.map((x) => x.id));
  assert.deepEqual(ids(), ["2", "1"]);
  assert.deepEqual(ids("violin"), ["1"]);
  assert.deepEqual(ids("weekly-review"), ["2"]);
  assert.deepEqual(ids("created:today"), ["2"]);
  assert.deepEqual(ids("by:me"), []);
  assert.deepEqual(kindsOf("kind:file"), ["file"]);
});

// MTD-i3hy0d: projects and chats are items too, so their screens' find lines read the same terms.
test("project and chat terms", () => {
  const its: Item[] = [
    { kind: "project", id: "a", title: "personal/magic-todo", time: "2026-11-19T10:00:00", project: "personal/magic-todo", running: true, open: true },
    { kind: "project", id: "b", title: "health/dense-watch", time: "2026-11-18T10:00:00", project: "health/dense-watch", queued: true, blocked: true, open: false },
    { kind: "chat", id: "c", title: "Lawn plan", time: "2026-11-19T09:00:00", project: "house", open: true },
    { kind: "chat", id: "d", title: "Old trip", time: "2026-11-02T09:00:00", archived: true },
  ];
  const ids = (q: string) => its.filter((it) => matchItem(parse(q), it, TODAY)).map((x) => x.id);
  assert.deepEqual(ids("kind:project is:running"), ["a"]);
  assert.deepEqual(ids("kind:project is:queued"), ["b"]);
  assert.deepEqual(ids("kind:project is:blocked"), ["b"]);
  assert.deepEqual(ids("kind:project -is:open"), ["b"]);
  assert.deepEqual(ids("kind:project dense"), ["b"]);
  assert.deepEqual(ids("kind:chat is:archived"), ["d"]);
  assert.deepEqual(ids("kind:chat is:open"), ["c"]);
  assert.deepEqual(ids("kind:chat project:house"), ["c"]);
  assert.deepEqual(ids("kind:chat created:2026-11-02"), ["d"]);
  assert.deepEqual(ids("kind:chat due:today"), []);
});
