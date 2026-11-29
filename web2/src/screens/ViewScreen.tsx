import { ArrowDownUp, ArrowLeft, Check, ChevronRight, CircleCheck, ClipboardList, Clock3, Gamepad2, Hourglass, ListChecks, MessageCircle, PartyPopper, Plus, Repeat2, Sparkle, type LucideIcon } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { useStore } from "@/data/store";
import { usePebble } from "@/data/pebble";
import { AskRow, TicketRow, askItem, askKey, askOrder, ticketItem, workTickets } from "@/components/Pebble";
import { selectItems } from "@/lib/items";
import { ReplyBox } from "@/components/ReplyBox";
import { ProjectFront } from "@/components/ProjectFront";
import { UsageHeader } from "@/components/Usage";
import { shipped } from "@/data/builtins";
import { RowGroup, Row, SectionHeader } from "@/components/Row";
import { Button } from "@/components/ui/button";
import { TodayHeader } from "@/components/TodayHeader";
import { TodayTotal } from "@/components/Timing";
import { Everywhere } from "@/components/Everywhere";
import { Chip, FilterBar, FilterEmpty, useFilter } from "@/components/FilterBar";
import { listDefIcon, listIcon } from "@/components/Nav";
import { LayoutSwitch, SaveView, ViewChips } from "@/components/Views";
import { handOrdered, hidesChores, hidesSubtasks, indexById, outOfSight } from "@/data/selectors";
import { listName, listValue } from "@/data/lists";
import { useFold } from "@/lib/fold";
import { SORT_KEYS, isDefault, setSort, sortFromString } from "@/lib/sort";
import { dayOf, daysBetween, friendlyDay, longDate, shortDate, weekday } from "@/lib/dates";
import { countLine, evaluate, ownOrder, sectioned, type EngineResult } from "@/lib/engine";
import { Ctx, namesHidden, parse, select, type Term } from "@/lib/query";
import { termValue } from "@/lib/filter";
import { go, href, setParam } from "@/lib/router";
import { sortCmp } from "@/lib/sort";
import { useSort } from "@/lib/use-sort";
import { viewParams } from "@/lib/viewparams";
import { cn, plural } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { findView, type SavedView } from "@/data/views";
import { ScreenHeader } from "./ScreenHeader";
import { HiddenHere } from "@/components/PaneMenu";
import { fmtRef, sectionRef } from "@/lib/pane";
import { screenRefOf } from "@/lib/usePane";

/** What an empty view says puts something in it, and the one action that does (4.1 rule 8). */
/** Chips of the Tasks screen are terms (docs/design-calendar-filters.md 6.4). The one category axis (todo 8kmp): a top-level task tagged `fun` is play; every other one is a responsibility. */
const FUN_TAG = "fun";
const QUICK = [
  { label: "Repeating", raw: "is:repeating", icon: <Repeat2 /> },
  { label: "Claude", raw: "who:claude", icon: <Sparkle /> },
  { label: "Responsibilities", raw: `-#${FUN_TAG}`, drop: [`#${FUN_TAG}`], icon: <ClipboardList /> },
  { label: "Fun", raw: `#${FUN_TAG}`, drop: [`-#${FUN_TAG}`], icon: <Gamepad2 /> },
  { label: "Show done", raw: "is:any", icon: <Check /> },
];
const hasStatus = (terms: Term[]) => terms.some((t) => t.key === "is" && t.values.some((v) => ["open", "done", "any", "archived"].includes(v.toLowerCase())));

