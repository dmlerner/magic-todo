// The engine's calendar layouts (web2/src/lib/callayout.ts): week and month over the day rule, on the data of tests/cases/agenda.json.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { buildAgenda } from "../src/data/agenda.ts";
import { addMonths, calendarLayout, layoutRange, monthRange, monthStart, weekStart } from "../src/lib/callayout.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/agenda.json", import.meta.url)), "utf8"));
const tasks = cases.tasks.map((t: object) => ({ ...cases.defaults, ...t }));
const today: string = cases.today;

test("a week is seven days from the anchor, plus the weeks asked for and the past shown", () => {
  assert.deepEqual(layoutRange("week", "2026-11-16"), { from: "2026-11-16", to: "2026-11-22" });
  assert.deepEqual(layoutRange("week", "2026-11-16", 1, 7), { from: "2026-11-09", to: "2026-11-29" });
});

test("a month is whole Monday-to-Sunday weeks", () => {
  assert.equal(weekStart("2026-11-18"), "2026-11-16");
  assert.equal(monthStart("2026-11-18"), "2026-11-01");
  assert.equal(addMonths("2026-12-31", 1), "2027-01-01");
  const r = monthRange("2026-11-18");
  assert.deepEqual(r, { from: "2026-10-26", to: "2026-12-06" });
  assert.deepEqual(layoutRange("month", "2026-11-18"), r);
});

test("the layouts are the day rule over their range, projected repeats and the overdue tray included", () => {
  for (const kind of ["week", "month"] as const) {
    const anchor = today;
    const { from, to } = layoutRange(kind, anchor);
    const got = calendarLayout(kind, tasks, today, anchor, { done: cases.done });
    assert.deepEqual(got, buildAgenda(tasks, today, from, to, { projected: true, done: cases.done, fuzzy: true }));
    assert.equal(got.days.length, kind === "week" ? 7 : (Date.parse(to) - Date.parse(from)) / 864e5 + 1);
  }
});
