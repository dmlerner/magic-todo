import assert from "node:assert/strict";
import { test } from "node:test";
import { deviceWait } from "../src/lib/devices.ts";

test("device waits name the device; other reasons are not device waits", () => {
  assert.equal(deviceWait("Waiting for the watch on wireless debugging (adb)"), "Needs watch");
  assert.equal(deviceWait("Waiting for the phone on wireless debugging (adb)"), "Needs phone");
  assert.equal(deviceWait("Waiting for the phone and watch on wireless debugging (adb)"), "Needs phone + watch");
  assert.equal(deviceWait("Waiting for quota pace"), null);
  assert.equal(deviceWait(undefined), null);
});
