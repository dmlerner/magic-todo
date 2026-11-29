// A job page reads as one conversation (MTD-lutage, MTD-0ei73e): Alex's words and Claude's words in order, each
// stretch of Claude's work between them one "tools" item (the page folds it to one line), the result said once.
// Needs the loader: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/*.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { chatItems, jobItems } from "../src/data/transcript.ts";
import type { Run, Step, Task } from "../src/data/types.ts";

let n = 0;
const step = (kind: Step["kind"], data: Step["data"] = {}, turn = 0): Step =>
  ({ id: ++n, rev: n, task: "j1", run: "j1@1", turn, time: `2026-11-19T10:00:${String(n).padStart(2, "0")}`, kind, summary: data.text ?? data.tool ?? "", data });
const task = (over: Partial<Task> = {}) => ({ id: "j1", title: "Fix the dryer power draw", notes: "Fix the dryer power draw", assignee_result: null, ...over }) as Task;
const run = (status: Run["status"]) => ({ status, question: null, finished: "2026-11-19T10:05:00" }) as unknown as Run;
const kinds = (items: { kind: string }[]) => items.map((i) => i.kind).join(" ");

test("a job's steps between two things said fold into one item; the result is said once", () => {
  n = 0;
  const steps = [
    step("thinking", { text: "look first" }), step("tool", { tool: "Read" }), step("tool", { tool: "Bash" }),
    step("text", { text: "Found it: the plug reports watts." }),
    step("tool", { tool: "Edit" }),
    step("text", { text: "Done. The dryer card shows watts." }),
    step("result", { text: "Done. The dryer card shows watts." }),
  ];
  const items = jobItems(task({ assignee_result: "Done. The dryer card shows watts." }), steps, run("done"));
  assert.equal(kinds(items), "alex tools claude tools claude");
  const folds = items.filter((i) => i.kind === "tools") as { steps: Step[] }[];
  assert.deepEqual(folds.map((f) => f.steps.length), [3, 1]);
  const last = items[items.length - 1] as { role?: string };
  assert.equal(last.role, "result");
});

test("a reply sits between the stretches; a subagent's words stay inside the fold", () => {
  n = 0;
  const steps = [
    step("tool", { tool: "Read" }), step("text", { text: "Which plug?" }),
    step("message", { text: "The garage one" }, 1),
    step("tool", { tool: "Bash" }, 1), step("text", { text: "sub says hi", sub: "a1" }, 1), step("tool", { tool: "Edit" }, 1),
  ];
  const items = jobItems(task(), steps, run("running"));
  assert.equal(kinds(items), "alex tools claude alex tools");
  assert.equal((items[4] as { steps: Step[] }).steps.length, 2);
});

test("a chat opens with its first message, then the same items", () => {
  n = 0;
  const items = chatItems(task({ notes: "what's left on the dryer?" }), [step("tool", { tool: "Read" }), step("text", { text: "Two things." })]);
  assert.equal(kinds(items), "alex tools claude");
  assert.equal((items[0] as { text: string }).text, "what's left on the dryer?");
});

test("a quoted passage rides on Alex's message: the chat's own quote on its first, a reply's on its step (design-panes F10)", () => {
  n = 0;
  const chat = task({ id: "c1", title: "Which blue?", notes: "Which blue?", chat: { about: "t1", quote: "the blue tiles" } });
  const items = chatItems(chat, [step("message", { from: "alex", text: "And the grout?", quote: "Grout is grey" }, 1), step("message", { from: "alex", text: "Thanks" }, 2)]);
  assert.deepEqual(items.map((i) => (i as { quote?: string }).quote), ["the blue tiles", "Grout is grey", undefined]);
});

test("skimRows: Claude's commentary folds with its work; its last words, Alex's and the result stay (todo tr0s)", async () => {
  const { skimRows } = await import("../src/data/transcript.ts");
  n = 0;
  const steps = [
    step("tool", { tool: "Read" }), step("text", { text: "Now TaskPage." }),
    step("tool", { tool: "Edit" }), step("text", { text: "Typechecking." }), step("tool", { tool: "Bash" }),
    step("text", { text: "Done. The side panel folds." }),
    step("message", { text: "also fewer updates" }, 1),
    step("tool", { tool: "Read" }, 1), step("text", { text: "Looking at the thread." }, 1), step("tool", { tool: "Edit" }, 1),
  ];
  const items = jobItems(task(), steps, run("running"));
  assert.equal(kinds(items), "alex tools claude tools claude tools claude alex tools claude tools");
  const shape2 = (its: typeof items, rows: ReturnType<typeof skimRows>) => rows.map((r) => (r.kind === "item" ? its[r.n].kind : `[${r.ns.length}]`)).join(" ");
  const shape = (rows: ReturnType<typeof skimRows>) => rows.map((r) => (r.kind === "item" ? items[r.n].kind : `[${r.ns.length}]`)).join(" ");
  // finished turn: five items fold, its last words stay; the live turn's work (the last item) is kept out
  assert.equal(shape(skimRows(items, items.length - 1)), "alex [5] claude alex [2] tools");
  assert.equal(shape(skimRows(items)), "alex [5] claude alex [3]");
  // Alex's reply lands while the turn still runs: the turn's last words are not commentary for the next turn's work
  n = 0;
  const mid = jobItems(task(), [
    step("tool", { tool: "Read" }), step("text", { text: "Checking." }), step("tool", { tool: "Edit" }),
    step("message", { text: "also this" }, 1),
    step("tool", { tool: "Bash" }), step("text", { text: "Done with the first." }),
    step("tool", { tool: "Read" }, 1), step("text", { text: "Now the second." }, 1), step("tool", { tool: "Edit" }, 1),
  ], run("running"));
  assert.equal(kinds(mid), "alex tools claude tools alex tools claude tools claude tools");
  assert.equal(shape2(mid, skimRows(mid, mid.length - 1)), "alex [3] alex tools claude [2] tools");
  // one stretch of work with nothing said in it stays the plain work fold
  assert.equal(shape(skimRows(jobItems(task(), [step("tool", { tool: "Read" }), step("text", { text: "Done." })], run("done")))), "alex tools claude");
});

test("the final words are said once when the result step drops their STATUS line", () => {
  n = 0;
  const steps = [step("tool", { tool: "Read" }), step("text", { text: "All done.\n\nSTATUS: done" }), step("result", { text: "All done." })];
  assert.equal(kinds(jobItems(task(), steps, run("running"))), "alex tools claude");
  const done = jobItems(task({ assignee_result: "All done." }), steps, run("done"));
  assert.equal(kinds(done), "alex tools claude");
  assert.equal((done[2] as { role?: string }).role, "result");
});
