// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { CODE_DOC, docValue, isLong, outline, parseDocValue, projectOf, remarkHeadingIds, resolveDocLink, slug, wantsOutline } from "../src/lib/docs.ts";

const at = (path: string) => ({ project: "magic-todo", path });

test("relative links between docs resolve from the doc's folder", () => {
  assert.deepEqual(resolveDocLink(at("docs/plan.md"), "design-v2.md"), at("docs/design-v2.md"));
  assert.deepEqual(resolveDocLink(at("docs/plan.md"), "../README.md#rules"), { ...at("README.md"), anchor: "rules" });
  assert.deepEqual(resolveDocLink(at("README.md"), "docs/x.md"), at("docs/x.md"));
  assert.deepEqual(resolveDocLink(at("docs/a/b.md"), "/CLAUDE.md"), at("CLAUDE.md"));
  assert.deepEqual(resolveDocLink(at("web2/"), "README.md"), at("web2/README.md")); // a folder base
  assert.deepEqual(resolveDocLink(at(""), "docs/my%20doc.md"), at("docs/my doc.md"));
});

test("links that are not a project doc stay ordinary links", () => {
  for (const l of ["https://x.org/a.md", "mailto:a@b", "#top", "../../etc.md", "notes.txt", "//host/a.md", ""])
    assert.equal(resolveDocLink(at("docs/plan.md"), l), null, l);
});

test("code that names a doc", () => {
  for (const s of ["docs/design-declutter.md", "README.md", "../x.md", "docs/plan.md#rules"]) assert.ok(CODE_DOC.test(s), s);
  for (const s of ["todo doc x.md y", "a.mdx", "https://a/b.md", "x.md and"]) assert.ok(!CODE_DOC.test(s), s);
});

test("slugs and the outline match GitHub's, repeats numbered, code fences skipped", () => {
  assert.equal(slug("6. Decided, filed: one markdown viewer"), "6-decided-filed-one-markdown-viewer");
  const md = "# Title\n\n## Plan\n\n```\n# not a heading\n```\n\n## Plan\n\n### `code` and [link](x.md)\n\n#### deep\n";
  assert.deepEqual(outline(md).map((o) => [o.depth, o.text, o.id]),
    [[1, "Title", "h-title"], [2, "Plan", "h-plan"], [2, "Plan", "h-plan-1"], [3, "code and link", "h-code-and-link"]]);
});

test("the remark plugin gives headings the outline's ids", () => {
  const h = (depth: number, ...children: { type: string; value?: string; children?: unknown[] }[]) => ({ type: "heading", depth, children });
  const tree = { type: "root", children: [h(1, { type: "text", value: "Title" }), h(2, { type: "text", value: "Plan" }), h(2, { type: "text", value: "Plan" }),
    h(3, { type: "inlineCode", value: "code" }, { type: "text", value: " and " }, { type: "link", children: [{ type: "text", value: "link" }] })] };
  remarkHeadingIds()(tree as never);
  const ids = tree.children.map((c) => (c as { data?: { hProperties?: { id?: string } } }).data?.hProperties?.id);
  assert.deepEqual(ids, ["h-title", "h-plan", "h-plan-1", "h-code-and-link"]);
});

test("long", () => {
  assert.ok(!isLong("short"));
  assert.ok(isLong("x\n".repeat(40)));
  const doc = "# A\n" + "text ".repeat(600) + "\n## B\n## C\n";
  assert.ok(wantsOutline(doc));
  assert.ok(!wantsOutline("# A\n## B\n## C\n"));
});

test("the doc param round-trips; bad ones are null", () => {
  const d = { ...at("docs/plan.md"), anchor: "rules" };
  assert.deepEqual(parseDocValue(docValue(d)), d);
  assert.equal(parseDocValue("magic-todo:../x.md"), null);
  assert.equal(parseDocValue("magic-todo:notes.txt"), null);
  assert.equal(parseDocValue(":x.md"), null);
});

test("the project a file or folder is in: the longest folder", () => {
  const ps = [{ key: "life", path: "/l" }, { key: "magic-todo", path: "/l/personal/magic-todo" }];
  assert.deepEqual(projectOf(ps, "/l/personal/magic-todo/docs/a.md"), at("docs/a.md"));
  assert.deepEqual(projectOf(ps, "/l/personal/magic-todo"), at(""));
  assert.deepEqual(projectOf(ps, "/l/personal/magic-todo/web2", true), at("web2/"));
  assert.deepEqual(projectOf(ps, "/l/personal/x.md"), { project: "life", path: "personal/x.md" });
  assert.equal(projectOf(ps, "/tmp/x.md"), null);
  assert.equal(projectOf(ps, "/l/personal/magic-todo-2/x.md")?.project, "life");
});
