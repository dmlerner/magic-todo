import { DocRoute } from "@/components/MarkdownViewer";
import { CloudOff, Ellipsis, TriangleAlert, X } from "lucide-react";
import { keyCaps, MOD, shortName, SURFACES, verb } from "@/verbs";
import { verbIcon } from "@/components/verbIcons";
import { useVerbRun } from "@/components/verbRun";
import { useEffect, useLayoutEffect, useState, type CSSProperties, type ReactNode } from "react";
import { AppMark, BottomTabs, FoldedSidebar, Rail, RailStrip, Sidebar } from "@/components/Nav";
import { CaptureBar, CaptureSheet } from "@/components/CaptureBar";
import { CommandPalette } from "@/components/CommandPalette";
import { SelectionChat } from "@/components/SelectionChat";
import { DragLayer } from "@/components/DragLayer";
import { Browse, ChordHint, usePullToBrowse } from "@/components/Browse";
import { HelpSheet } from "@/components/HelpSheet";
import { ReportSheet } from "@/components/ReportSheet";
import { PANE_PARAM, TicketPane } from "@/components/Pebble";
import { isJobPane, JobPane } from "@/components/Jobs";
import { openItem } from "@/components/Frame";
import { homeOf, runOwner, type PaneRef } from "@/lib/pane";
import { go, setParam } from "@/lib/router";
import { useTabTitle } from "@/lib/use-tab-title";
import { FALLBACK, SCREEN_NAMES } from "@/lib/tabtitle";
import { pinHref } from "@/lib/pins";
import { findView } from "@/data/views";
import { usePebble } from "@/data/pebble";
import { ARM_MS, decide } from "@/lib/advance";
import { Resizer } from "@/components/Resizer";
import { RowSheet } from "@/components/RowSheet";
import { SnoozePicker } from "@/components/Snooze";
import { Notice, UndoPill } from "@/components/Notice";
import { Button } from "@/components/ui/button";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useStore } from "@/data/store";
import { useKeyboard } from "@/keyboard";
import { Chat } from "@/screens/Chat";
import { Claude } from "@/screens/Claude";
import { History } from "@/screens/History";
import { Hidden } from "@/screens/Hidden";
import { Files } from "@/screens/Files";
import { Projects } from "@/screens/Projects";
import { Settings } from "@/screens/Settings";
import { EmptyDetail, TaskPage } from "@/screens/TaskPage";
import { ViewScreen } from "@/screens/ViewScreen";
import { Calendar } from "@/screens/Calendar";
import { useUI } from "@/ui-state";
import { cn } from "@/lib/utils";
import { DETAIL, SIDEBAR, useAdvance, useDetailHidden, useKeyHints, useListHidden, usePadding, usePaneWidth, useWidth } from "@/lib/prefs";
import { spacingVars } from "@/lib/spacing";
import { useRememberedLayout, useSidebarFolded } from "@/lib/usePane";
import { PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen } from "lucide-react";
import { setScreen, startTracking, track } from "@/lib/metrics";
import { usePathAdd } from "@/components/PathAdd";

/** The desktop sidebar's width when folded to its icon rail. */
const FOLDED_W = 56;

function Loading() {
  return (
    <div className="mx-auto grid w-full max-w-(--content-max) gap-3 px-(--pad-x) pt-24" aria-busy="true" aria-label="Loading">
      {[0, 1, 2, 3].map((i) => <div key={i} className="h-14 bg-well animate-pulse" style={{ animationDelay: `${i * 120}ms` }} />)}
    </div>
  );
}

