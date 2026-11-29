// Regex search mode (todo z83k), the same in every search box: a query that starts with "/" is one
// regular expression, not words: `/clean (toilet|sink)s?/`, `/^call /`, `/\bmtd-\w+/`. The closing
// slash is optional, so it matches while you type; case is ignored; there is no fuzzy matching. A
// pattern that doesn't compile matches nothing and the box says why (`regexError`). The filter
// language takes one as a term (lib/query.ts: `/dent(ist|al)/ list:house`), and the server does the
// same in Python (magictodo/textmatch.py: chat search, `todo list --filter`). The ".*" button on the
// Search, chat, filter and palette boxes (components/RegexToggle.tsx, query.ts toggleRegex) adds or
// removes the slashes.
// Pure functions, no imports, so node's test runner loads it as it is.

/** Does the query ask for regex mode? */
export const isRegexQuery = (q: string) => q.trimStart().startsWith("/");

/** The pattern inside the slashes: the query without its leading "/" and one closing "/". */
export function regexSource(q: string): string {
  const s = q.trim().slice(1);
  return s.endsWith("/") && !s.endsWith("\\/") ? s.slice(0, -1) : s;
}

const cache = new Map<string, RegExp | string>();

/** The compiled pattern (case-insensitive), or the error message when it doesn't compile. */
export function compileRegex(src: string): RegExp | string {
  let v = cache.get(src);
  if (v === undefined) {
    try { v = new RegExp(src, "i"); } catch (e) { v = String((e as Error).message ?? e).replace(/^Invalid regular expression: \/.*\/[a-z]*: /s, ""); }
    if (cache.size > 200) cache.clear();
    cache.set(src, v);
  }
  return v;
}

/** Regex mode for `q`: null when `q` is plain words; else the regex (null when the pattern is empty, which
 *  matches everything) and the error (a string when the pattern is bad, which matches nothing). */
export function queryRegex(q: string): { re: RegExp | null; error: string | null } | null {
  if (!isRegexQuery(q)) return null;
  const src = regexSource(q);
  if (!src) return { re: null, error: null };
  const v = compileRegex(src);
  return typeof v === "string" ? { re: null, error: v } : { re: v, error: null };
}

/** The error to show under a box, or null (plain words, or a pattern that compiles). */
export const regexError = (q: string) => queryRegex(q)?.error ?? null;

/** Does the regex-mode query match `text`? (Empty pattern: yes; bad pattern: no.) */
export function regexTest(rx: { re: RegExp | null; error: string | null }, text: string): boolean {
  if (rx.error) return false;
  return !rx.re || rx.re.test(text);
}

/** Where `re` matches in `text`: [start, end) of each match, at most `max`. */
export function regexSpans(re: RegExp, text: string, max = 50): [number, number][] {
  const g = new RegExp(re.source, re.flags.includes("g") ? re.flags : re.flags + "g");
  const out: [number, number][] = [];
  for (let m = g.exec(text); m && out.length < max; m = g.exec(text)) {
    if (m[0].length === 0) { g.lastIndex++; continue; }
    out.push([m.index, m.index + m[0].length]);
  }
  return out;
}

/** The character positions `re` matched in `text` (for marking them). */
export function regexPositions(re: RegExp, text: string): Set<number> {
  const out = new Set<number>();
  for (const [a, b] of regexSpans(re, text)) for (let i = a; i < b; i++) out.add(i);
  return out;
}

/** Does the query hold a /regex/ (a word starting with "/")? What the ".*" button shows as on. */
export const hasRegex = (q: string) => /(^|\s)-?\//.test(q);
