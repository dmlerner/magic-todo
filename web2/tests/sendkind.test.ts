// d/todo/<text> goes to Claude as Enter in the Add box would (web2/src/lib/sendkind.ts, todo fe5d).
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { LAST_KEY, pathKind, readLast, writeLast } from "../src/lib/sendkind.ts";

const box = new Map<string, string>();
(globalThis as { localStorage?: unknown }).localStorage = {
  getItem: (k: string) => box.get(k) ?? null, setItem: (k: string, v: string) => void box.set(k, v), removeItem: (k: string) => void box.delete(k),
};

test("a fresh device: Enter adds plain, d/todo/<text> goes to Claude", () => {
  box.clear();
  assert.equal(readLast(), "add");
  assert.equal(pathKind(), "claude");
});

test("after a button was used, d/todo/<text> does what Enter does", () => {
  writeLast("claude");
  assert.equal(readLast(), "claude");
  assert.equal(pathKind(), "claude");
  writeLast("add");
  assert.equal(box.get(LAST_KEY), "add");
  assert.equal(readLast(), "add");
  assert.equal(pathKind(), "add");
});