function ScreenView() {
  const { route } = useUI();
  useTabTitle(SCREEN_NAMES[route.screen] ?? "Today", FALLBACK);
  const { conn, version } = useStore();
  if (!version && conn !== "offline") return <Loading />;
  switch (route.screen) {
    case "all": return <ViewScreen key="tasks" slug="tasks" />;
    case "claude": return <Claude />;
    case "chat": return <Chat />;
    case "settings": return <Settings />;
    case "history": return <History />;
    case "hidden": return <Hidden />;
    case "files": return <Files />;
    case "projects": return <Projects />;
    case "ready": case "blocked": case "recent": case "catchup": return <ViewScreen key={route.screen} slug={route.screen} />;
    case "cal": return <Calendar />;
    default: return <ViewScreen slug="today" />;
  }
}

/** The bulk bar: what the keys do to the selection, as buttons. The verbs are SURFACES.bar (src/verbs.ts), each
 *  with its key as the tooltip; "More" opens the line's Do for every other verb (Rename, Reply, Repeat…). */
function SelectionBar() {
  const ui = useUI();
  const { readOnly } = useStore();
  const runVerb = useVerbRun();
  if (ui.layout === "phone" || !ui.selected.size) return null;
  const ids = [...ui.selected];
  const btn = "gap-1.5 px-2.5";
  return (
    <div className="pointer-events-auto flex h-12 max-w-full items-center gap-0.5 overflow-x-auto rounded-2xl border border-line-strong bg-overlay pl-4 pr-1.5 shadow-[0_24px_60px_-12px_rgba(0,0,0,1)] animate-fade-up [scrollbar-width:none]" data-testid="bulk-bar">
      <span className="mr-1.5 shrink-0 text-[14px] font-medium text-fg tnum">{ids.length} selected</span>
      {SURFACES.bar.map((id) => {
        const Icon = verbIcon(id);
        const keys = keyCaps(id);
        const title = keys ? `${verb(id).name} (${keys.join(" ")})` : verb(id).name;
        // Done and Snooze always say their word; the rest do from xl up and are icons below it, so the bar
        // (with More and Clear) fits a tablet's 800 px. Archive is always an icon.
        const always = id === "done" || id === "snooze";
        return id === "archive"
          ? <Button key={id} variant="ghost" size="icon-sm" disabled={readOnly} title={title} data-verb={id} onClick={() => runVerb(id, ids)} aria-label={shortName(id)}><Icon /></Button>
          : <Button key={id} variant="ghost" size="sm" className={always ? btn : "gap-1.5 px-2 xl:px-2.5"} disabled={readOnly} title={title} data-verb={id} onClick={() => runVerb(id, ids)} aria-label={shortName(id)}><Icon /><span className={always ? undefined : "hidden xl:inline"}>{shortName(id)}</span></Button>;
      })}
      <Button variant="ghost" size="icon-sm" onClick={() => ui.openDo()} title={`More (${MOD} K)`} aria-label="More"><Ellipsis /></Button>
      <Button variant="ghost" size="icon-sm" onClick={ui.clearSelect} aria-label="Clear selection"><X /></Button>
    </div>
  );
}

/** Phone Select mode: replaces the tabs at the bottom (SURFACES.phoneBar, then More for the rest). */
function PhoneSelectionBar() {
  const ui = useUI();
  const { readOnly } = useStore();
  const runVerb = useVerbRun();
  if (!ui.selectMode || ui.layout !== "phone") return null;
  const ids = [...ui.selected];
  const none = readOnly || !ids.length;
  const btn = "flex h-14 min-w-0 flex-1 flex-col items-center justify-center gap-0.5 rounded-lg text-[12px] font-medium text-fg-2 active:bg-white/[0.07] disabled:text-fg-4 [&_svg]:size-5";
  return (
    <div className="fixed inset-x-0 bottom-0 z-[35] border-t border-line-strong bg-overlay pb-[env(safe-area-inset-bottom)] animate-fade-up" data-testid="bulk-bar">
      <div className="flex h-11 items-center justify-between pl-4 pr-1.5">
        <span className="text-[14px] font-medium text-fg tnum">{ids.length} selected</span>
        <button type="button" onClick={ui.clearSelect} aria-label="Done selecting" className="h-9 rounded-lg px-3 text-[14px] font-semibold text-fg-2 active:bg-white/[0.07]">Cancel</button>
      </div>
      <div className="flex gap-1 px-1.5 pb-1.5">
        {SURFACES.phoneBar.map((id) => {
          const Icon = verbIcon(id);
          return <button key={id} type="button" className={btn} disabled={none} data-verb={id} onClick={() => runVerb(id, ids)}><Icon /><span className="max-w-full truncate">{shortName(id)}</span></button>;
        })}
        <button type="button" className={btn} disabled={!ids.length} onClick={() => ui.openDo()}><Ellipsis /><span>More</span></button>
      </div>
    </div>
  );
}

