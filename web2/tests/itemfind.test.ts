// Find inside an item (lib/itemfind.ts, UI 13b): the words, the part: / from: / has:file terms, narrowing.
import assert from "node:assert/strict";
import { test } from "node:test";
import { holds, keeps, narrows, parseItemFind, partsOf } from "../src/lib/itemfind.ts";

test("words become one highlight pattern; terms are read out", () => {
  const f = parseItemFind("hood speed part:you,next from:claude has:file");
  assert.deepEqual(f.parts, ["you", "next"]);
  assert.equal(f.from, "claude");
  assert.equal(f.hasFile, true);
  assert.equal(f.words, "hood speed");
  assert.ok(holds("The Hood is on", f) && holds("speed 2", f) && !holds("nothing here", f));
});

test("a typo in a term stays a word, so it finds nothing instead of being ignored", () => {
  const f = parseItemFind("part:yuo from:bob");
  assert.deepEqual(f.parts, []);
  assert.equal(f.from, null);
  assert.equal(f.words, "part:yuo from:bob");
});

test("quotes, regex and special characters", () => {
  assert.ok(holds("a b.c", parseItemFind('"b.c"')) && !holds("a bxc", parseItemFind('"b.c"')));
  assert.ok(holds("clean sinks", parseItemFind("/clean (toilet|sink)s?/")));
  assert.ok(parseItemFind("/(/").error);
  assert.equal(parseItemFind("part:you").re, null);
});

const TEXT = "Done.\n\n**For you:** pick a colour.\n\n**Changed:**\n- one\n\n**How:** by looking.";

test("narrowing: from:, part: and has:file", () => {
  assert.equal(narrows(parseItemFind("hood")), false);
  const you = parseItemFind("part:you");
  assert.ok(narrows(you));
  assert.ok(keeps(you, "claude", TEXT) && !keeps(you, "alex", "hi") && !keeps(you, "claude", "just a line"));
  assert.deepEqual(partsOf(TEXT, you).map((p) => p.kind), ["you"]);
  assert.deepEqual(partsOf(TEXT, parseItemFind("part:more,changed")).map((p) => p.kind), ["changed", "more"]);
  const me = parseItemFind("from:me");
  assert.ok(keeps(me, "alex", "x") && !keeps(me, "claude", "x") && !keeps(me, "other", "x"));
  const file = parseItemFind("has:file");
  assert.ok(keeps(file, "alex", "x", 1) && !keeps(file, "alex", "x", 0) && keeps(file, "claude", "ARTIFACT: /tmp/a.pdf"));
});
