import test from "node:test";
import assert from "node:assert/strict";
import { spreadOverdue } from "../src/lib/spread.ts";

const today = "2026-11-17";
const ids = (n: number) => Array.from({ length: n }, (_, i) => `t${i}`);

test("8 overdue on an empty week: no day more than one above another, oldest first on the earliest days", () => {
  const moves = spreadOverdue(ids(8), {}, today);
  const per = new Map<string, number>();
  for (const m of moves) per.set(m.day, (per.get(m.day) ?? 0) + 1);
  const counts = Array.from({ length: 7 }, (_, i) => per.get(`2026-11-${17 + i}`) ?? 0);
  assert.ok(Math.max(...counts) - Math.min(...counts) <= 1);
  assert.deepEqual(moves[0], { id: "t0", day: "2026-11-17" });
  assert.deepEqual(moves[7], { id: "t7", day: "2026-11-17" });
});

test("fills the lightest day first and breaks ties toward the earlier day", () => {
  const load = { "2026-11-17": 3, "2026-11-18": 0, "2026-11-19": 1, "2026-11-20": 1 };
  const moves = spreadOverdue(ids(3), { ...load, "2026-11-21": 5, "2026-11-22": 5, "2026-11-23": 5 }, today);
  assert.deepEqual(moves.map((m) => m.day), ["2026-11-18", "2026-11-18", "2026-11-19"]);
});

test("nothing overdue, nothing moves", () => assert.deepEqual(spreadOverdue([], {}, today), []));
