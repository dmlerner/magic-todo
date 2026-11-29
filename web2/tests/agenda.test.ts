// The calendar's day rule (web2/src/data/agenda.ts) against tests/cases/agenda.json, the case file tests/test_agenda.py runs too.
// Run: node --experimental-strip-types --test web2/tests/  (tests/test_web.py runs it too)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { buildAgenda } from "../src/data/agenda.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/agenda.json", import.meta.url)), "utf8"));
const tasks = cases.tasks.map((t: object) => ({ ...cases.defaults, ...t }));

for (const c of cases.cases) {
  test(c.name, () => {
    const a = c.args;
    const got = buildAgenda(tasks, cases.today, a.from, a.to, { q: a.q, projected: a.projected, done: cases.done, showDone: a.done });
    assert.deepEqual(got, c.expect);
  });
}

const proj = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/agenda_projected.json", import.meta.url)), "utf8"));
const ptasks = proj.tasks.map((t: object) => ({ ...proj.defaults, ...t }));
for (const c of proj.cases) {
  test(`projected: ${c.name}`, () => {
    const a = c.args;
    const got = buildAgenda(ptasks, proj.today, a.from, a.to, { q: a.q, projected: a.projected, done: proj.done, showDone: a.done });
    assert.deepEqual(got, c.expect);
  });
}

test("range limits", () => {
  assert.throws(() => buildAgenda(tasks, cases.today, "2026-11-17", "2026-11-16"));
  assert.throws(() => buildAgenda(tasks, cases.today, "2026-11-17", "2028-01-01"));
});
