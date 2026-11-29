// The list engine (docs/design-ground-up-ui.md 4.1): a view record in, sections of rows out. Pure: no React, so
// node tests run it (web2/tests/engine.test.ts). screens/ViewScreen.tsx draws what it returns.
//
// The rules it keeps:
//   - The view's filter, and what was typed, narrow every section (terms ANDed, lib/query.ts).
//   - Sections are tried in order; an item appears in the first one it matches (nothing is listed twice).
//   - `group` is shorthand for one section per value of a facet, in the facet's own order. A view narrowed to
//     one value of its group facet (`list:house` grouped by list) is grouped by status instead.
//   - Inside a section an item whose ancestor is there too is drawn under it (depth); one whose parent is not
//     there shows alone with the parent's title as context.
//   - A cap shows the first rows; `section` (the address) focuses one section, uncapped.
//   - An empty section is not returned.
import { listName } from "@/data/lists";
import { flatCmp, rank, siblingCmp } from "@/data/selectors";
import type { ListDef, Task } from "@/data/types";
import { Ctx, dropsBase, parse, select, type Term } from "./query";
import { GROUPS, sectionSlug, type Group } from "./viewparams";

/** What the engine reads of a view record (data/views.ts SavedView). */
export type ViewRecord = { slug: string; name: string; query: string; group: string; sections: { name: string; query: string; cap: number }[] };

export type EngineRow = { task: Task; depth: number; context: string | null };
export type EngineSection = {
  name: string; slug: string; query: string; cap: number;
  /** Every row of the section, in order; `shown` is what the cap (or the focus) leaves. */
  rows: EngineRow[]; shown: EngineRow[];
};
export type EngineResult = { sections: EngineSection[]; total: number; ids: string[]; group: Group | null; focused: string | null };

export type EngineOpts = {
  /** Terms typed on the spot (`q` in the address). */
  typed?: Term[];
  /** The address's `group`, over the record's. */
  group?: Group | null;
  /** The address's `section`: that section alone, uncapped. */
  section?: string | null;
  /** The order inside a section; default `ownOrder`. */
  cmp?: (section: { name: string; query: string }) => (a: Task, b: Task) => number;
  /** The lists in their own order (store `lists`), for group: list. */
  lists?: ListDef[];
};

const newest = (a: Task, b: Task) => b.created.localeCompare(a.created) || b.order - a.order;

/** Tasks' own order (hand order, else due), open before done (a done one only shows with "Show done"). */
const tasksOrder = (a: Task, b: Task) => (a.status === "done" ? 1 : 0) - (b.status === "done" ? 1 : 0) || siblingCmp(a, b);

/** Claude's jobs: the one with the newest activity first (the task's last change). */
const activity = (a: Task, b: Task) => (b.modified ?? b.created).localeCompare(a.modified ?? a.created) || b.order - a.order;

const dueKey = (t: Task) => t.due ?? "";
/** Today's day sections: due date, then Important first, then hand order (todayGroups' byDue). */
const byDue = (a: Task, b: Task) => (dueKey(a) < dueKey(b) ? -1 : dueKey(a) > dueKey(b) ? 1 : rank(a) - rank(b) || a.order - b.order);
/** Today's Important: dated ones first, by due date. */
const importantOrder = (a: Task, b: Task) => (!a.due !== !b.due ? (a.due ? -1 : 1) : byDue(a, b));

/** A view's own order, when no sort is chosen: Recently added newest first, a Snoozed section back soonest,
 *  Today's sections by due date (Just added and No date newest first), else the flat order (priority, due, hand order). */
