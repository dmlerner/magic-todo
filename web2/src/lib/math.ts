// LaTeX in Markdown (todo rmv6). remark-math reads `$x$` and `$$x$$`; this prepares text for it so a
// to-do list full of prices doesn't turn into maths, and so the other common delimiters work too:
//
//   - A single `$` opens maths only when the next character isn't a space, and closes only when the
//     character before it isn't a space and no digit follows (Pandoc's rule). "$5 and $10",
//     "$20-$30" and "paid $5 (was $7)" stay money; every `$` that isn't part of a pair is escaped.
//   - `\(x\)` becomes inline maths, `\[x\]` display maths (ChatGPT-style delimiters).
//   - `$$x$$` alone on a line becomes a display block (remark-math reads it as inline otherwise).
//   - Code (fenced blocks and `inline spans`) is left exactly as written.

/** Fenced code blocks and inline code spans: never touched. */
const CODE = /(^[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t]*\2[ \t]*$|(?![\s\S]))|(`+)(?!`)[\s\S]*?[^`]\3(?!`))/gm;

/** In prose, left to right: `\[...\]`, `\(...\)`, any other escaped character, a `$$...$$` span, a
 *  valid `$...$` pair, a lone `$`. One pass, so a `\\[2pt]` inside maths is never read as a delimiter. */
const TOKEN = /\\\[([\s\S]+?)\\\]|\\\(((?:(?!\n[ \t]*\n)[\s\S])+?)\\\)|\\[\s\S]|\$\$((?:\\[\s\S]|[^$\\])+?)\$\$|\$(?=[^\s$])(?:\\.|[^$\\\n])+?(?<=\S)\$(?!\d)|\$/g;

const block = (m: string) => `\n$$\n${m.trim()}\n$$\n`;

/** Is s[at, at+len) the only thing on its line (whitespace aside)? */
function aloneOnLine(s: string, at: number, len: number): boolean {
  const start = s.lastIndexOf("\n", at - 1) + 1;
  const end = s.indexOf("\n", at + len);
  return !s.slice(start, at).trim() && !s.slice(at + len, end < 0 ? undefined : end).trim();
}

function prose(text: string, found: { math: boolean }): string {
  return text.replace(TOKEN, (t: string, disp: string | undefined, inline: string | undefined, dd: string | undefined, at: number, s: string) => {
    if (disp !== undefined) { found.math = true; return block(disp); }
    if (inline !== undefined) { found.math = true; return `$$${inline.trim()}$$`; }
    if (dd !== undefined) { found.math = true; return aloneOnLine(s, at, t.length) ? block(dd) : t; }
    if (t === "$") return "\\$";
    if (t[0] === "$") found.math = true;
    return t;
  });
}

/** `text` ready for remark-math, and whether it has any maths at all (so KaTeX is only loaded when needed). */
export function prepareMath(md: string): { text: string; math: boolean } {
  const found = { math: false };
  let out = "";
  let last = 0;
  for (const m of md.matchAll(CODE)) {
    out += prose(md.slice(last, m.index), found) + m[0];
    last = m.index + m[0].length;
  }
  out += prose(md.slice(last), found);
  return { text: out, math: found.math };
}

/** Cheap first look: could this text have maths in it? */
export const mayHaveMath = (md: string) => md.includes("$") || md.includes("\\(") || md.includes("\\[");