/** Advance (docs/design-ground-up-ui.md 4.4, item 7): after a verb armed it (Done, Snooze, Archive, a reply
 *  to Needs you, an answer), once the item has left its section the next item of the section opens in its
 *  place, or the list comes back (the device's "advance" pref, Settings). Re-checked on every change of the
 *  store and of Pebble; the lists state their sections as they render (ui.listCtx). */
function Advance({ close }: { close: () => void }) {
  const ui = useUI();
  useStore();
  usePebble();
  const [pref] = useAdvance();
  useEffect(() => {
    const a = ui.armed.current;
    if (!a) return;
    const open = ui.route.task ?? ui.route.params.get(PANE_PARAM);
    const now = Date.now();
    if (open !== a.id || now - a.at > 3 * ARM_MS) { ui.armed.current = null; return; }
    const d = decide(a, ui.listCtx.current, now, pref);
    if (d.do === "wait") return;
    ui.armed.current = null;
    if (d.do === "open") openItem(ui.route, d.id);
    else if (d.do === "close") close();
  });
  return null;
}

/** Under 1200 px the open item is a page over the screen (4.4, item 5): a task, a chat, a Claude task, a
 *  Pebble ticket or question. */
function DetailPage({ close }: { close: () => void }) {
  const { route, layout } = useUI();
  const pane = route.params.get(PANE_PARAM);
  if (!route.task && !pane) return null;
  return (
    <div className="fixed inset-0 z-30 bg-canvas animate-[sheet-in-right_240ms_var(--ease-out)]" data-testid="detail-page">
      {route.task ? <TaskPage key={route.task} id={route.task} onClose={close} /> : isJobPane(pane) ? <JobPane key={pane} value={pane} onClose={close} /> : <TicketPane key={pane} value={pane!} onClose={close} />}
      <Floating className={layout === "phone" ? "inset-x-3 bottom-[100px]" : "inset-x-0 bottom-24 px-6"}><UndoPill /><Notice className="w-full max-w-[520px]" /></Floating>
    </div>
  );
}

/** Dialogs and layers every layout has. */
function Overlays() {
  return (
    <>
      <SnoozePicker />
      <RowSheet />
      <PhoneSelectionBar />
      <CommandPalette />
      <SelectionChat />
      <HelpSheet />
      <ReportSheet />
      <DocRoute />
      <Browse />
      <ChordHint />
      <DragLayer />
    </>
  );
}

function Floating({ children, className, style }: { children: ReactNode; className: string; style?: CSSProperties }) {
  return <div className={`pointer-events-none fixed z-30 flex flex-col items-center gap-2 ${className}`} style={style}>{children}</div>;
}

/** A permalink (#/i/<kind>/<id>, docs/design-panes.md 5) is only an address: it is replaced by where the item lives in a
 *  normal window (the screen with the item open), keeping `?full=1` and `?only=` (a task's side panel alone,
 *  components/SidePanel.tsx). A ref that points at nothing goes to Today. */
