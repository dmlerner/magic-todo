// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Artifact } from "../src/data/types.ts";
import { downloadUrl, isMobile, openKind, viewAs } from "../src/lib/artifacts.ts";

const art = (o: Partial<Artifact>): Artifact => ({
  id: 7, run: "r", kind: "file", label: "x", time: "2026-11-15T10:00:00", url: "/api/artifacts/7/file",
  mime: null, size: 10, task: "t", drive: "https://drive.google.com/file/d/F/view", ...o,
});

test("text and pictures open in the app's viewer", () => {
  assert.equal(viewAs(art({ path: "p/plan.md" })), "text");
  assert.equal(viewAs(art({ path: "p/a.jpg", mime: "image/jpeg", size: 9_000_000 })), "image");
  assert.equal(viewAs(art({ path: "p/a.mp4", mime: "video/mp4" })), "video");
  assert.equal(viewAs(art({ path: "p/big.log", size: 5_000_000, mime: "text/plain" })), null);
  assert.equal(openKind(art({ path: "p/a.png", mime: "image/png" })), "read");
  assert.equal(viewAs(art({ path: "p/a.png", mime: "image/png", missing: true })), null);
});

test("a PDF opens on Drive on the phone, in a tab on a computer", () => {
  const pdf = art({ path: "p/r.pdf", mime: "application/pdf" });
  assert.equal(openKind(pdf, true), "drive");
  assert.equal(openKind(pdf, false), "tab");
  assert.equal(openKind({ ...pdf, drive: null }, true), "tab");
  assert.equal(openKind(art({ path: "p/r.docx", mime: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" })), "drive");
  assert.equal(openKind(art({ kind: "url", url: "https://x.com" })), "tab");
});

test("every file has a download link; links and gone files don't", () => {
  assert.equal(downloadUrl(art({ path: "p/r.pdf" })), "/api/artifacts/7/file?download=1");
  assert.equal(downloadUrl(art({ kind: "url", url: "https://x.com" })), null);
  assert.equal(downloadUrl(art({ missing: true })), null);
});

test("phones are told apart from computers", () => {
  assert.ok(isMobile("Mozilla/5.0 (Linux; Android 15; Pixel 8; wv) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36"));
  assert.ok(!isMobile("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36"));
});
