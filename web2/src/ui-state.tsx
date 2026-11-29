// UI-only state shared across panes: layout, route, keyboard cursor, multi-select, palette, help,
// the "Snooze" and "Move" pickers (one task or the selection), the Search screen's text, and
// requests to open one of the task page's editors from the keyboard or the palette.
import type { HeaderSort } from "./screens/ScreenHeader";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLayout, type Layout } from "@/lib/media";
import { LAUNCH } from "@/launch";
import { go, useRoute, type Route } from "@/lib/router";
import { arm as armFor, type Armed, type ListCtx } from "@/lib/advance";
import { startShot } from "@/lib/screenshot";
import { isPopWindow } from "@/lib/pane";
import { androidShell } from "@/lib/android";

/** The line's Pick mode (docs/design-ground-up-ui.md 4.6): a verb that takes a value, as a chip, and the items it
 *  is for. `project`: the Chat screen's folder, which has no task yet, so it says where the pick goes. */
export type PickVerb = "move" | "block" | "due" | "tags" | "list" | "priority" | "folder" | "project" | "saveview" | "repeat" | "reply" | "subtask" | "rename";
export type Pick = { verb: PickVerb; ids: string[]; project?: { value: string | null; none: string; onPick: (path: string | null) => void } };

/** Editors the keyboard and palette can open on the task page. */
export type EditField = "due" | "repeat" | "list" | "tags" | "subtask" | "title" | "notes" | "priority" | "chat";

/** The solo layout (docs/design-panes.md 6.4): the app with the chrome removed and one column. `full`: this window,
 *  `?full=1` (Esc leaves). `pop`: a window made by Pop out (its name starts with POP_PREFIX). null: the normal app. */
export type Solo = null | "full" | "pop";