function RefRoute({ refv, full, only }: { refv: PaneRef; full: boolean; only: string | null }) {
  const store = useStore();
  const { notify } = store;
  const loading = ((refv.kind === "task" || refv.kind === "run") && !store.version && store.conn !== "offline") ||
    // a saved view's link: wait for the views (a cached copy may not have it yet), so it opens with its filter
    (refv.kind === "view" && !findView(store.allViews, refv.id) && !store.viewsFresh && store.conn !== "offline");
  useEffect(() => {
    if (loading) return;
    const own = refv.kind === "run" ? runOwner(refv.id) : null;
    const t = refv.kind === "task" ? store.task(refv.id) : own?.kind === "task" ? store.task(own.id) : undefined;
    const pin = refv.kind === "view" ? findView(store.allViews, refv.id) : undefined;   // any view, pinned or not
    const home = homeOf(refv, { claude: !!t && (!!t.chat || t.assignee === "claude"), viewHref: pin ? pinHref(pin) : null });
    if (!home) { go("today", null, {}, true); notify({ title: "That link doesn't point at anything here" }); return; }
    go(home.screen, home.task, { ...home.params, ...(full ? { full: "1" } : {}), ...(only ? { only } : {}) }, true);
  }, [loading, refv.kind, refv.id]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

/** The solo layout (6.4): the open item, else the screen, in one column with none of the app's chrome (no sidebar, tabs
 *  or capture bar). `full`: this window (`?full=1`; Esc or the exit button leave). `pop`: a window made by Pop out. */
function Solo() {
  const ui = useUI();
  const { route } = ui;
  const pane = route.params.get(PANE_PARAM);
  const close = () => { if (ui.solo === "pop") window.close(); else setParam("full", null); };
  return (
    <TooltipProvider>
      <div className="flex h-dvh flex-col bg-canvas" data-testid="solo" data-solo={ui.solo ?? undefined}>
        {route.task || pane ? (
          <div className="min-h-0 flex-1">
            {route.task ? <TaskPage key={route.task} id={route.task} onClose={close} />
              : isJobPane(pane) ? <JobPane key={pane} value={pane} onClose={close} />
              : <TicketPane key={pane} value={pane!} onClose={close} />}
          </div>
        ) : <main id="main-scroll" className="min-h-0 flex-1 overflow-y-auto"><ScreenView /><div className="h-24" /></main>}
      </div>
      <Floating className="inset-x-0 bottom-6 px-6"><UndoPill /><Notice className="w-full max-w-[520px]" /></Floating>
      <Floating className="right-0 top-3 px-6" style={{ left: 0 }}><OfflineBar /></Floating>
      <Overlays />
    </TooltipProvider>
  );
}

/** Shown on a 401: this browser has no cookie yet. */
function Login() {
  const [tok, setTok] = useState("");
  return (
    <div className="grid h-full place-items-center p-6">
      <form className="w-full max-w-[400px] rounded-2xl border border-line bg-raised p-6" data-testid="login"
        onSubmit={(e) => { e.preventDefault(); if (tok.trim()) location.href = "/login?token=" + encodeURIComponent(tok.trim()); }}>
        <AppMark className="mb-5" />
        <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-fg">Sign in to Magic to-do</h1>
        <p className="mt-1.5 text-[14px] leading-[21px] text-fg-3">
          Paste the token from <code className="font-mono text-[12.5px] text-fg-2">~/.config/magic-todo/token</code>, or open the login link from the README once on this device. It sets a cookie for ten years.
        </p>
        <input value={tok} onChange={(e) => setTok(e.target.value)} type="password" autoComplete="current-password" aria-label="Token" placeholder="Token"
          className="mt-5 h-12 w-full rounded-lg bg-well px-3.5 font-mono text-[14px] text-fg outline-none shadow-[inset_0_0_0_1px_var(--color-line-strong)] focus:shadow-[inset_0_0_0_1px_var(--color-fg-4)]" />
        <Button type="submit" variant="primary" size="lg" className="mt-3 w-full" disabled={!tok.trim()}>Sign in</Button>
      </form>
    </div>
  );
}

/** Offline: the last list this device saw, with the changes made since, which wait on the device
 *  until a poll gets through again. Online: changes made offline that the server refused. */
function OfflineBar() {
  const { conn, snapshotAt, version, refresh, waiting, rejected, stalled, refused } = useStore();
  if (conn !== "offline") return refused.length ? <RefusedBar /> : stalled ? <StalledBar /> : rejected.length ? <RejectedBar /> : null;
  const at = snapshotAt ? new Date(snapshotAt) : null;
  const when = at ? at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }) : null;
  const n = `${waiting} change${waiting === 1 ? "" : "s"}`;
  return (
    <div className="pointer-events-auto flex min-h-10 max-w-full items-center gap-2.5 rounded-full border border-line-strong bg-overlay py-1 pl-3.5 pr-1 text-[13px] text-fg-2 shadow-[0_12px_40px_-10px_rgba(0,0,0,1)] backdrop-blur-xl animate-fade-up" role="status" data-testid="offline-bar">
      <CloudOff className="size-4 shrink-0 text-late" />
      <span className="min-w-0 truncate">{!version ? "Offline, no list saved on this device yet" : waiting ? <>Offline, {n} saved here, sent when back</> : <>Offline, list from {when}, changes are kept here</>}</span>
      <button type="button" onClick={refresh} className="h-8 shrink-0 rounded-full px-3 font-medium text-fg hover:bg-white/[0.07]">Retry</button>
    </div>
  );
}

