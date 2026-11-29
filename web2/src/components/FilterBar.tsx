import { ArrowDown, ArrowUp, CornerDownLeft, EyeOff, Hash, Plus, Search, SearchX, X } from "lucide-react";
import { RegexToggle } from "./RegexToggle";
import { FindLine, useSuggestData } from "./FindLine";
import { moreCount, useEverywhere } from "./Everywhere";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useStore } from "@/data/store";
import { SortChips } from "./SortMenu";
import { dayOf } from "@/lib/dates";
import { goMatches, type GoTarget } from "@/lib/find";
import { pinHref, pinIcon, pinOn } from "@/lib/pins";
import type { SavedView } from "@/data/views";
import { listIcon } from "./Nav";
import { hasTerm, hasValue, looksMistyped, removeTerm, setKey, toggleTerm, toggleValue, WHEN, whenRaw } from "@/lib/filter";
import { href, setParam } from "@/lib/router";
import { badRegex, Ctx, parse, select } from "@/lib/query";
import { DEFAULT_SORT, DIRECTION_LABEL, isDefault, setSort, SORT_LABEL } from "@/lib/sort";
import { useSort } from "@/lib/use-sort";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { Dialog, SheetClose, SheetContent } from "./ui/sheet";

// The filter bar (docs/design-calendar-filters.md 6.4), one component for every list screen:
//
//   const f = useFilter();                       // q from the address (#/all?q=list%3Ahouse), its terms, a Ctx
//   keep = select(f.terms, f.ctx)                // the ids that match
//   <FilterBar f={f} count={n} quick={[...]} />  // box (desktop) or funnel + sheet (phone), chips, "N tasks"
//
// The filter lives in the hash param `q`: reload, Back and a link to the phone keep it. A chip is a term;
// a term the parser could not read shows as a dashed "text" chip, so a typo is visible, not a silent empty list.

export type Filter = { q: string; setQ: (q: string, replace?: boolean) => void; /** The find is widened to everything (`in=all` in the address; not on the calendar). */ wide: boolean; setWide: (on: boolean) => void; terms: ReturnType<typeof parse>; ctx: Ctx; today: string };

/** The screen's filter: `q` from the address, parsed, and a matcher context for it (one per render of the tasks). */
export function useFilter(): Filter {
  const ui = useUI();
  const { tasks, now, folders } = useStore();
  const q = ui.route.params.get("q") ?? "";
  const today = dayOf(now);
  const ctx = useMemo(() => new Ctx(tasks, today, undefined, { fuzzy: true, projects: folders }), [tasks, today, folders]);
  const terms = useMemo(() => parse(q), [q]);
  const wide = ui.route.params.get("in") === "all" && ui.route.screen !== "cal";
  return { q, setQ: (v, replace) => setParam("q", v.trim() ? v : null, replace), wide, setWide: (on) => setParam("in", on ? "all" : null), terms, ctx, today };
}

export function Chip({ on, onClick, children, icon, ...rest }: { on: boolean; onClick: () => void; children: ReactNode; icon?: ReactNode } & Record<string, unknown>) {
  return (
    <button type="button" onClick={onClick} aria-pressed={on} {...rest}
      className={cn("inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-3 text-[13px] font-medium transition-colors pointer-coarse:h-10 pointer-coarse:px-3.5 [&_svg]:size-3.5",
        on ? "border-fg bg-fg text-black" : "border-line-strong text-fg-2 hover:border-fg-4 hover:text-fg")}>
      {icon}{children}
    </button>
  );
}

/** A quick chip toggles one term (`raw`); `drop`: terms that cannot sit beside it. */
export type Quick = { label: string; raw: string; icon?: ReactNode; drop?: string[] };

/** "3 tasks", or "3 of 12 tasks" while a filter is on (`total`: what the screen shows unfiltered). */
const counted = (n: number, noun: string, total?: number) =>
  `${total !== undefined && total !== n ? `${n} of ${total}` : n} ${(total ?? n) === 1 ? noun.replace(/s$/, "") : noun}`;

