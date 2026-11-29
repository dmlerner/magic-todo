// Look (design-ground-up-ui.md 4.11, ticket UI 19): sentence-case headers, no strings joined with dots, rows as
// lines not cards, mono only for ids, keys and code. Colour placement is checked in the browser
// (tests/test_web.py::test_look_colour_only_in_glyph_when_and_primary); this file checks the sources.
// Run: node --import ./web2/tests/register.mjs --experimental-strip-types --test web2/tests/look.test.ts
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { test } from "node:test";

const root = new URL("../src/", import.meta.url);
function files(dir: URL): URL[] {
  return readdirSync(dir).flatMap((n) => {
    const u = new URL(n, dir);
    return statSync(u).isDirectory() ? files(new URL(n + "/", dir)) : /\.tsx?$/.test(n) ? [u] : [];
  });
}
const rel = (u: URL) => u.pathname.slice(root.pathname.length);

/** Source with comments blanked (strings are respected, so a "//" in a URL string stays). */
function stripComments(s: string): string {
  let out = "";
  for (let i = 0; i < s.length;) {
    const c = s[i], d = s[i + 1];
    if (c === "/" && d === "/") { while (i < s.length && s[i] !== "\n") i++; continue; }
    if (c === "/" && d === "*") { const e = s.indexOf("*/", i + 2); i = e < 0 ? s.length : e + 2; continue; }
    if (c === '"' || c === "'" || c === "`") {
      let j = i + 1;
      while (j < s.length && s[j] !== c) j += s[j] === "\\" ? 2 : 1;
      out += s.slice(i, j + 1); i = j + 1; continue;
    }
    out += c; i++;
  }
  return out;
}

const sources = files(root).map((u) => ({ rel: rel(u), src: stripComments(readFileSync(u, "utf8")) }));

test("headers are sentence case: no uppercase or letter-spaced labels", () => {
  const bad: string[] = [];
  for (const { rel, src } of sources) {
    for (const [i, line] of src.split("\n").entries()) {
      // first-letter:uppercase capitalises a sentence (a repeat label), which is sentence case.
      if (/(?<![\w-]:?first-letter:)\buppercase\b/.test(line.replace(/first-letter:uppercase/g, ""))) bad.push(`${rel}:${i + 1} uppercase`);
      if (/tracking-(wide|wider|widest|\[0\.\d+em\])/.test(line)) bad.push(`${rel}:${i + 1} letter-spacing`);
      // Upper-casing a computed label in code (a day name) is caps too; a key letter or a first letter is fine.
      if (/\)\.toUpperCase\(\)/.test(line.replace(/charAt\(0\)\.toUpperCase\(\)/g, ""))) bad.push(`${rel}:${i + 1} toUpperCase`);
    }
  }
  assert.deepEqual(bad, []);
});

test("no text is joined with dots: count lines use commas, rows use slots", () => {
  // Parsing server text that still carries " · " (a History line, a waiting reason) is allowed; showing a dot is not.
  const PARSE = /\.split\(" · "\)|\.replace\(\/[^/]*·[^/]*\/[gimsuy]*, ""\)/g;
  const bad: string[] = [];
  for (const { rel, src } of sources) {
    for (const [i, line] of src.split("\n").entries()) {
      if (/[·•]/.test(line.replace(PARSE, ""))) bad.push(`${rel}:${i + 1}: ${line.trim().slice(0, 90)}`);
    }
  }
  assert.deepEqual(bad, []);
});

// Mono is for ids, keys and code. A file that sets font-mono is listed here with what it shows in mono.
const MONO: Record<string, string> = {
  "components/ui/kbd.tsx": "keys",
  "components/ProjectFront.tsx": "ticket ids and error output",
  "components/HelpSheet.tsx": "keys",
  "components/LinePicks.tsx": "filter terms and keys",
  "components/Browse.tsx": "keys",
  "components/CaptureBar.tsx": "typed filter terms",
  "components/RegexToggle.tsx": "the regex flag",
  "components/FilterBar.tsx": "the filter as text",
  "components/Pebble.tsx": "ticket ids",
  "components/Activity.tsx": "tool commands, paths and output",
  "components/TodayHeader.tsx": "the latest tool command",
  "components/MarkdownViewer.tsx": "raw file contents and paths (ArtifactViewer uses it)",
  "components/Thread.tsx": "session ids and paths",
  "components/Everywhere.tsx": "ids",
  "components/Nav.tsx": "keys",
  "screens/ScreenHeader.tsx": "the / key hint",
  "components/UsageReport.tsx": "session ids",
  "screens/TaskPage.tsx": "task and session ids, folders",
  "screens/Projects.tsx": "ticket ids",
  "screens/Chat.tsx": "session ids and paths",
  "screens/Files.tsx": "paths",
  "screens/Settings.tsx": "ids, hosts and paths",
  "App.tsx": "the server address",
};

test("mono only where ids, keys or code are shown", () => {
  const bad = sources.filter(({ rel, src }) => /\bfont-mono\b/.test(src) && !(rel in MONO)).map(({ rel }) => rel);
  assert.deepEqual(bad, [], "a new font-mono: use it for ids, keys and code only, then list the file in MONO");
});

test("a group of rows is lines, not a card", () => {
  const row = sources.find((s) => s.rel === "components/Row.tsx")!.src;
  const group = row.slice(row.indexOf("export function RowGroup"), row.indexOf("export function SectionHeader"));
  assert.doesNotMatch(group, /rounded|bg-raised/);
  const header = row.slice(row.indexOf("export function SectionHeader"), row.indexOf("export function ItemRow"));
  assert.doesNotMatch(header, /text-(late|today|claude|accent)\b/, "section headers carry no colour");
});
