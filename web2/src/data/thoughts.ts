// The chat's "what Claude is doing" line (todo ergx): while a turn runs, the chat shows Claude's latest
// thought (a `thinking` step: the summary claude -p streams with --thinking-display summarized) or tool
// call, so Alex can tell it is not stuck. It changes at most every THOUGHT_MIN_MS, so it never flashes,
// and it expands into the whole chain of the turn.
import type { Step } from "./types";

export const THOUGHT_MIN_MS = 12_000;

/** The thoughts and tool calls of the turn Claude is on (the newest step's run and turn), oldest first.
 *  Claude's words are left out: the chat already shows them as messages. */
export function turnChain(steps: Step[]): Step[] {
  if (!steps.length) return [];
  const newest = steps.reduce((m, s) => (s.id > m.id ? s : m));
  return steps
    .filter((s) => s.run === newest.run && s.turn === newest.turn && (s.kind === "thinking" || s.kind === "tool"))
    .sort((a, b) => a.id - b.id);
}

export type Shown = { id: number; at: number } | null;

/** Which step the line shows at `now` (ms): the newest, unless the line changed less than `min` ago; then
 *  it keeps the old one and says how long until it may change (`recheckIn`, ms). */
export function pickThought(shown: Shown, newest: number | null, now: number, min = THOUGHT_MIN_MS): { shown: Shown; recheckIn: number | null } {
  if (newest == null || shown?.id === newest) return { shown, recheckIn: null };
  if (!shown || now - shown.at >= min) return { shown: { id: newest, at: now }, recheckIn: null };
  return { shown, recheckIn: shown.at + min - now };
}

// --- what a tool call is for, in words (todo j37p) ---------------------------------------------------
// A raw Bash line is nearly always `cd "/home/you/Insync/.../Google Drive/..." && ...`, so a truncated
// line said the same useless thing every time. The working line says what the call is for instead:
// the Bash call's own description, the site being read, the file being edited.

/** Imperative verbs Claude starts a Bash description with, so "Run the sim" reads "Running the sim". */
const VERBS = new Set(("add apply archive back build bump call change check clean clear click commit compare compute convert copy " +
  "count create decode delete deploy diff download dump edit export extract fetch fill find fix format generate get grab " +
  "grep inspect install kill launch list load log look make merge move open parse patch ping pull push query read rebuild " +
  "record reload remove rename render replace reset restart resize run save scan search send set show simulate sort start " +
  "stop sync tail take test tick time trash try update upload use verify view wait watch write").split(" "));
const DOUBLE = new Set(["run", "set", "get", "stop", "put", "cut", "map", "plan", "log", "grab", "tag", "commit", "submit", "drop", "ship", "zip", "skim"]);   // run -> running

const ing = (w: string) => DOUBLE.has(w) ? w + w.at(-1) + "ing" : /[^e]e$/.test(w) ? w.slice(0, -1) + "ing" : w + "ing";

/** "Run the sim and plot it" -> "Running the sim and plotting it"; a description that doesn't start with a
 *  known verb is left alone. */
export function gerund(text: string): string {
  const m = /^([A-Za-z]+)\b(.*)$/s.exec(text.trim());
  if (!m || !VERBS.has(m[1].toLowerCase())) return text.trim();
  const first = ing(m[1].toLowerCase());
  const rest = m[2].replace(/(,? and |, then |, )([a-z]+)\b/g, (all, sep: string, v: string) => (VERBS.has(v) ? sep + ing(v) : all));
  return first[0].toUpperCase() + first.slice(1) + rest;
}

/** One field of a tool call's input. The server keeps 400 chars of the input's JSON, so a long call's JSON
 *  is cut off: then the field is fished out of the text. */
export function inputField(s: Step, key: string): string {
  const raw = s.data.input ?? "";
  try {
    const v = (JSON.parse(raw) as Record<string, unknown>)[key];
    return typeof v === "string" ? v : "";
  } catch {
    const m = new RegExp(`"${key}":\\s*"((?:[^"\\\\]|\\\\.)*)"`).exec(raw);
    if (!m) return "";
    try { return JSON.parse(`"${m[1]}"`) as string; } catch { return m[1]; }
  }
}

const host = (url: string) => {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url.replace(/^\w+:\/\//, "").split("/")[0]; }
};
const base = (p: string) => p.replace(/\/+$/, "").split("/").pop() || p;
const quoted = (q: string, n = 80) => `“${q.length > n ? q.slice(0, n).trimEnd() + "…" : q}”`;

/** A Bash command without its leading `cd <dir> &&`, `source venv &&`, `T=... ;` hops, which say nothing. */
export function commandCore(cmd: string): string {
  let c = cmd.trim().split("\n")[0];
  for (;;) {
    const m = /^(?:(?:cd|source|\.)\s+|(?:export\s+)?\w+=)("[^"]*"|'[^']*'|\$\([^)"']*\)|[^\s;&$"'`]+)\s*(?:&&|;)\s*/.exec(c);
    if (!m) return c;
    c = c.slice(m[0].length);
  }
}

/** What a step is doing, in words: a thought's summary, or a tool call's purpose ("Searching the web for
 *  “x”", "Reading wikipedia.org", "Editing Chat.tsx", or the Bash call's own description). */
export function doing(s: Step): string {
  if (s.kind !== "tool") return s.summary;
  const t = s.data.tool ?? "";
  const f = (k: string) => inputField(s, k).trim();
  switch (t) {
    case "Bash": {
      const d = f("description") || / \.\.\.  \((.+)\)$/.exec(s.summary)?.[1]?.trim();   // long calls: "$ cmd ...  (description)"
      if (d) return gerund(d);
      const core = commandCore(f("command") || s.summary.replace(/^\$ /, ""));
      return core ? `Running ${core}` : "Running a command";
    }
    case "WebSearch": return `Searching the web for ${quoted(f("query") || s.summary.replace(/^Search: /, ""))}`;
    case "WebFetch": {
      const url = f("url") || s.summary.replace(/^Fetch /, "");
      const p = f("prompt");
      return `Reading ${host(url)}${p ? `: ${p.length > 90 ? p.slice(0, 90).trimEnd() + "…" : p}` : ""}`;
    }
    case "Read": return `Reading ${base(f("file_path") || s.summary.replace(/^Read /, ""))}`;
    case "Write": return `Writing ${base(f("file_path") || s.summary.replace(/^Write /, ""))}`;
    case "Edit": case "MultiEdit": return `Editing ${base(f("file_path") || s.summary.replace(/^\w+ /, ""))}`;
    case "NotebookEdit": return `Editing ${base(f("notebook_path") || s.summary.replace(/^\w+ /, ""))}`;
    case "Grep": case "Glob": {
      const pat = f("pattern") || s.summary.replace(/^\w+ /, "");
      const where = f("path");
      return `Searching ${where ? base(where) : "files"} for ${quoted(pat, 60)}`;
    }
    case "Agent": case "Task": return `Handing to a helper: ${f("description") || s.summary.replace(/^Agent: /, "")}`;
    case "TodoWrite": return "Updating its plan";
    case "Skill": return f("skill") ? `Using the ${f("skill")} skill` : "Using a skill";
    case "ToolSearch": return "Loading a tool";
  }
  const mcp = /^mcp__(.+?)__(.+)$/.exec(t);
  if (mcp) {
    const what = f("url") || f("query") || f("text");
    return `${mcp[1].replace(/[-_]/g, " ")}: ${mcp[2].replace(/_/g, " ")}${what ? ` ${what.slice(0, 80)}` : ""}`;
  }
  return s.summary;
}
