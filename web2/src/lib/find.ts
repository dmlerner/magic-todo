// The find line's text (docs/design-ground-up-ui.md 4.6), split the way every find uses it: the words and
// #tags that are searched for, and the key terms (list:house, due:<2w, is:ready ...) that are hard limits.
// Pure, so find inside an item (design-skimmable-output.md 2.3, ticket 13b) reads the same text the same way.
import { parse, termsToString, type Term } from "./query";

export type FindText = { words: string; limits: Term[] };

const isWord = (t: Term) => t.key === "text" || t.key === "regex" || (t.key === "tag" && t.raw.startsWith("#") && !t.neg);

export function splitFind(q: string): FindText {
  const terms = parse(q);
  const limits = terms.filter((t) => !isWord(t));
  if (!limits.length) return { words: q, limits: [] };
  return { words: termsToString(terms.filter(isWord)), limits };
}

// --- Go (4.6): views, lists and tags whose names match are the line's first results -------------------------

export type GoTarget = { kind: "view" | "list" | "tag"; name: string; href: string };

const KIND_ORDER = { view: 0, list: 1, tag: 2 } as const;

/** The places whose name the typed text names: the whole name or one of its words starts with it ("rea" is
 *  Ready, "added" is Recently added, "#fu" the tag fun). Only for plain text of two letters or more, with no
 *  key terms (`list:house` already says where it looks). Best first: the whole name, then its start, then a
 *  word's start; views before lists before tags. */
export function goMatches(q: string, places: GoTarget[], max = 3): GoTarget[] {
  const raw = q.trim().toLowerCase();
  if (raw.length < 2 || splitFind(q).limits.length || raw.startsWith("/")) return [];
  const tagOnly = raw.startsWith("#");
  const text = raw.replace(/^#/, "");
  if (!text) return [];
  const rank = (p: GoTarget): number => {
    if (tagOnly && p.kind !== "tag") return -1;
    const n = p.name.toLowerCase();
    if (n === text) return 3;
    if (n.startsWith(text)) return 2;
    if (n.split(/[\s\-_/]+/).some((w) => w.startsWith(text))) return 1;
    return -1;
  };
  return places.map((p) => ({ p, r: rank(p) })).filter((x) => x.r >= 0)
    .sort((a, b) => b.r - a.r || KIND_ORDER[a.p.kind] - KIND_ORDER[b.p.kind])
    .slice(0, max).map((x) => x.p);
}