export function ownOrder(view: Pick<ViewRecord, "slug">, section: { name?: string; query: string }): (a: Task, b: Task) => number {
  if (view.slug === "recent") return newest;
  if (view.slug === "tasks") return tasksOrder;
  if (view.slug === "today") return section.name === "Just added" || section.name === "No date" ? newest : section.name === "Important" ? importantOrder : byDue;
  if (view.slug === "claude") return section.name === "Queued" ? (a, b) => a.created.localeCompare(b.created) || a.order - b.order : activity;
  if (parse(section.query).some((t) => t.key === "is" && !t.neg && t.values.includes("snoozed"))) {
    const back = (t: Task) => (t.hide_until ?? "").slice(0, 10);
    return (a, b) => back(a).localeCompare(back(b)) || flatCmp(a, b);
  }
  return flatCmp;
}

type Spec = { name: string; query: string; cap: number };

const FACET_KEY: Partial<Record<Group, Term["key"]>> = { list: "list", tag: "tag", who: "who", priority: "p" };

/** The sections a group stands for, over the candidate tasks. */
function groupSpecs(group: Group, cands: Task[], ctx: Ctx, lists: ListDef[] | undefined): Spec[] {
  const s = (name: string, query: string): Spec => ({ name, query, cap: 0 });
  switch (group) {
    case "list": {
      // the derived list (UI 20): Claude's work in a project folder is grouped under that project
      const listOf = (t: Task) => ctx.listOf(t)?.toLowerCase() ?? "inbox";
      const ids = [...(lists ?? []).map((l) => l.id.toLowerCase())];
      for (const id of [...new Set(cands.map(listOf))].sort()) if (!ids.includes(id)) ids.push(id);
      return ids.map((id) => s(listName(id), `list:"${id}"`));
    }
    case "status":
      return [s("Needs you", "needs:me"), s("Running", "is:running"), s("Queued", "is:queued"), s("Blocked", "is:blocked"),
        s("Snoozed", "is:snoozed"), s("Open", "is:open"), s("Done", "is:done"), s("Other", "is:any")];
    case "due":
      return [s("Overdue", "due:overdue"), s("Today", "due:today"), s("Next 7 days", "due:tomorrow..+7d"), s("Later", "due:>7d"), s("No date", "due:none")];
    case "who":
      return [s("Me", "who:me"), s("Claude", "who:claude"), s("Housekeeper", "who:housekeeper")];
    case "priority":
      return [s("Important", "p:high"), s("Normal", "p:none"), s("Someday", "p:low")];
    case "tag": {
      const tags = [...new Set(cands.flatMap((t) => ctx.chain(t).flatMap((x) => x.tags.map((g) => g.toLowerCase()))))].sort();
      return [...tags.map((g) => s(`#${g}`, `#"${g}"`)), s("No tag", "")];
    }
    case "day": {
      const days = [...new Set(cands.map((t) => (t.due ?? "").slice(0, 10)).filter(Boolean))].sort();
      return [...days.map((d) => s(d, `due:${d}`)), s("No date", "due:none")];
    }
  }
}

/** One value of the group's facet named positively in the filter: the grouping says nothing, so group by status. */
function narrowedToOne(group: Group, terms: Term[]): boolean {
  const k = FACET_KEY[group];
  return !!k && terms.some((t) => t.key === k && !t.neg && t.values.length === 1);
}

/** Nest each item under its nearest ancestor in the same section; sort roots and siblings; flatten. */
function arrange(items: Task[], ctx: Ctx, cmp: (a: Task, b: Task) => number): EngineRow[] {
  const here = new Set(items.map((t) => t.id));
  const kids = new Map<string, Task[]>();
  const roots: Task[] = [];
  for (const t of items) {
    const up = ctx.chain(t).slice(1).find((a) => here.has(a.id));
    if (up) { const k = kids.get(up.id) ?? []; k.push(t); kids.set(up.id, k); } else roots.push(t);
  }
  const out: EngineRow[] = [];
  const walk = (t: Task, depth: number, root: boolean) => {
    const parent = root && t.parent ? ctx.byId.get(t.parent) : undefined;
    out.push({ task: t, depth, context: parent ? parent.title : null });
    for (const k of (kids.get(t.id) ?? []).sort(cmp)) walk(k, depth + 1, false);
  };
  for (const r of roots.sort(cmp)) walk(r, 0, true);
  return out;
}

