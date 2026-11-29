// The one composer's placeholder and action per item (docs/design-ground-up-ui.md 4.4, item 4). Run with the loader:
// node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { answerComposer, CHAT_STICKY_MS, chatComposer, chatHint, chatModeAtOpen, composerFor } from "../src/lib/composer.ts";

const run = (status: string, o: object = {}) => ({ status, session: "5e55100d-aaaa", chat: false, ...o }) as never;
const on = { online: true, readOnly: false };
const off = { online: false, readOnly: false };

// [name, run, context, placeholder | null, via]
const TABLE: [string, unknown, { online: boolean; readOnly: boolean; canReply?: boolean }, string | null, string?][] = [
  ["a task of Alex's", undefined, on, "Say what Claude should do…", "handBack"],
  ["a task of Alex's, offline", undefined, off, "Say what Claude should do…", "handBack"],
  ["Needs you", run("waiting"), on, "Reply to Claude…", "reply"],
  ["Needs you, offline, with a session: no box", run("waiting"), off, null],
  ["Needs you without a session goes into the notes", run("waiting", { session: "" }), off, "Reply to Claude…", "handBack"],
  ["finished", run("done"), on, "Reply…", "reply"],
  ["finished, session can't be continued", run("done"), { ...on, canReply: false }, null],
  ["running", run("running"), on, "Reply while it works…", "reply"],
  ["a reply waiting its turn", run("queued", { reply: { status: "queued" } }), on, "Add to your reply…", "reply"],
  ["queued, never ran", run("queued", { session: "" }), on, "Add to what you asked…", "handBack"],
  ["stopped", run("stopped"), on, "Reply to Claude…", "reply"],
  ["failed", run("failed"), on, "Reply to Claude…", "reply"],
  ["read-only", undefined, { online: true, readOnly: true }, null],
];
for (const [name, r, ctx, placeholder, via] of TABLE) {
  test(`composer: ${name}`, () => {
    const c = composerFor(r as never, ctx);
    assert.equal(c?.placeholder ?? null, placeholder);
    if (c) assert.equal(c.via, via);
  });
}

test("only Needs you has the Needs you tone", () => {
  assert.equal(composerFor(run("waiting"), on)?.needs, true);
  assert.equal(composerFor(run("done"), on)?.needs, false);
  assert.equal(composerFor(undefined, on)?.needs, false);
});

// A chat's box (4.4, item 4: "Message…"), and when there is none, why.
const chat = (o: object) => ({ online: true, readOnly: false, incognito: false, ...o });
const CHAT: [string, unknown, object, string | null][] = [
  ["a chat with a session", run("done"), {}, "Message…"],
  ["a chat Claude hasn't started (todo szs8)", run("queued", { session: "" }), {}, "Message…"],
  ["a chat not loaded yet", undefined, {}, "Message…"],
  ["a chat whose session can't go on", run("done"), { canReply: false }, null],
  ["offline: waits in the outbox", run("done"), { online: false }, "Message…"],
  ["offline, runs not loaded yet", undefined, { online: false }, "Message…"],
  ["offline, incognito: nothing kept on the device", run("done"), { online: false, incognito: true }, null],
  ["offline, before Claude has started", run("queued", { session: "" }), { online: false }, "Message…"],
  ["read-only", run("done"), { readOnly: true }, null],
];
for (const [name, r, o, placeholder] of CHAT) {
  test(`chat composer: ${name}`, () => {
    const c = chatComposer(r as never, chat(o) as never);
    assert.equal(c?.placeholder ?? null, placeholder);
    if (c) { assert.equal(c.label, "Reply"); assert.equal(c.offlineOk, true); }
  });
}

test("chat hint and the answer box", () => {
  assert.equal(chatHint({ online: true, incognito: false }), "");
  assert.equal(chatHint({ online: false, incognito: true }), "Offline: reconnect to keep chatting.");
  assert.equal(chatComposer(run("queued", { session: "" }), chat({}) as never)?.footer, "Claude answers it after its first reply");
  assert.equal(chatComposer(run("done"), chat({}) as never)?.footer, "Continues the same chat");
  const a = answerComposer("MTD-x1");
  assert.deepEqual([a.mode, a.placeholder, a.label], ["answer", "Reply…", "Reply MTD-x1"]);
});

test("a task's page opens in chat mode when Alex was just chatting there (todo jxsx)", () => {
  const now = Date.parse("2026-11-28T11:29:00-08:00");
  const ago = (ms: number) => new Date(now - ms).toISOString();
  assert.equal(chatModeAtOpen(true, undefined, undefined, now), true, "his choice this session wins");
  assert.equal(chatModeAtOpen(false, ago(60_000), undefined, now), false, "even over a fresh chat");
  assert.equal(chatModeAtOpen(undefined, ago(60_000), undefined, now), true, "spoke in the chat a minute ago");
  assert.equal(chatModeAtOpen(undefined, ago(CHAT_STICKY_MS + 1000), undefined, now), false, "too long ago");
  assert.equal(chatModeAtOpen(undefined, ago(60_000), ago(30_000), now), false, "replied to the job after the chat");
  assert.equal(chatModeAtOpen(undefined, ago(60_000), ago(90_000), now), true, "the job reply was before the chat");
  assert.equal(chatModeAtOpen(undefined, undefined, undefined, now), false, "no chat");
  assert.equal(chatModeAtOpen(undefined, "garbage", undefined, now), false, "a bad time is never");
});
