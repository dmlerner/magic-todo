// The Pebble view on the Claude tab (MTD-sdk845): Ask Alex tickets in "Waiting on you", grouped by
// project, each with its full description (Markdown), the recommended answer as one tap and a
// free-text answer; and "Projects", every project's other open tickets. A ticket or question opens in the
// detail frame every item uses (UI 9, docs/design-ground-up-ui.md 4.4 and 4.8; `?pt=<project>:<id>`): a page
// under 1200 px, the pane beside the list from 1200 px. Data: data/pebble.tsx. Design: docs/design-v2/README.md
// "Decided in MTD-sdk845".
import { Ban, Check, ChevronDown, ChevronRight, CircleDashed, CircleDot, Eye, FolderGit2, MessageCircle, MessageCircleQuestion, MessageSquare, Undo2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useTabTitle } from "@/lib/use-tab-title";
import { ITEM } from "@/lib/tabtitle";
import { PaneMenu } from "@/components/PaneMenu";
import { DetailBar, Frame, isPage } from "@/components/Frame";
import { FindCtx, useItemFindPage } from "@/components/ItemFind";
import { holds, keeps, narrows } from "@/lib/itemfind";
import { answerComposer } from "@/lib/composer";
import { askTitle, usePebble } from "@/data/pebble";
import { useStore } from "@/data/store";
import type { PebbleAsk, PebbleProject, PebbleTicket } from "@/data/types";
import { Pill } from "@/components/badges";
import { InDoc, MarkdownViewer } from "@/components/MarkdownViewer";
import { OlderSays, RestOfResult, ResultCard } from "@/components/Thread";
import { DetailsFold, SummaryCard, detailsHint } from "@/components/Summary";
import { summary } from "@/lib/summary";
import { ReplyBox } from "@/components/ReplyBox";
import { useChatInPlace } from "@/components/ChatAbout";
import { QuoteChip, rememberChatMode, storedChatMode, TaskChats, useItemChat } from "@/components/TaskChats";
import { chatComposer, chatModeAtOpen } from "@/lib/composer";
import { runFor } from "@/data/selectors";
import { ItemRow, RowGroup, SectionHeader } from "@/components/Row";
import type { Item } from "@/lib/items";
import { ago, isoTime } from "@/lib/dates";
import { go, type Screen } from "@/lib/router";
import { filterTickets, sortTickets } from "@/lib/ticketfind";
import { FilterBar, FilterEmpty, useFilter, type Quick } from "@/components/FilterBar";
import type { SortKey } from "@/lib/sort";
import { useSort } from "@/lib/use-sort";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

const FOLD_KEY = "mt2.pebbleFold";
const OPEN_BY_DEFAULT = 6; // ask groups up to this size start unfolded
import { PANE_PARAM } from "@/lib/router";
export { PANE_PARAM }; // the ticket in the desktop detail pane: "<project key>:<id>"
import { PROJECT_PARAM } from "@/lib/claudeaddress";
export { PROJECT_PARAM }; // #/claude?project=<key> opens the Claude view narrowed to that project

/** Whether the project page was opened from inside the app, so its Back can go back (else: the Claude tab). */
export const projectNav = { fromApp: false };
export function openProject(key: string) {
  projectNav.fromApp = true;
  go("claude", null, { [PROJECT_PARAM]: key });
}

/** pb's UTC timestamps as the app's local "YYYY-MM-DDTHH:MM:SS". */
export const pbTime = (s: string | null) => (s ? isoTime(new Date(s)) : null);

function loadFolds(): Record<string, boolean> {
  try { return JSON.parse(localStorage.getItem(FOLD_KEY) ?? "{}"); } catch { return {}; }
}

/** Open/closed per group, remembered on this device; `dflt` when never touched. */
function useFold(id: string, dflt: boolean): [boolean, () => void] {
  const [open, setOpen] = useState(() => loadFolds()[id] ?? dflt);
  return [open, () => {
    const next = !open;
    setOpen(next);
    try { localStorage.setItem(FOLD_KEY, JSON.stringify({ ...loadFolds(), [id]: next })); } catch { /* best-effort */ }
  }];
}

/** A ticket opens in the detail frame (`?pt=`), on every layout. */
export function openTicket(screen: Screen, params: URLSearchParams, value: string | null) {
  const q = Object.fromEntries(params);
  if (value) q[PANE_PARAM] = value; else delete q[PANE_PARAM];
  go(screen, null, q);
}