/** A view of Alex's own that lists by sections (not a calendar, not a built-in). It opens on the Tasks screen
 *  (data/views.ts viewHref), which draws this record, sections and all, rather than the Tasks record with only the
 *  view's top filter typed in: that ignored the sections (todo xpeq, Started today listed all of Tasks). */
export const sectioned = <V extends { builtin: boolean; layout: string; sections: unknown[] }>(v: V | undefined): V | undefined =>
  v && !v.builtin && v.layout === "list" && v.sections.length > 0 ? v : undefined;

/** Evaluate a view record over the tasks of `ctx`. */
export function evaluate(view: ViewRecord, ctx: Ctx, opts: EngineOpts = {}): EngineResult {
  // A status typed on the spot (Show done: is:any; Snoozed: is:hidden) is a deliberate widening: it replaces the view's own `is:active`.
  const typed = opts.typed ?? [];
  const widens = typed.some((t) => dropsBase(t) || (t.key === "is" && !t.neg && t.values.some((v) => v === "hidden" || v === "snoozed")));
  const own = widens ? parse(view.query).filter((t) => !(t.key === "is" && !t.neg && t.values.includes("active"))) : parse(view.query);
  const base = [...own, ...typed];
  let group: Group | null = null;
  let specs: Spec[];
  let within: Set<string> | undefined;
  if (view.sections.length) specs = view.sections;
  else {
    const want = opts.group ?? view.group;
    const g = (GROUPS as readonly string[]).includes(want) ? (want as Group) : null;
    // Tasks keeps its list header on one list's page (the hand-order reset and the drop target live on it)
    group = g && narrowedToOne(g, base) && !(view.slug === "tasks" && g === "list") ? "status" : g;
    if (group) {
      within = select(base, ctx);   // a group only splits what the view lists (its status words must not widen it)
      specs = groupSpecs(group, [...within].map((id) => ctx.byId.get(id)!), ctx, opts.lists);
    } else specs = [{ name: view.name, query: "", cap: 0 }];
  }
  const taken = new Set<string>();
  const sections: EngineSection[] = [];
  const focus = opts.section ?? null;
  let focused: string | null = null;
  for (const sp of specs) {
    const hit = select([...base, ...parse(sp.query)], ctx, within);
    const items: Task[] = [];
    for (const id of hit) if (!taken.has(id)) { taken.add(id); items.push(ctx.byId.get(id)!); }
    if (!items.length) continue;
    const slug = sectionSlug(sp.name);
    const cmp = (opts.cmp ?? ((s: { name: string; query: string }) => ownOrder(view, s)))(sp);
    const rows = arrange(items, ctx, cmp);
    if (focus && slug === focus) focused = slug;
    sections.push({ name: sp.name, slug, query: sp.query, cap: sp.cap, rows, shown: sp.cap > 0 && !(focus && slug === focus) ? rows.slice(0, sp.cap) : rows });
  }
  const drawn = focused ? sections.filter((s) => s.slug === focused) : sections;
  return { sections: drawn, total: sections.reduce((n, s) => n + s.rows.length, 0), ids: drawn.flatMap((s) => s.shown.map((r) => r.task.id)), group, focused };
}

/** The count line (rule 7): "2 blocked, 1 snoozed" from named sections, else "17 tasks". */
export function countLine(view: Pick<ViewRecord, "sections">, r: EngineResult): string {
  if (view.sections.length && !r.focused) {
    const parts = r.sections.map((s) => `${s.rows.length} ${s.name.toLowerCase()}`);
    return parts.length ? parts.join(", ") : "nothing";
  }
  const n = r.focused ? r.sections[0]?.rows.length ?? 0 : r.total;
  return `${n} ${n === 1 ? "task" : "tasks"}`;
}
