// The coordinator's review of a finished Claude run, as the app draws it (MTD-hw6kd1). The server writes
// each verdict as a "text" step with data.review (magictodo/dispatch.py Tasks.review, review_step_summary);
// it is the coordinator's decision, not Claude's words, so it never stands for what Claude said or is doing.
// Pure: node tests run it (web2/tests/review.test.ts).
import type { Review, Step } from "@/data/types";

export type ReviewTone = "quiet" | "claude" | "today";
export type ReviewLook = {
  label: string;      // "Review", "Review of the hand-back"
  said: string;       // the verdict in words
  tone: ReviewTone;   // accept/shadow/a failed review: quiet; send_back/follow_up: claude; alex: today
  text: string;       // the line: the verdict and the reviewer's reason
  message: string | null; // what the reviewer told the worker (send_back) or still wants (follow_up)
  applied: boolean;   // false in shadow mode: recorded, not acted on
};

const SAID: Record<Review["verdict"], string> = {
  accept: "Accepted", send_back: "Sent back", follow_up: "Accepted with a follow-up", alex: "Needs you",
};

/** A step's review record, or null when it is not a review step. */
export const reviewOf = (s: Step): Review | null => (s.kind === "text" && s.data.review ? s.data.review : null);

export const isReview = (s: Step) => reviewOf(s) !== null;

/** Long messages fold: past this many characters the row opens to show the rest. */
export const REVIEW_FOLD = 140;

export function reviewLook(r: Review): ReviewLook {
  const said = SAID[r.verdict] ?? r.verdict;
  const applied = !r.shadow;
  const failed = !!r.error;
  const tone: ReviewTone = !applied || failed || r.verdict === "accept" ? "quiet" : r.verdict === "alex" ? "today" : "claude";
  const why = failed ? `the review failed (${r.error}), so it was accepted` : (r.reason ?? "").trim();
  const message = !failed && (r.verdict === "send_back" || r.verdict === "follow_up") && r.message?.trim() ? r.message.trim() : null;
  return {
    label: r.handback ? "Review of the hand-back" : "Review",
    said, tone, applied, message,
    text: `${said}${why ? `: ${why}` : ""}${applied ? "" : " (not applied)"}`,
  };
}
