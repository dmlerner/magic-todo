// Today, the record (docs/design-ground-up-ui.md 4.1, ticket UI 7), against todayGroups, the hand-written rules it
// replaced (still in selectors.ts: the navigation's counts read it until the pins read the records, UI 8).
// On the shared cases (tests/cases/query.json) always; on a copy of the real data when MTD_TODAY_DATA names a
// tasks.json (read only): `MTD_TODAY_DATA=data/tasks.json node --import ./web2/tests/register.mjs ...`.
//
// What is the same: the Important set, the No date set (less what Just added took), and every due section's set
// (less what Important or Just added took). What is deliberately not: Just added comes first, so a fresh capture is
// listed there and not again in its due section (todayGroups listed it in both and the screen hid one); a dated subtask
// whose parent is in the same section is drawn under it (todayGroups dropped it when any ancestor was dated).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { shipped } from "../src/data/builtins.ts";
import { isClaudes, todayGroups, indexById } from "../src/data/selectors.ts";
import type { Task } from "../src/data/types.ts";
import { evaluate } from "../src/lib/engine.ts";
import { Ctx } from "../src/lib/query.ts";

function load(): { tasks: Task[]; today: string; label: string }[] {
  const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/query.json", import.meta.url)), "utf8"));
  const out = [{ label: "cases", today: cases.today as string,
    tasks: cases.tasks.map((t: object, i: number) => ({ ...cases.defaults, capture: null, order: i, position: null, ...t })) as Task[] }];
  const real = process.env.MTD_TODAY_DATA;
  if (real) {
    const d = JSON.parse(readFileSync(real, "utf8"));
    const today = new Date().toLocaleDateString("sv");
    out.push({ label: "real data", today, tasks: d.tasks.map((t: Task, i: number) => ({ chat: null, ...t, order: i })) });
  }
  return out;
}

for (const { tasks, today, label } of load()) {
  const now = `${today}T09:00:00`;
  const ctx = new Ctx(tasks, today);
  const byId = indexById(tasks);
  const r = evaluate(shipped("today")!, ctx);
  const sec = (name: string) => r.sections.find((s) => s.name === name)?.rows.map((x) => x.task.id) ?? [];
  const old = todayGroups(tasks, now);
  const ids = (rows: { task: Task }[]) => rows.map((x) => x.task.id);
  const taken = new Set([...sec("Just added"), ...sec("Important")]);

  test(`Today, the record, is todayGroups (${label}): the same sets in each section`, () => {
    assert.deepEqual(new Set(sec("Important")), new Set(ids(old.important)), "Important");
    const justAdded = new Set(sec("Just added"));
    assert.deepEqual(new Set(sec("No date")), new Set(ids(old.undated).filter((id) => !justAdded.has(id))), "No date");
    for (const [name, rows] of [["Overdue", old.overdue], ["Due today", old.today], ["Next up", old.next], ["Upkeep", old.upkeep], ["Housekeeper", old.housekeeper]] as const) {
      // todayGroups dropped a dated subtask under a dated ancestor; the record lists it (drawn under its parent when both are here)
      const covered = (id: string) => ctx.chain(byId.get(id)!).slice(1).some((a) => !!a.due);
      const want = new Set(ids(rows).filter((id) => !taken.has(id)));
      const got = new Set(sec(name).filter((id) => !(covered(id) && !want.has(id))));
      assert.deepEqual([...want].filter((id) => !got.has(id)), [], `${name}: nothing missing`);
      assert.deepEqual([...got].filter((id) => !want.has(id)), [], `${name}: nothing extra`);
    }
  });

  test(`Today (${label}): every task once, none of Claude's, no chat, nothing snoozed in a day section`, () => {
    const all = r.sections.flatMap((s) => s.rows.map((x) => x.task.id));
    assert.equal(new Set(all).size, all.length);
    for (const id of all) assert.ok(!isClaudes(byId.get(id)!, byId), id);
    for (const s of r.sections.filter((x) => x.name !== "Next up")) for (const row of s.rows) assert.ok(ctx.active(row.task), `${s.name}: ${row.task.id}`);
  });

  test(`Today (${label}): the caps are 5 and a section's order is its own`, () => {
    for (const n of ["Just added", "Important", "No date"]) assert.equal(r.sections.find((s) => s.name === n)?.cap, 5);
    const due = (name: string) => r.sections.find((s) => s.name === name)?.rows.filter((x) => x.depth === 0).map((x) => x.task.due ?? "") ?? [];
    for (const n of ["Overdue", "Due today", "Next up"]) assert.deepEqual(due(n), [...due(n)].sort(), `${n} by due date`);
    const created = (name: string) => r.sections.find((s) => s.name === name)?.rows.filter((x) => x.depth === 0).map((x) => x.task.created) ?? [];
    for (const n of ["Just added", "No date"]) assert.deepEqual(created(n), [...created(n)].sort().reverse(), `${n} newest first`);
  });
}
