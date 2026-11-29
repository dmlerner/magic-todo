// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { codeRef, remarkRefs, splitRefs, ticketIndex, type RefIndex } from "../src/lib/refs.ts";

const TASKS = new Set(["d0qv", "k6q2", "fkff", "gm9r", "that"]);
const ix: RefIndex = {
  task: (id) => TASKS.has(id),
  ticket: ticketIndex([{ key: "magic-todo", tickets: [{ id: "MTD-akk44u" }] }, { key: "piano", tickets: [{ id: "PNO-abc123" }] }]),
};
const refs = (text: string) => splitRefs(text, ix).filter((p) => typeof p !== "string");

test("the example from todo qx02: job d0qv is a link", () => {
  const s = "Got it, it's a bug. I've updated job d0qv to say so: keep the colouring.";
  const parts = splitRefs(s, ix);
  assert.deepEqual(parts, ["Got it, it's a bug. I've updated job ", { kind: "task", id: "d0qv", text: "d0qv" }, " to say so: keep the colouring."]);
});

test("ids with a digit link anywhere; unknown ids never do", () => {
  assert.deepEqual(refs("(todo k6q2, 2026-11-15) and zz99").map((r) => r.text), ["k6q2"]);
  assert.deepEqual(refs("see d0qv."), [{ kind: "task", id: "d0qv", text: "d0qv" }]);
  assert.deepEqual(refs("ab12 is not a task"), []);
});

test("letters-only ids need a word that says they are tasks", () => {
  assert.deepEqual(refs("that is fine"), []); // "that" happens to be a task id here
  assert.deepEqual(refs("task fkff is done").map((r) => r.text), ["fkff"]);
  assert.deepEqual(refs("todo task (fkff)").map((r) => r.text), ["fkff"]);
  assert.deepEqual(refs("Jobs fkff, gm9r and that are open").map((r) => r.text), ["fkff", "gm9r", "that"]);
  assert.deepEqual(refs("job fkff said that").map((r) => r.text), ["fkff"]); // the run ends at "said"
});

test("ids inside words, paths or hyphenated tokens stay text", () => {
  assert.deepEqual(refs("work/d0qv/notes and xd0qv and d0qv-old"), []);
  assert.deepEqual(refs("D0QV"), []);
});

test("Pebble tickets link by id, or by a prefix only one project uses", () => {
  assert.deepEqual(refs("closed MTD-akk44u."), [{ kind: "ticket", id: "MTD-akk44u", value: "magic-todo:MTD-akk44u", text: "MTD-akk44u" }]);
  assert.deepEqual(refs("MTD-zzz999").map((r) => r.kind === "ticket" && r.value), ["magic-todo:MTD-zzz999"]);
  assert.deepEqual(refs("ABC-123456 and UTF-8"), []);
});

test("a prefix two projects share links only their listed ids", () => {
  const t = ticketIndex([{ key: "a", tickets: [{ id: "X-aaaaaa" }] }, { key: "b", tickets: [{ id: "X-bbbbbb" }] }]);
  assert.equal(t("X-aaaaaa"), "a:X-aaaaaa");
  assert.equal(t("X-cccccc"), null);
});

test("inline code that is exactly one id links, letters-only included", () => {
  assert.deepEqual(codeRef("fkff", ix), { kind: "task", id: "fkff" });
  assert.equal(codeRef("fkff --done", ix), null);
});

test("the remark plugin turns text into links and leaves links and code blocks alone", () => {
  const tree = {
    type: "root",
    children: [
      { type: "paragraph", children: [{ type: "text", value: "job d0qv" }, { type: "inlineCode", value: "fkff" }] },
      { type: "paragraph", children: [{ type: "link", url: "https://x.test", children: [{ type: "text", value: "d0qv" }] }] },
      { type: "code", value: "d0qv" },
    ],
  };
  remarkRefs(ix)(tree as never);
  const [p1, p2, code] = tree.children as { children?: { type: string; data?: { hProperties: { dataRef: string } }; children?: unknown[] }[]; value?: string }[];
  assert.deepEqual(p1.children!.map((c) => c.type), ["text", "link", "link"]);
  assert.equal(p1.children![1].data!.hProperties.dataRef, "task:d0qv");
  assert.equal(p1.children![2].data!.hProperties.dataRef, "task:fkff");
  assert.equal((p1.children![1] as { url?: string }).url, "#/i/task/d0qv");   // the permalink (F9)
  assert.deepEqual(p2.children!.map((c) => c.type), ["link"]);
  assert.equal(p2.children![0].data, undefined);
  assert.equal(code.value, "d0qv");
});