/** Writes that have sat on the device for a while without reaching the server, though the app doesn't think it is offline
 *  (a stuck connection, a request that hangs): said plainly, and retried on its own. */
function StalledBar() {
  const { stalled, retryOutbox } = useStore();
  return (
    <div className="pointer-events-auto flex min-h-10 max-w-full items-center gap-2.5 rounded-full border border-line-strong bg-overlay py-1 pl-3.5 pr-1 text-[13px] text-fg-2 shadow-[0_12px_40px_-10px_rgba(0,0,0,1)] backdrop-blur-xl animate-fade-up" role="status" data-testid="stalled-bar">
      <CloudOff className="size-4 shrink-0 text-late" />
      <span className="min-w-0 truncate">Not saved to the server yet: {stalled} change{stalled === 1 ? "" : "s"} kept here, retrying</span>
      <button type="button" onClick={retryOutbox} className="h-8 shrink-0 rounded-full px-3 font-medium text-fg hover:bg-white/[0.07]">Retry now</button>
    </div>
  );
}

/** Creates the server refused: kept on the device with the reason, never dropped; Retry sends them again. */
function RefusedBar() {
  const { refused, retryOutbox, discardRefused } = useStore();
  const [first] = refused;
  return (
    <div className="pointer-events-auto flex min-h-10 max-w-full items-center gap-2.5 rounded-2xl border border-line-strong bg-overlay py-1.5 pl-3.5 pr-1 text-[13px] text-fg-2 shadow-[0_12px_40px_-10px_rgba(0,0,0,1)] backdrop-blur-xl animate-fade-up" role="alert" data-testid="refused-bar">
      <TriangleAlert className="size-4 shrink-0 text-late" />
      <span className="min-w-0">
        Server rejected {refused.length === 1 ? "a change" : `${refused.length} changes`}: it is still on this device
        <span className="block truncate text-fg-3" title={refused.map((r) => `${r.label}: ${r.error}`).join("\n")}>{first.label}: {first.error}</span>
      </span>
      <button type="button" onClick={retryOutbox} className="h-8 shrink-0 rounded-full px-3 font-medium text-fg hover:bg-white/[0.07]">Retry</button>
      <button type="button" onClick={() => discardRefused(first.op)} className="h-8 shrink-0 rounded-full px-3 font-medium text-fg-3 hover:bg-white/[0.07]">Discard</button>
    </div>
  );
}

