// Unit tests for the chat's thinking line (todo ergx). Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { commandCore, doing, gerund, pickThought, THOUGHT_MIN_MS, turnChain } from "../src/data/thoughts.ts";
import type { Step } from "../src/data/types.ts";

const step = (id: number, kind: Step["kind"], turn = 0, run = "c1@new"): Step => ({
  id, rev: 0, task: "c1", run, turn, time: "2026-11-15T12:00:00", kind, summary: `s${id}`, data: {},
});

test("the chain is the newest turn's thoughts and tool calls, oldest first", () => {
  const steps = [step(1, "start"), step(2, "thinking"), step(3, "text"), step(4, "tool"),
    step(6, "message", 1), step(7, "start", 1), step(9, "tool", 1), step(8, "thinking", 1)];
  assert.deepEqual(turnChain(steps).map((s) => s.id), [8, 9]);
  assert.deepEqual(turnChain(steps.slice(0, 4)).map((s) => s.id), [2, 4]);
  assert.deepEqual(turnChain([]), []);
});

test("the first thought shows at once", () => {
  assert.deepEqual(pickThought(null, 5, 1000), { shown: { id: 5, at: 1000 }, recheckIn: null });
  assert.deepEqual(pickThought(null, null, 1000), { shown: null, recheckIn: null });
});

test("a newer thought waits until the line has stood for the minimum", () => {
  const shown = { id: 5, at: 1000 };
  assert.deepEqual(pickThought(shown, 5, 99_000), { shown, recheckIn: null });      // nothing new: no timer
  assert.deepEqual(pickThought(shown, 6, 4000), { shown, recheckIn: THOUGHT_MIN_MS - 3000 });
  assert.deepEqual(pickThought(shown, 7, 1000 + THOUGHT_MIN_MS), { shown: { id: 7, at: 1000 + THOUGHT_MIN_MS }, recheckIn: null });
});

const call = (tool: string, input: Record<string, unknown> | string, summary = ""): Step => ({
  ...step(1, "tool"), summary, data: { tool, input: typeof input === "string" ? input : JSON.stringify(input) },
});
const CD = 'cd "/home/you/Drive/life/personal/magic-todo"';

test("a Bash call says its description, not `cd /home/you/...` (todo j37p)", () => {
  assert.equal(doing(call("Bash", { command: `${CD} && ls`, description: "List project folder" })), "Listing project folder");
  assert.equal(doing(call("Bash", { command: "python sim.py", description: "Simulate the stopping distance" })), "Simulating the stopping distance");
  assert.equal(doing(call("Bash", { command: "x", description: "Run the sweep" })), "Running the sweep");
  assert.equal(doing(call("Bash", { command: "x", description: "Python env check" })), "Python env check");   // not a verb: as is
  // input cut off at 400 chars: the description is fished out of the text, or out of the summary
  const long = JSON.stringify({ command: "y".repeat(500), description: "Fetch the price" }).slice(0, 400);
  assert.equal(doing(call("Bash", long + ' "description": "Fetch the price"')), "Fetching the price");
  assert.equal(doing(call("Bash", long, '$ cd x ...  (Make the PDF)')), "Making the PDF");
  assert.equal(doing(call("Bash", long, '$ cd x ...  (Use doing() in the chat)')), "Using doing() in the chat");
  // no description: the command, without its cd hop
  assert.equal(doing(call("Bash", { command: `${CD} && source venv/bin/activate && pytest -q` })), "Running pytest -q");
});

test("commandCore drops cd / source hops", () => {
  assert.equal(commandCore(`${CD} && sl status`), "sl status");
  assert.equal(commandCore("cd /tmp; ls -la"), "ls -la");
  assert.equal(commandCore("ls"), "ls");
  assert.equal(commandCore(`S=/tmp/x && P=$(python -c "import a; a.b('t')") && ls`), `P=$(python -c "import a; a.b('t')") && ls`);
  assert.equal(commandCore('T="/a b/todo"; S=$(mktemp -d) && export X=1 && "$T" add x'), '"$T" add x');
});

test("other tools say what they are for", () => {
  assert.equal(doing(call("WebSearch", { query: "pixel 8 battery" })), "Searching the web for “pixel 8 battery”");
  assert.equal(doing(call("WebFetch", { url: "https://www.rei.com/product/1", prompt: "Find the price" })), "Reading rei.com: Find the price");
  assert.equal(doing(call("Read", { file_path: "/home/you/x/Chat.tsx" })), "Reading Chat.tsx");
  assert.equal(doing(call("Edit", { file_path: "/a/b/thoughts.ts" })), "Editing thoughts.ts");
  assert.equal(doing(call("Grep", { pattern: "tool_summary", path: "/a/magictodo" })), "Searching magictodo for “tool_summary”");
  assert.equal(doing(call("Agent", { description: "Find the vet's fax" })), "Handing to a helper: Find the vet's fax");
  assert.equal(doing(call("Skill", { skill: "fax" })), "Using the fax skill");
  assert.equal(doing({ ...step(2, "thinking"), summary: "Weighing the two routes" }), "Weighing the two routes");
});

test("gerund", () => {
  assert.equal(gerund("Use the cache"), "Using the cache");
  assert.equal(gerund("Check status"), "Checking status");
  assert.equal(gerund("Stop the server"), "Stopping the server");
  assert.equal(gerund("Git status"), "Git status");
  assert.equal(gerund("Add tests and run them"), "Adding tests and running them");
  assert.equal(gerund("List files, check status, then commit"), "Listing files, checking status, then committing");
});
