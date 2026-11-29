import { Briefcase, Bug, Car, ChevronRight, LayoutList, FolderClosed, FolderGit2, FolderOpen, Hammer, HeartPulse, EyeOff, History as HistoryIcon, Home, Inbox, MoreHorizontal, PanelLeftClose, PanelLeftOpen, Plus, Search, Settings, ShoppingCart, Users, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { useStore } from "@/data/store";
import { INBOX } from "@/data/lists";
import type { ListDef } from "@/data/types";
import { claudeGroups, hidesChores, hidesSubtasks, indexById, isShown, todayGroups } from "@/data/selectors";
import { useViewCount } from "@/screens/ViewScreen";
import type { SavedView } from "@/data/views";
import { BAR_PINS, PRIMARY_PINS, chordMap, pinHref, pinIcon, pinOn } from "@/lib/pins";
import { useNavLists, useNavMore, useNavTags } from "@/lib/prefs";
import { useSidebarFolded } from "@/lib/usePane";
import { href } from "@/lib/router";
import { isOnly, termValue } from "@/lib/filter";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { DashLink, quotaAlarm, UsageMini } from "./Usage";
import { SideTree, useListTree } from "./ListTree";

// Lists are free-form names, so the icon is picked by name; anything else is a folder.
const LIST_ICON: [RegExp, LucideIcon][] = [
  [/^inbox$/, Inbox], [/house|home|clean|chore/, Home], [/health|medical|doctor|meds/, HeartPulse], [/errand|car/, Car],
  [/family|friends|people/, Users], [/project|diy|build/, Hammer], [/work|job/, Briefcase], [/shop|grocer/, ShoppingCart],
];
export const listIcon = (id: string | null): LucideIcon => {
  const k = (id || INBOX).toLowerCase();
  return LIST_ICON.find(([re]) => re.test(k))?.[1] ?? FolderClosed;
};

/** A list's icon: a project's (a list with a folder, UI 20), else by its name. */
export const listDefIcon = (l: ListDef): LucideIcon => (l.folder ? FolderGit2 : listIcon(l.id));

export function useCounts() {
  const { tasks, runs, now, settings } = useStore();
  const g = todayGroups(tasks, now, hidesChores(settings), hidesSubtasks(settings));
  const c = claudeGroups(runs);
  const ready = useViewCount("ready"), blocked = useViewCount("blocked");   // the views' own counts (lib/engine.ts)
  return {
    ready,
    blocked,
    due: g.overdue.length + g.today.length,
    overdue: g.overdue.length,
    running: c.running.length,
    unread: c.unread, // finished jobs not seen yet: a lime dot
    waiting: c.waiting.length, // jobs handed back; Pebble questions are counted on the Claude tab itself
    quota: quotaAlarm(settings?.usage), // the week's Claude quota is on track to run out (Usage.tsx)
  };
}

/** The live/offline dot and where the data comes from. */
export function ConnDot({ className, dotOnly }: { className?: string; /** Only the dot, the words as its tooltip. */ dotOnly?: boolean }) {
  const { conn, snapshotAt, transport, waiting } = useStore();
  const n = `${waiting} change${waiting === 1 ? "" : "s"}`;
  const at = snapshotAt ? new Date(snapshotAt) : null;
  const hm = at ? `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}` : "";
  const [dot, text] = conn === "live" ? ["bg-accent shadow-[0_0_8px_var(--color-accent)]", waiting ? `Live, sending ${n}…` : `Live, ${location.host}${transport === "poll" ? ", polling" : ""}`]
    : conn === "offline" ? ["bg-late", waiting ? `Offline, ${n} waiting` : `Offline, list from ${hm || "never"}`]
    : conn === "login" ? ["bg-today", "Not signed in"] : ["bg-fg-4 animate-pulse-dot", "Connecting…"];
  if (dotOnly) return <span className={className} title={text} aria-label={text} data-testid="conn-dot"><span className={cn("size-1.5 rounded-full", dot)} /></span>;
  return <div className={cn("flex items-center gap-2 text-[12px] text-fg-3", className)}><span className={cn("size-1.5 shrink-0 rounded-full", dot)} /><span className="truncate">{text}</span></div>;
}

/** A pin's badge: the count of the section its view names (Today: overdue and due; Claude: needs you), a dot for unread. */
function TabBadge({ slug, counts }: { slug: string; counts: ReturnType<typeof useCounts> }) {
  const screen = slug;
  if (screen === "today" && counts.due)
    return <span className={cn("absolute -right-2.5 -top-1.5 grid h-[18px] min-w-[18px] place-items-center rounded-full px-1 text-[11px] font-semibold leading-none tnum", "bg-white/[0.12] text-fg-2")}>{counts.due}</span>;
  if (screen === "ready" && counts.ready)
    return <span className="absolute -right-2.5 -top-1.5 grid h-[18px] min-w-[18px] place-items-center rounded-full bg-white/[0.12] px-1 text-[11px] font-semibold leading-none text-fg-2 tnum">{counts.ready}</span>;
  if (screen === "blocked" && counts.blocked)
    return <span className="absolute -right-2.5 -top-1.5 grid h-[18px] min-w-[18px] place-items-center rounded-full bg-white/[0.12] px-1 text-[11px] font-semibold leading-none text-fg-2 tnum">{counts.blocked}</span>;
  if (screen === "claude" && (counts.waiting || counts.unread))
    return (
      <>
        {counts.waiting > 0 && <span data-testid="claude-badge" className="absolute -right-2.5 -top-1.5 grid h-[18px] min-w-[18px] place-items-center rounded-full bg-white/[0.12] px-1 text-[11px] font-semibold leading-none text-fg-2 tnum">{counts.waiting}</span>}
        {counts.unread > 0 && <span data-testid="claude-unread-dot" aria-label={`${counts.unread} finished, unread`} className={cn("absolute size-2.5 rounded-full bg-accent ring-2 ring-canvas", counts.waiting ? "-bottom-0.5 -right-1" : "-right-1.5 -top-1")} />}
      </>
    );
  if (screen === "claude" && counts.quota)
    return <span data-testid="claude-quota-dot" aria-label="Claude quota on track to run out this week" className="absolute -right-1.5 -top-1 grid size-3.5 place-items-center rounded-full bg-late text-[10px] font-bold leading-none text-black ring-2 ring-canvas">!</span>;
  if (screen === "claude" && counts.running)
    return <span className="absolute -right-0.5 -top-0.5 size-2 rounded-full bg-claude animate-pulse-dot" />;
  return null;
}

/** Phone: bottom bar. The first four pins (Today, Tasks, Claude, Chats as shipped) and the + (the capture sheet).
 *  Browse (the title, the find button, a pull down) has the rest; Settings, Search and the tools are there too. */
export function BottomTabs() {
  const ui = useUI();
  const { pins } = useStore();
  const counts = useCounts();
  const slot = "group flex flex-col items-center justify-center gap-0.5";
  const bar = pins.slice(0, BAR_PINS);
  return (
    <nav className="safe-bottom border-t border-line bg-canvas/95 backdrop-blur-xl" aria-label="Main" data-testid="pin-bar">
      <div className="grid h-14" style={{ gridTemplateColumns: `repeat(${bar.length + 1}, minmax(0, 1fr))` }}>
        {bar.map((v) => {
          const on = pinOn(ui.route, v, true), Icon = pinIcon(v);
          return (
            <a key={v.name} href={pinHref(v)} aria-current={on ? "page" : undefined} className={slot} data-testid={v.slug === "chats" ? "nav-chats" : "nav-pin"}>
              <span className={cn("relative grid h-7 w-14 place-items-center rounded-full transition-colors", on ? "bg-white/[0.09] text-fg" : "text-fg-3")}>
                <Icon className="size-[22px]" strokeWidth={on ? 2.2 : 1.8} fill={v.slug === "claude" && on ? "currentColor" : "none"} />
                {v.builtin && <TabBadge slug={v.slug} counts={counts} />}
              </span>
              <span className={cn("max-w-full truncate text-[11px] font-medium leading-none", on ? "text-fg" : "text-fg-3")}>{v.name}</span>
            </a>
          );
        })}
        <button type="button" data-track="new-task" onClick={() => ui.setCaptureOpen(true)} aria-label="Add" data-write className="grid place-items-center">
          <span data-primary className="grid size-12 place-items-center rounded-full bg-accent text-accent-ink shadow-[0_6px_20px_-6px_rgba(200,241,105,0.55)] transition-transform active:scale-90"><Plus className="size-6" strokeWidth={2.6} /></span>
        </button>
      </div>
    </nav>
  );
}

/** Tablet: left rail. The button that hides it, the first pins as icons, then More (Browse: every place), Find,
 *  Projects, Report and Settings. Hidden (`[` or its button, remembered as the desktop's folded sidebar is,
 *  `pane:sidebar` hidden in ref_state for the tablet layout) it leaves RailStrip. */
export function Rail() {
  const ui = useUI();
  const { pins } = useStore();
  const counts = useCounts();
  const [, setFolded] = useSidebarFolded();
  const btn = (on: boolean) => cn("grid size-12 place-items-center rounded-full hover:bg-white/[0.06] hover:text-fg", on ? "bg-white/[0.09] text-fg" : "text-fg-3");
  return (
    <nav className="flex h-full w-[84px] shrink-0 flex-col items-center gap-1 overflow-y-auto border-r border-line bg-canvas py-4" aria-label="Main" data-testid="pin-rail">
      <button type="button" onClick={() => setFolded(true)} title="Hide the rail ([)" aria-label="Hide the rail" data-testid="rail-fold"
        className="mb-3 grid size-10 place-items-center rounded-lg text-fg-3 hover:bg-white/[0.06] hover:text-fg"><PanelLeftClose className="size-[20px]" /></button>
      {pins.slice(0, PRIMARY_PINS).map((v) => {
        const on = pinOn(ui.route, v, true), Icon = pinIcon(v);
        return (
          <a key={v.name} href={pinHref(v)} aria-current={on ? "page" : undefined} className="flex w-full flex-col items-center gap-1 py-2" data-testid={v.slug === "chats" ? "nav-chats" : "nav-pin"}>
            <span className={cn("relative grid h-9 w-14 place-items-center rounded-full transition-colors", on ? "bg-white/[0.09] text-fg" : "text-fg-3 hover:text-fg-2")}>
              <Icon className="size-[22px]" strokeWidth={on ? 2.2 : 1.8} fill={v.slug === "claude" && on ? "currentColor" : "none"} />
              {v.builtin && <TabBadge slug={v.slug} counts={counts} />}
            </span>
            <span className={cn("max-w-full truncate px-1 text-[11px] font-medium", on ? "text-fg" : "text-fg-3")}>{v.name}</span>
          </a>
        );
      })}
      <button type="button" onClick={() => ui.setBrowse(true)} className={cn("mt-auto", btn(false))} aria-label="More: every place" title="More: every place" data-testid="rail-browse">
        <LayoutList className="size-[22px]" />
      </button>
      <button type="button" onClick={ui.focusSearch} className={btn(false)} aria-label="Find" data-testid="rail-find">
        <Search className="size-[22px]" />
      </button>
      <a href={href("projects")} aria-current={ui.route.screen === "projects" ? "page" : undefined} className={btn(ui.route.screen === "projects")} aria-label="Projects" data-testid="rail-projects">
        <FolderOpen className="size-[22px]" />
      </a>
      <button type="button" onClick={() => ui.setReport(true)} className={btn(false)} aria-label="Report a bug" data-testid="rail-report">
        <Bug className="size-[22px]" />
      </button>
      <a href={href("settings")} aria-current={ui.route.screen === "settings" ? "page" : undefined} className={btn(ui.route.screen === "settings")} aria-label="Settings">
        <Settings className="size-[22px]" />
      </a>
    </nav>
  );
}

/** Tablet, the rail hidden: a thin strip that brings it back, with a dot when Claude needs Alex or has news. */
export function RailStrip() {
  const [, setFolded] = useSidebarFolded();
  const counts = useCounts();
  const news = counts.waiting > 0 || counts.unread > 0 || counts.quota;
  return (
    <button type="button" onClick={() => setFolded(false)} title="Show the rail ([)" aria-label="Show the rail" data-testid="rail-show"
      className="relative flex h-full w-10 shrink-0 flex-col items-center border-r border-line bg-canvas pt-5 text-fg-3 hover:bg-white/[0.03] hover:text-fg">
      <PanelLeftOpen className="size-[20px]" />
      {news && <span data-testid="rail-strip-dot" className="mt-3 size-2 rounded-full bg-accent" />}
    </button>
  );
}

export function AppMark({ className }: { className?: string }) {
  return (
    <span className={cn("grid size-9 place-items-center rounded-[11px] border border-line-strong bg-raised", className)}>
      <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="var(--color-accent)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="12" cy="12" r="8.5" />
        <path d="M8.3 12.2l2.5 2.5 5-5.2" />
      </svg>
    </span>
  );
}

function SideLink({ to, icon: Icon, label, count, on, k, drop }: { to: string; icon: LucideIcon; label: string; count?: number | string; tone?: "late" | "claude" | "today"; on: boolean; k?: string; drop?: string }) {
  return (
    <a href={to} aria-current={on ? "page" : undefined} data-drop-list={drop}
      className={cn("group flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-[14px] transition-colors", on ? "bg-white/[0.08] text-fg" : "text-fg-2 hover:bg-white/[0.04] hover:text-fg")}>
      <Icon className={cn("size-[17px] shrink-0", on ? "text-fg" : "text-fg-3")} />
      <span className="flex-1 truncate">{label}</span>
      {k && <span className="hidden font-mono text-[10.5px] text-fg-4 group-hover:inline">{k}</span>}
      {count !== undefined && count !== 0 && (
        <span className="text-[12.5px] text-fg-3 tnum">{count}</span>
      )}
    </a>
  );
}

/** What a pin's count says (the section its view names), for the sidebar. */
export function pinCount(v: SavedView, c: ReturnType<typeof useCounts>, open: number): { count?: number | string; tone?: "late" | "claude" | "today" } {
  if (!v.builtin) return {};
  switch (v.slug) {
    case "today": return { count: c.due, tone: c.overdue ? "late" : "today" };
    case "tasks": return { count: open };
    case "claude": return { count: c.waiting ? `${c.waiting} need you` : c.unread ? `${c.unread} new` : c.running, tone: c.waiting ? "today" : "claude" };
    case "ready": return { count: c.ready };
    case "blocked": return { count: c.blocked };
    default: return {};
  }
}

/** A folding heading in the sidebar (More, Lists, Tags): the chevron says it opens. */
function Fold({ label, open, onToggle, count, testid, children }: { label: string; open: boolean; onToggle: () => void; count?: number; testid: string; children: ReactNode }) {
  return (
    <div data-testid={testid} data-open={open || undefined}>
      <button type="button" aria-expanded={open} onClick={onToggle}
        className="group flex h-8 w-full items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-medium text-fg-3 hover:text-fg-2">
        <ChevronRight className={cn("size-3.5 shrink-0 transition-transform duration-150", open && "rotate-90")} />
        <span className="flex-1 truncate text-left">{label}</span>
        {!open && count !== undefined && count > 0 && <span className="text-[12px] text-fg-4 tnum">{count}</span>}
      </button>
      {open && children}
    </div>
  );
}

/** Desktop: the nav pane (docs/design-declutter.md). The first few pins at full weight, then "More" (the other pins,
 *  folded), Lists and Tags (each folds), and one quiet footer line. No find box: the screen's own Find (`/`) is the
 *  one Find, and it goes to places too. Folds to an icon rail with `[` or the button by the name. */
export function Sidebar() {
  const ui = useUI();
  const { tasks, lists, now, pins, settings, refStates } = useStore();
  const tree = useListTree();
  const hiddenN = refStates.filter((r) => r.hidden && !r.scope).length;
  const counts = useCounts();
  const chords = chordMap(pins);
  const [, setFolded] = useSidebarFolded();
  const [moreOpen, setMoreOpen] = useNavMore();
  const [listsOpen, setListsOpen] = useNavLists();
  const [tagsOpen, setTagsOpen] = useNavTags();
  const q = ui.route.screen === "all" ? ui.route.params.get("q") ?? "" : "";
  const listParam = isOnly(q, "list:" + (termValue(q, "list") ?? "")) ? termValue(q, "list") : null;
  const tagParam = isOnly(q, "#" + (termValue(q, "tag") ?? "")) ? termValue(q, "tag") : null;
  const byId = indexById(tasks);
  const open = tasks.filter((t) => !t.parent && !t.chat && isShown(t, byId, now));
  const tags = [...new Set(tasks.filter((t) => !t.archived).flatMap((t) => t.tags).filter((t) => !t.startsWith("model:") && t !== "needs-alex"))].sort();
  const primary = pins.slice(0, PRIMARY_PINS), rest = pins.slice(PRIMARY_PINS);
  // the open place is never folded away: its fold shows while it is open
  const restOn = rest.some((v) => pinOn(ui.route, v)) || ui.route.screen === "history" || ui.route.screen === "files" || ui.route.screen === "hidden";
  const link = (v: SavedView) => {
    const chord = v.key && chords.get(v.key) === v ? v.key : "";
    const c = pinCount(v, counts, open.length);
    return <SideLink key={v.name} to={pinHref(v)} icon={pinIcon(v)} label={v.name} count={c.count} tone={c.tone} on={pinOn(ui.route, v)} k={chord ? `G ${chord.toUpperCase()}` : undefined} />;
  };
  const alarm = quotaAlarm(settings?.usage);

  return (
    <nav className="flex h-full w-full flex-col bg-canvas" aria-label="Main" data-testid="sidebar">
      <div className="flex h-14 items-center gap-2.5 pl-4 pr-2">
        <AppMark className="size-8 rounded-[10px]" />
        <span className="flex-1 truncate text-[15px] font-semibold tracking-[-0.01em] text-fg">Magic to-do</span>
        <button type="button" onClick={() => setFolded(true)} title="Hide the sidebar ([)" aria-label="Hide the sidebar" data-testid="sidebar-fold"
          className="grid size-8 place-items-center rounded-lg text-fg-3 hover:bg-white/[0.06] hover:text-fg"><PanelLeftClose className="size-[18px]" /></button>
      </div>
      <div className="flex-1 overflow-y-auto px-3 pb-4">
        <div className="grid grid-cols-1 gap-0.5 pb-1 pt-1" data-testid="sidebar-pins">
          {primary.map(link)}
          <SideLink to={href("projects")} icon={FolderOpen} label="Projects" on={ui.route.screen === "projects"} />
        </div>
        <div className="grid gap-1 pt-2">
          <Fold label="More" open={moreOpen || restOn} onToggle={() => setMoreOpen(!(moreOpen || restOn))} testid="sidebar-more">
            <div className="grid grid-cols-1 gap-0.5 pb-1" data-testid="sidebar-more-pins">
              {rest.map(link)}
              {!rest.some((v) => v.builtin && v.slug === "history") && <SideLink to={href("history")} icon={HistoryIcon} label="History" on={ui.route.screen === "history"} />}
              {(hiddenN > 0 || ui.route.screen === "hidden") && <SideLink to={href("hidden")} icon={EyeOff} label="Hidden" count={hiddenN || undefined} on={ui.route.screen === "hidden"} />}
              <DashLink className="h-9 px-2.5" />
            </div>
          </Fold>
          {lists.length > 0 && (
            <Fold label="Lists" open={listsOpen || !!listParam || tree.here.length > 0} onToggle={() => setListsOpen(!(listsOpen || !!listParam || tree.here.length > 0))} count={tree.plain.length + tree.nodes.length} testid="sidebar-lists">
              <div className="grid grid-cols-1 gap-0.5 pb-1">
                {tree.plain.map((l) => (
                  <SideLink key={l.id} to={href("all", null, { q: `list:${l.id}` })} icon={listDefIcon(l)} label={l.name} count={l.count} on={listParam === l.id} drop={l.id} />
                ))}
              </div>
              {tree.nodes.length > 0 && <div className="grid grid-cols-1 gap-px border-t border-line pb-1 pt-1" data-testid="sidebar-tree"><SideTree nodes={tree.nodes} t={tree} /></div>}
              <button type="button" onClick={() => tree.setAll(!tree.all)} data-testid="sidebar-tree-all"
                className="h-7 w-full rounded-lg px-2.5 text-left text-[12px] text-fg-4 hover:text-fg-2 pointer-coarse:h-10">{tree.all ? "Hide empty folders" : "Show empty folders"}</button>
            </Fold>
          )}
          {tags.length > 0 && (
            <Fold label="Tags" open={tagsOpen || !!tagParam} onToggle={() => setTagsOpen(!(tagsOpen || !!tagParam))} count={tags.length} testid="sidebar-tags">
              <div className="flex flex-wrap gap-1.5 px-1.5 pb-1 pt-1">
                {tags.map((t) => (
                  <a key={t} href={href("all", null, { q: `#${t}` })} className={cn("rounded-md px-2 py-1 text-[12.5px] transition-colors", tagParam === t ? "bg-white/[0.1] text-fg" : "bg-white/[0.04] text-fg-3 hover:text-fg-2")}>#{t}</a>
                ))}
              </div>
            </Fold>
          )}
        </div>
      </div>
      <div className="border-t border-line px-3 py-2">
        {alarm && <UsageMini className="mb-1" />}
        <div className="flex items-center gap-1">
          <a href={href("settings")} aria-current={ui.route.screen === "settings" ? "page" : undefined} data-testid="sidebar-settings"
            className={cn("group flex h-9 min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2.5 text-[14px] transition-colors", ui.route.screen === "settings" ? "bg-white/[0.08] text-fg" : "text-fg-2 hover:bg-white/[0.04] hover:text-fg")}>
            <Settings className="size-[17px] shrink-0 text-fg-3" /><span className="flex-1 truncate">Settings</span>
            <span className="hidden font-mono text-[10.5px] text-fg-4 group-hover:inline">G S</span>
          </a>
          <button type="button" onClick={() => ui.setReport(true)} data-testid="sidebar-report" title="Report a bug or an idea (!)" aria-label="Report a bug"
            className="grid size-9 shrink-0 place-items-center rounded-lg text-fg-3 hover:bg-white/[0.06] hover:text-fg"><Bug className="size-[17px]" /></button>
          <ConnDot dotOnly className="grid size-9 shrink-0 place-items-center" />
        </div>
      </div>
    </nav>
  );
}

/** Desktop, the sidebar folded: a rail of the first pins as icons (with their badges), More (Browse, which has every
 *  place), Settings, and the button that unfolds it. */
export function FoldedSidebar() {
  const ui = useUI();
  const { pins } = useStore();
  const counts = useCounts();
  const [, setFolded] = useSidebarFolded();
  const btn = (on: boolean) => cn("relative grid size-10 place-items-center rounded-lg hover:bg-white/[0.06] hover:text-fg", on ? "bg-white/[0.09] text-fg" : "text-fg-3");
  return (
    <nav className="flex h-full w-full flex-col items-center gap-1 bg-canvas py-3" aria-label="Main" data-testid="sidebar-folded">
      <button type="button" onClick={() => setFolded(false)} title="Show the sidebar ([)" aria-label="Show the sidebar" data-testid="sidebar-unfold" className={cn(btn(false), "mb-2")}>
        <PanelLeftOpen className="size-[19px]" />
      </button>
      {pins.slice(0, PRIMARY_PINS).map((v) => {
        const on = pinOn(ui.route, v, true), Icon = pinIcon(v);
        return (
          <a key={v.name} href={pinHref(v)} title={v.name} aria-label={v.name} aria-current={on ? "page" : undefined} className={btn(on)} data-testid="rail-pin">
            <Icon className="size-[19px]" />
            {v.builtin && <TabBadge slug={v.slug} counts={counts} />}
          </a>
        );
      })}
      <a href={href("projects")} title="Projects" aria-label="Projects" className={btn(ui.route.screen === "projects")}><FolderOpen className="size-[19px]" /></a>
      <button type="button" onClick={() => ui.setBrowse(true)} title="More: every place" aria-label="More" className={btn(false)}><MoreHorizontal className="size-[19px]" /></button>
      <a href={href("settings")} title="Settings" aria-label="Settings" className={cn(btn(ui.route.screen === "settings"), "mt-auto")}><Settings className="size-[19px]" /></a>
      <ConnDot dotOnly className="grid size-10 place-items-center" />
    </nav>
  );
}
