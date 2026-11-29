// What the conversation with Claude says, as items (components/Thread.tsx draws them; UI 9, MTD-lutage): Alex's
// words, Claude's words, each stretch of Claude's work between two things said as one "tools" item (the job page
// folds it to one line, MTD-0ei73e), dispatcher notes, reviews and errors. Pure, so node's test runner can load it
// (web2/tests/transcript.test.ts).
import type { Run, Step, Task } from "@/data/types";
import { reviewOf } from "@/lib/review";

export type Item =
  (| { kind: "alex"; key: string; text: string; files?: number[]; reply?: string; quote?: string }   // quote: the passage it is about (F10)
  | { kind: "claude"; key: string; text: string; role?: "needs" | "result"; at?: string } // at: when it was said (todo v62d)
  | { kind: "note"; key: string; text: string } // the dispatcher woke the chat: a job it filed finished (todo 94rw)
  | { kind: "tools"; key: string; steps: Step[] }
  | { kind: "review"; key: string; step: Step } // the coordinator's verdict on a finished run (MTD-hw6kd1): not Claude's words
  | { kind: "error"; key: string; text: string; stopped: boolean })
  // run: the run (its key) the steps behind it belong to; Thread marks where each run starts (`?run=`, F12);
  // turn: the turn of that run (a reply of Alex's starts the next), for skimRows
  & { run?: string; turn?: number };

const NOTE_ENTRY = /^\[(\d{4}-\d\d-\d\d) (Claude|Alex)\] ?/;

/** The notes as what Alex first wrote, then each "[date Claude]" / "[date Alex]" entry in order. */
export function noteEntries(notes: string): { first: string; entries: { who: "alex" | "claude"; text: string; date: string }[] } {
  const first: string[] = [];
  const entries: { who: "alex" | "claude"; text: string[]; date: string }[] = [];
  for (const line of notes.split("\n")) {
    const m = line.match(NOTE_ENTRY);
    if (m) entries.push({ who: m[2] === "Claude" ? "claude" : "alex", text: [line.slice(m[0].length)], date: m[1] });
    else (entries.length ? entries[entries.length - 1].text : first).push(line);
  }
  return { first: first.join("\n").trim(), entries: entries.map((e) => ({ who: e.who, text: e.text.join("\n").trim(), date: e.date })).filter((e) => e.text) };
}

const norm = (x: string) => x.replace(/\s+/g, " ").trim();
/** The session's closing "STATUS: done" line: on the final text step, not on the result the dispatcher keeps. */
const STATUS_LINE = /\n+STATUS: [\w-]+\s*$/;

/** The same words: a notes entry is cut at NOTE_MAX with " [...]" (magictodo/dispatch.py note_entry); the final text
 *  step's STATUS line is not part of them. */
export function sameText(a: string, b: string): boolean {
  const x = norm(a.replace(STATUS_LINE, "")), y = norm(b.replace(STATUS_LINE, ""));
  if (x === y) return true;
  const cut = (s: string) => (s.endsWith(" [...]") ? s.slice(0, -6) : null);
  const cy = cut(y), cx = cut(x);
  return (cy !== null && x.startsWith(cy)) || (cx !== null && y.startsWith(cx));
}

/** Steps as items: Alex's messages, Claude's words, stretches of work, notes from the dispatcher, errors. A
 *  final text step repeats the result step's text, so a result's text is only added when no text step of its
 *  turn already said it. */
function stepItems(steps: Step[]): Item[] {
  const out: Item[] = [];
  let tools: Step[] = [];
  const flush = () => { if (tools.length) out.push({ kind: "tools", key: `tools-${tools[0].id}`, steps: tools, run: tools[0].run, turn: tools[0].turn }); tools = []; };
  const said = new Map<string, Set<string>>(); // run:turn -> the texts Claude said in it
  for (const s of [...steps].sort((a, b) => a.id - b.id)) {
    const turn = `${s.run}:${s.turn}`;
    if (tools.length && (tools[0].run !== s.run || tools[0].turn !== s.turn)) flush(); // one fold never spans two turns
    if (s.kind === "tool" || s.kind === "thinking") tools.push(s);
    else if (s.kind === "message" && s.data.from === "dispatcher") { flush(); out.push({ kind: "note", key: `s${s.id}`, text: s.summary, run: s.run }); }
    else if (s.kind === "message") { flush(); out.push({ kind: "alex", key: `s${s.id}`, text: (s.data.text ?? s.summary).trim(), files: s.data.files, reply: s.data.reply as string | undefined, quote: s.data.quote as string | undefined, run: s.run }); }
    else if (s.kind === "text" && reviewOf(s)) { flush(); out.push({ kind: "review", key: `s${s.id}`, step: s, run: s.run }); }
    else if (s.kind === "text") {
      if (s.data.sub) continue; // a subagent's words
      const t = (s.data.text ?? s.summary).trim();
      if (!t) continue;
      flush();
      out.push({ kind: "claude", key: `s${s.id}`, text: t, at: s.time, run: s.run, turn: s.turn });
      if (!said.has(turn)) said.set(turn, new Set());
      said.get(turn)!.add(t);
    } else if (s.kind === "result") {
      const t = (s.data.text ?? "").trim();
      if (t && ![...(said.get(turn) ?? [])].some((x) => sameText(x, t))) { flush(); out.push({ kind: "claude", key: `s${s.id}`, text: t, at: s.time, run: s.run, turn: s.turn }); }
    } else if (s.kind === "error") {
      flush();
      out.push({ kind: "error", key: `s${s.id}`, text: s.summary || s.data.error || "Something went wrong", stopped: !!s.data.stopped, run: s.run });
    }
  }
  flush();
  return out;
}

