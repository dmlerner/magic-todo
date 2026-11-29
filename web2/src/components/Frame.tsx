// The detail frame every kind of item is drawn in (docs/design-ground-up-ui.md 4.4): tasks, Claude's tasks,
// chats (screens/TaskPage.tsx) and Pebble tickets and questions (components/Pebble.tsx TicketPage). The parts
// come in one order and each is drawn only when it holds something; the bar on top says where the item was
// opened from, its position there, and steps to the previous and next item (lib/advance.ts).
import { ArrowLeft, ChevronDown, ChevronUp, Search, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { Button } from "@/components/ui/button";
import { FullExit, HiddenHere, InsideMenu } from "@/components/PaneMenu";
import { InfoOnly, SideFrame } from "@/components/SidePanel";
import { useLongPress } from "@/components/touch";
import { useStore } from "@/data/store";
import { fmtRef, partRef, type FrameKind, type PaneRef } from "@/lib/pane";
import { positionIn, type Position } from "@/lib/advance";
import { go, type Route } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

export function Section({ title, right, children, className }: { title: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={className}>
      <div className="mb-2.5 flex items-center gap-3">
        <h3 className="text-[13px] font-semibold text-fg-2">{title}</h3>
        {right && <div className="ml-auto">{right}</div>}
      </div>
      {children}
    </section>
  );
}

/** The detail's parts, in the one order every kind of item uses (4.4, item 1). */
export const PARTS = ["header", "properties", "notes", "subtasks", "conversation", "chats", "files", "history"] as const;
export type Parts = Partial<Record<(typeof PARTS)[number], ReactNode>>;

/** The parts Hide can take out of a frame (design-panes F1): all but the header, which says what the item is. */
export const HIDEABLE_PARTS: readonly string[] = PARTS.filter((p) => p !== "header");
const PART_NAMES: Record<string, string> = { properties: "Properties", notes: "Notes", subtasks: "Subtasks", conversation: "Conversation", chats: "Chats", files: "Files", history: "History" };

/** One frame: each part in its place, drawn only when it has something in it (`empty:hidden`: a part
 *  whose pieces all render nothing takes no room). `frame` names the kind of detail: each part but the header then has
 *  a "..." on hover (a long-press on touch) with Hide, which takes `part:<frame>/<part>` out of every detail of that
 *  kind; a quiet line at the foot says what is hidden and opens the Hidden screen. */
/** `side` (todo tr0s): parts drawn in the task page's side panel ("Time and files", components/SidePanel.tsx), beside
 *  the rest on a wide frame and under one fold on a narrow one; with `only`, the frame is that panel alone (its own
 *  window or full screen). */
export function Frame({ parts, frame, side }: { parts: Parts; frame?: FrameKind; side?: { parts: readonly Part[]; item: string; title: string; only?: boolean } }) {
  const { isHiddenRef } = useStore();
  const hidden = frame ? HIDEABLE_PARTS.filter((p) => parts[p as keyof Parts] && isHiddenRef(fmtRef(partRef(frame, p)))) : [];
  const draw = (p: Part) => !parts[p] || hidden.includes(p) ? null : frame && p !== "header"
    ? <FramePart key={p} part={p} refv={partRef(frame, p)}>{parts[p]}</FramePart>
    : <div key={p} data-part={p} className="grid grid-cols-1 gap-6 empty:hidden">{parts[p]}</div>;
  const note = hidden.length > 0 && <HiddenHere names={hidden.map((p) => PART_NAMES[p] ?? p)} testid="hidden-parts" />;
  if (!side?.parts.length) return <>{PARTS.map(draw)}{note}</>;
  const sideParts = PARTS.filter((p) => side.parts.includes(p)).map(draw);
  if (side.only) return <InfoOnly title={side.title}>{sideParts}</InfoOnly>;
  return <SideFrame main={PARTS.filter((p) => !side.parts.includes(p)).map(draw)} side={sideParts} note={note} item={side.item} />;
}

export type Part = (typeof PARTS)[number];

/** A part with its "...": the menu sits in the gutter to the left, so it covers none of the part's own buttons; the
 *  part still takes no room when its pieces render nothing. */
function FramePart({ part, refv, children }: { part: string; refv: PaneRef; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const lp = useLongPress(() => setOpen(true));
  return (
    <div data-part={part} className="group/inside relative [&:has(>[data-part-body]:empty)]:hidden"
      onPointerDown={(e) => { if (!(e.target as HTMLElement).closest("button, a, [contenteditable], [role=row]")) lp.down(e); }}
      onPointerMove={lp.move} onPointerUp={lp.end} onPointerCancel={lp.end} onContextMenu={lp.onContextMenu}>
      <InsideMenu refv={refv} open={open} onOpenChange={setOpen} label={PART_NAMES[part] ?? part} className="absolute -left-7 top-0 z-[1] max-md:-left-1 max-md:-top-7" />
      <div data-part-body className="grid grid-cols-1 gap-6 empty:hidden">{children}</div>
    </div>
  );
}

/** Under 1200 px the detail is a page (Back on the left); from 1200 px a pane beside the list (Close on the
 *  right). By width alone (4.4, item 5). */
export const isPage = (layout: string) => layout !== "desktop";

/** Where the open item sits in the list it was opened from (ui.listCtx), if it is there. */
export function usePosition(id: string): Position | null {
  const ui = useUI();
  const ctx = ui.listCtx.current;
  return ctx && ctx.screen === ui.route.screen ? positionIn(ctx, id) : null;
}

/** The detail param of a Pebble ticket or question: `?pt=<project>:<id>` (components/Pebble.tsx). */
const PT = "pt";

/** Open an item of a list in the detail, in place of the open one (no new history entry, so Back still
 *  leaves the detail): a task by its id, a ticket or question by "<project>:<id>" (lists mix them: the
 *  Claude tab's questions are tickets). */
export function openItem(route: Route, id: string | null, replace = true) {
  const q = Object.fromEntries(route.params);
  delete q[PT];
  if (id?.includes(":")) go(route.screen, null, { ...q, [PT]: id }, replace);
  else go(route.screen, id, q, replace);
}

/** "Claude, Needs you, 3 of 23" with previous and next (4.4, item 6). `where` is drawn when there is no
 *  position (an item opened by a link): the task's crumbs, a ticket's project; `keepWhere` draws it in place
 *  of the list's name even then (a subtask: its parents say more than the list it was opened from). */
export function DetailBar({ id, where, keepWhere, menu, onClose, onFind }: { id: string; where: ReactNode; keepWhere?: boolean; menu?: ReactNode; onClose: () => void; onFind?: () => void }) {
  const ui = useUI();
  const open = (to: string) => openItem(ui.route, to);
  const page = isPage(ui.layout);
  const pos = usePosition(id);
  return (
    <div className={cn("flex shrink-0 items-center gap-1 border-b border-line bg-canvas/90 backdrop-blur-xl", page ? "h-14 px-1.5 pt-[env(safe-area-inset-top)]" : "h-14 px-3")} data-testid="detail-bar">
      {page && <Button variant="ghost" size="icon" onClick={onClose} aria-label="Back"><ArrowLeft className="!size-[22px]" /></Button>}
      {pos?.label && !keepWhere ? <div className="min-w-0 flex-1 truncate px-1 text-[13.5px] text-fg-3" data-testid="position-from">{pos.label}</div> : where}
      {pos && <>
        <span className="shrink-0 px-1 text-[13px] text-fg-3 tnum" data-testid="position">{pos.index + 1} of {pos.count}</span>
        <Button variant="ghost" size="icon" aria-label="Previous" disabled={!pos.prev} onClick={() => pos.prev && open(pos.prev)}><ChevronUp /></Button>
        <Button variant="ghost" size="icon" aria-label="Next" disabled={!pos.next} onClick={() => pos.next && open(pos.next)}><ChevronDown /></Button>
      </>}
      {onFind && <Button variant="ghost" size="icon" onClick={onFind} aria-label="Find in this" title="Find in this" data-testid="item-find-open"><Search /></Button>}
      {menu}
      {ui.solo === "full" ? <FullExit /> : !page && <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close"><X /></Button>}
    </div>
  );
}

/** The page opens at the start of Claude's last message (4.4, item 3): `[data-last-claude]` is brought to the
 *  top when it is below the fold, once on open and once more when the conversation has loaded. After that a
 *  live conversation (a chat, a running job) follows new messages while Alex is at the bottom. */
export function useOpenAt(scroller: RefObject<HTMLDivElement | null>, id: string, loaded: boolean, grow: unknown, follow: boolean) {
  const stick = useRef(false);
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const at = el.querySelector<HTMLElement>("[data-last-claude]");
    if (at) {
      const top = at.getBoundingClientRect().top - el.getBoundingClientRect().top;
      if (top > el.clientHeight - 120) el.scrollTop += top - 12;
    } else if (follow) el.scrollTo({ top: el.scrollHeight });
    stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  }, [id, loaded]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const el = scroller.current;
    if (el && follow && stick.current) el.scrollTo({ top: el.scrollHeight });
  }, [grow]); // eslint-disable-line react-hooks/exhaustive-deps
  return (e: React.UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };
}

/** Run `fn` after the browser has painted (two frames), so the first paint of a page makes no request
 *  (4.4, item 8): the page draws from the cache, then fetches. `fn` may return a cleanup. */
export function afterPaint(fn: () => void | (() => void)): () => void {
  let undo: void | (() => void);
  let t = 0;
  const raf = requestAnimationFrame(() => { t = window.setTimeout(() => { undo = fn(); }, 0); });
  return () => { cancelAnimationFrame(raf); clearTimeout(t); if (typeof undo === "function") undo(); };
}
