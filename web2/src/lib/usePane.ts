// What a pane (an item, a screen) can do beside its own content (docs/design-panes.md 6): Full screen, Pop out, Copy
// link, Hide. One place for the rules, so the shared PaneMenu, the keys (keyboard.ts) and the palette agree.
// `paneActions` is a plain function (the keyboard calls it with the latest ui and store); `usePane` is the hook.
import { useEffect, useLayoutEffect, useReducer, useRef } from "react";
import { openItem } from "@/components/Frame";
import { isIncognito } from "@/data/incognito";
import type { Store } from "@/data/store";
import { findView, viewRefId, type SavedView } from "@/data/views";
import { useStore } from "@/data/store";
import { useUI, type UI } from "@/ui-state";
import { androidShell, pinIcon, pinLabel } from "./android";
import { rememberedPop, withFull, withPop } from "@/data/refstate";
import { canPopOut, fmtRef, HIDEABLE_KINDS, inside, isPopWindow, linkable, parseRef, popFeatures, popName, popOrigin, refPath, refUrl, viewSlugOf, type PaneRef } from "./pane";
import { PANE_PARAM, setParam, type Route } from "./router";

/** The ref of the open item: a task (?t), or a ticket / job pane (?pt). null: no item is open. */
export function itemRefOf(route: Route): PaneRef | null {
  if (route.task) return { kind: "task", id: route.task };
  const pt = route.params.get(PANE_PARAM);
  if (!pt) return null;
  return pt.startsWith("job:") ? { kind: "job", id: pt.slice(4) } : { kind: "ticket", id: pt };
}

/** The ref of the screen on show: a built-in view by its slug, a saved view (#/all?view=Name) by its slug (`views`: the
 *  store's allViews; a view it doesn't know keeps the name from the address), else the screen. */
export function screenRefOf(route: Route, views: SavedView[] = []): PaneRef {
  const slug = viewSlugOf(route.screen);
  const named = route.params.get("view");
  if (route.screen === "all" && named) { const v = findView(views, named); return { kind: "view", id: v ? viewRefId(v) : named }; }
  return slug ? { kind: "view", id: slug } : { kind: "screen", id: route.screen };
}

/** What fills the window in the full-screen layout: the open item, else the screen. */
export const fullRefOf = (route: Route, views: SavedView[] = []): PaneRef => itemRefOf(route) ?? screenRefOf(route, views);

const same = (a: PaneRef | null, b: PaneRef | null) => !!a && !!b && a.kind === b.kind && a.id === b.id;

export type PaneState = {
  /** Hidden by Hide (its own flag; a task under a hidden one is out of sight but not `hidden`). */
  hidden: boolean;
  canHide: boolean;
  canPop: boolean;
  /** The Android app: Pin to home screen, in place of Pop out (its WebView has one window). */
  canPin: boolean;
  canFull: boolean;
  /** It has a permalink (a part of the detail and a pane do not). */
  canLink: boolean;
  /** Full screen is on for this window (the `?full=1` solo layout, or the browser's full screen in a pop-out). */
  isFull: boolean;
  /** "Always open full screen" can be set here: in the full-screen layout, on what fills it (F11). */
  canAlways: boolean;
  /** It opens full screen by itself on this layout class (`ref_state.state.full`, scope = layout class). */
  alwaysFull: boolean;
  /** The permalink, `<origin>/#/i/<kind>/<id>`. */
  link: string;
  hide: () => void;
  unhide: () => void;
  toggleHidden: () => void;
  copyLink: () => void;
  popOut: () => void;
  pin: () => void;
  toggleFull: () => void;
  toggleAlwaysFull: () => void;
};

const fullscreenNow = () => typeof document !== "undefined" && !!document.fullscreenElement;

