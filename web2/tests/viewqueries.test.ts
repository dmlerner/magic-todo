// The list rules the screens code by hand (selectors.ts: readyRows, blockedGroups, claudeGroups, openChats) written as
// filter queries (web2/src/lib/query.ts), over the data of tests/cases/query.json: both give the same items.
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { claudeGroups, deriveRuns, openChats } from "../src/data/selectors.ts";
import { blockedGroups, readyRows } from "./legacy-views.ts";
import { Ctx, select } from "../src/lib/query.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/query.json", import.meta.url)), "utf8"));
const tasks = cases.tasks.map((t: object, i: number) => ({ ...cases.defaults, order: i, position: null, ...t }));
const NOW = `${cases.today}T09:00:00`;

// Run records for the tasks the cases give one (their status as the runs API says it).
const apiRuns = cases.runs.map((r: { task: string; status: string; run: { seen: string | null; finished: string | null } }) => ({
  key: `${r.task}@x`, task: r.task, title: "", status: r.status === "running" ? "running" : r.status, attempts: 1, started: "2026-11-17T07:00:00",
  starts: [], session_id: null, model: null, cwd: null, steps: 0, last_step: null, result: null, error: null, cost_usd: null,
  seen: r.run.seen, finished: r.run.finished, replying: false, replies: [],
}));
const runs = deriveRuns(tasks, apiRuns, null, NOW);
const ctx = new Ctx(tasks, cases.today, undefined, { runs });
const q = (query: string) => [...select(query, ctx)].sort();
const ids = (xs: string[]) => [...xs].sort();

test("readyRows is is:ready", () => {
  const rows = ids(readyRows(tasks, NOW).map((r) => r.task.id));
  assert.ok(rows.length > 3);
  assert.deepEqual(q("is:ready"), rows);
});

test("blockedGroups is is:blocked and is:snoozed", () => {
  const g = blockedGroups(tasks, NOW);
  assert.ok(g.onTask.length && g.onDate.length);
  assert.deepEqual(q("is:blocked"), ids(g.onTask.map((r) => r.task.id)));
  assert.deepEqual(q("is:snoozed"), ids(g.onDate.map((r) => r.task.id)));
});

test("claudeGroups is five queries", () => {
  const g = claudeGroups(runs);
  for (const part of [g.running, g.queued, g.scheduled, g.waiting, g.finished]) assert.ok(part.length, "each section has an item in the data");
  assert.deepEqual(q("is:running"), ids(g.running.map((r) => r.task)));
  assert.deepEqual(q("is:queued start:none"), ids(g.queued.map((r) => r.task)));
  assert.deepEqual(q("is:queued start:any"), ids(g.scheduled.map((r) => r.task)));
  assert.deepEqual(q("needs:me"), ids(g.waiting.map((r) => r.task)));
  assert.deepEqual(q("is:finished is:top"), ids(g.finished.map((r) => r.task)));
  assert.equal(q("is:unread -is:chat").length, g.unread); // unread chats are in Catch up, not the Claude tab
});

test("openChats is is:chat", () => {
  assert.deepEqual(q("is:chat"), ids(openChats(tasks).map((t) => t.id)));
});
