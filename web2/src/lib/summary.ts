// Summary first (docs/design-declutter.md P5, MTD-cymbmm): a finished Claude result, or a closed ticket's
// newest comment, split into what leads the page (the gist, For you, Next and the ARTIFACT lines) and the rest
// (what changed, how it was checked, decisions), which waits under one Details. Pure: components/Summary.tsx
// draws it. Built on the brief (lib/brief.ts, docs/design-skimmable-output.md 2.1).
import { brief, type Part } from "./brief.ts";

export type Link = { target: string; label: string };
export type Summary = { gist: string; lead: string; top: Part[]; rest: Part[]; links: Link[] };

const LINE = /^\W{0,4}ARTIFACT:\s*(.*?)\s*$/i;
const SEP = /\s+[—–-]+\s+|\s*[—–]+\s*|:\s+/;
const trim = (s: string, chars: string) => {
  let a = 0, b = s.length;
  while (a < b && chars.includes(s[a])) a++;
  while (b > a && chars.includes(s[b - 1])) b--;
  return s.slice(a, b);
};

/** (target, label) of what follows `ARTIFACT:`: a port of magictodo/artifacts.py split_line. */
export function splitArtifact(rest: string): [string, string] {
  rest = trim(trim(rest.trim(), "*_").trim(), " ");
  const q = rest[0];
  if (q && "`'\"".includes(q)) {
    const end = rest.indexOf(q, 1);
    if (end > 0) return [rest.slice(1, end), trim(rest.slice(end + 1), " \t-—–:*_`")];
  }
  const m = rest.match(SEP);
  if (m && m.index !== undefined) return [trim(rest.slice(0, m.index), "`*_ "), trim(rest.slice(m.index + m[0].length), " *_`")];
  const [first, ...more] = rest.split(/\s+/);
  return first ? [trim(first, "`*_"), trim(more.join(" "), " *_`")] : ["", ""];
}

/** Every ARTIFACT line of a text, in order (a ticket comment names its deliverables this way too). */
export function artifactLines(text: string): Link[] {
  const out: Link[] = [];
  for (const ln of (text || "").split("\n")) {
    const m = ln.trim().match(LINE);
    if (!m) continue;
    const [target, label] = splitArtifact(m[1]);
    if (target) out.push({ target, label });
  }
  return out;
}

const LEADS = new Set(["you", "next"]);

/** The gist, the parts that lead (you, next), the rest (changed, then every other part), the ARTIFACT lines.
 *  A text that opens with a table, list or code has no gist: that opening (`lead`, the brief's "Details") leads
 *  the card instead and leaves the rest. */
export function summary(text: string): Summary {
  const b = brief(text);
  let rest = b.parts.filter((p) => !LEADS.has(p.kind));
  const opening = !b.gist ? rest.find((p) => p.kind === "more" && p.title === "Details") : undefined;
  if (opening) rest = rest.filter((p) => p !== opening);
  return {
    gist: b.gist,
    lead: opening?.text ?? "",
    top: b.parts.filter((p) => LEADS.has(p.kind)),
    rest,
    links: artifactLines(text),
  };
}

/** What Alex asked, as one line for the card: the first non-empty line of his words, markdown marks dropped. */
export function askedLine(words: string, max = 160): string {
  const line = (words || "").split("\n").map((l) => l.trim()).find((l) => l && !/^(```|~~~|---)/.test(l)) ?? "";
  const plain = line.replace(/^#{1,6}\s+|^[-*+]\s+|^\d+[.)]\s+|^>\s*/, "").replace(/\*\*|__|`/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").trim();
  return plain.length > max ? `${plain.slice(0, max - 1).trimEnd()}…` : plain;
}