export type UI = {
  layout: Layout;
  route: Route;
  solo: Solo;
  cursor: string | null;
  setCursor: (id: string | null) => void;
  selected: Set<string>;
  toggleSelect: (id: string, on?: boolean) => void;
  /** Select every visible row from the anchor (last toggled, or the cursor) to `id`. */
  selectRange: (id: string) => void;
  selectAll: () => void;
  /** Leave Select mode too (a phone). */
  clearSelect: () => void;
  /** Phone Select mode: tapping rows adds and removes them, and the bulk bar replaces the tabs. */
  selectMode: boolean;
  /** Enter Select mode with this row selected (adds a history entry, so the back gesture leaves it). */
  startSelect: (id: string) => void;
  /** The task whose long-press action sheet is open. */
  sheetFor: string | null;
  setSheetFor: (id: string | null) => void;
  open: (id: string | null) => void;
  /** The line in Do mode (Ctrl/Cmd-K, `>` typed first in the find line): verbs for the selection, then commands. */
  palette: boolean;
  setPalette: (v: boolean) => void;
  /** Open the line in Do mode with this text already typed (what followed the `>`). */
  openDo: (text?: string) => void;
  /** The text openDo was given, read once by the line as it opens. */
  doText: { current: string };
  /** The line in Pick mode: a verb chip and its value's choices (Move, Blocked by, Due, Tags, List, Priority, a folder). */
  pick: Pick | null;
  setPick: (p: Pick | null) => void;
  help: boolean;
  setHelp: (v: boolean) => void;
  /** The Report a bug sheet (components/ReportSheet.tsx), from any screen. */
  report: boolean;
  setReport: (v: boolean) => void;
  /** Browse (components/Browse.tsx): the pins, views, lists and tags, narrowed as Alex types. */
  browse: boolean;
  setBrowse: (v: boolean) => void;
  /** Tasks the "Snooze" picker is open for (one, or the selection). */
  snoozeFor: string[] | null;
  setSnoozeFor: (ids: string | string[] | null) => void;
  /** The line's Move pick for these tasks. */
  setMoveFor: (ids: string | string[] | null) => void;
  /** The line's Blocked by pick for this task. */
  setBlockerFor: (id: string | null) => void;
  /** The find line is open above the list (it also shows while it holds text); a new screen closes it. */
  findOpen: boolean;
  closeFind: () => void;
  /** The open screen's filter (FilterBar registers it): its term count, or null when the screen has none. The header's
   *  Filter button shows while it is set and opens the sheet through `filterAsk` (docs/design-declutter.md). */
  filterHere: number | null;
  setFilterHere: (n: number | null) => void;
  filterAsk: number;
  openFilter: () => void;
  /** Find in everything: the Tasks list with the text in its line, widened to everywhere (`#/all?q=...&in=all`). */
  findEverywhere: (q: string) => void;
  editReq: { id: string; field: EditField; n: number } | null;
  requestEdit: (id: string, field: EditField) => void;
  clearEdit: () => void;
  /** Put the caret in the find line (on Tasks when the screen has none), once it is on screen. */
  focusSearch: () => void;
  /** Keyboard / palette targets: the selection, else the cursor (else the open task). */
  targets: () => string[];
  captureRef: { current: HTMLTextAreaElement | null };
  /** Phone: the capture sheet (the centre +) is open. */
  captureOpen: boolean;
  setCaptureOpen: (v: boolean) => void;
  /** "Add": open the sheet on a phone, put the caret in the bar elsewhere. */
  focusCapture: () => void;
  searchRef: { current: HTMLInputElement | null };
  /** Set by an open item's page (components/ItemFind.tsx) while the list is out of sight: `/` opens its find. */
  itemFind: { current: (() => boolean) | null };
  /** The phone header's sort, folded into the Filter sheet when the screen has both (MTD-7ln4cv): the header sets
   *  it, the sheet shows it as its first group. */
  sortHere: { current: HeaderSort | null };
  visibleIds: { current: string[] };
  /** The list on screen, by section (set as it renders: ViewScreen, Claude, Search): the detail bar's
   *  position and previous / next, and advance (lib/advance.ts). */
  listCtx: { current: ListCtx | null };
  /** A verb that may take the item out of its section was used on it (Done, Snooze, Archive, a reply to
   *  Needs you, an answer): once it has left, the next item opens (App's Advance). False: the item isn't in
   *  the list on screen (opened by a link), so there is nothing to advance to. */
  arm: (id: string) => boolean;
  armed: { current: Armed | null };
};

const Ctx = createContext<UI | null>(null);
export const useUI = () => {
  const u = useContext(Ctx);
  if (!u) throw new Error("UIProvider missing");
  return u;
};

const ids = (v: string | string[] | null) => (v === null ? null : Array.isArray(v) ? (v.length ? v : null) : [v]);