function RejectedBar() {
  const { rejected, dismissRejected } = useStore();
  const [first] = rejected;
  return (
    <div className="pointer-events-auto flex min-h-10 max-w-full items-center gap-2.5 rounded-2xl border border-line-strong bg-overlay py-1.5 pl-3.5 pr-1 text-[13px] text-fg-2 shadow-[0_12px_40px_-10px_rgba(0,0,0,1)] backdrop-blur-xl animate-fade-up" role="alert" data-testid="rejected-bar">
      <TriangleAlert className="size-4 shrink-0 text-late" />
      <span className="min-w-0">
        {rejected.length === 1 ? "A change made offline couldn't be applied" : `${rejected.length} changes made offline couldn't be applied`}
        <span className="block truncate text-fg-3" title={rejected.map((r) => `${r.label}: ${r.error}`).join("\n")}>{first.label}: {first.error}</span>
      </span>
      <button type="button" onClick={dismissRejected} className="h-8 shrink-0 rounded-full px-3 font-medium text-fg hover:bg-white/[0.07]">OK</button>
    </div>
  );
}

export function App() {
  const ui = useUI();
  const store = useStore();
  useKeyboard();
  usePathAdd();   // d/todo/<text> (todo ntes)
  useRememberedLayout();
  const [keyHints] = useKeyHints();
  const [sideWide] = usePaneWidth(SIDEBAR);
  const [folded] = useSidebarFolded();
  const sideW = folded ? FOLDED_W : sideWide;
  const [detailW] = usePaneWidth(DETAIL);
  const [hiddenFor, setHiddenFor] = useDetailHidden();
  const [listOff, setListOff] = useListHidden();
  useEffect(() => {
    if (keyHints) document.body.dataset.keyhints = "";
    else delete document.body.dataset.keyhints;
  }, [keyHints]);
  useEffect(() => {
    if (store.readOnly) document.body.dataset.readonly = "";
    else delete document.body.dataset.readonly;
    document.body.classList.toggle("offline", store.conn === "offline");
  }, [store.readOnly, store.conn]);
  const { route, layout } = ui;
  // Settings > This device > Width and Padding, as CSS variables on <html> before the paint (todo 696d).
  const [width] = useWidth();
  const [padding] = usePadding();
  useLayoutEffect(() => {
    const st = document.documentElement.style;
    for (const [k, v] of Object.entries(spacingVars(width, padding, layout))) st.setProperty(k, v);
  }, [width, padding, layout]);
  const [phoneMain, setPhoneMain] = useState<HTMLElement | null>(null);   // pull the list down: Browse
  usePullToBrowse(phoneMain, () => ui.setBrowse(true));
  const pane = route.params.get(PANE_PARAM);
  // Leave the detail: the pane closes; a page goes back to where it was opened from (previous / next and
  // advance replace the address, so Back is the list).
  const close = () => {
    if (layout !== "desktop" && history.length > 1) { history.back(); return; }
    openItem(route, null, false);
  };
  // A new screen or filter starts at the top; opening a Pebble ticket in the pane (?pt=) doesn't.
  const listParams = new URLSearchParams(route.params);
  listParams.delete(PANE_PARAM);
  useEffect(() => { document.getElementById("main-scroll")?.scrollTo(0, 0); }, [route.screen, listParams.toString()]);
  useEffect(startTracking, []);
  // What Alex looks at, and on what layout (lib/metrics.ts; the param names, not their values).
  useEffect(() => { setScreen(route.screen); track("view", route.screen, { layout, params: [...listParams.keys()] }); }, [route.screen, listParams.toString()]);
  useEffect(() => { if (route.task) track("open", "task", { screen: route.screen, layout }); }, [route.task]);
  if (store.conn === "login") return <Login />;
  if (route.ref) return <RefRoute refv={route.ref} full={route.params.has("full")} only={route.params.get("only")} />;
  if (ui.solo) return <Solo />;

  // Settings has no detail pane on desktop; it takes the list and detail columns.
  const wideScreen = route.screen === "settings" || route.screen === "chat";
  const chatScreen = route.screen === "chat";

  if (layout === "phone") {
    return (
      <TooltipProvider>
        <div className="flex h-full flex-col">
          <main id="main-scroll" ref={setPhoneMain} className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-6">
            {(store.conn === "offline" || store.rejected.length > 0 || store.stalled > 0 || store.refused.length > 0) && <div className="flex justify-center px-3 pt-[max(10px,env(safe-area-inset-top))]"><OfflineBar /></div>}
            {route.screen !== "chat" && <ScreenView />}
            <div className="h-6" />
          </main>
          <div className="relative z-20 shrink-0">
            <div className="pointer-events-none absolute inset-x-0 bottom-full h-8 bg-gradient-to-t from-black to-transparent" />
            <BottomTabs />
          </div>
          {!route.task && !pane && <Floating className="inset-x-3 bottom-[76px]"><UndoPill /><Notice className="w-full" /></Floating>}
          {route.screen === "chat" && !route.task && <div className="fixed inset-0 z-30 bg-canvas animate-[sheet-in-right_240ms_var(--ease-out)]"><ScreenView /></div>}
          <DetailPage close={close} />
        </div>
        <Advance close={close} />
        <CaptureSheet />
        <Overlays />
      </TooltipProvider>
    );
  }

  if (layout === "tablet") {
    const railW = folded ? 40 : 84;   // the rail, or the strip it leaves when hidden (`[`)
    return (
      <TooltipProvider>
        <div className="flex h-full">
          {folded ? <RailStrip /> : <Rail />}
          {route.screen === "chat" ? <main id="main-scroll" className="min-w-0 flex-1 overflow-hidden"><ScreenView /></main> : (
          <main id="main-scroll" className="min-w-0 flex-1 overflow-y-auto">
            <div className="sticky top-0 z-10 bg-canvas/90 px-(--pad-x) pb-3 pt-4 backdrop-blur-xl">
              <div className="mx-auto max-w-[calc(var(--content-max)-2*var(--pad-x))]"><CaptureBar /></div>
            </div>
            <ScreenView />
            <div className="h-24" />
          </main>)}
        </div>
        <Floating className="right-0 bottom-6 px-6" style={{ left: railW }}><SelectionBar /><UndoPill /><Notice className="w-full max-w-[520px]" /></Floating>
        <DetailPage close={close} />
        <Advance close={close} />
        <Floating className="right-0 top-3 px-6" style={{ left: railW }}><OfflineBar /></Floating>
        <Overlays />
      </TooltipProvider>
    );
  }

  // Desktop: sidebar | list | detail, the edges dragged to any width (remembered on this device).
  // The detail pane is there only while something is open in it, so the list gets the room
  // (todo q462: show less by default); with Keyboard hints on, the empty pane shows the keys.
  // The pane by width alone (UI 9, 4.4 item 5): the calendar too (its week drops to the narrower layout
  // while an item is open; it was a dialog before).
  // Hidden (`]`, or the button on its edge): a thin strip that brings it back; another item opened shows it again.
  const itemKey = route.task ? `t:${route.task}` : pane ? `p:${pane}` : null;
  const hidden = !!itemKey && hiddenFor === itemKey;
  const detail = !wideScreen && (!!route.task || !!pane || keyHints) && !hidden;
  const strip = !wideScreen && hidden;
  // The list hidden (`\`, or the button under the pane's hide; todo hjw1): only while an item is open, which then
  // takes the list's room too (a chat read wide); a strip on the left brings the list back.
  const listGone = detail && !!itemKey && listOff;
  return (
    <TooltipProvider>
      <div className="flex h-full">
        <div className="h-full shrink-0" style={{ width: sideW }}>{folded ? <FoldedSidebar /> : <Sidebar />}</div>
        {folded ? <div className="w-px shrink-0 bg-line" /> : <Resizer pane={SIDEBAR} side="left" label="Resize the sidebar" />}
        {listGone && (
          <button type="button" onClick={() => setListOff(false)} title="Show the list (\)" aria-label="Show the list" data-testid="list-show"
            className="flex h-full w-10 shrink-0 flex-col items-center gap-2 border-r border-line bg-canvas pt-4 text-fg-3 hover:bg-white/[0.03] hover:text-fg">
            <PanelLeftOpen className="size-[18px]" />
          </button>
        )}
        {/* Hidden, not unmounted: the list keeps its scroll, cursor and the position the detail bar steps through. */}
        <main id="main-scroll" className={cn("min-w-[360px] flex-1", chatScreen ? "overflow-hidden" : "overflow-y-auto", listGone && "hidden")}
          style={detail ? undefined : { ["--content-max" as string]: "var(--content-solo)" }}>
          {chatScreen ? <ScreenView /> : <>
          <div className="sticky top-0 z-10 bg-canvas/90 px-(--pad-x) pb-2 pt-4 backdrop-blur-xl">
            <div className={cn("mx-auto", wideScreen ? "max-w-[calc(var(--wide-max)-2*var(--pad-x))]" : "max-w-[calc(var(--content-max)-2*var(--pad-x))]")}><CaptureBar /></div>
          </div>
          <ScreenView />
          <div className="h-24" />
          </>}
        </main>
        {strip && (
          <button type="button" onClick={() => setHiddenFor(null)} title="Show the detail pane (])" aria-label="Show the detail pane" data-testid="detail-show"
            className="flex h-full w-10 shrink-0 flex-col items-center gap-2 border-l border-line bg-canvas pt-4 text-fg-3 hover:bg-white/[0.03] hover:text-fg">
            <PanelRightOpen className="size-[18px]" />
          </button>
        )}
        {detail && <>
          {!listGone && <div className="relative flex shrink-0">
            <Resizer pane={DETAIL} side="right" label="Resize the detail pane" />
            {itemKey && <>
              <button type="button" onClick={() => setHiddenFor(itemKey)} title="Hide the detail pane (])" aria-label="Hide the detail pane" data-testid="detail-hide"
                className="absolute left-1/2 top-[60px] z-20 grid size-6 -translate-x-1/2 place-items-center rounded-full border border-line-strong bg-raised text-fg-3 shadow hover:text-fg">
                <PanelRightClose className="size-3.5" />
              </button>
              <button type="button" onClick={() => setListOff(true)} title="Hide the list: the open item takes the whole width (\)" aria-label="Hide the list" data-testid="list-hide"
                className="absolute left-1/2 top-[92px] z-20 grid size-6 -translate-x-1/2 place-items-center rounded-full border border-line-strong bg-raised text-fg-3 shadow hover:text-fg">
                <PanelLeftClose className="size-3.5" />
              </button>
            </>}
          </div>}
          <aside className={cn("h-full min-w-0 overflow-hidden", listGone ? "flex-1" : "shrink-0")} style={listGone ? undefined : { width: detailW }}>
            {route.task ? <TaskPage key={route.task} id={route.task} onClose={close} />
              : isJobPane(pane) ? <JobPane key={pane} value={pane} onClose={close} />
              : pane ? <TicketPane key={pane} value={pane} onClose={close} />
              : <EmptyDetail />}
          </aside>
        </>}
      </div>
      <Advance close={close} />
      <Floating className={cn("px-6", listGone ? "bottom-[110px]" : "bottom-6")} style={{ left: sideW + (listGone ? 41 : 1), right: detail && !listGone ? detailW + 1 : strip ? 40 : 0 }}><SelectionBar /><UndoPill /><Notice className="w-full max-w-[520px]" /></Floating>
      <Floating className="right-0 top-3 px-6" style={{ left: sideW + 1 }}><OfflineBar /></Floating>
      <Overlays />
    </TooltipProvider>
  );
}
