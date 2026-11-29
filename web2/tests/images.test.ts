// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { attachmentUrl, isOwnImage } from "../src/lib/images.ts";

test("attachment:ID becomes the served file URL, nothing else does", () => {
  assert.equal(attachmentUrl("attachment:12"), "/api/artifacts/12/file");
  for (const bad of ["attachment:1/../../x", "attachment:abc", "attachment:", "https://x.test/a.png", "/api/artifacts/1/file"])
    assert.equal(attachmentUrl(bad), null);
});

test("only the server's own artifact files load as images", () => {
  assert.equal(isOwnImage("/api/artifacts/12/file"), true);
  for (const bad of ["https://evil.test/p.png", "//evil.test/api/artifacts/1/file", "/api/artifacts/1/file?x=1",
    "/api/artifacts/1/drive", "/api/artifacts/../x/file", "data:image/png;base64,AA", undefined, ""])
    assert.equal(isOwnImage(bad), false);
});
