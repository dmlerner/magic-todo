// The filter language (web2/src/lib/query.ts) against tests/cases/query.json, the case file tests/test_query.py runs too.
// Run: node --experimental-strip-types --test web2/tests/  (tests/test_web.py runs it too)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { Ctx, overridesBase, parse, select, termsToString } from "../src/lib/query.ts";

type Case = { query: string; today?: string; ids?: string[]; terms?: { neg: boolean; key: string; values: string[] }[] };
const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/query.json", import.meta.url)), "utf8"));
const tasks = cases.tasks.map((t: object) => ({ ...cases.defaults, ...t }));
const ctx = (today?: string) => new Ctx(tasks, today ?? cases.today, new Set<string>(cases.files), { runs: cases.runs });

test("parse", () => {
  for (const c of cases.parse as Case[]) {
    assert.deepEqual(parse(c.query).map(({ neg, key, values }) => ({ neg, key, values })), c.terms, c.query);
  }
});

test("match", () => {
  for (const c of cases.match as Case[]) {
    assert.deepEqual([...select(c.query, ctx(c.today))].sort(), c.ids, `${c.query} @${c.today ?? "base"}`);
  }
});

test("a hidden task whose run is waiting or failed still shows (F4: it stays in Needs you)", () => {
  const c = cases.hide_needs_you;
  const hs = c.tasks.map((t: object) => ({ ...cases.defaults, ...t }));
  const hctx = new Ctx(hs, cases.today, new Set<string>(), { runs: c.runs });
  for (const m of c.match as Case[]) assert.deepEqual([...select(m.query, hctx)].sort(), m.ids, m.query);
});

test("chats never match, even with a status word", () => {
  assert.ok(!select("is:any", ctx()).has("t15"));
  assert.ok(!select("who:claude is:open", ctx()).has("t15"));
});

test("overridesBase", () => {
  assert.ok(overridesBase("is:done list:house"));
  assert.ok(overridesBase("who:me"));
  assert.ok(!overridesBase("list:house is:ready due:<2w"));
});

test("terms can be reused and printed", () => {
  const terms = parse('list:house "water change" -#fun');
  assert.equal(termsToString(terms), 'list:house "water change" -#fun');
  assert.deepEqual(select(terms, ctx()), select('list:house "water change" -#fun', ctx()));
});

test("files fall back to the artifacts count", () => {
  const withArtifacts = tasks.map((t: { id: string }) => (t.id === "t10" ? { ...t, artifacts: 2 } : t));
  assert.deepEqual([...select("has:files", new Ctx(withArtifacts, cases.today))], ["t10"]);
});
