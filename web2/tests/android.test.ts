// The Android shell's bridge helpers (src/lib/android.ts; docs/design-panes.md F7).
import { test } from "node:test";
import assert from "node:assert/strict";
import { androidShell, pinIcon, pinLabel } from "../src/lib/android.ts";

test("no shell in a browser or node", () => {
  assert.equal(androidShell(), null);
});

test("a shortcut's icon follows what it opens", () => {
  assert.equal(pinIcon({ kind: "task", id: "ab12" }), "task");
  assert.equal(pinIcon({ kind: "task", id: "ab12" }, true), "claude");
  assert.equal(pinIcon({ kind: "ticket", id: "mtd:MTD-1" }), "claude");
  assert.equal(pinIcon({ kind: "view", id: "today" }), "today");
  assert.equal(pinIcon({ kind: "view", id: "This week" }), "view");
  assert.equal(pinIcon({ kind: "doc", id: "mtd:docs/chat.md" }), "view");
});

test("a shortcut's name: the title, else something readable from the id", () => {
  assert.equal(pinLabel({ kind: "task", id: "ab12" }, "  Clean toilets "), "Clean toilets");
  assert.equal(pinLabel({ kind: "task", id: "ab12" }), "ab12");
  assert.equal(pinLabel({ kind: "doc", id: "mtd:docs/chat.md" }), "chat.md");
  assert.equal(pinLabel({ kind: "ticket", id: "mtd:MTD-7ln4cv" }), "MTD-7ln4cv");
  assert.equal(pinLabel({ kind: "screen", id: "today" }), "Today");
});
