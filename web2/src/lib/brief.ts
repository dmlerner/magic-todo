// The brief: Claude's text as a gist and kinds of parts (docs/design-skimmable-output.md 2.1, todo cyfk).
// An exact port of magictodo/brief.py; both run tests/cases/brief.json.

export type Kind = "you" | "next" | "changed" | "more";
export type Part = { kind: Kind; title: string; text: string };
export type Brief = { gist: string; parts: Part[] };

export const KINDS: Kind[] = ["you", "next", "changed", "more"];

const YOU = /^(for you|needs? you|you need|you should|you must|you can|your (call|turn|move|decision|answer)|to decide|decide|decisions? (for|needed)|open questions?|questions?( for you)?|ask alex|action( needed| items?| required)?|what i need|over to you|please|what you('d)? (can|need to|should|have to|must) do)\b/;
const NEXT = /^(next|what happens next|what'?s next|still (missing|open|to do|waiting)|waiting|follow[- ]?ups?|queued|will happen|later|left to do|left open|remaining|not (yet )?(done|finished|covered)|what'?s left|what is left|scheduled|what happens on its own|on its own)\b/;
const CHANGED = /^(changed|what changed|changes|what i (did|changed|fixed|built)|done|committed|commits?|files changed|fix(ed)?|built|shipped|landed|what'?s gone)\b/;

const HASH = /^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$/;
const BOLD_LINE = /^\s{0,3}(?:\*\*|__)(.+?)(?:\*\*|__)\s*:?\s*$/;
const LEAD_IN = /^\s{0,3}(?:\*\*|__)([^*_]{1,60}?)(?::(?:\*\*|__)|(?:\*\*|__):)\s+(\S.*)$/;
const DROP = /^\W{0,4}(ARTIFACT|STATUS):/i;

const BLOCK = /^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||>|```|~~~|---\s*$|\*\*\*\s*$)/;
const SENTENCE_END = /(?<=[.!?]["'”’)\]*_]*)\s+(?=[A-Z0-9"“'‘(\[*_`$])/;
const MAX = 280;

export function kindOf(title: string): Kind {
  const t = title.replace(/[*_`]/g, "").trim().toLowerCase();
  if (YOU.test(t)) return "you";
  if (NEXT.test(t)) return "next";
  if (CHANGED.test(t)) return "changed";
  return "more";
}

function heading(line: string, atParaStart: boolean): [string, string] | null {
  let m = line.match(HASH);
  if (m) return [m[1].trim(), ""];
  m = line.match(BOLD_LINE);
  if (m) {
    const title = m[1].trim().replace(/:+$/, "").trim();
    if (title && title.length <= 80 && !title.includes("**") && !title.includes("__")) return [title, ""];
  }
  if (atParaStart && (m = line.match(LEAD_IN))) return [m[1].trim(), m[2].trim()];
  return null;
}

function sentences(text: string): string[] {
  return text.split(SENTENCE_END).map((s) => s.trim()).filter(Boolean);
}

function splitGist(md: string): [string, string] {
  const lines = md.trim().split("\n");
  if (!md.trim() || BLOCK.test(lines[0])) return ["", md.trim()];
  const para: string[] = [];
  let i = 0;
  while (i < lines.length && lines[i].trim() && !BLOCK.test(lines[i])) para.push(lines[i++].trim());
  const s = sentences(para.join(" "));
  let n = Math.min(2, s.length);
  if (n === 2 && s[0].length + s[1].length > MAX) n = 1;
  const tail = s.slice(n).join(" ");
  const rest = [tail, lines.slice(i).join("\n").trim()].filter((x) => x.trim()).join("\n\n");
  return [s.slice(0, n).join(" "), rest];
}

/** The gist and the parts in the order they are drawn: you, next, changed, then the rest as written. */
export function brief(text: string): Brief {
  const lines = (text || "").replace(/\r\n/g, "\n").split("\n").filter((ln) => !DROP.test(ln));
  const pre: string[] = [];
  const raw: { title: string; lines: string[] }[] = [];
  let cur = pre;
  let inCode = false;
  lines.forEach((ln, i) => {
    if (/^\s*(```|~~~)/.test(ln)) inCode = !inCode;
    const h = inCode ? null : heading(ln, i === 0 || !lines[i - 1].trim());
    if (h) {
      raw.push({ title: h[0], lines: h[1] ? [h[1]] : [] });
      cur = raw[raw.length - 1].lines;
    } else cur.push(ln);
  });
  let parts: Part[] = raw.map((p) => ({ kind: kindOf(p.title), title: p.title, text: p.lines.join("\n").trim() }));
  let preamble = pre.join("\n").trim();
  if (!preamble && parts.length && parts[0].kind === "more") {
    preamble = parts[0].text;
    parts[0] = { ...parts[0], text: "" };
  }
  const [gist, rest] = splitGist(preamble);
  if (rest) parts.unshift({ kind: "more", title: "Details", text: rest });
  parts = parts.filter((p) => p.text);
  parts = parts.map((p, i) => ({ p, i })).sort((a, b) => KINDS.indexOf(a.p.kind) - KINDS.indexOf(b.p.kind) || a.i - b.i).map((x) => x.p);
  return { gist, parts };
}
