// Find inside one item (docs/design-skimmable-output.md 2.3, ticket UI 13b). The same line as a list's, read
// the same way (lib/find.ts splitFind: words and #tags are searched for), plus three terms that only mean
// something on an item and narrow its conversation:
//
//   part:you|next|changed|more   only Claude's messages' parts of that kind (comma = or)
//   from:claude | from:me        only that side's messages ("alex" is "me")
//   has:file                     only messages that carry a file (attachments, or an ARTIFACT line)
//
// Matches are found with one regex: every word alternated (each is highlighted, an "or"; a list's find ANDs
// its words because it picks rows, here you are looking at one text), or the typed /regex/. A term with a
// bad value (`part:yuo`) stays a word, so a typo finds nothing rather than being ignored.
// Pure, so node's test runner loads it as it is.
import { KINDS, brief, type Kind, type Part } from "./brief.ts";
import { splitFind } from "./find.ts";
import { compileRegex, isRegexQuery, regexSource } from "./regex.ts";

export type Who = "alex" | "claude" | "other";
export type ItemFind = {
  /** The highlight pattern (global, case-insensitive), null with no words. */
  re: RegExp | null;
  words: string;
  parts: Kind[];
  from: "claude" | "me" | null;
  hasFile: boolean;
  /** The regex was typed and does not compile: says why. */
  error: string | null;
};

const KEYED = /(^|\s)(part|from|has):(\S*)/gi;
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export function parseItemFind(q: string): ItemFind {
  const parts: Kind[] = [];
  let from: ItemFind["from"] = null;
  let hasFile = false;
  const rest = q.replace(KEYED, (whole, pre: string, key: string, val: string) => {
    const v = val.toLowerCase();
    if (key.toLowerCase() === "part") {
      const ks = v.split(",").filter(Boolean);
      if (!ks.length || !ks.every((k) => (KINDS as string[]).includes(k))) return whole;
      parts.push(...(ks as Kind[]));
    } else if (key.toLowerCase() === "from") {
      if (v === "claude") from = "claude";
      else if (v === "me" || v === "alex") from = "me";
      else return whole;
    } else if (v === "file" || v === "files") hasFile = true;
    else return whole;
    return pre;
  });
  const words = splitFind(rest.trim()).words.trim();
  let re: RegExp | null = null;
  let error: string | null = null;
  if (isRegexQuery(words)) {
    const src = regexSource(words);
    const c = src ? compileRegex(src) : null;
    if (typeof c === "string") error = c;
    else if (c) re = new RegExp(c.source, "gi");
  } else if (words) {
    const ws = (words.match(/"[^"]*"|\S+/g) ?? []).map((w) => w.replace(/^"|"$/g, "")).filter(Boolean);
    if (ws.length) re = new RegExp(ws.map(esc).join("|"), "gi");
  }
  return { re, words, parts: [...new Set(parts)], from, hasFile, error };
}

/** Does the line narrow the conversation (as opposed to only finding in it)? */
export const narrows = (f: ItemFind | null): boolean => !!f && (f.from !== null || f.parts.length > 0 || f.hasFile);

/** Does `text` hold a match? (What opens a fold.) */
export function holds(text: string, f: ItemFind | null): boolean {
  if (!f?.re || !text) return false;
  f.re.lastIndex = 0;
  const hit = f.re.test(text);
  f.re.lastIndex = 0;
  return hit;
}

const FILE_TEXT = /^\W{0,4}ARTIFACT:|attachment:\d+|\/api\/artifacts\/\d+/im;

/** Does a message stay in the narrowed conversation? `files`: how many attachments it carries. */
export function keeps(f: ItemFind | null, who: Who, text: string, files = 0): boolean {
  if (!f) return true;
  if (f.from && (who === "other" || (f.from === "me") !== (who === "alex"))) return false;
  if (f.parts.length && (who !== "claude" || !partsOf(text, f).length)) return false;
  if (f.hasFile && !(files > 0 || FILE_TEXT.test(text))) return false;
  return true;
}

/** The parts of a message's brief the `part:` terms ask for (all of them with no `part:`). */
export function partsOf(text: string, f: ItemFind | null): Part[] {
  const ps = brief(text).parts;
  return f?.parts.length ? ps.filter((p) => f.parts.includes(p.kind)) : ps;
}
