// The line's Due… pick (UI 14, lib/pickday.ts): a typed phrase read as days. Today is Wed 2026-11-18.
import assert from "node:assert/strict";
import { test } from "node:test";
import { pickDays } from "../src/lib/pickday.ts";

const T = "2026-11-18";

test("weekdays: the next one, then the one after; 'next' swaps them", () => {
  assert.deepEqual(pickDays("fri", T), ["2026-11-20", "2026-11-27"]);
  assert.deepEqual(pickDays("friday", T), ["2026-11-20", "2026-11-27"]);
  assert.deepEqual(pickDays("wed", T), ["2026-11-25", "2026-12-02"]);   // never today
  assert.deepEqual(pickDays("next fri", T), ["2026-11-27", "2026-11-20"]);
  assert.deepEqual(pickDays("th", T), ["2026-11-19", "2026-11-26"]);
  assert.deepEqual(pickDays("f", T), []);
});

test("today, tomorrow, next week, spans", () => {
  assert.deepEqual(pickDays("today", T), [T]);
  assert.deepEqual(pickDays("tom", T), ["2026-11-19"]);
  assert.deepEqual(pickDays("next week", T), ["2026-11-23"]);
  assert.deepEqual(pickDays("3d", T), ["2026-11-21"]);
  assert.deepEqual(pickDays("in 2 weeks", T), ["2026-12-02"]);
  assert.deepEqual(pickDays("1m", "2026-01-31"), ["2026-02-28"]);
});

test("dates: month and day either way, slashes, ISO, a bare day", () => {
  assert.deepEqual(pickDays("nov 20", T), ["2026-11-20"]);
  assert.deepEqual(pickDays("20 nov", T), ["2026-11-20"]);
  assert.deepEqual(pickDays("nov 2", T), ["2027-11-02"]);       // past this year: next year's
  assert.deepEqual(pickDays("12/3", T), ["2026-12-03"]);
  assert.deepEqual(pickDays("2027-01-05", T), ["2027-01-05"]);
  assert.deepEqual(pickDays("20", T), ["2026-11-20"]);
  assert.deepEqual(pickDays("5th", T), ["2026-12-05"]);
  assert.deepEqual(pickDays("feb 30", T), []);
});

test("a time before or after the day", () => {
  assert.deepEqual(pickDays("fri 5pm", T), ["2026-11-20T17:00", "2026-11-27T17:00"]);
  assert.deepEqual(pickDays("tomorrow at 9:30am", T), ["2026-11-19T09:30"]);
  assert.deepEqual(pickDays("17:00 tom", T), ["2026-11-19T17:00"]);
  assert.deepEqual(pickDays("5 pm", T), [`${T}T17:00`]);
});

test("words that are no day give nothing", () => {
  assert.deepEqual(pickDays("", T), []);
  assert.deepEqual(pickDays("walrus", T), []);
  assert.deepEqual(pickDays("repeat", T), []);
});
