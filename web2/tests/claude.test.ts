// The Claude view is a record (UI 10): the engine over the shipped `claude` record gives claudeGroups' sets, each in its
// own section (the first section an item matches), and the old `seg=` / `project=` addresses land on a section or a filter.
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/*.test.ts
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { shipped } from "../src/data/builtins.ts";
import { claudeGroups, deriveRuns } from "../src/data/selectors.ts";
import { evaluate } from "../src/lib/engine.ts";
import { Ctx } from "../src/lib/query.ts";
import { claudeRedirect } from "../src/lib/claudeaddress.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/query.json", import.meta.url)), "utf8"));
const tasks = cases.tasks.map((t: object, i: number) => ({ ...cases.defaults, order: i, position: null, ...t }));
const NOW = `${cases.today}T09:00:00`;
const apiRuns = cases.runs.map((r: { task: string; status: string; run: { seen: string | null; finished: string | null } }) => ({
  key: `${r.task}@x`, task: r.task, title: "", status: r.status, attempts: 1, started: "2026-11-17T07:00:00",
  starts: [], session_id: null, model: null, cwd: null, steps: 0, last_step: null, result: null, error: null, cost_usd: null,
  seen: r.run.seen, finished: r.run.finished, replying: false, replies: [],
}));
const runs = deriveRuns(tasks, apiRuns, null, NOW);
const ctx = new Ctx(tasks, cases.today, undefined, { runs });
const view = shipped("claude")!;
const r = evaluate(view, ctx);
const ids = (name: string) => (r.sections.find((s) => s.name === name)?.rows ?? []).map((x) => x.task.id).sort();
const sorted = (xs: string[]) => [...xs].sort();

test("the Claude record has claudeGroups' sections, an item in the first it matches", () => {
  const g = claudeGroups(runs);
  assert.deepEqual(ids("Needs you"), sorted(g.waiting.map((x) => x.task)));
  assert.deepEqual(ids("Running"), sorted(g.running.map((x) => x.task)));
  assert.deepEqual(ids("Queued"), sorted([...g.queued, ...g.scheduled].map((x) => x.task)));
  const unread = g.finished.filter((x) => x.run && !x.run.seen).map((x) => x.task);
  assert.deepEqual(ids("Unread"), sorted(unread));
  assert.deepEqual(ids("Finished"), sorted(g.finished.map((x) => x.task).filter((t) => !unread.includes(t))));
  const all = r.sections.flatMap((s) => s.rows.map((x) => x.task.id));
  assert.equal(new Set(all).size, all.length, "nothing is listed twice");
});

test("Needs you shows 7 and Show all opens it uncapped", () => {
  const cap = view.sections.find((s) => s.name === "Needs you")!.cap;
  assert.equal(cap, 7);
  const all = evaluate(view, ctx, { section: "needs-you" });
  assert.equal(all.focused, "needs-you");
  assert.equal(all.sections[0].shown.length, all.sections[0].rows.length);
});

test("old addresses open the right section or filter", () => {
  const p = (s: string) => new URLSearchParams(s);
  assert.deepEqual(claudeRedirect(p("seg=needs")), { screen: "claude", params: { section: "needs-you" } });
  assert.deepEqual(claudeRedirect(p("seg=finished")), { screen: "claude", params: { section: "finished" } });
  assert.deepEqual(claudeRedirect(p("seg=running")), { screen: "claude", params: { section: "running" } });
  assert.deepEqual(claudeRedirect(p("seg=questions")), { screen: "claude", params: { section: "questions" } });
  assert.deepEqual(claudeRedirect(p("seg=chats")), { screen: "chat", params: {} });
  assert.equal(claudeRedirect(p("seg=system")), null);
  assert.equal(claudeRedirect(p("")), null);
  assert.deepEqual(claudeRedirect(p("project=magic-todo")), { screen: "claude", params: { q: "project:magic-todo" } });
});
