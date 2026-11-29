// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { isIncognito, withoutIncognito } from "../src/data/incognito.ts";

test("incognito chats and their subtasks stay out of the saved copy", () => {
  const tasks = [
    { id: "a", parent: null },
    { id: "c", parent: null, chat: { about: null, incognito: true } },
    { id: "c1", parent: "c" },
    { id: "c2", parent: "c1" },
    { id: "n", parent: null, chat: { about: null } },
  ];
  assert.deepEqual(withoutIncognito(tasks).map((t) => t.id), ["a", "n"]);
  assert.equal(isIncognito(tasks[1]), true);
  assert.equal(isIncognito(tasks[4]), false);
});

test("no incognito chat: the same array comes back", () => {
  const tasks = [{ id: "a", parent: null }];
  assert.equal(withoutIncognito(tasks), tasks);
});

import { enterChat, erasedText, keepOf, parseKeep } from "../src/data/incognito.ts";

const tick = () => new Promise((r) => setTimeout(r, 5));

test("erase on leave: only a real navigation away from that chat erases it", async () => {
  const gone: string[] = [];
  const erase = (id: string) => gone.push(id);
  // React StrictMode: mount, unmount, mount at once
  const first = enterChat("c1", () => true, erase);
  first();
  const second = enterChat("c1", () => true, erase);
  await tick();
  assert.deepEqual(gone, []);
  second();                       // really leaving
  await tick();
  assert.deepEqual(gone, ["c1"]);
  // going from one chat to another erases only the one left
  const a = enterChat("a", () => true, erase);
  const b = enterChat("b", () => true, erase);
  a();
  await tick();
  assert.deepEqual(gone, ["c1", "a"]);
  b();
  await tick();
  assert.deepEqual(gone, ["c1", "a", "b"]);
});

test("a chat kept for a set time is not erased on leave", async () => {
  const gone: string[] = [];
  enterChat("k", () => false, (id) => gone.push(id))();
  await tick();
  assert.deepEqual(gone, []);
});

test("keep time labels", () => {
  assert.equal(keepOf({ chat: { keep_min: 60 } }), 60);
  assert.equal(keepOf({ chat: { keep_min: null } }), null);
  assert.equal(parseKeep(""), null);
  assert.equal(parseKeep("1440"), 1440);
  assert.equal(erasedText(null), "Erased when you leave");
  assert.equal(erasedText(60), "Erased after 1 h idle");
  assert.equal(erasedText(30), "Erased after 30 min idle");
  assert.equal(erasedText(1440), "Erased after 1 day idle");
});