function useTicketOpen(project: string, id: string): { active: boolean; show: () => void } {
  const ui = useUI();
  const value = `${project}:${id}`;
  return { active: ui.route.params.get(PANE_PARAM) === value, show: () => openTicket(ui.route.screen, ui.route.params, value) };
}

/** "<project key>:<id>": a question's place in the list and in `?pt=`. */
export const askKey = (a: PebbleAsk) => `${a.project.key}:${a.id}`;

/** The questions in the order the Questions list draws them: projects with the newest question first, each
 *  project's by priority, newest first. Answered ones are left out (they have left the list: advance). */
export function askOrder(asks: PebbleAsk[]): PebbleAsk[] {
  return askGroups(asks).flatMap((g) => g.asks).filter((a) => a.answered === undefined);
}

function askGroups(asks: PebbleAsk[]): { p: PebbleProject; asks: PebbleAsk[] }[] {
  const by = new Map<string, { p: PebbleProject; asks: PebbleAsk[] }>();
  for (const a of asks) {
    const g = by.get(a.project.key) ?? { p: a.project, asks: [] };
    g.asks.push(a);
    by.set(a.project.key, g);
  }
  const newest = (a: PebbleAsk) => a.status_changed ?? a.created ?? "";
  const latest = (as: PebbleAsk[]) => as.map(newest).sort().pop() ?? "";
  const groups = [...by.values()];
  for (const g of groups) g.asks.sort((a, b) => (a.priority ?? 9) - (b.priority ?? 9) || newest(b).localeCompare(newest(a)));
  groups.sort((a, b) => latest(b.asks).localeCompare(latest(a.asks)));
  return groups;
}

function Chevron({ open, side }: { open: boolean; side?: boolean }) {
  return <ChevronDown className={cn("size-4 shrink-0 text-fg-3 transition-transform duration-200", (!open || side) && "-rotate-90")} />;
}

/** A project's name, where it lives, and how many tickets of each kind; the header of its group.
 *  Tapping the name opens the project's page (give Claude a job there, see all its tickets: todo
 *  task c382); the chevron on the right folds the group. */