/** The items where a run starts: {index: run key}, the first item made from each run's steps (Thread puts a mark
 *  before it, so `?run=<key>` can scroll there). */
export function runStarts(items: Item[]): Map<number, string> {
  const out = new Map<number, string>();
  const seen = new Set<string>();
  items.forEach((it, n) => { if (it.run && !seen.has(it.run)) { seen.add(it.run); out.set(n, it.run); } });
  return out;
}

/** A chat's conversation: its first message (the notes up to the routing note, magictodo/chat.py message())
 *  and every step, all its runs. */
export function chatItems(task: Task, steps: Step[]): Item[] {
  const notes = task.notes.split(/\n+\[\d{4}-\d\d-\d\d Claude\]/)[0];
  const first = (notes.trim() ? notes : task.title).trim();
  return [...(first ? [{ kind: "alex", key: "first", text: first, files: task.chat?.files, quote: task.chat?.quote } as Item] : []), ...stepItems(steps)];
}

/** A Claude task's conversation: what Alex asked and the notes' entries (earlier runs' questions, results and
 *  his answers), then this run's steps; an entry the steps say again is left to the steps, in its place. Then,
 *  from the cache when the steps haven't said it (yet): the question it is waiting on, or its result. */
export function jobItems(task: Task, steps: Step[], run: Run | undefined): Item[] {
  const { first, entries } = noteEntries(task.notes);
  const fromSteps = stepItems(steps);
  const has = (who: "alex" | "claude", text: string) => fromSteps.some((i) => i.kind === who && sameText(i.text, text));
  const out: Item[] = [];
  const opening = first || task.title.trim();
  if (opening) out.push({ kind: "alex", key: "first", text: opening });
  entries.forEach((e, n) => { if (!has(e.who, e.text)) out.push(e.who === "claude" ? { kind: "claude", key: `n${n}`, text: e.text, at: e.date } : { kind: "alex", key: `n${n}`, text: e.text }); });
  out.push(...fromSteps);
  const said = (text: string) => out.some((i) => i.kind === "claude" && sameText(i.text, text));
  const ended = run?.finished ?? run?.run?.finished ?? undefined;
  if (run?.status === "waiting" && run.question && !said(run.question)) out.push({ kind: "claude", key: "question", text: run.question, at: ended });
  if (run?.status === "waiting" && !run.question && !out.some((i) => i.kind === "claude")) out.push({ kind: "claude", key: "question", text: "Claude handed this back.", at: ended });
  const result = task.assignee_result?.trim();
  if (run?.status === "done" && result && !said(result)) out.push({ kind: "claude", key: "result", text: result, at: ended });
  return withRoles(out, run, result);
}

/** Claude's last words are its question while the task waits on Alex, its result once it is done. Keyed by
 *  the role, so the cache's copy (drawn first) and the steps' copy (once they load) are one element: Needs you
 *  doesn't remount or blink when the conversation loads (MTD-y8embk). */
function withRoles(items: Item[], run: Run | undefined, result: string | undefined): Item[] {
  const last = items.findLastIndex((i) => i.kind === "claude");
  if (last < 0 || !run) return items;
  const it = items[last] as Extract<Item, { kind: "claude" }>;
  const role = run.status === "waiting" ? "needs" : run.status === "done" && result && sameText(it.text, result) ? "result" : undefined;
  return role ? items.map((x, i) => (i === last ? { ...it, key: role, role } : x)) : items;
}


/** One line of a job's transcript as drawn: an item, or a stretch of items folded into one line. */
export type Row = { kind: "item"; n: number } | { kind: "stretch"; ns: number[] };

/** A job's transcript for skimming (todo tr0s, Alex: "i don't need 'Now TaskPage' etc. … human readability/
 *  skimmability is much better than having lots of info default visible"). Claude's running commentary, a plain
 *  message of its own after which it went on working in the same run and turn, folds with the work around it into one line
 *  per stretch. In view stay Alex's words, Claude's last words of each turn, its question and result, reviews,
 *  notes and errors. `keep`: an item never folded (the live work, drawn as the working line). Indexes into `items`. */
export function skimRows(items: Item[], keep = -1): Row[] {
  const narration = (n: number) => {
    const it = items[n];
    if (it.kind !== "claude" || it.role) return false;
    for (let m = n + 1; m < items.length; m++) {
      const x = items[m];
      if (it.run && x.run && x.run !== it.run) return false;
      if (it.turn != null && x.turn != null && x.turn !== it.turn) return false; // its turn's last words, even with a reply in between
      if (x.kind === "tools") return true;
      if (x.kind !== "claude" || x.role) return false;
    }
    return false;
  };
  const folds = (n: number) => n !== keep && (items[n].kind === "tools" || narration(n));
  const rows: Row[] = [];
  for (let n = 0; n < items.length;) {
    if (!folds(n)) { rows.push({ kind: "item", n: n++ }); continue; }
    const ns: number[] = [];
    while (n < items.length && folds(n)) ns.push(n++);
    if (ns.length > 1) rows.push({ kind: "stretch", ns });
    else rows.push({ kind: "item", n: ns[0] });
  }
  return rows;
}
