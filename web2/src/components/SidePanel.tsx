// The task page's side panel, "Time and files" (todo tr0s): the files and history parts (time and estimates,
// files, how the run went) beside the conversation on a wide detail, under one fold on a narrow one. Like every
// other pane (docs/design-panes.md) it can be hidden (collapsed to a thin rail, `i`), popped out into its own
// window, shown full screen and linked to. Decisions: docs/design-declutter.md 4.6.
// Kept out of Frame.tsx: it uses lib/usePane's neighbours, and usePane imports Frame.
import { ChevronRight, Ellipsis, PanelRightClose, PanelRightOpen } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/menu";
import { verbIcon } from "@/components/verbIcons";
import { rememberedPop } from "@/data/refstate";
import { useStore } from "@/data/store";
import { androidShell } from "@/lib/android";
import { canPopOut, isPopWindow, popFeatures, popName, refUrl, type PaneRef } from "@/lib/pane";
import { useSideFold } from "@/lib/prefs";
import { go } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { verb } from "@/verbs";

export const SIDE_TITLE = "Time and files";
/** Collapsed to its rail on a wide detail: hidden in `ref_state` with scope = the layout class, like the sidebar (F2),
 *  so it stays collapsed on every desktop-sized window and never touches the tablet's. */
export const INFO_REF = "pane:info";
/** `?only=info` with the solo layout (full screen, a pop-out): the task page draws just its side panel. */
export const ONLY = "only";
const TOGGLE = "mtd:toggle-info";

/** The `i` key: hide or show the open task's side panel (the column's collapse, or the fold). */
export const toggleSidePanel = () => window.dispatchEvent(new Event(TOGGLE));

/** This window shows only the side panel of the task: `?only=info`, and only in the solo layout (leaving full screen
 *  drops back to the whole page; TaskPage then clears the param). */
export function useInfoOnly(): boolean {
  const ui = useUI();
  return !!ui.solo && ui.route.params.get(ONLY) === "info";
}

/** Wide enough for a side column beside the reading column: the frame's own width, so a narrow desktop pane folds
 *  like the phone and a widened pane or full screen gets the column. */
const SIDE_MIN = 800;

/** The parts' frame with a side panel: from SIDE_MIN px a column on the right that stays in view (collapsible to a
 *  rail); narrower, one "Time and files" fold at the foot, closed until opened (remembered on this device). Either
 *  holds nothing when every side part is empty. `item`: the task, for Pop out, Full screen and the link. */
export function SideFrame({ main, side, note, item }: { main: ReactNode; side: ReactNode; note: ReactNode; item: string }) {
  const ui = useUI();
  const store = useStore();
  const ref = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(false);
  const [open, setOpen] = useSideFold();
  const collapsed = store.isHiddenRef(INFO_REF, ui.layout);
  const setCollapsed = (v: boolean) => { if (!store.readOnly) void store.setHidden(INFO_REF, v, ui.layout); };
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fit = () => setWide(el.clientWidth >= SIDE_MIN);
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  // the `i` key: whichever this layout shows
  const toggle = useRef(() => {});
  toggle.current = () => { if (wide) setCollapsed(!collapsed); else setOpen(!open); };
  useEffect(() => {
    const on = () => toggle.current();
    window.addEventListener(TOGGLE, on);
    return () => window.removeEventListener(TOGGLE, on);
  }, []);
  // empty: no part body in it renders anything (FramePart hides itself the same way)
  const none = "[&:not(:has([data-part-body]:not(:empty)))]:hidden";
  const key = "I";
  return (
    <div ref={ref} data-side={wide ? (collapsed ? "rail" : "column") : "fold"}
      className={cn("grid grid-cols-1 gap-6", wide && (collapsed ? "grid-cols-[minmax(0,1fr)_auto] items-start gap-4" : "grid-cols-[minmax(0,1fr)_minmax(300px,36%)] items-start gap-8"))}>
      <div className="grid min-w-0 grid-cols-1 gap-6">{main}{note}</div>
      {wide ? collapsed
        ? <div data-testid="detail-side" className={cn("sticky top-2", none)}>
            <button type="button" data-testid="side-expand" aria-label={`Show ${SIDE_TITLE.toLowerCase()}`} title={`Show ${SIDE_TITLE.toLowerCase()} (${key})`} onClick={() => setCollapsed(false)}
              className="flex flex-col items-center gap-2 rounded-lg border border-line px-1.5 py-3 text-[12.5px] text-fg-3 hover:border-line-strong hover:text-fg">
              <PanelRightOpen className="size-4" /><span className="[writing-mode:vertical-rl]">{SIDE_TITLE}</span>
            </button>
            {/* the parts stay mounted (their data and timers), out of sight */}
            <div hidden>{side}</div>
          </div>
        : <div data-testid="detail-side" aria-label={SIDE_TITLE} className={cn("sticky top-2 grid min-w-0 grid-cols-1 gap-5 border-l border-line pl-6 text-[13.5px]", none)}>
            <div className="-mr-2 -mt-1.5 flex items-center gap-0.5">
              <h3 className="min-w-0 flex-1 truncate text-[13px] font-semibold text-fg-2">{SIDE_TITLE}</h3>
              <SideMenu item={item} />
              <Button variant="ghost" size="icon" className="size-8" data-testid="side-collapse" aria-label={`Hide ${SIDE_TITLE.toLowerCase()}`}
                title={`Hide ${SIDE_TITLE.toLowerCase()} (${key})`} disabled={store.readOnly} onClick={() => setCollapsed(true)}><PanelRightClose /></Button>
            </div>
            {side}
          </div>
        : <details data-testid="detail-side" open={open} onToggle={(e) => setOpen(e.currentTarget.open)} className={cn("group/side border-t border-line pt-1", none)}>
            <summary className="flex min-h-11 cursor-pointer list-none items-center gap-1.5 text-[13.5px] text-fg-3 hover:text-fg" data-testid="detail-side-open">
              <ChevronRight className="size-3.5 transition-transform group-open/side:rotate-90" /><span className="flex-1">{SIDE_TITLE}</span>
              {/* the menu's own clicks must not open or close the fold */}
              <span onClick={(e) => e.preventDefault()}><SideMenu item={item} /></span>
            </summary>
            <div className="mt-3 grid grid-cols-1 gap-6">{side}</div>
          </details>}
    </div>
  );
}