function ProjectHead({ p, open, toggle, right, testid }: { p: PebbleProject; open: boolean; toggle: () => void; right: ReactNode; testid: string }) {
  return (
    <>
    <div data-testid={testid} data-project={p.key} className="flex min-h-[52px] w-full items-stretch">
      <button type="button" onClick={() => openProject(p.key)} data-testid="open-project-page" aria-label={`Open ${p.name}`}
        className="flex min-w-0 flex-1 items-center gap-3 py-2 pl-4 pr-1 text-left transition-colors hover:bg-[#101013]">
        <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-well text-fg-2"><FolderGit2 className="size-[17px]" /></span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-1 text-[15px] font-medium text-fg"><span className="truncate">{p.name}</span><ChevronRight className="size-3.5 shrink-0 text-fg-4" /></span>
          <span className="block truncate font-mono text-[11.5px] text-fg-3">{p.rel}</span>
        </span>
        <span className="flex shrink-0 items-center gap-1.5">{right}</span>
      </button>
      <button type="button" onClick={toggle} aria-expanded={open} aria-label={open ? `Fold ${p.name}` : `Unfold ${p.name}`} data-testid="fold"
        className="grid w-12 shrink-0 place-items-center transition-colors hover:bg-[#101013]">
        <Chevron open={open} />
      </button>
    </div>
    {p.write_error && <div role="alert" data-testid="write-error" className="px-4 pb-2.5 text-[13px] text-fg-2">Couldn't save your reply: {p.write_error.text}</div>}
    </>
  );
}

/** Older comments shown as gist lines before "N earlier" folds the rest away. */
const OLDER_SHOWN = 5;

/** A ticket's comments by the brief rule (UI 17b, docs/design-skimmable-output.md 2.2): the newest as its brief (gist;
 *  for you, next, changed open; the other parts folded by heading), each older one as its gist line that opens on a
 *  tap. Oldest first, as a conversation reads, so the brief is last, nearest the answer box. */
function Comments({ t, summarized }: { t: PebbleTicket; summarized?: boolean }) {
  const { now } = useStore();
  const [more, setAll] = useState(false);
  const find = useContext(FindCtx);
  // find inside the ticket (UI 13b): earlier comments holding a match open; part: and has:file narrow them
  // (a comment carries no author, so from: leaves them alone)
  const narrow = narrows(find) ? { ...find!, from: null } : null;
  const list = narrow ? t.comments.filter((c) => keeps(narrow, "claude", c.text)) : t.comments;
  if (!t.comments.length) return null;
  const newest = list[list.length - 1];
  const older = list.slice(0, -1);
  const all = more || older.slice(0, -OLDER_SHOWN).some((c) => holds(c.text, find));
  const shown = all ? older : older.slice(-OLDER_SHOWN);
  const when = (c: { time: string | null }) => (c.time ? pbTime(c.time) ?? undefined : undefined);
  return (
    <div className="mt-4 grid min-w-0 grid-cols-[minmax(0,1fr)] gap-1" data-testid="pebble-comments">
      <div className="flex items-center gap-1.5 text-[12px] font-semibold text-fg-3"><MessageSquare className="size-3.5" />Comments<span className="tnum">{t.comments.length}</span></div>
      {narrow && !list.length && <p className="text-[14px] text-fg-3" data-testid="find-none">No comment matches.</p>}
      {!all && older.length > OLDER_SHOWN && (
        <button type="button" onClick={() => setAll(true)} data-testid="comments-earlier" className="w-fit min-h-9 text-[13px] text-fg-3 underline decoration-fg-4 underline-offset-4 hover:text-fg">{older.length - OLDER_SHOWN} earlier</button>
      )}
      {shown.map((c, i) => <div key={i} className="min-w-0" data-testid="pebble-comment" data-folded=""><OlderSays text={c.text} at={when(c)} /></div>)}
      {newest && (
        <div className="mt-1 min-w-0" data-testid="pebble-comment" data-newest="">
          {/* summarized: the newest leads the page as its card (TicketPane); here only the rest of it */}
          {summarized && !find?.parts.length ? <RestOfResult text={newest.text} />
            : <ResultCard text={newest.text} only={find?.parts.length ? find.parts : undefined} />}
          {newest.time && <div className="mt-0.5 text-[11.5px] text-fg-3 tnum">{ago(pbTime(newest.time)!, now)}</div>}
        </div>
      )}
    </div>
  );
}

/** An ask answered from here: what was sent, with Take back while no session has picked it up. (The answer
 *  box itself is the frame's pinned composer: TicketPane.) */
function AskAnswer({ ask }: { ask: PebbleAsk }) {
  const { online } = useStore();
  const readOnly = !online; // tickets live in Pebble, through the server
  const pb = usePebble();
  return (
      <div className="mt-4 flex flex-wrap items-center gap-2 rounded-lg bg-well px-3 py-2.5 text-[13.5px] text-fg-2" data-testid="ask-answered">
        <Check className="size-4 shrink-0 text-accent" />
        <span className="min-w-0 flex-1">
          <span className="mr-1.5 text-fg">Replied</span>{ask.status === "open" ? "reopened for the next task" : ask.status === "in_progress" ? "Claude is on it" : "sending…"}
          <span className="mt-0.5 block text-fg-3 [overflow-wrap:anywhere]">“{ask.answered}”</span>
        </span>
        {ask.status === "open" && !readOnly && (
          <button type="button" onClick={() => void pb.unanswer(ask)} className="inline-flex h-9 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium text-fg-2 hover:bg-white/[0.06] hover:text-fg"><Undo2 className="size-3.5" />Take back</button>
        )}
        <button type="button" onClick={() => pb.dismiss(ask)} aria-label="Hide" className="grid size-9 place-items-center rounded-lg text-fg-3 hover:bg-white/[0.06] hover:text-fg"><X className="size-4" /></button>
      </div>
  );
}

// --- Waiting on you: Ask Alex -------------------------------------------------------------

/** A question as an item (lib/items.ts): kind ticket, is:question, its project. */
export const askItem = (a: PebbleAsk): Item & { ask: PebbleAsk } => ({
  kind: "ticket", id: askKey(a), title: a.title, words: `${a.id} ${a.recommended ?? ""}`, time: pbTime(a.status_changed ?? a.created) ?? "",
  project: a.project.key, question: true, open: true, ask: a,
});

/** A question (design 4.3): the amber `?` glyph, the question, its recommended answer (or what it waits on) as the
 *  second line, its age as the when. Tap opens it in the detail frame with "Answer…". */
export function AskRow({ ask }: { ask: PebbleAsk }) {
  const { now } = useStore();
  const pane = useTicketOpen(ask.project.key, ask.id);
  const [title, after] = askTitle(ask.title);
  const when = pbTime(ask.status_changed ?? ask.created);
  const done = ask.answered !== undefined;
  const waits = [after, ...ask.blocked_by].filter(Boolean).join(", ");
  return (
    <ItemRow kind="ticket" id={askKey(ask)} testid="ask" data={{ ticket: ask.id, question: true }} active={pane.active} onOpen={pane.show}
      glyph={done ? <Check className="text-accent" strokeWidth={2.6} aria-label="Replied" /> : <MessageCircleQuestion className="text-today" aria-label="Question" />}
      title={title} dim={done}
      second={<>
        {done ? <span className="text-fg-2">Replied</span>
          : ask.recommended ? <span className="min-w-0 truncate">Recommended: <span className="text-fg-2">{ask.recommended}</span></span>
          : <span className="font-mono text-[11.5px]">{ask.id}</span>}
        {waits && <span className="truncate text-fg-2">after {waits}</span>}
      </>}
      when={when ? ago(when, now) : null} whenTone={done ? undefined : "today"} />
  );
}

function AskGroup({ p, asks }: { p: PebbleProject; asks: PebbleAsk[] }) {
  const [open, toggle] = useFold(`ask:${p.key}`, asks.length <= OPEN_BY_DEFAULT);
  const waiting = asks.filter((a) => a.answered === undefined).length;
  return (
    <RowGroup>
      <ProjectHead p={p} open={open} toggle={toggle} testid="ask-group"
        right={waiting > 0 ? <Pill tone="today">{waiting} {waiting === 1 ? "question" : "questions"}</Pill> : <Pill tone="accent">replied</Pill>} />
      {open && asks.map((a) => <AskRow key={a.id} ask={a} />)}
    </RowGroup>
  );
}

/** The Ask Alex groups for "Waiting on you": projects with the newest question first. */
export function AskGroups() {
  const { asks: every } = usePebble();
  const { isHiddenRef } = useStore();
  // Hide never swallows a question for Alex: a hidden ask that is still waiting on him stays (the backend does the same for tasks).
  const asks = every.filter((a) => a.answered === undefined || !isHiddenRef(`ticket:${askKey(a).replace("/", ":")}`));
  if (!asks.length) return null;
  return <>{askGroups(asks).map((g) => <AskGroup key={g.p.key} p={g.p} asks={g.asks} />)}</>;
}

// --- Projects: the rest of the tickets -----------------------------------------------------

const STATUS_ORDER = { in_progress: 0, open: 1, blocked: 2 } as const;
/** A project's tickets other than its asks: going first, then open, then blocked; by priority, newest first. */
export const workTickets = (p: PebbleProject) => p.tickets.filter((t) => !t.ask)
  .sort((a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status] || (a.priority ?? 9) - (b.priority ?? 9) || (b.status_changed ?? "").localeCompare(a.status_changed ?? ""));

function StatusIcon({ t }: { t: PebbleTicket }) {
  if (t.status === "in_progress") return <CircleDot className="size-4 text-claude" aria-label="In progress" />;
  if (t.status === "blocked") return /^watch\b/i.test(t.title) ? <Eye className="size-4 text-fg-3" aria-label="Watching" /> : <Ban className="size-4 text-fg-3" aria-label="Blocked" />;
  return <CircleDashed className="size-4 text-fg-3" aria-label="Open" />;
}

function statusWord(t: PebbleTicket): string {
  if (t.ask) return "needs you";
  if (t.status === "in_progress") return "in progress";
  if (t.status === "blocked") return /^watch\b/i.test(t.title) ? "watching" : "blocked";
  return "open";
}

/** A ticket as an item (lib/items.ts): kind ticket, its project; open unless closed. */
export const ticketItem = (projectKey: string, t: PebbleTicket): Item & { ticket: PebbleTicket } => ({
  kind: "ticket", id: `${projectKey}:${t.id}`, title: t.title, words: t.id, time: pbTime(t.status_changed ?? t.created) ?? "",
  project: projectKey, question: t.ask, open: true, ticket: t,   // the app is sent open tickets only
});

/** A ticket (design 4.3): its status glyph, the title, the id and what it waits on as the second line, its age as the
 *  when; a P0/P1 is Important (`!`). Tap opens it in the detail frame. */
export function TicketRow({ p, t }: { p: PebbleProject; t: PebbleTicket }) {
  const { now } = useStore();
  const pane = useTicketOpen(p.key, t.id);
  const when = pbTime(t.status_changed ?? t.created);
  const high = t.priority != null && t.priority <= 1;
  return (
    <ItemRow kind="ticket" id={`${p.key}:${t.id}`} testid="ticket" data={{ ticket: t.id, status: t.status }} active={pane.active} onOpen={pane.show} lines={1}
      glyph={<StatusIcon t={t} />}
      title={<span className={cn(high && "font-semibold before:mr-1 before:font-extrabold before:content-['!']", t.status === "blocked" && "text-fg-2")}>{t.title}</span>}
      second={<>
        <span className="font-mono text-[11.5px]">{t.id}</span>
        {t.status === "in_progress" && <span className="text-fg-2">in progress</span>}
        {t.blocked_by.length > 0 && <span className="truncate">after {t.blocked_by.join(", ")}</span>}
      </>}
      when={when ? ago(when, now) : null} />
  );
}

function ProjectGroup({ p, tickets, found }: { p: PebbleProject; tickets: PebbleTicket[]; found?: boolean }) {
  const [unfolded, toggleKept] = useFold(`proj:${p.key}`, false);
  // A find shows its matches unfolded (folding one then lasts only while finding); clearing it brings the kept fold back.
  const [shut, setShut] = useState(false);
  const open = found ? !shut : unfolded;
  const toggle = found ? () => setShut(!shut) : toggleKept;
  const c = p.counts;
  return (
    <div className="min-w-0">
    <RowGroup>
      <ProjectHead p={p} open={open} toggle={toggle} testid="project-group" right={<>
        {c.in_progress > 0 && <Pill tone="claude">{c.in_progress} going</Pill>}
        {c.open > 0 && <Pill>{c.open} open</Pill>}
        {c.blocked - c.asks > 0 && <Pill className="max-sm:hidden">{c.blocked - c.asks} blocked</Pill>}
      </>} />
      {open && tickets.map((t) => <TicketRow key={t.id} p={p} t={t} />)}
      {open && p.error && <div className="px-4 py-3 text-[13px] text-fg-2">{p.error}</div>}
      {open && !tickets.length && !p.error && (
        <div className="px-4 py-3 text-[13.5px] text-fg-3">{!p.loaded ? "Reading tickets…" : p.counts.asks ? "Only questions for you: they are under Needs you." : "Nothing open."}{p.hidden && " Hidden from this tab (Settings)."}</div>
      )}
    </RowGroup>
    </div>
  );
}

/** The System page's header sort, over the tickets inside each project (MTD-i3hy0d). */
export const TICKET_SORT = { screen: "tickets", fields: ["priority", "created", "modified", "title"] as SortKey[], defaultLabel: "In progress, then priority" };
const TICKET_QUICK: Quick[] = [
  { label: "In progress", raw: "is:running", drop: ["-is:running"] }, { label: "Not started", raw: "-is:running", drop: ["is:running"] },
  { label: "Blocked", raw: "is:blocked" }, { label: "Important", raw: "p:high" },
];

/** "Projects": each project with open work, the busiest first; tickets open in place (or in the
 *  detail pane on a desktop). */
export function ProjectsSection() {
  const { view, refresh } = usePebble();
  // The find line (MTD-9w4hc1, MTD-i3hy0d): the shared FilterBar, opened from the header's Find. Words narrow the
  // tickets (lib/ticketfind.ts), terms (project:, is:running, p:high) filter them; its text is `q` in the address
  // (#/claude?seg=system&q=...), like every list's, so Back and reload keep it. The header's Sort orders each
  // project's tickets.
  const { route } = useUI();
  const f = useFilter();
  const sort = useSort(TICKET_SORT.screen);
  const { isHiddenRef } = useStore();
  if (!view) return null;
  const shown = view.projects.filter((p) => !p.hidden);
  const all = shown
    .map((p) => ({ p, tickets: workTickets(p).filter((t) => !isHiddenRef(`ticket:${p.key}:${t.id}`)) }))
    .filter((r) => r.tickets.length || r.p.error)
    .sort((a, b) => b.p.counts.in_progress - a.p.counts.in_progress || b.tickets.length - a.tickets.length || a.p.name.localeCompare(b.p.name));
  const finding = f.terms.length > 0;
  const rows = filterTickets(all, f.terms, f.today).map((r) => ({ ...r, tickets: sortTickets(r.tickets, sort) }));
  const idle = shown.length - all.length;
  const total = all.reduce((n, r) => n + r.tickets.length, 0);
  const found = rows.reduce((n, r) => n + r.tickets.length, 0);
  return (
    <section data-testid="projects">
      <SectionHeader title="Projects" count={all.length} sub={`${total} open tickets, Pebble`}
        right={view.loading || view.refreshing ? <span className="text-[12.5px] text-fg-3 shimmer-text">Reading tickets…</span>
          : <button type="button" onClick={refresh} className="-my-2 h-9 rounded-md px-2 text-[12.5px] text-fg-3 hover:bg-white/[0.06] hover:text-fg">Rescan</button>} />
      <FilterBar f={f} count={found} total={total} noun="tickets" quick={TICKET_QUICK} items quiet sort={TICKET_SORT} className="mb-2.5"
        onOpen={() => { const r = rows[0]; if (!r?.tickets[0]) return false; openTicket(route.screen, route.params, `${r.p.key}:${r.tickets[0].id}`); return true; }} />
      {view.loading && !all.length ? (
        <div className="grid gap-2">{[0, 1, 2].map((i) => <div key={i} className="h-[52px] bg-well animate-pulse" />)}</div>
      ) : finding && !rows.length ? (
        <FilterEmpty f={f} hidden={total} noun="tickets" />
      ) : (
        <div className="grid gap-2.5">
          {rows.map((r) => <ProjectGroup key={r.p.key} p={r.p} tickets={r.tickets} found={finding} />)}
          {idle > 0 && !finding && <p className="px-1 text-[12.5px] text-fg-3">{idle} more {idle === 1 ? "project has" : "projects have"} nothing open. Settings lists them all.</p>}
        </div>
      )}
    </section>
  );
}

// --- the detail frame ----------------------------------------------------------------------

/** A ticket or question in the detail frame (UI 9): the bar (where it was opened from and its place there,
 *  previous and next), its title and status (header), project and priority (properties), the description
 *  (notes), the comments and the answer sent (conversation); a question's answer box is the pinned composer,
 *  "Answer…", with the recommended answer above it as one tap (4.8). A page under 1200 px, the pane from
 *  1200 px (App.tsx). */
export function TicketPane({ value, onClose }: { value: string; onClose: () => void }) {
  const { view, asks, answer } = usePebble();
  const { now, online, readOnly, runs, activityFor } = useStore();
  const ui = useUI();
  const i = value.lastIndexOf(":");
  const [key, id] = [value.slice(0, i), value.slice(i + 1)];
  const p = view?.projects.find((x) => x.key === key);
  const ask = asks.find((a) => a.project.key === key && a.id === id);
  const t: PebbleTicket | undefined = ask ?? p?.tickets.find((x) => x.id === id);
  const [title, after] = t?.ask || ask ? askTitle(t!.title) : [t?.title ?? "", null];
  const when = pbTime(t?.status_changed ?? t?.created ?? null);
  useTabTitle(title || id, ITEM);
  // Chat about this ticket, in place (docs/design-panes.md F10, as a task's page does in 7.2): its chats (`chat.ticket`)
  // are a Chats part here, and the composer's chat mode talks to the newest one; the Chat button, Shift+C and selected
  // text (quoted) turn it on. A question's answer box gives way to it while it is on; "×" brings the box back.
  const path = p?.path ?? ask?.project.path ?? "";
  const tc = useItemChat(value, { ticket: { project: path, id, title: t?.title } });
  // chat mode is remembered per ticket for this app session, so it outlives the pane (todo jxsx, as a task's page)
  const [chatMode, setChatModeNow] = useState(() => storedChatMode(value) ?? false);
  const setChatMode = (on: boolean) => { rememberChatMode(value, on); setChatModeNow(on); };
  const [focusN, setFocusN] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  // nothing stored for this ticket: open in chat mode when Alex just spoke in its newest chat (chatModeAtOpen, as a
  // task's page does); chats arrive after the pane draws, so decide once per ticket when the first one is there
  const decided = useRef<string | null>(null);
  useEffect(() => {
    const st = storedChatMode(value);
    setChatModeNow(st ?? false);
    decided.current = st === undefined ? null : value;
  }, [value]);
  const newest = tc.chats[0];
  useEffect(() => {
    if (decided.current === value || !newest) return;
    decided.current = value;
    if (chatModeAtOpen(undefined, newest.chat?.said || newest.created, null, Date.now())) setChatModeNow(true);
  }, [value, newest]);
  useEffect(() => { if (focusN) box.current?.querySelector("textarea")?.focus(); }, [focusN]);
  const enterChat = (fresh = false) => { if (fresh) tc.startNew(); setChatMode(true); setFocusN((n) => n + 1); };
  useChatInPlace((on) => {
    if (on.ticket !== value || !t || !path || readOnly) return false;
    if (on.quote !== undefined) tc.setQuote(on.quote);
    enterChat();
    return true;
  });
  const leaveChat = () => { setChatMode(false); tc.setQuote(null); };
  const cc = chatMode && !readOnly ? chatComposer(tc.active ? runFor(runs, tc.active.id) : undefined, { online, readOnly, canReply: tc.active ? activityFor(tc.active.id)?.can_reply : undefined, incognito: false }) : null;
  // the answer box's Chat button: what is typed goes to this ticket's chat; nothing typed just turns chat mode on
  const chat = async (m: string) => { enterChat(); return m ? tc.send(m) : true; };
  const page = isPage(ui.layout);
  const scroller = useRef<HTMLDivElement>(null);
  const find = useItemFindPage(value, scroller, page);
  const c = ask && ask.answered === undefined && online ? answerComposer(ask.id) : null;
  // summary first (MTD-cymbmm): the newest comment leads as a card, the rest of it and the older comments wait
  // under one Details. Not on an unanswered question: there the description is the question and stays first.
  const unanswered = !!t && (!!ask || !!t.ask) && ask?.answered === undefined;
  const lead = t && !unanswered ? t.comments[t.comments.length - 1] : undefined;
  const leadRest = useMemo(() => (lead ? summary(lead.text).rest : []), [lead]);
  const where = (
    <div className="flex min-w-0 flex-1 items-center gap-1.5 px-1 text-[13.5px] text-fg-3">
      <FolderGit2 className="size-4 shrink-0" />
      <span className="truncate">{p?.name ?? ask?.project.name ?? key}</span>
      <span className="truncate font-mono text-[11.5px] text-fg-4">{p?.rel ?? ask?.project.rel}</span>
    </div>
  );
  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas" data-testid="ticket-pane" data-ticket={id} data-chat-ticket={t ? value : undefined}>
      <DetailBar id={value} where={where} onClose={onClose} onFind={find.show}
        menu={t && <>
          <Button variant="ghost" size="icon" aria-label="Chat about this" title="Chat about this (⇧C)" data-testid="ticket-chat" onClick={() => enterChat()}><MessageCircle /></Button>
          <PaneMenu refv={{ kind: "ticket", id: value }} noHide={unanswered} />
        </>} />
      {find.bar}
      {!t ? (
        <div className="grid flex-1 place-items-center p-8 text-center text-[14px] text-fg-3">{view ? `${id} isn’t open any more in ${key}.` : "Loading…"}</div>
      ) : <>
        <FindCtx.Provider value={find.f}><InDoc base={p ? { project: p.key, path: "" } : null}><div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
          <div className={cn("mx-auto grid w-full max-w-(--page-max) grid-cols-1 gap-6", page && ui.layout === "phone" ? "px-(--pad-x) pb-6 pt-4" : "px-(--pad-x) pb-12 pt-6")}>
            <Frame frame="ticket" parts={{
              header: <h1 className="text-[22px] font-semibold leading-[29px] tracking-[-0.015em] text-fg">{title}</h1>,
              properties: <>
                <div className="-mt-2 flex flex-wrap items-center gap-2 text-[12.5px] text-fg-3" data-testid="ticket-props">
                  <span className="font-mono text-[12px] text-fg-2">{t.id}</span>
                  <Pill tone={ask && ask.answered === undefined ? "today" : t.status === "in_progress" ? "claude" : "neutral"}>{ask?.answered !== undefined ? "replied" : statusWord(t)}</Pill>
                  {t.priority != null && <span className="text-[11.5px] tnum">P{t.priority}</span>}
                  {when && <span className="tnum">{ago(when, now)}</span>}
                  {after && <span>after {after}</span>}
                  {t.blocked_by.length > 0 && <span>after {t.blocked_by.join(", ")}</span>}
                </div>
                {lead && <SummaryCard text={lead.text} title={`${t.id}: newest comment`} at={lead.time ? pbTime(lead.time) ?? undefined : undefined} />}
              </>,
              notes: <div data-testid="ask-body">{t.description
                ? <MarkdownViewer breaks title={title} className="text-[15px] leading-[23px] text-fg-2 [&_strong]:text-fg">{t.description}</MarkdownViewer>
                : <p className="text-[14px] text-fg-3">{t.ask ? "No description; the title is the question." : "No description."}</p>}</div>,
              conversation: (t.comments.length > 0 || ask?.answered !== undefined) && <>
                {lead ? <>
                  {(leadRest.length > 0 || t.comments.length > 1) && (
                    <DetailsFold text={t.comments.map((x) => x.text).join("\n")}
                      hint={detailsHint([...leadRest.map((x) => x.title), t.comments.length > 1 && `${t.comments.length - 1} earlier ${t.comments.length === 2 ? "comment" : "comments"}`])}>
                      <Comments t={t} summarized />
                    </DetailsFold>
                  )}
                </> : <Comments t={t} />}
                {ask && ask.answered !== undefined && <AskAnswer key={ask.id} ask={ask} />}
              </>,
              chats: path && <TaskChats about={value} tc={tc} onNew={() => enterChat(true)} />,
            }} />
          </div>
        </div></InDoc></FindCtx.Provider>
        {cc ? (
          <div ref={box} data-testid="composer" data-mode={cc.mode} className={cn("shrink-0 border-t border-line bg-canvas/95 backdrop-blur-xl", ui.layout === "phone" ? "px-3 pb-[max(10px,env(safe-area-inset-bottom))] pt-2.5" : "px-5 pb-3 pt-3")}>
            <div className="mx-auto mb-1.5 flex w-full max-w-(--page-max)">
              <span className="inline-flex h-7 items-center gap-1 rounded-full bg-well pl-2.5 pr-1 text-[13px] text-fg-2" data-testid="chat-mode">
                <MessageCircle className="size-3.5 text-claude" />Chat about this ticket
                <button type="button" aria-label="Stop chatting about this ticket" data-testid="chat-mode-off" onClick={leaveChat}
                  className="grid size-5 place-items-center rounded-full text-fg-3 hover:bg-white/[0.08] hover:text-fg"><X className="size-3.5" /></button>
              </span>
            </div>
            {tc.quote && <QuoteChip quote={tc.quote} onClear={() => tc.setQuote(null)} />}
            <ReplyBox key={`chat:${value}`} variant="pinned" className="mx-auto w-full max-w-(--page-max)" label={cc.label} offlineOk={cc.offlineOk}
              placeholder={tc.active ? cc.placeholder : "Ask Claude about this ticket…"} onSend={(text) => tc.send(text)} />
          </div>
        ) : c && ask && (
          <div data-testid="composer" data-mode={c.mode} className={cn("shrink-0 border-t border-line bg-canvas/95 backdrop-blur-xl", ui.layout === "phone" ? "px-3 pb-[max(10px,env(safe-area-inset-bottom))] pt-2.5" : "px-5 pb-3 pt-3")}>
            {tc.chats.length > 0 && !readOnly && (
              // the pane shows a chat, so say where Send goes when it is not that chat (todo jxsx)
              <div className="mx-auto mb-1.5 flex w-full max-w-(--page-max)">
                <span className="inline-flex h-7 items-center gap-1.5 rounded-full bg-well pl-2.5 pr-1 text-[13px] text-fg-2" data-testid="task-mode">
                  To the ticket, not the chat
                  <button type="button" data-testid="chat-mode-on" onClick={() => enterChat()}
                    className="inline-flex h-5 items-center gap-1 rounded-full px-1.5 text-claude hover:bg-white/[0.08]"><MessageCircle className="size-3.5" />Chat instead</button>
                </span>
              </div>
            )}
            <ReplyBox key={ask.id} variant="pinned" className="mx-auto w-full max-w-(--page-max)" label={c.label} placeholder={c.placeholder} autoFocus={!page}
              suggestion={ask.recommended ?? undefined} footer={ui.layout === "phone" ? undefined : <>A comment in {ask.project.name}’s Pebble; the ticket reopens for its next task. Or chat it through first.</>}
              onChat={chat} onSend={(text) => { ui.arm(value); return answer(ask, text === ask.recommended ? `Go with your recommended default: ${text}` : text); }} />
          </div>
        )}
      </>}
    </div>
  );
}