export function FilterBar({ f, count, total, noun = "tasks", quick = [], lead, always, under, sort, fixed, quiet, items, onOpen, ownLine, hiddenMatch = [], className }: {
  f: Filter; count: number; noun?: string; quick?: Quick[]; className?: string;
  /** The ids of tasks hidden with Hide that this find would have found (F13): "3 hidden match" under the line opens the
   *  same find with `is:hidden`. The screen finds them (its own view and scope); none draws nothing. They are not
   *  counted again in "Everywhere: N more". */
  hiddenMatch?: string[];
  /** The screen's extras (layout, Recent, Save view): in the Filter sheet, under "Show as". */
  lead?: ReactNode;
  /** A control the screen needs in sight (the calendar's List · Week · Month): first in the row, always shown. */
  always?: ReactNode;
  /** How many the screen shows with no filter; with a filter on, the count reads "3 of 12". */
  total?: number;
  /** Opened from a task: the sheet offers "Under this". */
  under?: { id: string; title: string } | null;
  /** The screen's sort key (lib/sort): on the phone a non-default sort shows as a chip with an ×. */
  sort?: { screen: string; note?: string };
  /** The screen has its own fixed set (Today, Ready, Blocked): the sheet leaves out Snoozed and
   *  Done too, which could only empty it (docs/find-filter-sort.md). */
  fixed?: boolean;
  /** The screen has its own count line (a view record, 4.1 rule 7): count here only while a filter is on ("3 of 12"). */
  quiet?: boolean;
  /** The list is not tasks (Projects, Chats, the System ticket list, MTD-i3hy0d): the sheet offers only the screen's
   *  own Quick terms (no lists, tags, due...), and the arrows and Enter do not walk task rows. */
  items?: boolean;
  /** Enter in the find line with no place matched: open the screen's first row (`items` lists). */
  onOpen?: () => boolean;
  /** The screen draws its own find line (Chats: server search and Claude mode): only the chips and the sheet here. */
  ownLine?: boolean;
}) {
  const ui = useUI();
  const phone = ui.layout === "phone";
  const [sheet, setSheet] = useState(false);
  const sortNow = useSort(sort?.screen ?? "");
  const quickRaws = quick.map((c) => c.raw);
  // Plain words are in the line itself; a chip is for a key term, or a mistyped one (the dashed "text" chip).
  const chips = f.terms.map((t, i) => ({ t, i })).filter(({ t }) => !quickRaws.includes(t.raw) && (t.key !== "text" || looksMistyped(t)));
  const set = (v: string) => f.setQ(v);
  // The line opens from the header's Find, `/` or the rail, and stays while it holds text (docs/design-declutter.md:
  // one Find, nothing on screen until it is wanted; the same on every layout).
  const showLine = !ownLine && (ui.findOpen || !!f.q.trim() || f.wide);
  const hint = useEverywhere(f.q, !f.wide && !!f.q.trim());
  const more = moreCount(hint.res, new Set(items ? [] : [...ui.visibleIds.current, ...hiddenMatch]));   // an items list shows no tasks
  const ids = () => ui.visibleIds.current;
  const move = (dir: 1 | -1) => {
    const all = ids();
    if (!all.length) return;
    const at = ui.cursor ? all.indexOf(ui.cursor) : -1;
    const next = all[Math.max(0, Math.min(all.length - 1, at < 0 ? (dir > 0 ? 0 : all.length - 1) : at + dir))];
    ui.setCursor(next);
    document.querySelector(`[data-task="${next}"]`)?.scrollIntoView({ block: "nearest" });
  };
  const openFocused = () => {
    const all = ids();
    const id = ui.cursor && all.includes(ui.cursor) ? ui.cursor : all[0];
    if (!id) return false;
    ui.open(id);
    return true;
  };
  // Go (4.6): views, lists and tags whose names the typed text names are the first results, above the list, so
  // `rea` Enter opens Ready. Arrows go from them into the list and back; Enter opens the focused one.
  const places = usePlaces();
  const goRows = f.wide ? [] : goMatches(f.q, places);
  const [goAt, setGoAt] = useState(0);
  const [inList, setInList] = useState(false);
  useEffect(() => { setGoAt(0); setInList(false); }, [f.q]);
  const goTo = (t: GoTarget) => { location.hash = t.href; };
  const moveAll = (dir: 1 | -1) => {
    if (!inList && goRows.length) {
      if (dir < 0) setGoAt(Math.max(0, goAt - 1));
      else if (goAt < goRows.length - 1) setGoAt(goAt + 1);
      else if (ids().length) { setInList(true); ui.setCursor(ids()[0]); document.querySelector(`[data-task="${ids()[0]}"]`)?.scrollIntoView({ block: "nearest" }); }
      return;
    }
    const all = ids();
    if (dir < 0 && goRows.length && (!ui.cursor || all.indexOf(ui.cursor) <= 0)) { setInList(false); setGoAt(goRows.length - 1); return; }
    move(dir);
  };
  const openFirst = (draft: string) => {
    const m = f.wide ? [] : goMatches(draft, places);
    if (m.length && !inList) { goTo(m[Math.min(goAt, m.length - 1)]); return true; }
    return items ? onOpen?.() ?? false : openFocused();
  };
  const line = total !== undefined && total !== count ? `${count} of ${total}` : String(count);
  // The quick chips and the screen's extras (layout, Recent, Save view) wait in the Filter sheet; a quick chip that
  // is on shows in the row, with the other terms, so what filters the list is always in sight.
  const onQuick = quick.filter((c) => hasTerm(f.q, c.raw));
  const sorted = phone && !!sort && !isDefault(sortNow);
  // Filter lives in the header beside Find (ScreenHeader's FilterButton): register this list's filter there, and open
  // the sheet when it asks.
  const { setFilterHere, filterAsk } = ui;
  useEffect(() => { setFilterHere(f.terms.length); }, [setFilterHere, f.terms.length]);
  useEffect(() => () => setFilterHere(null), [setFilterHere]);
  const asked = useRef(filterAsk);
  useEffect(() => { if (filterAsk !== asked.current) { asked.current = filterAsk; setSheet(true); } }, [filterAsk]);
  return (
    <div className={cn("grid grid-cols-1 gap-3", className)} data-testid="filter-bar">
      {showLine && (
        <div className="grid min-w-0 grid-cols-1 gap-1.5">
          <div className="flex min-w-0 items-center gap-2">
          <div className="min-w-0 flex-1">
          <FindLine q={f.q} setQ={f.setQ} inputRef={ui.searchRef} label="Find"
            chip={f.wide ? <span className="inline-flex items-center gap-1" data-testid="find-wide">Everywhere<button type="button" aria-label="Back to this list" onClick={() => f.setWide(false)} className="grid size-4 place-items-center text-fg-3 hover:text-fg"><X className="size-3" /></button></span> : "Find"}
            count={f.wide || !f.q.trim() ? undefined : line}
            onMove={f.wide || items ? undefined : moveAll} onOpen={openFirst} onWiden={f.wide ? undefined : () => f.setWide(true)} onDo={ui.openDo} onClose={ui.closeFind} />
          </div>
          </div>
          {goRows.length > 0 && (
            <div className="grid gap-0.5" data-testid="find-go-rows">
              {goRows.map((t, i) => {
                const v = t.kind === "view" ? places.views.get(t.name) : undefined;
                const Icon = v ? pinIcon(v) : t.kind === "list" ? listIcon(places.lists.get(t.name) ?? null) : Hash;
                const on = !inList && i === goAt;
                return (
                  <button key={`${t.kind} ${t.name}`} type="button" data-testid="find-go" data-on={on || undefined} onClick={() => goTo(t)} onMouseEnter={() => { setInList(false); setGoAt(i); }}
                    className={cn("flex h-9 items-center gap-2.5 rounded-lg px-3 text-left text-[13.5px] pointer-coarse:h-11 [&>svg]:size-4 [&>svg]:shrink-0", on ? "bg-white/[0.07] text-fg" : "text-fg-2 hover:bg-white/[0.04]")}>
                    <Icon className="text-fg-3" />
                    <span className="min-w-0 flex-1 truncate">Go to {t.kind === "tag" ? `#${t.name}` : t.name}</span>
                    <span className="text-[12px] text-fg-3">{t.kind}</span>
                    {on && <CornerDownLeft className="text-fg-3 pointer-coarse:hidden" />}
                  </button>
                );
              })}
            </div>
          )}
          {!f.wide && f.q.trim() && hiddenMatch.length > 0 && (
            <button type="button" data-testid="find-hidden" onClick={() => f.setQ(`${f.q.trim()} is:hidden`)}
              title="Hidden with Hide: out of every list until unhidden. Opens this find with is:hidden."
              className="flex h-9 items-center gap-2 rounded-lg px-3 text-left text-[13px] text-fg-3 hover:bg-white/[0.04] hover:text-fg-2 pointer-coarse:h-11">
              <EyeOff className="size-3.5 shrink-0" /><span className="min-w-0 flex-1 truncate">{hiddenMatch.length} hidden match</span>
            </button>
          )}
          {!f.wide && f.q.trim() && more.n > 0 && (
            <button type="button" data-testid="find-everywhere" onClick={() => f.setWide(true)}
              className="flex h-9 items-center gap-2 rounded-lg px-3 text-left text-[13px] text-fg-3 hover:bg-white/[0.04] hover:text-fg-2 pointer-coarse:h-11">
              <span className="min-w-0 flex-1 truncate">Everywhere: {more.n} more ({more.kinds.join(", ")})</span>
              <span className="hidden text-[11.5px] text-fg-4 md:inline">Tab</span>
            </button>
          )}
        </div>
      )}
      {(always || chips.length > 0 || onQuick.length > 0 || sorted || (!quiet && !showLine)) && (
      <div className={cn("flex items-center gap-2 overflow-x-auto pb-1 [scrollbar-width:none]", phone && "-mx-4 px-4")} data-testid="filter-chips">
        {always}
        {chips.map(({ t, i }) => {
          const bad = t.key === "regex" ? badRegex(t.raw.replace(/^-/, "")) : null;
          const typo = looksMistyped(t) || !!bad;
          return (
            <span key={i} data-testid="filter-term" data-kind={typo ? "typo" : t.key} title={bad ? `Bad regex: ${bad}` : typo ? `Not a filter: read as the words “${t.raw}”` : undefined}
              className={cn("inline-flex h-8 shrink-0 items-center gap-1 rounded-full border pl-3 pr-1 text-[13px] pointer-coarse:h-10",
                typo ? "border-dashed border-line-strong text-fg-2" : t.key === "text" ? "border-line-strong text-fg-2" : "border-line-strong bg-white/[0.06] text-fg")}>
              {typo && <span className="text-[11px] opacity-80">{bad ? "regex" : "text"}</span>}
              <span className="max-w-[16rem] truncate">{t.raw}</span>
              <button type="button" aria-label={`Remove ${t.raw}`} onClick={() => set(removeTerm(f.q, i))}
                className="grid size-6 place-items-center rounded-full text-fg-3 hover:text-fg pointer-coarse:size-8"><X className="size-3.5" /></button>
            </span>
          );
        })}
        {onQuick.map((c) => (
          <Chip key={c.raw} on onClick={() => set(toggleTerm(f.q, c.raw, c.drop))} icon={c.icon}>{c.label}</Chip>
        ))}
        {phone && sort && <SortChip {...sort} />}
        <span data-testid="filter-count" className="ml-auto shrink-0 pl-2 text-[12.5px] tabular-nums text-fg-3">{quiet && !f.terms.length ? null : counted(count, noun, f.terms.length ? total : undefined)}</span>
      </div>)}
      <FilterSheet f={f} open={sheet} onOpenChange={setSheet} count={count} noun={noun} under={under} fixed={fixed} quick={quick} lead={lead} phone={phone} items={items} />
    </div>
  );
}

