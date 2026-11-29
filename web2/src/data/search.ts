// The general search (the Search screen, todo b2tb): every task the app holds (open, done and
// archived; the app loads them all with ?all=true) and every Pebble ticket, by any words in them.
// Every word must match somewhere in the item, and at least one in its own text: the task it sits
// under, its list and a ticket's project only narrow (so "dentist" doesn't bring every step of
// "Find a dentist"; "dentist reviews" finds its "Read reviews"). A word starting with # matches
// tags only. A word found nowhere as typed may still match the title fuzzily, its letters in
// order with gaps (lib/fuzzy.ts: "dntst" finds "Find a dentist"; todo p87y). Ranked: the whole
// phrase in the title, then every word in the title, then the words elsewhere, then fuzzy title
// matches; ties go to what was opened most and lately (frecency), then to the newer item.
// A /regex/ word (todo z83k, lib/regex.ts) must match the item's text the same way (`-/re/`: must not);
// it may hold spaces, ends at a "/" before a space or the end, and is never fuzzy.
// Pure functions, no React.
import { markRuns, matchWord } from "@/lib/fuzzy";
import { compileRegex, regexSpans } from "@/lib/regex";
import { listName } from "./lists";
import type { PebbleProject, PebbleTicket, Task } from "./types";

/** Where the words were found when it wasn't the title: shown under the result, words marked. */
export type Snippet = { label: string; text: string };

export type TaskHit = { task: Task; score: number; snippet: Snippet | null };
export type TicketHit = { project: PebbleProject; ticket: PebbleTicket; score: number; snippet: Snippet | null };

/** `chats` are chat tasks (todo d295): they are kept out of the task groups and open on the Chat screen. */
export type SearchResults = { open: TaskHit[]; done: TaskHit[]; archived: TaskHit[]; chats: TaskHit[]; tickets: TicketHit[] };

const norm = (s: string | null | undefined) => (s ?? "").toLowerCase();

/** The query as words (lowercased); "#tag" words are kept with their #; a /regex/ word is kept as typed,
 *  as "/" + its pattern ("-/" when negated), without the closing slash. */
export function words(q: string): string[] {
  const out: string[] = [];
  for (const m of q.matchAll(/-?\/(?:\\.|[^\\])*?(?:\/(?=\s|$)|$)|\S+/g)) {
    const w = m[0];
    if (/^-?\//.test(w)) {
      const neg = w.startsWith("-"), body = w.slice(neg ? 2 : 1);
      const src = body.endsWith("/") && !body.endsWith("\\/") ? body.slice(0, -1) : body;
      if (src) out.push((neg ? "-/" : "/") + src);
    } else out.push(w.toLowerCase());
  }
  return out;
}

const isRe = (w: string) => w.startsWith("/") || w.startsWith("-/");
/** A regex word's pattern compiled, or null when it is bad. */
const reOf = (w: string) => { const r = compileRegex(w.slice(w.startsWith("-") ? 2 : 1)); return typeof r === "string" ? null : r; };

/** `ctx`: where the item sits (parent, list, project), not its own text. */
type Field = { label: string; text: string; ctx?: boolean };

/** Score fields against the words: 0 when some word is nowhere. `tags` take the # words. */
function score(title: string, fields: Field[], tags: string[], ws: string[], phrase: string, id: string): { score: number; snippet: Snippet | null } {
  if (!ws.length) return { score: 0, snippet: null };
  const t = norm(title);
  const hay = [t, ...fields.map((f) => norm(f.text)), ...tags.map((g) => "#" + norm(g))].join("\n");
  const own = [t, ...fields.filter((f) => !f.ctx).map((f) => norm(f.text))].join("\n");
  let inTitle = 0, inOwn = 0;
  const fuzzy = new Set<string>();
  const raw = [title, ...fields.map((f) => f.text)];
  const rawOwn = [title, ...fields.filter((f) => !f.ctx).map((f) => f.text)];
  for (const w of ws) {
    if (isRe(w)) {
      const re = reOf(w);
      if (!re) return { score: 0, snippet: null };
      if (w.startsWith("-")) { if (raw.some((x) => re.test(x))) return { score: 0, snippet: null }; continue; }
      if (!raw.some((x) => re.test(x))) return { score: 0, snippet: null };
      if (re.test(title)) inTitle++;
      if (rawOwn.some((x) => re.test(x))) inOwn++;
      continue;
    }
    if (w.startsWith("#")) {
      const g = w.slice(1);
      if (!tags.some((x) => norm(x).includes(g))) return { score: 0, snippet: null };
      continue;
    }
    if (w === id) { inTitle++; inOwn++; continue; }
    if (!hay.includes(w)) {
      if (!matchWord(w, title, t)) return { score: 0, snippet: null };
      fuzzy.add(w); inTitle++; inOwn++; continue;
    }
    if (t.includes(w)) inTitle++;
    if (own.includes(w)) inOwn++;
  }
  const plain = ws.filter((w) => !w.startsWith("#") && !w.startsWith("-/"));
  if (plain.length && !inOwn) return { score: 0, snippet: null };
  const s = fuzzy.size ? 0.5 : phrase && t.includes(phrase) ? 3 : inTitle === plain.length ? 2 : 1;
  // The first field holding a word the title lacks (its own text before where it sits): what the
  // result shows under its title. Else, for a subtask, the task it is under.
  const inText = (w: string, text: string) => isRe(w) ? !!reOf(w)?.test(text) : norm(text).includes(w);
  const missing = plain.filter((w) => !inText(w, title) && w !== id && !fuzzy.has(w));
  const has = (f: Field) => missing.some((w) => inText(w, f.text));
  const f = (missing.length && (fields.find((x) => !x.ctx && has(x)) ?? fields.find(has))) || fields.find((x) => x.label === "In");
  return { score: s, snippet: f ? { label: f.label, text: excerpt(f.text, missing) } : null };
}