/** The panel on its own (`?only=info` in a pop-out or full screen): "Time and files for <task>", then the parts. */
export function InfoOnly({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div data-testid="detail-side" data-side="only" className="grid min-w-0 grid-cols-1 gap-6 text-[13.5px]">
      <h2 className="min-w-0 text-[15px] font-semibold text-fg-2"><span>{SIDE_TITLE}</span><span className="font-normal text-fg-3"> for {title}</span></h2>
      {children}
    </div>
  );
}

/** The side panel's "...": Full screen, Pop out, Copy link (the pane menu's verbs and words; Hide is the collapse
 *  button beside it). Pop out reuses one window for every task's panel, at the size it was last left. */
function SideMenu({ item }: { item: string }) {
  const ui = useUI();
  const store = useStore();
  const task: PaneRef = { kind: "task", id: item };
  const canPop = !isPopWindow() && canPopOut(ui.layout, typeof navigator === "undefined" ? "" : navigator.userAgent);
  const link = `${refUrl(task)}?full=1&${ONLY}=info`;
  const FullIcon = verbIcon("full"), PopIcon = verbIcon("popout"), LinkIcon = verbIcon("link");
  const full = () => go(ui.route.screen, ui.route.task, { ...Object.fromEntries(ui.route.params), full: "1", [ONLY]: "info" });
  const pop = () => {
    const w = window.open(`${refUrl(task)}?${ONLY}=info`, popName(ui.layout, INFO_REF), popFeatures(task, rememberedPop(store.refStates, INFO_REF, ui.layout)));
    if (!w) store.notify({ tone: "error", title: "The browser blocked the window", detail: "Allow pop-ups for this site, then try again." });
  };
  const copy = () => {
    const done = () => store.notify({ tone: "info", title: "Link copied", detail: link });
    const shell = androidShell();
    if (shell) { shell.shareLink(link, SIDE_TITLE); done(); }
    else navigator.clipboard?.writeText(link).then(done, () => store.notify({ tone: "error", title: "Couldn't copy the link", detail: link }));
  };
  if (ui.solo) return null;
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button variant="ghost" size="icon" className="size-8" aria-label={`${SIDE_TITLE} actions`} data-testid="side-menu"><Ellipsis /></Button>
      </MenuTrigger>
      <MenuContent>
        <MenuItem onSelect={full}><FullIcon />{verb("full").name}</MenuItem>
        {canPop && <MenuItem onSelect={pop}><PopIcon />{verb("popout").name}</MenuItem>}
        <MenuItem onSelect={copy}><LinkIcon />{verb("link").name}</MenuItem>
      </MenuContent>
    </Menu>
  );
}