/** Where Go can take the line: every view but the open one, the lists and the tags. */
function usePlaces(): GoTarget[] & { views: Map<string, SavedView>; lists: Map<string, string> } {
  const ui = useUI();
  const { allViews, lists, tasks } = useStore();
  const tags = useSuggestData().tags.filter((t) => t !== "needs-alex");
  return useMemo(() => {
    const shown = allViews.filter((v) => !pinOn(ui.route, v));
    const out: GoTarget[] = [
      ...shown.map((v) => ({ kind: "view" as const, name: v.name, href: pinHref(v) })),
      ...lists.map((l) => ({ kind: "list" as const, name: l.name, href: href("all", null, { q: `list:${l.id}` }) })),
      ...tags.map((t) => ({ kind: "tag" as const, name: t, href: href("all", null, { q: `#${t}` }) })),
    ];
    return Object.assign(out, { views: new Map(shown.map((v) => [v.name, v])), lists: new Map(lists.map((l) => [l.name, l.id])) });
  }, [allViews, lists, tasks, ui.route]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** The phone's header shows the sort as an icon only, so a sort other than the screen's own order also
 *  sits in the chip row, saying what it is, with an × back to the screen's order. */
function SortChip({ screen, note }: { screen: string; note?: string }) {
  const s = useSort(screen);
  if (isDefault(s)) return null;
  const Dir = s.desc ? ArrowDown : ArrowUp;
  return (
    <span data-testid="sort-chip" title={note} className="inline-flex h-10 shrink-0 items-center gap-1 rounded-full border border-line-strong pl-3 pr-1 text-[13px] text-fg-2">
      <Dir className="size-3.5" />
      <span>{SORT_LABEL[s.key]}, {DIRECTION_LABEL[s.key][s.desc ? 1 : 0].toLowerCase()}</span>
      <button type="button" aria-label="Back to this screen's own order" onClick={() => setSort(screen, DEFAULT_SORT)}
        className="grid size-8 place-items-center rounded-full text-fg-3 hover:text-fg"><X className="size-3.5" /></button>
    </span>
  );
}

/** What a screen shows when its filter hides everything it would list (`hidden` of them): says so, and
 *  the ways out. `fixed`: the screen has its own set (Today, Ready, Blocked), so a filter asking for
 *  done, resting or Claude's tasks is offered on Tasks, which can show them. */
export function FilterEmpty({ f, hidden, noun = "tasks", fixed, search = true }: { f: Filter; hidden: number; noun?: string; fixed?: boolean; search?: boolean }) {
  const { capture, readOnly } = useStore();
  const words = f.terms.filter((t) => t.key === "text" || t.key === "regex").map((t) => t.raw).join(" ");
  const link = "inline-flex h-9 items-center rounded-full border border-line-strong px-3.5 text-[13.5px] text-fg-2 hover:text-fg pointer-coarse:h-10";
  return (
    <div data-testid="filter-empty" className="grid gap-3 rounded-xl border border-dashed border-line-strong px-4 py-5 text-[14px] text-fg-3">
      <span className="flex items-center gap-3">
        <SearchX className="size-5 shrink-0" />
        {hidden > 0 ? `The filter hides ${hidden === 1 ? `the one ${noun.replace(/s$/, "")}` : `all ${hidden} ${noun}`} here.` : "Nothing matches the filter."}
      </span>
      <span className="flex flex-wrap gap-2">
        <button type="button" data-testid="filter-empty-clear" onClick={() => f.setQ("")} className={link}>Clear filter</button>
        {fixed && <a href={href("all", null, { q: f.q })} data-testid="filter-empty-tasks" className={link}>Open in Tasks</a>}
        {search && words && <button type="button" data-testid="filter-empty-search" onClick={() => f.setWide(true)} className={link}>Find everywhere for “{words}”</button>}
        {words && !readOnly && <button type="button" data-testid="find-add" onClick={() => { void capture(f.q.trim()).then((id) => { if (id) f.setQ(""); }); }} className={link}><Plus className="mr-1 size-4" />Add as a task</button>}
      </span>
    </div>
  );
}

// --- phone: the sheet, built from real values --------------------------------------------------------

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid gap-2">
      <h3 className="text-[12px] font-semibold text-fg-3">{title}</h3>
      <div className="flex flex-wrap gap-2">{children}</div>
    </section>
  );
}

