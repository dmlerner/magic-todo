// Fuzzy matching for every search box in the app (todo p87y), in the spirit of fzf: each word of
// the query must appear in the text, either as a plain substring or as its letters in order with
// gaps ("cln tlts" finds "Clean toilets", "mtd" finds "magic-todo"). Plain substrings always rank
// above scattered letters; among those, matches at the start of a word rank higher and tight
// ones beat spread-out ones. Pure functions, no React, cheap enough to run over every task on
// each keystroke (tests/fuzzy.test.ts times it on 20,000 tasks). A query starting with "/" is a
// regular expression instead (lib/regex.ts, todo z83k): fuzzyScore, fuzzyPositions and rank take it.
import { queryRegex, regexPositions, regexTest } from "./regex.ts";

/** Words shorter than this only match as substrings: two scattered letters match nearly anything. */
export const FUZZY_MIN = 3;
/** Texts longer than this only take substrings (notes, Claude's results): letters scattered over a
 *  page match everything. Titles and names are well under it. */
export const FUZZY_MAX_TEXT = 300;
/** How many places the first letter may start from when looking for the best scattered match. */
const MAX_STARTS = 12;

const isWordChar = (c: string) => /[\p{L}\p{N}]/u.test(c);

/** Is position `i` of `orig` the start of a word (after a space, -, _, /, a lower-to-upper change)? */
function boundary(orig: string, i: number): boolean {
  if (i === 0) return true;
  const p = orig[i - 1], c = orig[i];
  if (!isWordChar(p)) return true;
  return p === p.toLowerCase() && c !== c.toLowerCase(); // camelCase
}

export type WordMatch = { score: number; positions: number[]; exact: boolean };

/** One word (already lowercased) against `orig` (its lowercase is `low`). Scores: a substring is
 *  0.75 to 1 (1 at the very start, 0.9 at a word start); scattered letters are 0.1 to 0.6. */
export function matchWord(w: string, orig: string, low = orig.toLowerCase(), fuzzy = true): WordMatch | null {
  if (!w) return { score: 1, positions: [], exact: true };
  // Best substring: one at a word start beats the first one found.
  let at = low.indexOf(w), best = -1;
  for (let i = at; i >= 0; i = low.indexOf(w, i + 1)) {
    if (boundary(orig, i)) { best = i; break; }
  }
  if (at >= 0) {
    const i = best >= 0 ? best : at;
    const score = i === 0 ? 1 : best >= 0 ? 0.9 : 0.75;
    return { score, positions: Array.from({ length: w.length }, (_, k) => i + k), exact: true };
  }
  if (!fuzzy || w.length < FUZZY_MIN || low.length > FUZZY_MAX_TEXT) return null;
  // Scattered: try each start of the first letter (up to MAX_STARTS), match the rest greedily,
  // then pull the start forward (fzf's backward pass) so the span is as tight as it can be.
  let top: WordMatch | null = null;
  let starts = 0;
  for (let s = low.indexOf(w[0]); s >= 0 && starts < MAX_STARTS; s = low.indexOf(w[0], s + 1), starts++) {
    let j = s, k = 1;
    for (j = s + 1; j < low.length && k < w.length; j++) if (low[j] === w[k]) k++;
    if (k < w.length) break; // no later start can finish either
    const end = j - 1;
    // Backward from the end: the latest start that still holds every letter.
    const pos: number[] = new Array(w.length);
    let b = end;
    for (let q = w.length - 1; q >= 0; q--) { while (low[b] !== w[q]) b--; pos[q] = b; b--; }
    const span = pos[w.length - 1] - pos[0] + 1;
    if (span > w.length * 4 + 4) continue; // too spread out to be what was meant
    let bonus = 0;
    for (let q = 0; q < pos.length; q++) {
      if (boundary(orig, pos[q])) bonus += 1;
      else if (q > 0 && pos[q] === pos[q - 1] + 1) bonus += 0.6;
    }
    const quality = bonus / w.length;                   // 0..1
    const tight = w.length / span;                      // 0..1
    const score = 0.1 + 0.3 * quality + 0.2 * tight - (pos[0] === 0 ? 0 : 0.02);
    if (!top || score > top.score) top = { score, positions: pos, exact: false };
  }
  return top;
}

/** The query as lowercase words. */
export const queryWords = (q: string) => q.toLowerCase().split(/\s+/).filter(Boolean);

/** The whole query against one text: 0 when some word is missing, else the words' mean score,
 *  plus 0.2 when the whole phrase is in the text as typed. */
export function fuzzyScore(query: string | string[], text: string): number {
  const rx = typeof query === "string" ? queryRegex(query) : null;
  if (rx) return regexTest(rx, text) ? 1 : 0;
  const ws = typeof query === "string" ? queryWords(query) : query;
  if (!ws.length) return 1;
  const low = text.toLowerCase();
  let sum = 0;
  for (const w of ws) {
    const m = matchWord(w, text, low);
    if (!m) return 0;
    sum += m.score;
  }
  const phrase = ws.length > 1 && low.includes(ws.join(" ")) ? 0.2 : 0;
  return sum / ws.length + phrase;
}

/** Character positions in `text` that the query's words matched (for marking them). */
export function fuzzyPositions(query: string | string[], text: string): Set<number> {
  const rx = typeof query === "string" ? queryRegex(query) : null;
  if (rx) return rx.re ? regexPositions(rx.re, text) : new Set();
  const ws = typeof query === "string" ? queryWords(query) : query;
  const low = text.toLowerCase();
  const out = new Set<number>();
  for (const w of ws) matchWord(w, text, low)?.positions.forEach((p) => out.add(p));
  return out;
}

/** Split `text` into marked and plain runs by `positions`. */
export function markRuns(text: string, positions: Set<number>): { text: string; hit: boolean }[] {
  const out: { text: string; hit: boolean }[] = [];
  for (let i = 0; i < text.length; i++) {
    const hit = positions.has(i);
    const last = out[out.length - 1];
    if (last && last.hit === hit) last.text += text[i];
    else out.push({ text: text[i], hit });
  }
  return out.length ? out : [{ text, hit: false }];
}

/** Rank `items` by the query against `text(item)`, boosted by `boost(item)` (frecency, 0 = none),
 *  best first, at most `limit`. An empty query keeps the order, most-boosted first. */
export function rank<T>(items: readonly T[], query: string, text: (x: T) => string, boost: (x: T) => number = () => 0, limit = Infinity): T[] {
  const rx = queryRegex(query);
  const ws = rx ? (rx.re || rx.error ? [query] : []) : queryWords(query);
  const scored: { x: T; s: number; i: number }[] = [];
  items.forEach((x, i) => {
    const f = rx ? fuzzyScore(query, text(x)) : fuzzyScore(ws, text(x));
    if (f > 0) scored.push({ x, s: ws.length ? withBoost(f, boost(x)) : boost(x), i });
  });
  scored.sort((a, b) => b.s - a.s || a.i - b.i);
  return (limit < scored.length ? scored.slice(0, limit) : scored).map((r) => r.x);
}

/** A match score lifted by frecency: up to 1.75x for something used a lot lately. */
export const withBoost = (score: number, frecency: number) => score * (1 + 0.25 * Math.min(3, Math.log2(1 + Math.max(0, frecency))));