export function paneActions(ref: PaneRef | null, { ui, store }: { ui: UI; store: Store }): PaneState {
  const r = ref ?? { kind: "screen", id: "today" } as PaneRef;
  const key = fmtRef(r);
  const route = ui.route;
  const isItem = same(ref, itemRefOf(route));
  const isScreen = same(ref, screenRefOf(route, store.allViews)) && !itemRefOf(route);
  const task = r.kind === "task" ? store.task(r.id) : undefined;
  const hidden = !!ref && store.isHiddenRef(key);
  // Any view can be hidden (design-panes F6) but Today: it is the home every fallback opens.
  const canHide = !!ref && HIDEABLE_KINDS.includes(r.kind) && !(r.kind === "view" && r.id === "today") && !store.readOnly && !isIncognito(task);
  const pop = isPopWindow();
  const shell = androidShell();
  const canPin = !!ref && !pop && !!shell && !isIncognito(task) && !inside(r.kind) && shell.canPin();
  const canPop = !!ref && !pop && !isIncognito(task) && canPopOut(ui.layout, typeof navigator === "undefined" ? "" : navigator.userAgent) && !inside(r.kind);
  // Full screen is for what does not already fill the window: a pane on desktop, a list on any layout but the
  // phone's; in the solo layout it is the way out. In the Android app it also hides the system bars, so it is offered
  // everywhere there.
  const fills = !shell && ((isItem && ui.layout !== "desktop") || (isScreen && ui.layout === "phone"));
  const canFull = !!ref && !inside(r.kind) && (ui.solo !== null || !fills);
  const canLink = !!ref && linkable(r.kind);
  const isFull = ui.solo === "full" || (ui.solo === "pop" && fullscreenNow());
  const link = refUrl(r);
  const alwaysFull = !!ref && store.refStateOf(key, ui.layout).full === true;
  const canAlways = ui.solo === "full" && same(ref, fullRefOf(route, store.allViews)) && r.kind !== "run" && !store.readOnly && !isIncognito(task);
  const label = pinLabel(r, task?.title);

  const setHidden = (v: boolean) => { if (canHide) void store.setHidden(key, v); };
  return {
    hidden, canHide, canPop, canPin, canFull, canLink, isFull, link, canAlways, alwaysFull,
    toggleAlwaysFull: () => { if (canAlways) void store.setRefState(key, withFull(store.refStateOf(key, ui.layout), !alwaysFull), ui.layout); },
    hide: () => setHidden(true),
    unhide: () => setHidden(false),
    toggleHidden: () => setHidden(!hidden),
    copyLink: () => {
      const done = () => store.notify({ tone: "info", title: "Link copied", detail: link });
      const fail = () => store.notify({ tone: "error", title: "Couldn't copy the link", detail: link });
      if (shell) { shell.shareLink(link, label); done(); }   // copies it and opens the share sheet
      else if (navigator.clipboard?.writeText) navigator.clipboard.writeText(link).then(done, fail); else fail();
    },
    pin: () => { if (canPin) shell!.pin(refPath(r), label, pinIcon(r, !!task && (!!task.chat || task.assignee === "claude"))); },
    popOut: () => {
      if (!canPop) return;
      const w = window.open(link, popName(ui.layout, key), popFeatures(r, rememberedPop(store.refStates, key, ui.layout)));
      if (!w) { store.notify({ tone: "error", title: "The browser blocked the window", detail: "Allow pop-ups for this site, then try again." }); return; }
      if (isItem) openItem(route, null, false);   // the item moves to its own window: close it here
    },
    toggleFull: () => {
      if (!canFull) return;
      if (ui.solo === "pop") {
        if (document.fullscreenElement) void document.exitFullscreen();
        else void document.documentElement.requestFullscreen?.().catch(() => {});
      } else if (ui.solo === "full") setParam("full", null);
      else if (isItem || isScreen) setParam("full", "1");
      else {
        // an item that is not open here (a row's menu): its permalink, in the solo layout (RefRoute keeps `full`)
        location.hash = `#${refPath(r)}?full=1`;
      }
    },
  };
}

