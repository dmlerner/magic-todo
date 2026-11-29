// When Claude said something (todo v62d): the stamp under each message. Run with the loader:
// node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { said, saidFull } from "../src/lib/dates.ts";

const NOW = "2026-11-18T15:45:00"; // a Wednesday

test("said: fresh, today, this week, older, a day alone", () => {
  assert.equal(said("2026-11-18T15:44:40", NOW), "just now");
  assert.equal(said("2026-11-18T15:39:00-08:00", NOW), "3:39 PM, 6 min ago"); // a step's offset time
  assert.equal(said("2026-11-18T09:00:00", NOW), "9 AM, 6 h ago");
  assert.equal(said("2026-11-17T21:14:00", NOW), "yesterday 9:14 PM");
  assert.equal(said("2026-11-16T21:14:00", NOW), "Mon 9:14 PM");
  assert.equal(said("2026-11-07T21:14:00", NOW), "Nov 7, 9:14 PM");
  assert.equal(said("2025-11-07T21:14:00", NOW), "Nov 7, 2025, 9:14 PM");
  assert.equal(said("2026-11-18", NOW), "today");
  assert.equal(said("2026-11-17", NOW), "yesterday");
  assert.equal(said("2026-11-14", NOW), "Sat");
  assert.equal(said("2026-11-01", NOW), "Nov 1");
});

test("saidFull: the whole date and time", () => {
  assert.equal(saidFull("2026-11-18T15:40:31-08:00"), "Wednesday, Nov 18, 2026, 3:40:31 PM");
  assert.equal(saidFull("2026-11-18"), "Wednesday, Nov 18, 2026");
});