function FilterSheet({ f, open, onOpenChange, count, noun, under, fixed, quick = [], lead, phone, items }: { f: Filter; open: boolean; onOpenChange: (o: boolean) => void; count: number; noun: string; under?: { id: string; title: string } | null; fixed?: boolean; quick?: Quick[]; lead?: ReactNode; phone: boolean; items?: boolean }) {
  const { lists, tasks } = useStore();
  const { sortHere } = useUI();
  const sortBy = phone ? sortHere.current : null;   // the phone header's Sort, folded in here (MTD-7ln4cv)
  const data = useSuggestData();
  const [raw, setRaw] = useState(f.q);
  const sent = useRef(f.q);
  useEffect(() => { if (f.q !== sent.current) { sent.current = f.q; setRaw(f.q); } }, [f.q]);
  useEffect(() => { if (open) { sent.current = f.q; setRaw(f.q); } }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const counts = useMemo(() => {
    if (!open || items) return new Map<string, number>();
    return new Map(lists.map((l) => [l.id, select(`list:${l.id}`, f.ctx).size]));
  }, [open, lists, f.ctx]);
  const tagCounts = useMemo(() => {
    const m = new Map<string, number>();
    if (open) for (const t of tasks) if (t.status === "open" && !t.archived && !t.chat) for (const g of t.tags) m.set(g, (m.get(g) ?? 0) + 1);
    return m;
  }, [open, tasks]);
  const set = (v: string) => { sent.current = v; setRaw(v); f.setQ(v); };
  const edit = (v: string) => { sent.current = v; setRaw(v); f.setQ(v, true); };
  const val = (key: "list" | "tag" | "who" | "p", v: string, label: string, n?: number) => (
    <Chip key={`${key}${v}`} on={hasValue(f.q, key, v)} onClick={() => set(toggleValue(f.q, key, v))}>{label}{n !== undefined && <span className="text-fg-3">{n}</span>}</Chip>
  );
  const one = (key: "due" | "every" | "est", rawTerm: string, label: string) => (
    <Chip key={rawTerm} on={hasTerm(f.q, rawTerm)} onClick={() => set(setKey(f.q, key, rawTerm))}>{label}</Chip>
  );
  const term = (rawTerm: string, label: string) => <Chip key={rawTerm} on={hasTerm(f.q, rawTerm)} onClick={() => set(toggleTerm(f.q, rawTerm))}>{label}</Chip>;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <SheetContent side={phone ? "bottom" : "right"} title="Filter" className={phone ? "max-h-[88vh]" : "w-[min(480px,88vw)] bg-overlay"}>
        <div className="flex h-14 shrink-0 items-center justify-between border-b border-line px-4">
          <span className="text-[16px] font-semibold text-fg">Filter <span data-testid="filter-sheet-count" className="ml-2 font-normal text-fg-3">{count} {count === 1 ? noun.replace(/s$/, "") : noun}</span></span>
          <span className="flex items-center gap-1">
            {f.q.trim() && <button type="button" onClick={() => set("")} className="h-10 rounded-md px-3 text-[14px] text-fg-2 hover:text-fg">Clear</button>}
            <SheetClose />
          </span>
        </div>
        <div className="grid gap-5 overflow-y-auto px-4 py-4" data-testid="filter-sheet">
          {sortBy && <div data-testid="sheet-sort"><Group title="Sort"><SortChips {...sortBy} Chip={Chip} /></Group></div>}
          {lead && <Group title="Show as">{lead}</Group>}
          {quick.length > 0 && <Group title="Quick">{quick.map((c) => <Chip key={c.raw} on={hasTerm(f.q, c.raw)} onClick={() => set(toggleTerm(f.q, c.raw, c.drop))} icon={c.icon}>{c.label}</Chip>)}</Group>}
          {under && <Group title="Under this">{term(`under:${under.id}`, under.title)}</Group>}
          {!items && <>
          <Group title="List">{lists.map((l) => val("list", l.id, l.name, counts.get(l.id)))}</Group>
          {data.tags.length > 0 && <Group title="Tags">{data.tags.map((t) => val("tag", t, `#${t}`, tagCounts.get(t)))}</Group>}
          <Group title="Who">{val("who", "me", "Me")}{val("who", "claude", "Claude")}{val("who", "housekeeper", "Housekeeper")}</Group>
          <Group title="When">{WHEN.map((w) => one("due", whenRaw(w, f.today), w.label))}</Group>
          <Group title="Repeats">{term("is:repeating", "Repeating")}{one("every", "every:<2w", "Every 2 weeks or less")}{one("every", "every:>1m", "Rarer than monthly")}</Group>
          <Group title="Priority">{val("p", "high", "Important")}{val("p", "low", "Someday")}</Group>
          <Group title="Time">{one("est", "est:<15", "15 min or less")}{one("est", "est:<30", "30 min or less")}</Group>
          {!fixed && <Group title="Show">{term("is:ready", "Ready")}{term("is:hidden", "Hidden and snoozed")}{term("is:any", "Done too")}</Group>}
          </>}
          <label className="grid gap-2">
            <span className="text-[12px] font-semibold text-fg-3">The filter, as text</span>
            <span className="flex h-12 items-center gap-2.5 rounded-xl border border-line bg-raised px-3.5 text-fg-3 focus-within:border-fg-4">
              <Search className="size-[18px] shrink-0" />
              <input value={raw} onChange={(e) => edit(e.target.value)} aria-label="Filter text" autoCapitalize="off" autoCorrect="off" spellCheck={false}
                placeholder={items ? "words, is:running, project:…" : "words, list:house, due:<2w"} className="h-full min-w-0 flex-1 bg-transparent text-[15px] text-fg outline-none placeholder:text-fg-3" />
              <RegexToggle q={raw} setQ={edit} />
            </span>
          </label>
        </div>
        <div className="shrink-0 border-t border-line p-3">
          <button type="button" onClick={() => onOpenChange(false)} className="h-12 w-full rounded-xl bg-fg text-[15px] font-semibold text-black">Show {count} {count === 1 ? noun.replace(/s$/, "") : noun}</button>
        </div>
      </SheetContent>
    </Dialog>
  );
}
