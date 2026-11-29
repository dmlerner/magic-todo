// The engine for the other kinds of item (docs/design-ground-up-ui.md 3.1, 4.1, 4.3; UI 17): changes (History),
// tickets and questions (Pebble), jobs. They are not tasks, so lib/engine.ts (which evaluates over the task
// store) does not hold them; this file evaluates a view record over a plain list of them with the same rules:
// the view's filter and what was typed narrow every section, sections are tried in order and an item is in
// the first one it matches, `group: day` is one section per day, a cap shows the first rows, `section` focuses
// one uncapped. Pure: no React, so node tests run it (web2/tests/items.test.ts).
//
// Which terms apply to which kind (a term that does not apply finds nothing, as `kind:change` finds no task):
//   every kind     kind:, text words (title, then the item's other words; scattered letters as every box),
//                  title:, /regex/
//   change         by:me|claude (me: Alex's own hands, history.MINE; claude: everything else: Claude's
//                  sessions, phrase edits, the housekeeper's Keep ticks, tests), created:<day range> (when
//                  it happened)
//   ticket         project: (and list:, its alias), is:question, is:open (not closed), is:done (closed), is:any
//   job            is:open (not paused), is:failed (failing, failed, broken, stale, tripped), is:any
//   file           created:<day range> (when the run named it), is:any (UI 17b); words also read its path and
//                  the task or job it is filed under
//   ticket, too    is:running (in progress), is:blocked, p:high|low|none (P0-P1 | P3-P4 | P2)
//   project        (the Projects screen, MTD-i3hy0d) is:running (a job running), is:queued, is:blocked (tickets
//                  waiting on Alex or a date), is:open (the backlog works it), project:<folder>
//   chat           (Chats, MTD-i3hy0d) is:open (not archived), is:archived, is:any, project:<its project's
//                  name>, created:<day range> (when it was started)
// The screens that list these (Projects, Chats, the System ticket list) read `q` through the same FilterBar
// as every list, so the same header (Sort, Find, Filter) works on all of them (docs/design-declutter.md P3).
import { matchWord } from "./fuzzy.ts";
import { FUZZY_FILTER_MIN, dateRange, parse, type Term } from "./query.ts";
import { compileRegex } from "./regex.ts";

export type ItemKind = "change" | "ticket" | "job" | "file" | "project" | "chat";

export type Item = {
  kind: ItemKind;
  /** Unique within its kind: an event id, `<project>:<ticket>`, a job name. */
  id: string;
  title: string;
  /** Other words find reads (a change's line, a ticket's id, a job's purpose). */
  words?: string;
  /** When it happened or last changed (local ISO): the order (newest first) and the day group. */
  time: string;
  by?: "me" | "claude";
  project?: string;
  question?: boolean;
  /** false: closed (ticket), paused (job). */
  open?: boolean;
  failed?: boolean;
  /** A ticket in progress; a project with a job running. */
  running?: boolean;
  /** A project with jobs queued. */
  queued?: boolean;
  /** A blocked ticket; a project with tickets waiting on Alex or a date. */
  blocked?: boolean;
  /** A ticket's priority, 0-4. */
  priority?: number;
  /** A chat that was archived. */
  archived?: boolean;
};

export type ItemView = { slug: string; name: string; query: string; group: string; sections: { name: string; query: string; cap: number }[] };
export type ItemSection<T extends Item> = { name: string; slug: string; query: string; cap: number; rows: T[]; shown: T[] };
export type ItemResult<T extends Item> = { sections: ItemSection<T>[]; total: number; focused: string | null };

const slugOf = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