const EMPTY: Record<string, { icon: LucideIcon; text: string; action: { label: string; run: "capture" | "ready" } }> = {
  ready: { icon: CircleCheck, text: "Nothing is ready: everything is done, blocked, snoozed or Claude's.", action: { label: "Add a task", run: "capture" } },
  blocked: { icon: Hourglass, text: "Nothing is blocked or snoozed. A task comes here when it waits on another (Blocked by… in its menu) or is snoozed.", action: { label: "Open Ready", run: "ready" } },
  tasks: { icon: ListChecks, text: "Nothing here yet. What you type, say to Assistant or add to the Keep note shows up here.", action: { label: "Add a task", run: "capture" } },
  claude: { icon: Sparkle, text: "Nothing needs you and nothing is running. Claude's questions, results and tasks show up here.", action: { label: "Add a task for Claude", run: "capture" } },
  recent: { icon: Clock3, text: "Nothing added in the last 14 days. What you type here, say to Assistant or add to the Keep note shows up here.", action: { label: "Add a task", run: "capture" } },
};

/** Today's sections that are one folded line at the end that opens in place: upkeep (coffee maker parts, smoke alarms,
 *  filters) and the housekeeper's late chores (not Alex's). Their label ends with what the count means. */
const FOLDS: Record<string, string> = { Upkeep: "due", Housekeeper: "late" };
/** What each Today section looks like (4.1): the colour of its header, the words after it, and the test ids. */
const TODAY_HEAD: Record<string, { tone?: "late" | "today" | "accent"; sub?: string; testid?: string }> = {
  "Just added": { tone: "accent", sub: "newest first", testid: "just-added-section" },
  Important: { tone: "accent", testid: "important-section" },
  Overdue: { tone: "late" },
  "Due today": { tone: "today" },
  "Next up": { sub: "the coming week" },
  "No date": { sub: "newest first", testid: "undated-section" },
  Upkeep: { testid: "upkeep-fold" },
  Housekeeper: { testid: "housekeeper-fold" },
};
/** Today always draws this section, even empty (a short line of its own). */
const ALWAYS = "Due today";

/** The view record for `slug`: the server's, else the built-in as shipped (before /api/views has answered once). */
export function useView(slug: string): SavedView | undefined {
  const { allViews } = useStore();
  return allViews.find((v) => v.slug === slug) ?? shipped(slug);
}

/** The engine over the store's tasks and Claude runs (counts in the navigation use it too). */
export function useEngineCtx(fuzzy = false): Ctx {
  const { tasks, runs, now, folders, settings } = useStore();
  const today = dayOf(now);
  const hideChores = hidesChores(settings);   // Settings > Show chores (todo k030)
  const hideSubtasks = hidesSubtasks(settings);   // Settings > Show subtasks (todo 49fc)
  return useMemo(() => new Ctx(tasks, today, undefined, { fuzzy, runs, projects: folders, hideChores, hideSubtasks }), [tasks, today, runs, fuzzy, folders, hideChores, hideSubtasks]);
}

/** How many items a view lists (its pin's count), by the engine. */
export function useViewCount(slug: string): number {
  const v = useView(slug);
  const ctx = useEngineCtx();
  const { lists } = useStore();
  return useMemo(() => (v ? evaluate(v, ctx, { lists }).total : 0), [v, ctx, lists]);
}

/** One component draws a view record (docs/design-ground-up-ui.md 4.1): its sections (or its group), caps with
 *  "Show all", the focused section in the address, the count line, the empty state. Ready, Blocked and Recently added. */
const IS_HIDDEN = parse("is:hidden");

