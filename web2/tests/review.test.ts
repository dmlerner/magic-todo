// The coordinator's review steps as the app draws them (MTD-hw6kd1, web2/src/lib/review.ts).
import assert from "node:assert/strict";
import { test } from "node:test";
import { isReview, reviewLook, reviewOf } from "../src/lib/review.ts";
import type { Review, Step } from "../src/data/types.ts";

const step = (kind: Step["kind"], data: Step["data"] = {}): Step =>
  ({ id: 1, rev: 1, task: "t", run: "t@1", turn: 0, time: "2026-11-19T10:00:00", kind, summary: "x", data });
const rec = (o: Partial<Review>): Review => ({ verdict: "accept", reason: "", message: "", shadow: false, round: 1, ...o });

test("only a text step with data.review is a review", () => {
  assert.equal(isReview(step("text", { review: rec({}) })), true);
  assert.equal(isReview(step("text", { text: "Review: looks done" })), false);
  assert.equal(reviewOf(step("tool", { review: rec({}) } as Step["data"])), null);
});

test("tone and words by verdict", () => {
  const a = reviewLook(rec({ verdict: "accept", reason: "The report is attached." }));
  assert.deepEqual([a.tone, a.text, a.message, a.applied], ["quiet", "Accepted: The report is attached.", null, true]);
  const s = reviewLook(rec({ verdict: "send_back", reason: "Skipped step 2", message: "Do step 2, then finish." }));
  assert.deepEqual([s.tone, s.text, s.message], ["claude", "Sent back: Skipped step 2", "Do step 2, then finish."]);
  const d = reviewLook(rec({ verdict: "alex", reason: "Needs his login" }));
  assert.deepEqual([d.tone, d.text], ["today", "Needs you: Needs his login"]);
  const f = reviewLook(rec({ verdict: "follow_up", reason: "Mostly done", message: "Add the chart" }));
  assert.deepEqual([f.tone, f.message], ["claude", "Add the chart"]);
});

test("shadow is quiet and says it was not applied", () => {
  const s = reviewLook(rec({ verdict: "send_back", reason: "Skipped step 2", message: "Do step 2", shadow: true }));
  assert.equal(s.tone, "quiet");
  assert.equal(s.applied, false);
  assert.match(s.text, /^Sent back: Skipped step 2 \(not applied\)$/);
});

test("a failed review reads as accepted, quietly; a hand-back's review says so", () => {
  const e = reviewLook(rec({ verdict: "accept", error: "timeout" }));
  assert.equal(e.tone, "quiet");
  assert.match(e.text, /review failed \(timeout\)/);
  assert.equal(reviewLook(rec({ handback: true })).label, "Review of the hand-back");
});
