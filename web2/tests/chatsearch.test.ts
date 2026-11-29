// The chat search box's local half (web2/src/data/chatsearch.ts, todo 3g78).
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { aiHits, allChats, around, firstMessage, localMatches, mergeServer } from "../src/data/chatsearch.ts";

const chat = (id: string, title: string, notes = "", created = "2026-11-10T09:00:00", archived: string | null = null) =>
  ({ id, title, notes, created, archived, chat: { about: null } });

const tasks = [
  chat("a", "Dryer power draw", "Dryer power draw\nhow many kW?", "2026-11-12T09:00:00"),
  chat("b", "Toilet schedule", "Toilet schedule\nevery three weeks please\n\n[2026-11-12 Claude] Runs in scratch", "2026-11-11T09:00:00", "2026-11-13T00:00:00"),
  chat("c", "Plan the trip", "Plan the trip\nto the dentist and the dryer shop", "2026-11-13T09:00:00"),
  { id: "t", title: "Not a chat", notes: "dryer", created: "2026-11-14T00:00:00", archived: null },
];

test("every chat, open ones first, newest first", () => {
  assert.deepEqual(allChats(tasks).map((t) => t.id), ["c", "a", "b"]);
});

test("the chat Alex last spoke in comes first (todo sb03)", () => {
  const said = (t: (typeof tasks)[number], at: string) => ({ ...t, chat: { about: null, said: at } });
  const [a, b, c, t] = tasks;
  // a was made before c, but Alex wrote in it after c was made
  assert.deepEqual(allChats([said(a, "2026-11-13T10:00:00"), b, c, t]).map((x) => x.id), ["a", "c", "b"]);
  assert.deepEqual(allChats([said(a, "2026-11-12T10:00:00"), b, c, t]).map((x) => x.id), ["c", "a", "b"]);
});

test("titles match fuzzily, first messages as typed", () => {
  const all = allChats(tasks);
  assert.deepEqual(localMatches(all, "dryr pwr").map((h) => h.task.id), ["a"]);          // scattered letters in a title
  const hits = localMatches(all, "dryer");
  assert.deepEqual(hits.map((h) => h.task.id), ["a", "c"]);                             // title match above message-only
  assert.equal(hits[1].who, "alex");
  assert.ok(hits[1].line!.includes("dryer shop"));
  assert.deepEqual(localMatches(all, "three weeks").map((h) => h.task.id), ["b"]);      // archived too
  assert.deepEqual(localMatches(all, "scratch").map((h) => h.task.id), []);            // routing's note is not his message
  assert.equal(localMatches(all, "").length, 3);
});

test("server hits add conversation-only matches; Claude's picks keep its order", () => {
  const all = allChats(tasks);
  const byId = (id: string) => all.find((t) => t.id === id);
  const merged = mergeServer(localMatches(all, "dryer"), [
    { id: "a", title: "", created: "", archived: null },
    { id: "b", title: "", created: "", archived: null, snippet: "…the dryer vent…", who: "claude" },
    { id: "gone", title: "", created: "", archived: null },
  ], byId);
  assert.deepEqual(merged.map((h) => [h.task.id, h.line ?? null]), [["a", null], ["c", merged[1].line!], ["b", "…the dryer vent…"]]);
  assert.deepEqual(aiHits([{ id: "b", title: "", created: "", archived: null, why: "chores" }, { id: "x", title: "", created: "", archived: null }], byId)
    .map((h) => [h.task.id, h.line]), [["b", "chores"]]);
});

test("helpers", () => {
  assert.equal(firstMessage({ title: "T", notes: "" }), "T");
  assert.equal(around("a ".repeat(100) + "needle " + "b ".repeat(100), "needle").includes("needle"), true);
});
