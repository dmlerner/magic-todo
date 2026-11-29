// Find on the Pebble project list (System page, MTD-9w4hc1): the find line's words narrow each project's open
// tickets, through lib/fuzzy.ts like every other box; key terms (project:, is:running, p:high) go to lib/items.ts.
// A ticket matches on its project's name and folder, its id and title (fuzzy), or its description (substrings
// only, however short: scattered letters over a paragraph match nearly anything). Projects keep their order, tickets theirs;
// a project with no match drops out. Pure, no React (tests/ticketfind.test.ts).
import { fuzzyScore, matchWord, queryWords } from "./fuzzy.ts";
import { queryRegex } from "./regex.ts";
import { matchItem, type Item } from "./items.ts";
import type { Term } from "./query.ts";
import type { Sort } from "./sort.ts";

export type FindableTicket = { id: string; title: string; description: string };
export type FindableProject = { name: string; rel: string };

/** How well `q` matches one ticket of project `p`: 0 is no match. Every word must match the head (fuzzy) or the
 *  description (as typed, worth half); a `/regex/` query tests both as one text. */
export function ticketScore(q: string, p: FindableProject, t: FindableTicket): number {
  const head = `${p.name} ${p.rel} ${t.id} ${t.title}`;
  if (queryRegex(q)) return fuzzyScore(q, `${head}\n${t.description}`);
  const ws = queryWords(q);
  if (!ws.length) return 1;
  const low = head.toLowerCase(), dlow = t.description.toLowerCase();
  let sum = 0;
  for (const w of ws) {
    const s = matchWord(w, head, low)?.score ?? (dlow.includes(w) ? 0.5 * 0.75 : 0);
    if (!s) return 0;
    sum += s;
  }
  return sum / ws.length;
}

/** The rows with only the tickets `q` matches; rows left with none are dropped. An empty `q` keeps everything. */
export function findTickets<P extends FindableProject, T extends FindableTicket, R extends { p: P; tickets: T[] }>(rows: R[], q: string): R[] {
  if (!q.trim()) return rows;
  return rows
    .map((r) => ({ ...r, tickets: r.tickets.filter((t) => ticketScore(q, r.p, t) > 0) }))
    .filter((r) => r.tickets.length > 0);
}

// --- the shared find line's terms and the header's sort (MTD-i3hy0d) -----------------------------------
// The System ticket list reads `q` through the same FilterBar as every list: its words (and a /regex/) go to
// ticketScore above, the rest are item terms (lib/items.ts: project:, is:running, is:blocked, p:high...), and
// -word drops the tickets that have it. The header's Sort orders tickets inside each project.

export type TermTicket = FindableTicket & { status: string; priority: number | null; created: string | null; status_changed: string | null };

/** `q` split into what ticketScore reads (positive words and a regex) and the item terms. */
export function splitTicketQuery(terms: Term[]): { words: string; rest: Term[] } {
  const isWord = (t: Term) => !t.neg && (t.key === "text" || t.key === "regex");
  return { words: terms.filter(isWord).map((t) => t.raw).join(" "), rest: terms.filter((t) => !isWord(t)) };
}

export function ticketItem(p: FindableProject, t: TermTicket): Item {
  return { kind: "ticket", id: `${p.name}:${t.id}`, title: t.title, words: `${t.id} ${t.description}`, time: t.status_changed ?? t.created ?? "",
    project: p.name, running: t.status === "in_progress", blocked: t.status === "blocked", priority: t.priority ?? 2, open: true };
}

/** The rows with only the tickets the parsed find line matches; rows left with none are dropped. */
export function filterTickets<P extends FindableProject, T extends TermTicket, R extends { p: P; tickets: T[] }>(rows: R[], terms: Term[], today: string): R[] {
  const { words, rest } = splitTicketQuery(terms);
  const found = findTickets(rows, words);
  if (!rest.length) return found;
  return found
    .map((r) => ({ ...r, tickets: r.tickets.filter((t) => matchItem(rest, ticketItem(r.p, t), today)) }))
    .filter((r) => r.tickets.length > 0);
}

/** The header's sort over one project's tickets; `default` keeps their order (in progress, then priority). */
export function sortTickets<T extends TermTicket>(tickets: T[], sort: Sort): T[] {
  if (sort.key === "default") return tickets;
  const val = (t: T): string | number | null =>
    sort.key === "priority" ? t.priority ?? 2 : sort.key === "created" ? t.created : sort.key === "modified" ? t.status_changed ?? t.created
      : sort.key === "title" ? t.title.toLocaleLowerCase() : null;
  const dir = sort.desc ? -1 : 1;
  return tickets.map((t, i) => [t, i] as const).sort(([a, i], [b, j]) => {
    const va = val(a), vb = val(b);
    if (va === null || vb === null) return va === vb ? i - j : va === null ? 1 : -1;
    const c = typeof va === "number" && typeof vb === "number" ? va - vb : String(va).localeCompare(String(vb));
    return c * dir || i - j;
  }).map(([t]) => t);
}
