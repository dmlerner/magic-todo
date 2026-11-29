// The brief parser (web2/src/lib/brief.ts) against tests/cases/brief.json, the case file tests/test_brief.py runs too.
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { brief } from "../src/lib/brief.ts";

const cases = JSON.parse(readFileSync(fileURLToPath(new URL("../../tests/cases/brief.json", import.meta.url)), "utf8"));

test("brief cases", () => {
  for (const c of cases) assert.deepEqual(brief(c.text), { gist: c.gist, parts: c.parts }, c.name);
});