/** About 120 characters of `text` around the first of `ws` in it, on one line. */
export function excerpt(text: string, ws: string[], width = 120): string {
  const flat = text.replace(/\s+/g, " ").trim();
  const low = flat.toLowerCase();
  if (flat.length <= width) return flat;
  const hits = ws.map((w) => isRe(w) ? (reOf(w)?.exec(flat)?.index ?? -1) : low.indexOf(w)).filter((i) => i >= 0);
  const at = hits.length ? Math.min(...hits) : 0;
  const start = Math.max(0, at - Math.floor(width / 3));
  const end = Math.min(flat.length, start + width);
  return (start > 0 ? "…" : "") + flat.slice(start, end).trim() + (end < flat.length ? "…" : "");
}

/** Split `text` into plain and matched parts, for marking the words. */
export function marks(text: string, ws: string[]): { text: string; hit: boolean }[] {
  const plain = ws.filter((w) => !w.startsWith("#") && !w.startsWith("-/") && w.length > 0);
  if (!plain.length) return [{ text, hit: false }];
  const at = new Set<number>();
  const low = text.toLowerCase();
  for (const w of plain) {
    const re = isRe(w) ? reOf(w) : null;
    const spans: [number, number][] = re ? regexSpans(re, text)
      : [...low.matchAll(new RegExp(w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g"))].map((m) => [m.index!, m.index! + w.length]);
    for (const [a, b] of spans) for (let i = a; i < b; i++) at.add(i);
  }
  return markRuns(text, at);
}

function taskFields(t: Task, parent: Task | undefined): Field[] {
  const f: Field[] = [];
  if (t.notes) f.push({ label: "Notes", text: t.notes });
  if (t.assignee_result) f.push({ label: "Claude", text: t.assignee_result });
  if (t.capture?.text && norm(t.capture.text) !== norm(t.title)) f.push({ label: "Typed", text: t.capture.text });
  if (parent) f.push({ label: "In", text: parent.title, ctx: true });
  f.push({ label: "List", text: listName(t.list), ctx: true });
  return f;
}

const newest = (t: Task) => t.archived && t.archived !== "yes" ? t.archived : t.completed ?? t.created;

/** `boost(key)`: frecency of "task:<id>" / "ticket:<id>", for ties (0 when not given). */
export function search(tasks: Task[], projects: PebbleProject[], q: string, boost: (key: string) => number = () => 0, keep: Set<string> | null = null): SearchResults {
  const out: SearchResults = { open: [], done: [], archived: [], chats: [], tickets: [] };
  const ws = words(q);
  if (!ws.length && !keep) return out;
  const phrase = ws.some(isRe) ? "" : ws.filter((w) => !w.startsWith("#")).join(" ");
  const byId = new Map(tasks.map((t) => [t.id, t]));
  for (const t of tasks) {
    if (keep && !keep.has(t.id)) continue;
    const parent = t.parent ? byId.get(t.parent) : undefined;
    const { score: s, snippet } = ws.length ? score(t.title, taskFields(t, parent), t.tags, ws, phrase, t.id) : { score: 1, snippet: null };
    if (!s) continue;
    const hit = { task: t, score: s, snippet };
    (t.chat ? out.chats : t.archived ? out.archived : t.status === "done" ? out.done : out.open).push(hit);
  }
  const fr = new Map<string, number>();
  const f = (key: string) => { let v = fr.get(key); if (v === undefined) fr.set(key, v = boost(key)); return v; };
  const ft = (h: TaskHit) => f(`task:${h.task.id}`);
  const cmp = (a: TaskHit, b: TaskHit) => b.score - a.score || ft(b) - ft(a) || newest(b.task).localeCompare(newest(a.task));
  out.open.sort((a, b) => b.score - a.score || ft(b) - ft(a) || (a.task.due ?? "9999").localeCompare(b.task.due ?? "9999") || a.task.order - b.task.order);
  out.done.sort(cmp);
  out.archived.sort(cmp);
  out.chats.sort(cmp);
  for (const p of keep ? [] : projects) {
    for (const k of p.tickets) {
      const fields: Field[] = [
        { label: "Ticket", text: k.description },
        ...k.comments.map((c) => ({ label: "Comment", text: c.text })),
        { label: "Project", text: p.name, ctx: true },
      ];
      const { score: s, snippet } = score(k.title, fields, [], ws, phrase, k.id.toLowerCase());
      if (s) out.tickets.push({ project: p, ticket: k, score: s, snippet });
    }
  }
  const fk = (h: TicketHit) => f(`ticket:${h.ticket.id}`);
  out.tickets.sort((a, b) => b.score - a.score || fk(b) - fk(a) || (b.ticket.updated ?? "").localeCompare(a.ticket.updated ?? ""));
  return out;
}
