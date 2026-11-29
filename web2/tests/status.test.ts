// The Row's status function and its "when" (docs/design-ground-up-ui.md 3.3, 4.3). Run with the loader:
// node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { STATUS, statusOf, whenOf, type Status } from "../src/lib/status.ts";

const NOW = "2026-11-18T09:00:00";
const t = (o: object = {}) => ({ archived: null, status: "open" as const, due: null, hide_until: null, repeat: null, created: "2026-11-18T08:00:00", completed: null, ...o });
const run = (status: string, o: object = {}) => ({ status, chat: false, started: "2026-11-18T08:30:00", starts: undefined, ...o }) as never;

// [task, run, flags, status]: first matching rule wins.
const TABLE: [string, object, object | null, { blocked?: boolean; snoozed?: boolean }, Status][] = [
  ["archived beats everything", { archived: "x", status: "done" }, run("waiting"), { blocked: true }, "archived"],
  ["waiting is needs", {}, run("waiting"), {}, "needs"],
  ["needs beats blocked and snoozed", {}, run("waiting"), { blocked: true, snoozed: true }, "needs"],
  ["running", {}, run("running"), {}, "running"],
  ["queued", {}, run("queued"), { snoozed: true }, "queued"],
  ["failed", {}, run("failed"), {}, "failed"],
  ["stopped", {}, run("stopped"), {}, "stopped"],
  ["a chat stopped between turns is open", {}, run("stopped", { chat: true }), {}, "open"],
  ["done", { status: "done" }, null, { blocked: true }, "done"],
  ["done by Claude", { status: "done" }, run("done"), {}, "done"],
  ["blocked", {}, null, { blocked: true, snoozed: true }, "blocked"],
  ["snoozed", {}, null, { snoozed: true }, "snoozed"],
  ["open", {}, null, {}, "open"],
  ["open with a finished run record (a chat)", {}, run("done"), {}, "open"],
];
for (const [name, task, r, flags, want] of TABLE) test(`status: ${name}`, () => assert.equal(statusOf(t(task), r as never, flags), want));

test("every status has a glyph, a tone and a filter word", () => {
  for (const s of Object.keys(STATUS) as Status[]) assert.ok(STATUS[s].glyph && STATUS[s].tone && STATUS[s].filter.includes(":"));
});

test("when: due day, late, today, nothing", () => {
  assert.deepEqual(whenOf(t({ due: "2026-11-15" }), null, "open", { now: NOW }), { text: "3d late", tone: "late" });
  assert.deepEqual(whenOf(t({ due: "2026-11-18" }), null, "open", { now: NOW }), { text: "Today", tone: "today" });
  assert.equal(whenOf(t({ due: "2026-11-20" }), null, "open", { now: NOW })?.text, "Fri");
  assert.equal(whenOf(t(), null, "open", { now: NOW }), null);
  assert.equal(whenOf(t({ due: "2026-11-15" }), null, "open", { now: NOW, showDue: false }), null);
});
test("when: back and starts", () => {
  assert.equal(whenOf(t({ hide_until: "2026-11-23" }), null, "snoozed", { now: NOW })?.text, "back Mon");
  assert.equal(whenOf(t({ due: "2026-12-09", hide_until: "2026-12-09", repeat: { every: "3w" } }), null, "snoozed", { now: NOW })?.text, "back Dec 9");
  assert.equal(whenOf(t({ hide_until: "2026-11-23" }), run("queued", { starts: "2026-11-23" }), "queued", { now: NOW })?.text, "starts Mon");
  assert.equal(whenOf(t(), run("queued"), "queued", { now: NOW }), null);
});
test("when: running time, needs-you age, added, done", () => {
  assert.deepEqual(whenOf(t(), run("running"), "running", { now: NOW }), { text: "30m", tone: "claude" });
  assert.equal(whenOf(t(), run("waiting"), "needs", { now: NOW, since: "2026-11-18T08:20:00" })?.text, "40 min ago");
  assert.equal(whenOf(t({ due: "2026-11-15" }), null, "open", { now: NOW, added: true })?.text, "1 h ago");
  assert.equal(whenOf(t({ status: "done", completed: "2026-11-18T08:50:00" }), null, "done", { now: NOW })?.text, "10 min ago");
});
// Sorted by date modified, a row says when it last changed, so an old task that a Claude note just touched
// explains why it is on top (todo 6rd5).
test("when: edited, for the date-modified sort", () => {
  const old = t({ created: "2026-11-10T08:00:00", modified: "2026-11-18T08:35:00", due: "2026-11-15" });
  assert.deepEqual(whenOf(old, null, "open", { now: NOW, edited: true }), { text: "edited 25 min ago", tone: "plain" });
  assert.equal(whenOf(t({ status: "done", completed: "2026-11-17T08:00:00", modified: "2026-11-18T08:00:00" }), null, "done", { now: NOW, edited: true })?.text, "edited 1 h ago");
  assert.equal(whenOf(t({ due: "2026-11-15" }), null, "open", { now: NOW, edited: true })?.text, "edited 1 h ago", "no modified: its created");
  assert.equal(whenOf(old, null, "open", { now: NOW })?.text, "3d late", "off without the flag");
});