export function ViewScreen({ slug }: { slug: string }) {
  const { tasks, lists, views, allViews, unorder, online, now, markAllSeen, capture, isHiddenRef } = useStore();
  const ui = useUI();
  const pb = usePebble();
  const isTasks = slug === "tasks";
  // Alex's own list view opens on the Tasks screen (viewHref). One with sections is drawn as itself, sections and
  // all; else the Tasks record with the view's filter typed in (todo xpeq: Started today showed all of Tasks).
  const ownRec = isTasks ? sectioned(findView(views, ui.route.params.get("view"))) : undefined;
  const rec = useView(slug);
  const view = ownRec ?? rec;
  const isClaude = slug === "claude";
  const isToday = slug === "today";
  const [openFolds, setOpenFolds] = useState<Set<string>>(new Set());
  const sortKey = isTasks ? "everything" : slug;   // lib/sort's name for the Tasks screen (keyboard.ts reads it)
  const fold = useFold(useMemo(() => indexById(tasks), [tasks]));
  const f = useFilter();
  const ctx = useEngineCtx(true);
  const sort = useSort(sortKey);
  const p = viewParams(ui.route.params);
  // Claude: tickets are not tasks, so the Questions section (and a project's Tickets) are drawn from Pebble beside the engine's.
  const pseudoFocus = isClaude && (p.section === "questions" || p.section === "tickets") ? p.section : null;
  const r: EngineResult | null = useMemo(() => {
    if (!view) return null;
    return evaluate(view, ctx, { typed: f.terms, group: p.group, section: pseudoFocus ? null : p.section, lists, cmp: (s) => sortCmp(sort, tasks, ownOrder(view, s)) });
  }, [view, ctx, f.terms, p.group, p.section, pseudoFocus, lists, sort, tasks]);
  // F13: what Hide keeps out of this find. The same view and words with `is:hidden`, less what is already drawn (a hidden
  // task waiting on Alex shows anyway, F4) and less snoozed ones (`is:hidden` takes those too, but they are not Hide's).
  const hiddenMatch = useMemo(() => {
    if (!view || !r || !f.q.trim() || namesHidden(f.terms)) return [];
    const shown = new Set(r.sections.flatMap((s) => s.rows.map((x) => x.task.id)));
    const wide = evaluate(view, ctx, { typed: [...f.terms, ...IS_HIDDEN], group: p.group, section: pseudoFocus ? null : p.section, lists });
    const ids = new Set(wide.sections.flatMap((s) => s.rows.map((x) => x.task.id)));
    return [...ids].filter((id) => !shown.has(id) && outOfSight(ctx.byId.get(id)!, ctx.byId));
  }, [view, r, ctx, f.q, f.terms, p.group, p.section, pseudoFocus, lists]);
  const unfiltered = useMemo(() => (view && f.terms.length ? evaluate(view, ctx, { group: p.group, lists }).total : r?.total ?? 0), [view, ctx, f.terms.length, p.group, lists, r]);
  // Opening a saved view puts its sort on (docs/find-filter-sort.md); once per opening, so a sort picked
  // while it is open stays until "Update view" or another view.
  const viewName = ui.route.params.get("view");
  const applied = useRef<string | null>(null);
  useEffect(() => {
    if (!isTasks) return;
    const v = findView(views, viewName);
    if (!viewName) applied.current = null;
    else if (v && applied.current !== viewName) { applied.current = viewName; setSort("everything", sortFromString(v.sort)); }
  }, [isTasks, viewName, views]);
  const sorted = !isDefault(sort);
  const folded = useMemo(() => new Map((r?.sections ?? []).map((s) => [s.slug, isTasks ? fold.visible(s.shown) : s.shown.map((row) => ({ row, kids: false }))])),
    [r, isTasks, fold]); // eslint-disable-line react-hooks/exhaustive-deps
  // Hide on a section (design-panes F1): `section:<view>/<slug>`, the view being this screen's view ref (a saved view by
  // its name). A hidden section is not drawn, unless it is the one focused (its link opens it).
  const viewRefId = (() => { const v = screenRefOf(ui.route, allViews); return v.kind === "view" ? v.id : slug; })();
  const secRef = (s: { slug: string }) => sectionRef(viewRefId, s.slug);
  const hiddenSecs = useMemo(() => (r && !r.focused ? r.sections.filter((s) => isHiddenRef(fmtRef(sectionRef(viewRefId, s.slug)))) : []), [r, isHiddenRef, viewRefId]);
  const foldedAway = (s: { name: string; slug: string }) => isToday && !r?.focused && s.name in FOLDS && !openFolds.has(s.slug);
  // Today: the folded lines go after the other sections
  const ordered = useMemo(() => {
    if (pseudoFocus) return [];
    const shown = (r?.sections ?? []).filter((s) => !hiddenSecs.includes(s));
    return r && isToday && !r.focused ? [...shown.filter((s) => !(s.name in FOLDS)), ...shown.filter((s) => s.name in FOLDS)] : shown;
  }, [r, isToday, pseudoFocus, hiddenSecs]);
  ui.visibleIds.current = r ? ordered.filter((s) => !foldedAway(s)).flatMap((s) => (folded.get(s.slug) ?? []).map((x) => x.row.task.id)) : [];
  const phone = ui.layout === "phone";
  // The header's "N due, M this week": each section's own query over the view's filter and what is typed, whatever
  // an earlier section took (a task is listed once, but it is still due).
  const countOf = (name: string, typed: boolean) => {
    const q = view?.sections.find((x) => x.name === name)?.query;
    return q === undefined || !view ? 0 : select([...parse(view.query), ...(typed ? f.terms : []), ...parse(q)], ctx).size;
  };
  // Claude's questions and tickets (Pebble), narrowed to a project when the filter names one (`project:<folder>`)
  const projectTerm = isClaude ? termValue(f.q, "project") : null;
  const proj = projectTerm ? pb.view?.projects.find((x) => x.key.toLowerCase() === projectTerm.toLowerCase()) : undefined;
  const qSec = isClaude ? view?.sections.find((x) => parse(x.query).some((t) => t.key === "kind" && t.values.includes("ticket"))) : undefined;
  // Listed by the item engine (lib/items.ts): the section's own query (`kind:ticket is:question`) and what was typed (words,
  // project:, a status that leaves questions out); a section naming another kind stands apart from the view's task filter.
  const askAll = useMemo(() => (isClaude ? askOrder(pb.asks).map(askItem) : []), [isClaude, pb.asks]);
  const askTyped = isClaude ? selectItems(qSec?.query ?? "kind:ticket is:question", askAll, f.terms, f.today).map((x) => x.ask) : [];
  const tickets = proj ? selectItems("kind:ticket", workTickets(proj).map((t) => ticketItem(proj.key, t)), f.terms, f.today).map((x) => x.ticket) : [];
  if (!view || !r) return null;

  const focused = r.focused ? r.sections[0] : null;
  const focusName = focused ? focused.name : pseudoFocus === "questions" ? "Questions" : pseudoFocus === "tickets" ? "Tickets" : null;
  const askCap = qSec?.cap ?? 0;
  const askShown = pseudoFocus === "questions" || !askCap ? askTyped : askTyped.slice(0, askCap);
  const showAsks = isClaude && !focused && (!pseudoFocus || pseudoFocus === "questions") && askTyped.length > 0;
  const showTickets = isClaude && !focused && (!pseudoFocus || pseudoFocus === "tickets") && tickets.length > 0;
  const askIdx = qSec ? view.sections.indexOf(qSec) : -1;
  const askAtN = ordered.findIndex((s) => view.sections.findIndex((x) => x.name === s.name) > askIdx);
  const askAt = askAtN < 0 ? ordered.length : askAtN;
  const askBlock = showAsks ? (
    <section key="questions" data-testid="waiting-asks" data-section="questions">
      <SectionHeader title="Questions" count={askTyped.length} tone="today" right={askShown.length < askTyped.length ? (
        <button type="button" onClick={() => setParam("section", "questions")} data-testid="show-all" className="mb-0.5 text-[12.5px] text-fg-3 underline decoration-fg-4 underline-offset-2 hover:text-fg">Show all {askTyped.length}</button>) : undefined} />
      <RowGroup>{askShown.map((a) => <AskRow key={a.id} ask={a} />)}</RowGroup>
    </section>) : null;
  const ticketBlock = showTickets ? (
    <section key="tickets" data-testid="project-tickets" data-section="tickets">
      <SectionHeader title="Tickets" count={tickets.length} sub="Pebble" right={pseudoFocus !== "tickets" && tickets.length > 8 ? (
        <button type="button" onClick={() => setParam("section", "tickets")} data-testid="show-all" className="mb-0.5 text-[12.5px] text-fg-3 underline decoration-fg-4 underline-offset-2 hover:text-fg">Show all {tickets.length}</button>) : undefined} />
      <RowGroup>{(pseudoFocus === "tickets" ? tickets : tickets.slice(0, 8)).map((t) => <TicketRow key={t.id} p={proj!} t={t} />)}</RowGroup>
    </section>) : null;
  const claudeCount = () => {
    const parts = (r.focused ? r.sections : r.sections).map((s) => `${s.rows.length} ${s.name.toLowerCase()}`);
    if (askTyped.length && !r.focused) parts.splice(Math.max(0, askAt), 0, `${askTyped.length} ${askTyped.length === 1 ? "question" : "questions"}`);
    return parts.length ? parts.join(", ") : "nothing";
  };
  const named = view.sections.length > 0 || !!r.group;      // sections that have names worth a header
  // the when on a row is "added 2 h ago" when the list is in the order things were added
  const added = sort.key === "created" || (sort.key === "default" && slug === "recent");
  // and "edited 35 min ago" when it is in the order things last changed (todo 6rd5)
  const edited = sort.key === "modified";
  const empty = EMPTY[slug];
  const list = termValue(f.q, "list"), tag = termValue(f.q, "tag");
  const title = focusName ? focusName : isClaude && proj ? proj.name : isTasks ? (viewName && views.some((v) => v.name === viewName) ? viewName : list ? listName(list) : tag ? `#${tag}` : view.name) : view.name;
  // the detail's "Today, Overdue, 3 of 7" and advance (lib/advance.ts)
  const sectionIds = ordered.filter((x) => !foldedAway(x)).map((x) => ({ name: named ? x.name : "", ids: (folded.get(x.slug) ?? []).map((y) => y.row.task.id) }));
  if (isClaude) {   // a question is "<project>:<id>"; the engine's sections hold tasks
    if (showAsks) sectionIds.splice(askAt, 0, { name: "Questions", ids: askShown.map(askKey) });
    if (showTickets) sectionIds.push({ name: "Tickets", ids: tickets.map((t) => `${proj!.key}:${t.id}`) });
  }
  ui.listCtx.current = { screen: ui.route.screen, title, query: [view.query, f.q].map((x) => (x ?? "").trim()).filter(Boolean).join(" "), sections: sectionIds };
  const secRows = (name: string) => r.sections.find((s) => s.name === name)?.rows ?? [];
  const totalIds = isToday ? [...r.sections.filter((s) => ["Important", "Overdue", "Due today"].includes(s.name)).flatMap((s) => s.shown.map((x) => x.task.id))] : [];
  const oldestDue = secRows("Overdue").map((x) => x.task.due ?? "").filter(Boolean).sort()[0];
  const oldest = oldestDue ? -daysBetween(now, oldestDue) : 0;
  // Today's "Due today" is drawn even when empty, at its place among the sections
  const alwaysIdx = view.sections.findIndex((x) => x.name === ALWAYS);
  const alwaysOn = isToday && !focused && alwaysIdx >= 0 && !secRows(ALWAYS).length;
  const after = ordered.findIndex((s) => s.name in FOLDS || view.sections.findIndex((x) => x.name === s.name) > alwaysIdx);
  const alwaysAt = alwaysOn ? (after < 0 ? ordered.length : after) : -1;
  const alwaysBox = alwaysOn ? (
    <section key="always"><SectionHeader title={ALWAYS} count={0} tone="today" />
      <div className="flex items-center gap-3 rounded-xl border border-dashed border-line-strong px-4 py-5 text-[14px] text-fg-3">
        <PartyPopper className="size-5 text-fg-3" />{f.terms.length && countOf(ALWAYS, false) ? `The filter hides the ${countOf(ALWAYS, false)} due today.` : "Nothing else today."}
      </div>
    </section>) : null;
  const readAll = (name: string) => isClaude && name === "Unread";
  const act = () => (empty?.action.run === "ready" ? go("ready") : ui.focusCapture());

  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : "max-w-(--content-max) px-(--pad-x)")} data-testid="view" data-view={slug}>
      <ScreenHeader oneLine={!isTasks} sort={isTasks ? { screen: sortKey, fields: SORT_KEYS, defaultLabel: "Your order / due date", note: "Drag to reorder is off while sorted." } : isToday ? { screen: slug, defaultLabel: "Due date" } : { screen: slug }} title={title}
        sub={isToday && !focused ? <>{phone ? `${weekday(now)} ${shortDate(now)}` : longDate(now)}{!phone && <span data-testid="today-due" className="tnum">, {plural(countOf("Overdue", true) + countOf("Due today", true), "due", "due")}</span>}</> : <span data-testid="count-line">{isClaude ? claudeCount() : countLine(view, r)}</span>}
        {...(isClaude ? { right: (
          <span className="flex items-center gap-3">
            <a href={href("claude", null, { seg: "system" })} data-testid="claude-system" className="text-[13px] text-fg-3 hover:text-fg">System</a>
            <Button variant="secondary" size="sm" className="gap-1.5" data-testid="chat-with-claude" onClick={() => go("chat")}><MessageCircle />Chat with Claude</Button>
          </span>) } : {})}
        {...(isToday && !phone ? { right: <TodayTotal ids={totalIds} /> } : {})} />
      <div className={cn("grid grid-cols-1", phone ? "gap-3" : "gap-6")} {...(isTasks ? { "data-drop-scope": true } : {})}>
        {/* a project's page leads with its State, then what is in flight (MTD-r2d57p); its tickets and jobs follow */}
        {isClaude && proj && !focusName && <ProjectFront key={proj.key} project={proj.key} path={proj.path} />}
        <FilterBar f={f} count={r.total} total={isTasks && hasStatus(f.terms) ? undefined : unfiltered} sort={{ screen: sortKey }} fixed={!isTasks} quiet hiddenMatch={hiddenMatch}
          {...(isTasks ? { quick: QUICK, sort: { screen: sortKey, note: "Drag to reorder is off while sorted." },
            lead: <><LayoutSwitch f={f} /><Chip on={false} onClick={() => go("recent", null, f.q.trim() ? { q: f.q } : undefined)} icon={<Clock3 />} data-testid="recent-chip">Recent</Chip><SaveView f={f} sort={sortKey} /><ViewChips className="mx-0 flex-wrap overflow-visible px-0 pb-0" /></> } : {})} />
        {f.wide ? <Everywhere q={f.q} onAdd={(text) => { void capture(text).then((id) => { if (id) f.setQ(""); }); }} /> : <>
        {focusName && (
          <button type="button" onClick={() => setParam("section", null)} data-testid="section-back"
            className="-mt-1 inline-flex items-center gap-1.5 justify-self-start rounded-lg py-1 text-[13.5px] text-fg-3 hover:text-fg">
            <ArrowLeft className="size-4" />All of {view.name}
          </button>
        )}
        {view.header === "week" && !focused && <TodayHeader phone={phone} />}
        {view.header === "usage" && !focusName && <UsageHeader className="-mt-2" />}
        {isClaude && proj && !focusName && (
          <ReplyBox label={`Give to Claude in ${proj.name}`} offlineOk placeholder={`Say what Claude should do in ${proj.name}…`}
            footer={<>Starts a Claude task in this project's folder; it shows here.</>}
            onSend={(text) => capture(text, { assignee: "claude", cwd: proj.path }).then((id) => id !== false)} />
        )}
        {ordered.map((s, i) => {
          const th = isToday ? TODAY_HEAD[s.name] : undefined;
          const foldLabel = foldedAway(s) || (isToday && !focused && s.name in FOLDS);
          if (foldLabel) {
            const open = openFolds.has(s.slug);
            return (
              <section key={s.slug} data-testid={th?.testid ?? "view-section"} data-section={s.slug}>
                <button type="button" aria-expanded={open} onClick={() => setOpenFolds((o) => { const n = new Set(o); if (n.has(s.slug)) n.delete(s.slug); else n.add(s.slug); return n; })}
                  className="flex h-11 w-full items-center gap-2 rounded-xl px-1 text-left text-[13.5px] text-fg-3 hover:text-fg-2">
                  <ChevronRight className={cn("size-4 shrink-0 transition-transform duration-150", open && "rotate-90")} />
                  <span>{s.name}, {s.rows.length} {FOLDS[s.name]}</span>
                </button>
                {open && <RowGroup>{s.rows.map((x) => <Row key={x.task.id} task={x.task} context={x.context} depth={x.depth} plain dragDay />)}</RowGroup>}
              </section>
            );
          }
          const more = s.rows.length - s.shown.length;
          const rows = folded.get(s.slug) ?? [];
          const dropList = isTasks && r.group === "list" ? s.query.match(/^list:"(.*)"$/)?.[1] ?? null : null;
          const hand = dropList !== null && handOrdered(s.rows.filter((x) => x.depth === 0).map((x) => x.task));
          const listDef = dropList !== null ? lists.find((l) => l.id === dropList) : undefined;
          const Icon = dropList !== null ? (listDef ? listDefIcon(listDef) : listIcon(dropList)) : null;   // a project list: its folder icon (UI 20)
          const head = named && !focused && (
            <SectionHeader refv={secRef(s)} title={s.name} count={isTasks ? s.rows.filter((x) => x.depth === 0).length : s.rows.length} tone={th?.tone}
              sub={s.name === "Overdue" && oldest > 1 ? `oldest ${oldest} days` : th?.sub} right={(more > 0 || hand || Icon || readAll(s.name)) ? (
              <span className="mb-0.5 flex items-center gap-3">
                {hand && online && !sorted && (
                  <button type="button" data-write onClick={() => unorder(null, listValue(dropList!))} title="Drop your order: sort this list by due date again"
                    className="inline-flex items-center gap-1 text-[12.5px] text-fg-3 hover:text-fg">
                    <ArrowDownUp className="size-3.5" />Your order <span className="underline decoration-fg-4 underline-offset-2">sort by due</span>
                  </button>
                )}
                {readAll(s.name) && (
                  <button type="button" data-testid="mark-all-read" onClick={markAllSeen} className="-my-2 h-10 rounded-md px-2.5 text-[13px] text-fg-2 hover:bg-white/[0.06] hover:text-fg">Mark all read</button>
                )}
                {more > 0 && (
                  <button type="button" onClick={() => setParam("section", s.slug)} data-testid="show-all"
                    className="text-[12.5px] text-fg-3 underline decoration-fg-4 underline-offset-2 hover:text-fg">Show all {s.rows.length}</button>
                )}
                {Icon && <Icon className="size-4 text-fg-4" />}
              </span>
            ) : undefined} />
          );
          const todayRow = (x: EngineResult["sections"][number]["rows"][number], more?: object) => (
            <Row key={x.task.id} task={x.task} context={x.context} depth={x.depth} plain dragDay added={s.name === "Just added" || added} edited={edited} {...more} />
          );
          // the phone's Next up: a line for each day, in date order
          const byDay = isToday && phone && s.name === "Next up" ? [...new Set(rows.map((x) => dayOf(x.row.task.due!)))].sort().map((d) => ({ day: d, rows: rows.filter((x) => dayOf(x.row.task.due!) === d) })) : null;
          return (
            <Fragment key={s.slug}>
              {i === alwaysAt && alwaysBox}
              {i === askAt && askBlock}
              <section data-testid={th?.testid ?? "view-section"} data-section={s.slug} {...(dropList !== null ? { "data-list-group": dropList } : {})}>
                {dropList !== null ? <div data-drop-list={dropList} className="rounded-lg">{head}</div> : head}
                <RowGroup>
                  {byDay ? byDay.map((d) => (
                    <div key={d.day} data-testid="next-day" className="[&>*+*]:border-t [&>*+*]:border-line">
                      <div className="bg-canvas/60 px-4 pb-0.5 pt-1.5 text-[12px] font-medium text-fg-3">{friendlyDay(d.day, now) === weekday(d.day) ? weekday(d.day, true) : friendlyDay(d.day, now)} <span className="ml-2 normal-case tracking-normal text-fg-4">{shortDate(d.day)}</span></div>
                      {d.rows.map(({ row: x }) => todayRow(x, { showDue: false }))}
                    </div>
                  )) : rows.map(({ row: x, kids }) => isToday ? todayRow(x) : (
                    <Row key={x.task.id} task={x.task} context={x.context} depth={x.depth} showList={r.group !== "list"} added={added} edited={edited}
                      {...(isTasks ? { lines: 3 as const, drag: !x.task.archived && !sorted, fold: kids ? { open: fold.isOpen(x.task), toggle: () => fold.toggle(x.task) } : null } : {})} />
                  ))}
                  {isToday && s.name === "Just added" && !focused && (
                    <a href={href("recent")} data-testid="just-added-recent" className="flex h-11 w-full items-center gap-2 px-4 text-left text-[13.5px] text-fg-3 hover:text-fg-2">
                      <ChevronRight className="size-4 shrink-0" />All recently added, Claude jobs too
                    </a>
                  )}
                </RowGroup>
                {isToday && s.name === "No date" && !focused && (
                  <a href={href("all")} data-testid="today-everything" className="flex h-11 items-center gap-2 px-1 text-[13.5px] text-fg-3 hover:text-fg-2">
                    <ChevronRight className="size-4 shrink-0" />All tasks, by list
                  </a>
                )}
              </section>
            </Fragment>
          );
        })}
        {alwaysAt === ordered.length && alwaysBox}
        {askAt === ordered.length && askBlock}
        {ticketBlock}
        <HiddenHere names={hiddenSecs.map((s) => s.name)} />
        {!r.sections.length && !(isToday && !focused) && !showAsks && !showTickets && !pseudoFocus && (f.terms.length && unfiltered ? <FilterEmpty f={f} hidden={isTasks && hasStatus(f.terms) ? 0 : unfiltered} fixed={!isTasks} search={!isTasks} /> : (
          <div className="grid gap-3 rounded-xl border border-dashed border-line-strong px-4 py-5 text-[14px] text-fg-3" data-testid="view-empty">
            <span className="flex items-center gap-3">{empty ? <empty.icon className="size-5 shrink-0 text-fg-3" /> : null}{empty?.text ?? `Nothing in ${view.name}.`}</span>
            {empty && (
              <button type="button" onClick={act} data-testid="view-empty-action"
                className="inline-flex h-9 items-center gap-1.5 justify-self-start rounded-full border border-line-strong px-3.5 text-[13.5px] text-fg-2 hover:text-fg pointer-coarse:h-10">
                {empty.action.run === "capture" && <Plus className="size-4" />}{empty.action.label}
              </button>
            )}
          </div>
        ))}
        {isToday && !focused && f.terms.length > 0 && !r.sections.length && unfiltered > 0 && <FilterEmpty f={f} hidden={unfiltered} fixed />}
        {isClaude && !proj && (
          <div className="flex justify-center">
            <Button variant="ghost" size="sm" onClick={ui.focusCapture} data-testid="give-claude-job"><Sparkle />Add a task for Claude</Button>
          </div>
        )}
        </>}
      </div>
    </div>
  );
}