/** `paneActions` for a component; re-renders when the browser's full screen changes (pop-out window). */
export function usePane(ref: PaneRef | null): PaneState {
  const ui = useUI();
  const store = useStore();
  const [, tick] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    document.addEventListener("fullscreenchange", tick);
    return () => document.removeEventListener("fullscreenchange", tick);
  }, []);
  return paneActions(ref, { ui, store });
}

/** The chrome ref for the desktop's sidebar and the tablet's rail (docs/design-panes.md F2). */
export const SIDEBAR_REF = "pane:sidebar";
/** Where the fold lived before F2: this device only. Carried over once, then removed. */
export const OLD_FOLD_KEY = "mtd.pref.side.folded";

/** The sidebar (desktop) or rail (tablet) folded away: `pane:sidebar` hidden in `ref_state` with scope = the layout
 *  class, so folding it on the desktop folds it on every desktop-sized window and never touches the tablet or the
 *  phone (the phone has no sidebar: always false there). */
export const sidebarFolded = (store: Pick<Store, "isHiddenRef">, layout: UI["layout"]): boolean =>
  layout !== "phone" && store.isHiddenRef(SIDEBAR_REF, layout);
export function setSidebarFolded(store: Pick<Store, "setHidden">, layout: UI["layout"], on: boolean): void {
  if (layout !== "phone") void store.setHidden(SIDEBAR_REF, on, layout);
}

let carried = false;
/** Once per page load, on the first non-phone layout: a device folded under the old key keeps its fold, now synced
 *  for its layout class, and the key goes. */
function carryOldFold(store: Pick<Store, "isHiddenRef" | "setHidden">, layout: UI["layout"]): void {
  if (carried || layout === "phone") return;
  carried = true;
  let old: string | null = null;
  try { old = localStorage.getItem(OLD_FOLD_KEY); localStorage.removeItem(OLD_FOLD_KEY); } catch { /* private mode */ }
  if (old === "1" && !store.isHiddenRef(SIDEBAR_REF, layout)) void store.setHidden(SIDEBAR_REF, true, layout);
}

/** `[`, and the buttons that fold and unfold the sidebar and the rail. */
export function useSidebarFolded(): [boolean, (on: boolean) => void] {
  const ui = useUI();
  const store = useStore();
  useLayoutEffect(() => carryOldFold(store, ui.layout), [store, ui.layout]);
  return [sidebarFolded(store, ui.layout), (on) => setSidebarFolded(store, ui.layout, on)];
}

/** Remembered layout per ref (docs/design-panes.md F11), for App: what Alex marked "Always open full screen" on this
 *  layout class goes full screen each time it is opened (once per opening: Exit full screen sticks until he opens
 *  something else); and a popped-out window saves its size and place as it closes, under the ref it was popped out
 *  for and the opener's layout class, where the next Pop out of it reads them (`popFeatures`). */
export function useRememberedLayout(): void {
  const ui = useUI();
  const store = useStore();
  const latest = useRef({ ui, store });
  latest.current = { ui, store };
  const target = fmtRef(fullRefOf(ui.route, store.allViews));
  const opened = `${ui.layout}|${target}`;
  useEffect(() => {
    const { ui, store } = latest.current;
    if (ui.solo || ui.route.ref || store.refStateOf(target, ui.layout).full !== true) return;
    if (paneActions(parseRef(target), { ui, store }).canFull) setParam("full", "1", true);   // replace: Back is where it was opened from
  }, [opened]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const o = popOrigin(window.name);
    if (!o || o.ref.startsWith("run:")) return;   // a run has no state of its own
    let saved = false;
    const save = () => {
      if (saved) return;
      saved = true;
      const { store } = latest.current;
      const next = withPop(store.refStateOf(o.ref, o.scope), { w: window.innerWidth, h: window.innerHeight, x: window.screenX, y: window.screenY });
      if (next) void store.setRefState(o.ref, next, o.scope, true);
    };
    window.addEventListener("beforeunload", save);
    window.addEventListener("pagehide", save);
    return () => { window.removeEventListener("beforeunload", save); window.removeEventListener("pagehide", save); };
  }, []);
}