export function UIProvider({ children }: { children: ReactNode }) {
  const layout = useLayout();
  const route = useRoute();
  const solo: Solo = isPopWindow() ? "pop" : route.params.has("full") ? "full" : null;
  // The Android app hides its system bars for the full-screen solo layout (immersive; design-panes F7).
  useEffect(() => { androidShell()?.setFullScreen(solo === "full"); }, [solo]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [selectMode, setSelectMode] = useState(false);
  const [sheetFor, setSheetFor] = useState<string | null>(null);
  const [palette, setPaletteOn] = useState(false);
  const [pick, setPickOn] = useState<Pick | null>(null);
  // One line: Do and Pick never show at once (choosing a verb with a value swaps Do for its Pick).
  const setPalette = useCallback((v: boolean) => { setPaletteOn(v); if (v) setPickOn(null); }, []);
  const setPick = useCallback((p: Pick | null) => { setPickOn(p && (p.ids.length > 0 || p.project || p.verb === "saveview") ? p : null); if (p) setPaletteOn(false); }, []);
  const [help, setHelp] = useState(false);
  const [report, setReportOn] = useState(false);
  // Opening it takes the page screenshot first, before the sheet covers the page (MTD-dpj2xj).
  const setReport = useCallback((v: boolean) => { if (v) startShot(); setReportOn(v); }, []);
  const [browse, setBrowse] = useState(false);
  const [captureOpen, setCaptureShown] = useState(() => LAUNCH.capture && layout === "phone");   // opened by a launcher shortcut or a share (launch.ts)
  const [snoozeFor, setSnooze] = useState<string[] | null>(null);
  const [findOpen, setFindOpen] = useState(false);
  const closeFind = useCallback(() => setFindOpen(false), []);
  const [filterHere, setFilterHere] = useState<number | null>(null);
  const [filterAsk, setFilterAsk] = useState(0);
  const openFilter = useCallback(() => setFilterAsk((n) => n + 1), []);
  const findAt = useRef(0);   // when Find was opened: a jump to Tasks made by the opening itself doesn't close it
  useEffect(() => { if (Date.now() - findAt.current > 1000) setFindOpen(false); }, [route.screen]);
  const [editReq, setEditReq] = useState<UI["editReq"]>(null);
  const [refs] = useState(() => ({
    captureRef: { current: null as HTMLTextAreaElement | null },
    searchRef: { current: null as HTMLInputElement | null },
    itemFind: { current: null as (() => boolean) | null },
    sortHere: { current: null as HeaderSort | null },
    visibleIds: { current: [] as string[] },
    listCtx: { current: null as ListCtx | null },
    armed: { current: null as Armed | null },
    doText: { current: "" },
  }));
  const anchor = useRef<string | null>(null);
  const latest = useRef({ cursor, selected, route });
  latest.current = { cursor, selected, route };

  // The selection belongs to the list on screen.
  const pushed = useRef(false);   // Select mode added a history entry (so the back gesture leaves it)
  const capPushed = useRef(false);   // so did the capture sheet (below)
  useEffect(() => { setSelected(new Set()); anchor.current = null; setSelectMode(false); pushed.current = false; setSheetFor(null); }, [route.screen, route.params.toString()]);
  useEffect(() => {
    const on = () => {
      if (pushed.current && !history.state?.select) { pushed.current = false; setSelectMode(false); setSelected(new Set()); anchor.current = null; }
      if (capPushed.current && !history.state?.capture) { capPushed.current = false; setCaptureShown(false); }
    };
    window.addEventListener("popstate", on);
    return () => window.removeEventListener("popstate", on);
  }, []);

  // The phone's capture sheet adds a history entry too (todo task 7mek): Back (the gesture, or the
  // Android app's Back, which follows the WebView's history) closes the sheet instead of changing the
  // screen behind it. Closing it any other way (sending, Escape, tapping outside) takes the entry off.
  const setCaptureOpen = useCallback((v: boolean) => {
    setCaptureShown(v);
    if (v && !capPushed.current) { capPushed.current = true; history.pushState({ capture: 1 }, ""); }
    else if (!v && capPushed.current) { capPushed.current = false; if (history.state?.capture) history.back(); }
  }, []);
  useEffect(() => { if (captureOpen) setCaptureOpen(true); }, []);   // opened at launch (a shortcut or a share)

  const toggleSelect = useCallback((id: string, on?: boolean) => {
    anchor.current = id;
    setSelected((s) => {
      const n = new Set(s);
      if (on ?? !n.has(id)) n.add(id);
      else n.delete(id);
      return n;
    });
  }, []);

  const selectRange = useCallback((id: string) => {
    const vis = refs.visibleIds.current;
    const from = anchor.current ?? latest.current.cursor ?? id;
    let a = vis.indexOf(from), b = vis.indexOf(id);
    if (a < 0) a = b;
    if (a > b) [a, b] = [b, a];
    setSelected((s) => new Set([...s, ...vis.slice(a, b + 1)]));
  }, [refs]);

  const selectAll = useCallback(() => setSelected(new Set(refs.visibleIds.current)), [refs]);
  const clearSelect = useCallback(() => {
    setSelected(new Set());
    anchor.current = null;
    setSelectMode(false);
    if (pushed.current) { pushed.current = false; history.back(); }
  }, []);
  const startSelect = useCallback((id: string) => {
    anchor.current = id;
    setSelected(new Set([id]));
    setSelectMode(true);
    if (!pushed.current) { pushed.current = true; history.pushState({ select: 1 }, ""); }
  }, []);

  const open = useCallback((id: string | null) => {
    if (id) setCursor(id);
    go(route.screen, id, Object.fromEntries(route.params));
  }, [route]);

  const targets = useCallback(() => {
    const { selected, cursor, route } = latest.current;
    return selected.size ? [...selected] : cursor ? [cursor] : route.task ? [route.task] : [];
  }, []);

  const focusSearch = useCallback(() => {
    if (refs.itemFind.current?.()) return;
    const r = latest.current.route;
    setFindOpen(true);
    findAt.current = Date.now();
    if (!refs.searchRef.current?.isConnected || !refs.searchRef.current.offsetParent) {
      if (!["today", "all", "claude", "ready", "blocked", "recent", "cal", "chat", "history", "files", "projects"].includes(r.screen)) go("all", r.task);
    }
    // Retry until focus really lands: the line may mount late, or not be visible yet, on a loaded machine.
    const until = Date.now() + 3000;
    const tryFocus = () => {
      const el = refs.searchRef.current;
      if (el && el.isConnected) { el.focus(); if (document.activeElement === el) return; }   // landed once: stop, so a later tap elsewhere keeps its focus
      if (Date.now() < until) requestAnimationFrame(tryFocus);
    };
    requestAnimationFrame(tryFocus);
  }, [refs]);

  const findEverywhere = useCallback((q: string) => {
    setFindOpen(true);
    findAt.current = Date.now();
    go("all", latest.current.route.task, { q, in: "all" });
    focusSearch();
  }, [focusSearch]);

  const focusCapture = useCallback(() => {
    if (layout === "phone") setCaptureOpen(true);
    else refs.captureRef.current?.focus();
  }, [layout, refs]);

  const arm = useCallback((id: string) => {
    const ctx = refs.listCtx.current;
    refs.armed.current = ctx && ctx.screen === latest.current.route.screen ? armFor(ctx, id, Date.now()) : null;
    return !!refs.armed.current;
  }, [refs]);

  const openDo = useCallback((text = "") => { refs.doText.current = text; setPalette(true); }, [refs, setPalette]);

  const requestEdit = useCallback((id: string, field: EditField) => setEditReq((r) => ({ id, field, n: (r?.n ?? 0) + 1 })), []);

  const value = useMemo<UI>(() => ({
    layout, route, solo, cursor, setCursor, selected, toggleSelect, selectRange, selectAll, clearSelect, selectMode, startSelect, sheetFor, setSheetFor,
    open, palette, setPalette, openDo, pick, setPick, help, setHelp, report, setReport, browse, setBrowse, captureOpen, setCaptureOpen, focusCapture,
    snoozeFor, setSnoozeFor: (v) => setSnooze(ids(v)), setMoveFor: (v) => { const x = ids(v); setPick(x ? { verb: "move", ids: x } : null); },
    setBlockerFor: (id) => setPick(id ? { verb: "block", ids: [id] } : null),
    findOpen, closeFind, filterHere, setFilterHere, filterAsk, openFilter, findEverywhere, editReq, requestEdit, clearEdit: () => setEditReq(null), targets, focusSearch, arm, ...refs,
  }), [arm, focusSearch, layout, route, solo, cursor, selected, toggleSelect, selectRange, selectAll, clearSelect, selectMode, startSelect, sheetFor, open, palette, setPalette, openDo, pick, setPick, help, report, browse, captureOpen, setCaptureOpen, focusCapture, snoozeFor, findOpen, closeFind, filterHere, filterAsk, openFilter, findEverywhere, editReq, requestEdit, targets, refs]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
