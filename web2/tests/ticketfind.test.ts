// Find on the Pebble project list (MTD-9w4hc1). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { findTickets, ticketScore } from "../src/lib/ticketfind.ts";

const t = (id: string, title: string, description = "") => ({ id, title, description });
const rows = [
  { p: { name: "magic-todo", rel: "personal/magic-todo" }, tickets: [t("MTD-1", "Find on the Pebble screen"), t("MTD-2", "Wear app tile", "Quick settings tile for capture")] },
  { p: { name: "dense-watch", rel: "health/dense-watch" }, tickets: [t("DW-9", "Bottom right arc"), t("DW-10", "Complication limit")] },
];
const ids = (rs: typeof rows) => rs.flatMap((r) => r.tickets.map((x) => x.id));

test("empty query keeps every row", () => {
  assert.equal(findTickets(rows, "  "), rows);
});

test("title words narrow tickets and drop projects with none", () => {
  const r = findTickets(rows, "pebble");
  assert.deepEqual(ids(r), ["MTD-1"]);
  assert.equal(r.length, 1);
});

test("fuzzy letters in a title, as every box does", () => {
  assert.deepEqual(ids(findTickets(rows, "cmpl lmt")), ["DW-10"]);
});

test("the project's name keeps all its tickets; with a title word it narrows", () => {
  assert.deepEqual(ids(findTickets(rows, "dense")), ["DW-9", "DW-10"]);
  assert.deepEqual(ids(findTickets(rows, "dense arc")), ["DW-9"]);
});

test("ids match", () => {
  assert.deepEqual(ids(findTickets(rows, "dw-10")), ["DW-10"]);
});

test("descriptions match as substrings, below a title match", () => {
  assert.deepEqual(ids(findTickets(rows, "capture")), ["MTD-2"]);
  const p = rows[0].p;
  assert.ok(ticketScore("tile", p, rows[0].tickets[1]) > ticketScore("capture", p, rows[0].tickets[1]));
});

test("a short description takes no scattered letters", () => {
  const p = { name: "magic-todo", rel: "personal/magic-todo" };
  assert.equal(ticketScore("stop", p, t("MAGI-nclhbk", "Keep mirror: a housekeeper list", "Mirror list 'housekeeper' into the Housekeeper note.")), 0);
});

test("words may split between title and description; regex reads both", () => {
  assert.deepEqual(ids(findTickets(rows, "tile capture")), ["MTD-2"]);
  assert.deepEqual(ids(findTickets(rows, "/quick\\s+settings/")), ["MTD-2"]);
});

test("nothing matches: no rows", () => {
  assert.deepEqual(findTickets(rows, "zzqx"), []);
});

// MTD-i3hy0d: the shared find line's terms and the header's sort.
import { filterTickets, sortTickets, splitTicketQuery } from "../src/lib/ticketfind.ts";
import { parse } from "../src/lib/query.ts";

const tt = (id: string, title: string, status: string, priority: number | null, created: string) =>
  ({ id, title, description: "", status, priority, created, status_changed: created });
const trows = [
  { p: { name: "magic-todo", rel: "personal/magic-todo" }, tickets: [tt("MTD-1", "Same list header", "in_progress", 2, "2026-11-19"), tt("MTD-2", "Wear tile", "open", 1, "2026-11-10"), tt("MTD-3", "Watch: a date", "blocked", 3, "2026-11-15")] },
  { p: { name: "dense-watch", rel: "health/dense-watch" }, tickets: [tt("DW-9", "Bottom right arc", "open", 0, "2026-11-01")] },
];
const tids = (q: string) => filterTickets(trows, parse(q), "2026-11-19").flatMap((r) => r.tickets.map((x) => x.id));

test("ticket terms: words go to the fuzzy find, the rest are item terms", () => {
  assert.deepEqual(splitTicketQuery(parse("header is:running -wear")).words, "header");
  assert.deepEqual(tids("is:running"), ["MTD-1"]);
  assert.deepEqual(tids("is:blocked"), ["MTD-3"]);
  assert.deepEqual(tids("p:high"), ["MTD-2", "DW-9"]);
  assert.deepEqual(tids("project:dense-watch"), ["DW-9"]);
  assert.deepEqual(tids("-is:running project:magic-todo"), ["MTD-2", "MTD-3"]);
  assert.deepEqual(tids("-tile project:magic-todo"), ["MTD-1", "MTD-3"]);
  assert.deepEqual(tids("arc"), ["DW-9"]);
  assert.deepEqual(tids("due:today"), []);   // a task-only term finds no ticket
});

test("ticket sort: priority, newest, title; default keeps the order", () => {
  const ts = trows[0].tickets;
  assert.deepEqual(sortTickets(ts, { key: "default", desc: false }).map((x) => x.id), ["MTD-1", "MTD-2", "MTD-3"]);
  assert.deepEqual(sortTickets(ts, { key: "priority", desc: false }).map((x) => x.id), ["MTD-2", "MTD-1", "MTD-3"]);
  assert.deepEqual(sortTickets(ts, { key: "created", desc: true }).map((x) => x.id), ["MTD-1", "MTD-3", "MTD-2"]);
  assert.deepEqual(sortTickets(ts, { key: "title", desc: false }).map((x) => x.id), ["MTD-1", "MTD-3", "MTD-2"]);
});
