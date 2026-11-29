// Unit tests for the chat outbox's queued copies (todo mbag). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { isCreate, nextOp, refusedOps, stalledOps, unarrived, type QueuedOp } from "../src/data/outbox.ts";
import type { Step } from "../src/data/types.ts";

const op = (id: string, text: string): QueuedOp => ({ op: id, seq: 1, kind: "reply", method: "POST", path: "/tasks/h318/reply", body: { text }, task: "h318", label: "x", queued: "2026-11-18T09:42:04" });
const step = (id: number, data: Step["data"]): Step => ({ id, rev: 0, task: "h318", run: "r", turn: 1, time: "2026-11-18T09:42:04", kind: "message", summary: data.text ?? "", data } as Step);

test("a queued message whose step has arrived is not shown again", () => {
  const q = [op("op-a", "test"), op("op-b", "and another")];
  assert.deepEqual(unarrived(q, [step(1, { from: "alex", text: "test", op: "op-a" })]).map((o) => o.op), ["op-b"]);
});

test("the same words sent again are a new message, not the arrived one", () => {
  const q = [op("op-b", "test")];
  assert.deepEqual(unarrived(q, [step(1, { from: "alex", text: "test", op: "op-a" })]).map((o) => o.op), ["op-b"]);
});

test("no activity, or steps from an older server without op ids: everything queued is shown", () => {
  const q = [op("op-a", "test")];
  assert.equal(unarrived(q, undefined), q);
  assert.deepEqual(unarrived(q, [step(1, { from: "alex", text: "test" })]), q);
});

const mk = (id: string, kind: QueuedOp["kind"], task: string, extra: Partial<QueuedOp> = {}): QueuedOp =>
  ({ op: id, seq: 1, kind, method: "POST", path: `/tasks/${task}/${kind}`, body: {}, task, label: id, queued: "2026-11-28T15:24:00", ...extra });

test("a refused create is kept, not sent again, and so are the writes made against it", () => {
  const q = [mk("op-c", "chat", "4e68", { failed: "bad cwd" }), mk("op-r", "reply", "4e68"), mk("op-t", "done", "abcd")];
  assert.equal(isCreate(q[0]), true);
  assert.equal(nextOp(q)?.op, "op-t");
  assert.deepEqual(refusedOps(q).map((o) => o.op), ["op-c"]);
  // Retry clears the mark: the create goes first again
  assert.equal(nextOp(q.map((o) => ({ ...o, failed: undefined })))?.op, "op-c");
});

test("nothing to send when only refused creates are left", () => {
  assert.equal(nextOp([mk("op-c", "add", "4e68", { failed: "x" })]), undefined);
  assert.equal(nextOp([]), undefined);
});

test("a write is stalled once it has waited past the limit, a refused one is not", () => {
  const t0 = Date.parse("2026-11-28T15:24:00");
  const q = [mk("op-a", "add", "4e68"), mk("op-b", "add", "zzzz", { failed: "x" })];
  assert.equal(stalledOps(q, t0 + 5_000, 15_000).length, 0);
  assert.deepEqual(stalledOps(q, t0 + 16_000, 15_000).map((o) => o.op), ["op-a"]);
});
