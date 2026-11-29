// Summary first (web2/src/lib/summary.ts, MTD-cymbmm): what leads a finished result, what waits under Details.
import assert from "node:assert/strict";
import { test } from "node:test";
import { artifactLines, askedLine, splitArtifact, summary } from "../src/lib/summary.ts";

const RESULT = `The commit hook now checks every new commit. It runs the tests first.

**For you:** use scripts/land.sh to bring work in.

**Next:** nothing queued.

**Changed:**
- scripts/pre-commit.sh: tests the commit

**Real run**
Ran it on three commits.

ARTIFACT: docs/hook.md — how the hook works
ARTIFACT: \`life/some dir/report.pdf\` the report
STATUS: done`;

test("the gist, For you and Next lead; changed and the rest wait; ARTIFACT lines become links", () => {
  const s = summary(RESULT);
  assert.equal(s.gist, "The commit hook now checks every new commit. It runs the tests first.");
  assert.deepEqual(s.top.map((p) => p.kind), ["you", "next"]);
  assert.deepEqual(s.rest.map((p) => [p.kind, p.title]), [["changed", "Changed"], ["more", "Real run"]]);
  assert.deepEqual(s.links, [
    { target: "docs/hook.md", label: "how the hook works" },
    { target: "life/some dir/report.pdf", label: "the report" },
  ]);
});

test("a result with no parts is all gist; nothing waits", () => {
  const s = summary("Done: the dryer starts at 6.");
  assert.equal(s.gist, "Done: the dryer starts at 6.");
  assert.deepEqual([s.top, s.rest, s.links], [[], [], []]);
});

test("a result that opens with a table leads with the table, not a made-up gist", () => {
  const s = summary("| Case | Price |\n|---|---|\n| Bobelock | $189 |\n\n**Next:** order it.");
  assert.equal(s.gist, "");
  assert.match(s.lead, /Bobelock/);
  assert.deepEqual([s.top.map((p) => p.kind), s.rest], [["next"], []]);
});

test("splitArtifact matches the server's forms", () => {
  assert.deepEqual(splitArtifact("https://x.org/a — A page"), ["https://x.org/a", "A page"]);
  assert.deepEqual(splitArtifact("docs/a.md"), ["docs/a.md", ""]);
  assert.deepEqual(splitArtifact("**docs/a.md** the doc"), ["docs/a.md", "the doc"]);
  assert.deepEqual(artifactLines("no lines here"), []);
});

test("askedLine: his first line, plain and short", () => {
  assert.equal(askedLine("\n**Make** the hook check `amends` too.\nMore detail"), "Make the hook check amends too.");
  assert.equal(askedLine("- [the doc](docs/x.md) please"), "the doc please");
  assert.equal(askedLine("x".repeat(200), 10), `${"x".repeat(9)}…`);
  assert.equal(askedLine(""), "");
});
