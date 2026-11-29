// d/todo/<text> adds <text> (web2/src/lib/pathadd.ts, todo ntes).
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { isLaunchQuery, pathText } from "../src/lib/pathadd.ts";

test("the path is the text, decoded", () => {
  assert.equal(pathText("/foo"), "foo");
  assert.equal(pathText("/buy%20milk"), "buy milk");
  assert.equal(pathText("/fix%20the%20a/b%20switch/"), "fix the a/b switch");
  assert.equal(pathText("/caf%C3%A9"), "café");
  assert.equal(pathText("/100%"), "100%");   // not valid percent-encoding: kept as typed
});

test("the app's own addresses add nothing", () => {
  for (const p of ["/", "", "//", "/index.html", "/login", "/api/tasks", "/assets/app.js", "/icons/x.png", "/sw.js", "/manifest.json", "/favicon.ico", "/%20"]) {
    assert.equal(pathText(p), null, p);
  }
});

test("a ? or # typed in the text comes back; the app's routes and launch queries don't", () => {
  assert.equal(pathText("/clean%20toilets%20", "", "#house"), "clean toilets #house");
  assert.equal(pathText("/call%20mom", "?%20maybe", ""), "call mom? maybe");
  assert.equal(pathText("/foo", "", "#/today"), "foo");
  assert.equal(pathText("/foo", "?capture=me", ""), "foo");
  assert.ok(isLaunchQuery("?share=1&text=x") && !isLaunchQuery("?%20maybe"));
});

test("d/chat: /chat opens a new chat, /chat/<text> with the text in the box (todo hjee)", async () => {
  const { chatPath, chatHref } = await import("../src/lib/pathadd.ts");
  assert.equal(chatPath("/chat"), "");
  assert.equal(chatPath("/chat/"), "");
  assert.equal(chatPath("/Chat"), "");
  assert.equal(chatPath("/chat/what%27s%20due%20today"), "what's due today");
  assert.equal(chatPath("/chat/is%20it%20done", "?", ""), "is it done?");
  assert.equal(chatPath("/chat/a/b"), "a/b");
  assert.equal(chatPath("/chat", "", "#/today"), "");
  for (const p of ["/", "/chats", "/chat%20with%20mom", "/buy%20milk", "/api/chats"]) assert.equal(chatPath(p), null, p);
  // a chat path is never a task; a task that only starts with the word still is
  assert.equal(pathText("/chat"), null);
  assert.equal(pathText("/chat/hello"), null);
  assert.equal(pathText("/chat%20with%20mom"), "chat with mom");
  assert.equal(pathText("/chats"), "chats");
  assert.equal(chatHref(""), "/#/chat");
  assert.equal(chatHref("what's due?"), "/#/chat?text=what%27s+due%3F");
});
