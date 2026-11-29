// One word per concept (design-ground-up-ui.md 3.4, ticket UI 18): no retired word in any text a person can read.
// Run: node --experimental-strip-types --test web2/tests/
// It reads every .ts/.tsx under web2/src, blanks the comments, and looks inside quoted strings, template
// strings and JSX text. Identifiers, routes and stored values are not text, so they are not looked at.
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { test } from "node:test";

const RETIRED = [
  "Not today", "Resting", "Back on the list", "Waiting for a date", "Claude needs you", "Assign to Claude",
  "Take back from Claude", "Tell Claude", "Message Claude", "Ask a follow-up", "Not done after all",
  "Search everything", "New task", "Everything", "Attachments", "Arrange",
];

// Genuine exceptions: [file suffix, the retired word, why]. Keep this short.
const ALLOW: [string, string, string][] = [
  // "Waiting for the watch on wireless debugging (adb)" is the server's reason text, matched, not shown as ours;
  // it isn't in RETIRED, so nothing is needed here. Add an entry only when a retired word must stay.
  ["data/pebble.tsx", "Ask Alex", "data: Pebble ticket titles that start 'Ask Alex:' (not in RETIRED; listed for the next reader)"],
  // old hash routes: `#/all`-style links keep working; they carry no retired word today.
];

// Import specifiers and URL paths are code, not text.
const PATHISH = /^[`"']?(\.{0,2}\/|@\/|\/api)/;

const root = new URL("../src/", import.meta.url);
function files(dir: URL): URL[] {
  return readdirSync(dir).flatMap((n) => {
    const u = new URL(n + (statSync(new URL(n, dir)).isDirectory() ? "/" : ""), dir);
    return n.endsWith("/") || statSync(u).isDirectory() ? files(u) : /\.tsx?$/.test(n) ? [u] : [];
  });
}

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

/** Quoted and template strings, plus the text between JSX tags (`>text<`). */
function texts(src: string): string[] {
  const out: string[] = [];
  for (const m of src.matchAll(/"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`/g)) out.push(m[0]);
  for (const m of src.matchAll(/>([^<>{}=;()]*[A-Za-z][^<>{}=;()]*)</g)) out.push(m[1]);
  return out;
}

test("no retired word appears in any visible text", () => {
  const bad: string[] = [];
  for (const u of files(root)) {
    const rel = u.pathname.slice(root.pathname.length);
    const found = texts(stripComments(readFileSync(u, "utf8")));
    for (const w of RETIRED) {
      if (ALLOW.some(([f, word]) => rel.endsWith(f) && word === w)) continue;
      // Case-sensitive: lowercase search keywords (palette `value`s) deliberately keep the old words findable.
      const re = new RegExp(`\\b${w}\\b`);
      for (const t of found) if (!PATHISH.test(t) && re.test(t)) bad.push(`${rel}: "${w}" in ${t.slice(0, 80)}`);
    }
  }
  assert.deepEqual(bad, []);
});