function applies(term: Term, it: Item, today: string): boolean {
  const low = term.values.map((v) => v.toLowerCase());
  switch (term.key) {
    case "kind": return low.includes(it.kind);
    case "text": {
      const w = low[0];
      const title = it.title.toLowerCase();
      return title.includes(w) || (it.words ?? "").toLowerCase().includes(w) || (matchWord(w, it.title, title)?.score ?? 0) >= FUZZY_FILTER_MIN;
    }
    case "title": return it.title.toLowerCase().includes(low[0]);
    case "regex": {
      const re = compileRegex(term.values[0]);
      return typeof re !== "string" && (re.test(it.title) || re.test(it.words ?? ""));
    }
    case "by": return it.kind === "change" && !!it.by && low.includes(it.by);
    case "created": {
      if (it.kind !== "change" && it.kind !== "file" && it.kind !== "chat") return false;
      const day = it.time.slice(0, 10);
      return term.values.some((v) => {
        const r = dateRange(v, today, false, "created");
        return !!r && (r.k === "any" || (r.k === "range" && (r.lo === null || day >= r.lo) && (r.hi === null || day <= r.hi)));
      });
    }
    case "project": case "list": return (it.kind === "ticket" || it.kind === "project" || it.kind === "chat") && !!it.project && low.includes(it.project.toLowerCase());
    case "p": {
      if (it.kind !== "ticket" || it.priority === undefined) return false;
      const p = it.priority <= 1 ? "high" : it.priority >= 3 ? "low" : "none";
      return low.includes(p);
    }
    case "is": return low.some((v) => {
      if (v === "any") return true;
      if (v === "open") return it.kind === "chat" ? !it.archived : it.kind !== "change" && it.open !== false;
      if (v === "archived") return it.kind === "chat" && !!it.archived;
      if (v === "done") return it.kind === "ticket" && it.open === false;
      if (v === "question") return it.kind === "ticket" && !!it.question;
      if (v === "failed") return it.kind === "job" && !!it.failed;
      if (v === "running") return (it.kind === "ticket" || it.kind === "project") && !!it.running;
      if (v === "queued") return it.kind === "project" && !!it.queued;
      if (v === "blocked") return (it.kind === "ticket" || it.kind === "project") && !!it.blocked;
      return false;
    });
    default: return false;
  }
}

/** Does the item match every term (`-` negates one)? */
export function matchItem(terms: Term[], it: Item, today: string): boolean {
  return terms.every((t) => applies(t, it, today) !== t.neg);
}

/** The terms a query names a kind with: a view whose filter says `kind:change` lists changes. */
export const kindsOf = (q: string | Term[]): ItemKind[] =>
  (typeof q === "string" ? parse(q) : q).filter((t) => t.key === "kind" && !t.neg).flatMap((t) => t.values.map((v) => v.toLowerCase()))
    .filter((v): v is ItemKind => v === "change" || v === "ticket" || v === "job" || v === "file");

/** The view's own terms with what was typed: a typed `by:` replaces the view's (History's Mine / Claude's /
 *  Everyone chip is a typed term over the record's `by:me`). */
export function itemTerms(query: string, typed: Term[] = []): Term[] {
  const own = parse(query);
  const replaced = new Set(typed.filter((t) => t.key === "by").map((t) => t.key));
  return [...own.filter((t) => !replaced.has(t.key)), ...typed];
}

const newestFirst = (a: Item, b: Item) => (a.time < b.time ? 1 : a.time > b.time ? -1 : 0);

/** Evaluate a view record over items. `today` (YYYY-MM-DD) is for `created:` words. */
export function evaluateItems<T extends Item>(view: ItemView, items: T[], opts: { typed?: Term[]; section?: string | null; today: string; cmp?: (a: T, b: T) => number }): ItemResult<T> {
  const base = itemTerms(view.query, opts.typed);
  const cands = items.filter((it) => matchItem(base, it, opts.today)).sort(opts.cmp ?? newestFirst);
  let specs: { name: string; query: string; cap: number }[];
  if (view.sections.length) specs = view.sections;
  else if (view.group === "day") {
    const days = [...new Set(cands.map((it) => it.time.slice(0, 10)))];   // newest first already
    specs = days.map((d) => ({ name: d, query: `created:${d}`, cap: 0 }));
  } else specs = [{ name: view.name, query: "", cap: 0 }];
  const taken = new Set<string>();
  const sections: ItemSection<T>[] = [];
  const focus = opts.section ?? null;
  let focused: string | null = null;
  for (const sp of specs) {
    const terms = parse(sp.query);
    const rows = cands.filter((it) => !taken.has(it.kind + it.id) && matchItem(terms, it, opts.today));
    if (!rows.length) continue;
    for (const it of rows) taken.add(it.kind + it.id);
    const slug = slugOf(sp.name);
    if (focus && slug === focus) focused = slug;
    sections.push({ name: sp.name, slug, query: sp.query, cap: sp.cap, rows, shown: sp.cap > 0 && !(focus && slug === focus) ? rows.slice(0, sp.cap) : rows });
  }
  const drawn = focused ? sections.filter((s) => s.slug === focused) : sections;
  return { sections: drawn, total: sections.reduce((n, s) => n + s.rows.length, 0), focused };
}

/** Select the items of `items` that one section's query (with the view's filter and what was typed) matches. */
export function selectItems<T extends Item>(query: string, items: T[], typed: Term[], today: string): T[] {
  const terms = itemTerms(query, typed);
  return items.filter((it) => matchItem(terms, it, today));
}
