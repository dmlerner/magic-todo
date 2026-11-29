// The keyboard's late echo after Send (todo qnrg). Run with the loader:
// node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { ECHO_MS, echoGuard } from "../src/lib/imeEcho.ts";

const MSG = "How about you look at the duration and set a timer but yeah I get it switched to using the real app is certainly better you can even switch during the episode if it gets done";
const clock = () => { let t = 1000; return { now: () => t, tick: (ms: number) => { t += ms; } }; };

test("the last dictated phrase coming back into the emptied box is dropped", () => {
  const c = clock();
  const g = echoGuard(c.now);
  g.sent(MSG);
  c.tick(600);
  assert.equal(g.isEcho("", "is certainly better you can even switch during the episode if it gets done"), true);
});

test("capitals, punctuation and a leading space don't hide the echo", () => {
  const c = clock();
  const g = echoGuard(c.now);
  g.sent("Sure, let's do that. Thanks!");
  assert.equal(g.isEcho("", " thanks"), true);
});

test("the whole message coming back is an echo too", () => {
  const g = echoGuard();
  g.sent("next episode");
  assert.equal(g.isEcho("", "Next episode"), true);
});

test("only once per send", () => {
  const g = echoGuard();
  g.sent("next episode");
  assert.equal(g.isEcho("", "episode"), true);
  assert.equal(g.isEcho("", "episode"), false);
});

test("typing a new message is never taken for an echo", () => {
  const g = echoGuard();
  g.sent("ok yes");
  for (const s of ["y", "ye"]) assert.equal(g.isEcho("", s), false);
  assert.equal(g.isEcho("", "s"), false);
  assert.equal(g.isEcho("", "no"), false);
  assert.equal(g.isEcho("", "something new entirely"), false);
});

test("after the window, or into a box with text, nothing is dropped", () => {
  const c = clock();
  const g = echoGuard(c.now);
  g.sent(MSG);
  assert.equal(g.isEcho("draft", "draft if it gets done"), false);
  c.tick(ECHO_MS + 1);
  assert.equal(g.isEcho("", "if it gets done"), false);
});

test("a send that failed (words given back) is not guarded", () => {
  const g = echoGuard();
  g.sent("next episode");
  g.cancel();
  assert.equal(g.isEcho("", "next episode"), false);
});

test("words that only look like the end don't match", () => {
  const g = echoGuard();
  g.sent("set a timer");
  assert.equal(g.isEcho("", "a"), false);   // one letter
  assert.equal(g.isEcho("", "timer please"), false);
  assert.equal(g.isEcho("", "a timer set"), false);
});
