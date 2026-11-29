// A Claude result split into a headline (its first one or two sentences: what Alex reads at a
// glance) and everything else, which the job page folds under "Details" (todo task ezww).

/** A line that starts a Markdown block other than a plain paragraph. */
const BLOCK = /^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||>|```|~~~|---\s*$|\*\*\*\s*$)/;
const HEADING = /^\s*#{1,6}\s/;
/** Where one sentence ends and the next begins: . ! or ? (closing quotes, brackets or bold may
 *  follow), whitespace, then something a sentence starts with. */
const SENTENCE_END = /(?<=[.!?]["'”’)\]*_]*)\s+(?=[A-Z0-9"“'‘(\[*_`$])/;
const MAX = 280; // two sentences longer than this: the headline is the first one only

export function sentences(text: string): string[] {
  return text.split(SENTENCE_END).map((s) => s.trim()).filter(Boolean);
}

/** `headline` is "" when the result doesn't open with prose (a table, a list, code): then all of
 *  it is `rest`. Leading headings stay in `rest`, so nothing is lost. */
export function splitResult(md: string): { headline: string; rest: string } {
  const lines = md.trim().split("\n");
  let i = 0;
  const lead: string[] = [];
  while (i < lines.length && (!lines[i].trim() || HEADING.test(lines[i]))) {
    if (lines[i].trim()) lead.push(lines[i]);
    i++;
  }
  if (i >= lines.length || BLOCK.test(lines[i])) return { headline: "", rest: md.trim() };
  const para: string[] = [];
  while (i < lines.length && lines[i].trim() && !BLOCK.test(lines[i])) para.push(lines[i++].trim());
  const s = sentences(para.join(" "));
  let n = Math.min(2, s.length);
  if (n === 2 && s[0].length + s[1].length > MAX) n = 1;
  const headline = s.slice(0, n).join(" ");
  const tail = s.slice(n).join(" ");
  const rest = [lead.join("\n"), tail, lines.slice(i).join("\n").trim()].filter((x) => x.trim()).join("\n\n");
  return { headline, rest };
}

/** The headline as one plain line (no bold, links as their text), for list rows. */
export function plainHeadline(md: string): string {
  const { headline } = splitResult(md);
  const text = headline || (md.split("\n").find((l) => l.trim() && !HEADING.test(l)) ?? "");
  return text.replace(/\*\*|__/g, "").replace(/`/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").trim();
}
