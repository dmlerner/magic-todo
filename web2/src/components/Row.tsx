import { Archive, Check, ChevronRight, CloudUpload, CornerDownRight, EyeOff, Folder, Paperclip, Repeat2, Sparkle, Square, X } from "lucide-react";
import { useState, type PointerEvent } from "react";
import { useStore } from "@/data/store";
import { addDays, dayOf, repeatShort } from "@/lib/dates";
import { armDrag, useDragging } from "./DragLayer";
import { blockedBy, hiddenIn, isHidden, isUnread, progress, runFor } from "@/data/selectors";
import type { Task } from "@/data/types";
import { folderProjectLabel, listName, projectOf } from "@/data/lists";
import { subtreeCost, usd } from "@/lib/sort";
import { STATUS, statusOf, whenOf, type Status } from "@/lib/status";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { plainHeadline } from "@/lib/headline";
import { DragHandle, SelectCircle, SwipeReveal, useLongPress, useSwipe, type SwipeSides } from "./touch";
import { shortName, SURFACES, verb } from "@/verbs";
import { verbIcon } from "./verbIcons";
import { useVerbRun } from "./verbRun";
import { RowTime } from "./Timing";
import { InsideMenu } from "./PaneMenu";
import type { PaneRef } from "@/lib/pane";
import { ProgressBadge } from "./badges";

/** Alex's circle: Open, Blocked (a bar through it), Snoozed (dashed) and Done (checked). Tap ticks it. */
export function CheckCircle({ task, late, onDone, size = 22, className, shape = "circle", label }: { task: Task; late?: boolean; onDone: () => void; size?: number; className?: string; shape?: "circle" | "bar" | "dash"; label?: string }) {
  const { readOnly } = useStore();
  const [pressed, setPressed] = useState(false);
  const done = task.status === "done" || pressed;
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={done}
      aria-label={done ? `Done: ${task.title}` : `Mark done: ${task.title}`}
      title={label}
      data-track="check-done"
      aria-disabled={readOnly || undefined}
      data-write
      onClick={(e) => {
        e.stopPropagation();
        if (readOnly) return;
        if (task.status === "done") return onDone();
        setPressed(true);
        setTimeout(() => { onDone(); setPressed(false); }, 420);
      }}
      className={cn("group/check relative grid size-11 shrink-0 place-items-center rounded-full outline-offset-0 pointer-fine:size-8", className)}
    >
      <span
        className={cn(
          "relative grid place-items-center rounded-full border-[1.75px] transition-[background-color,border-color,transform] duration-200",
          done ? "border-accent bg-accent animate-pop" : late ? "border-late/80 group-hover/check:border-late group-hover/check:bg-late/10" : "border-fg-4 group-hover/check:border-fg-2 group-hover/check:bg-white/[0.04]",
          !done && shape === "dash" && "border-dashed",
        )}
        style={{ width: size, height: size }}
      >
        {!done && shape === "bar" && <span className="absolute h-[1.75px] w-[55%] rounded-full bg-fg-3" data-testid="glyph-bar" />}
        {done && (
          <svg viewBox="0 0 24 24" className="size-[70%]" fill="none" stroke="var(--color-accent-ink)" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M5 12.5l4.5 4.5L19 7.5" strokeDasharray="24" className="animate-[check-draw_260ms_var(--ease-out)_both]" />
          </svg>
        )}
      </span>
    </button>
  );
}

const TONE = { dim: "text-fg-3", today: "text-today", claude: "text-claude", late: "text-late", accent: "text-accent", plain: "text-fg-3" };

/** Claude's states: a spark (amber needs you, violet running or queued), a cross, a square, a small box. Not tickable:
 *  the tap goes to the row, which opens it. */
function ClaudeGlyph({ status, unread, size, className }: { status: Status; unread: boolean; size: number; className?: string }) {
  const g = STATUS[status];
  const px = size * 0.85;
  return (
    <span className={cn("relative grid size-11 shrink-0 place-items-center pointer-fine:size-8", TONE[g.tone], className)} data-testid="status-glyph" data-status={status} role="img" aria-label={g.label}>
      {g.glyph === "spark" || g.glyph === "spark-ring" ? (
        <Sparkle style={{ width: px, height: px }} fill={g.glyph === "spark" ? "currentColor" : "none"} strokeWidth={1.75}
          className={cn(status === "running" && "motion-safe:animate-[spin_6s_linear_infinite]")} />
      ) : g.glyph === "cross" ? <X style={{ width: px, height: px }} strokeWidth={2.6} />
        : g.glyph === "square" ? <Square style={{ width: px * 0.8, height: px * 0.8 }} fill="currentColor" strokeWidth={0} />
        : g.glyph === "check" ? <Check style={{ width: px, height: px }} strokeWidth={3} />
        : <Archive style={{ width: px * 0.8, height: px * 0.8 }} strokeWidth={1.75} />}
      {unread && <span className="absolute right-[9px] top-[9px] size-2 rounded-full bg-accent ring-2 ring-canvas pointer-fine:right-[3px] pointer-fine:top-[3px]" data-testid="unread-dot" />}
    </span>
  );
}

type RowProps = { task: Task; context?: string | null; depth?: number; showList?: boolean; showDue?: boolean; fold?: { open: boolean; toggle: () => void } | null; plain?: boolean; drag?: boolean; dragDay?: boolean; lines?: 2 | 3;
  /** The small size (the calendar chip, design 4.1): `chip` is glyph, title of up to two lines and a small meta line; `mini` is glyph and one-line title (a month cell). `chipLate`: days late, said on the meta line. `past`: dimmed (done that day). */
  size?: "chip" | "mini"; chipLate?: number; past?: boolean;
  /** Show when it was added ("2 h ago") as the when: the Recent and Just added lists (todo n46f). */
  added?: boolean;
  /** Show when it last changed ("edited 35 min ago") as the when: lists sorted by date modified (todo 6rd5). */
  edited?: boolean };

// The cursor follows the mouse only when the mouse really moves: a list that reorders or scrolls
// under a still pointer (Ctrl+arrows, j/k) must not hand the cursor to whatever row lands there.
let lastXY = "";
function pointerMoved(e: React.MouseEvent): boolean {
  const xy = `${e.screenX},${e.screenY}`;
  if (xy === lastXY) return false;
  lastXY = xy;
  return true;
}

/** The one row (design 4.3): glyph, priority mark, title, second line, when. Every list draws a task with it.
 *  `plain`: a resting repeating task shown where it belongs (Today's Next up), so not dimmed.
 *  `drag`: can be dragged with a mouse to reorder / reparent, and is a drop target (Tasks). */
export function Row({ task, context, depth = 0, showList = true, showDue = true, fold, plain, drag, dragDay, lines = 2, added, edited, size, chipLate = 0, past }: RowProps) {
  const { now, tasks, complete, runs, readOnly, online, pending, folders } = useStore();
  // its list, else (top level) its Claude folder's project: list and project are one (UI 20). A folder in an area
  // with no project of its own files under Life but shows its area/subfolder ("house/lawn", todo bj8h).
  const list = task.list ? listName(task.list) : task.parent ? null : folderProjectLabel(task.assignee_cwd, folders);
  // finer than the list it is filed (and grouped) under: shown even inside that list's group
  const finer = !!list && !task.list && !task.parent && list !== listName(projectOf(task.assignee_cwd, folders));
  const ui = useUI();
  const runVerb = useVerbRun();
  const phone = ui.layout === "phone";
  const desk = ui.layout === "desktop";
  const cost = subtreeCost(tasks).get(task.id) ?? 0;
  const p = progress(tasks, task.id);
  const run = runFor(runs, task.id);
  const block = task.status === "open" && !task.archived ? blockedBy(tasks, task) : null;
  const late = !!task.due && task.due < now.slice(0, 10) && task.status === "open";
  const snoozed = task.status === "open" && isHidden(task, now);
  // Hidden with Hide, itself or under a parent: only `is:hidden` (or a question / failure, F4) draws it, so say so (F13).
  const hidden = hiddenIn(tasks, task);
  const status = statusOf(task, run, { blocked: !!block && block.blockers.length > 0, snoozed });
  const unread = !!run && isUnread(run);
  const dim = snoozed && !plain && !run;
  const active = ui.route.task === task.id;
  const isCursor = ui.cursor === task.id && !phone;
  const isSel = ui.selected.has(task.id);
  const dragging = useDragging(task.id);
  const open = task.status === "open" && !(run && run.status !== "waiting");
  // A done task (Claude's too, unless a reply is going) can only be archived.
  const doneHere = task.status === "done" && !(run && (run.status === "running" || run.status === "queued"));
  const canSwipe = !readOnly && !task.archived && !ui.selectMode && (open || doneHere);

  // Swipe (touch): right is the status's main verb (Done); left puts it away (Not today when open, Archive when
  // finished). The verbs are SURFACES.swipe (src/verbs.ts). History has Undo and "Pick a day".
  const swipeVerbs = open ? SURFACES.swipe.open : SURFACES.swipe.finished;
  const side = (id: string, leaves: boolean) => { const Icon = verbIcon(id); return { label: shortName(id), icon: <Icon strokeWidth={id === "done" || id === "seen" ? 3 : undefined} />, leaves }; };
  const sides: SwipeSides = !canSwipe ? {} : open
    ? { right: side(swipeVerbs.right, true), left: side(swipeVerbs.left, true) }
    : { left: side(swipeVerbs.left, true), ...(unread ? { right: side(swipeVerbs.right, false) } : {}) };
  const sw = useSwipe(sides, (dir) => {
    const id = dir > 0 ? swipeVerbs.right : swipeVerbs.left;
    // Snooze by swipe takes the table's default value: tomorrow.
    runVerb(id === "snooze" ? `snooze:${addDays(dayOf(now), 1)}` : id, [task.id]);
  });
  const { dx, leaving } = sw;
  // Long-press: the action sheet (RowSheet). Not while selecting (tapping selects), swiping, or on a deleted row.
  const selecting = ui.selectMode;
  const lp = useLongPress(() => { sw.reset(); ui.setSheetFor(task.id); }, !selecting && !task.archived && !leaving);
  const onDown = (e: PointerEvent) => {
    lp.down(e);
    if (e.pointerType === "mouse") { if ((drag || dragDay) && online) armDrag(e, task.id, task.title); return; }
    sw.down(e);
  };
  const onMove = (e: PointerEvent) => { lp.move(e); sw.move(e); };
  const onUp = () => { lp.end(); sw.up(); };

  // Second line: the start of the last message for Needs you and finished Claude work, the step Claude is on
  // for Running; otherwise the meta.
  const rawMessage = status === "needs" ? run?.question ?? null
    : status === "running" ? run?.last?.summary ?? null
    : ["done", "failed", "stopped"].includes(status) ? task.assignee_result || (status === "stopped" ? "Stopped by you" : null) : null;
  const message = rawMessage ? plainHeadline(rawMessage) || null : null;
  const when = whenOf(task, run, status, { now, showDue, added, edited, since: status === "needs" ? run?.finished ?? task.modified ?? run?.started ?? null : null });
  const whenEl = when && (
    <span className={cn("shrink-0 whitespace-nowrap text-[13px] tnum", when.tone === "late" ? "text-late" : when.tone === "today" ? "text-today" : when.tone === "claude" ? "text-claude" : "text-fg-3")} data-testid="row-when" data-tone={when.tone}>{when.text}</span>
  );

  // Fixed order, each with its own slot: hidden, list, repeat, subtasks done of total, tags, files, estimate, cost.
  const meta = (
    <>
      {pending(task.id) && <span className="inline-flex items-center text-fg-3" title="Saved on this device; not on the server yet" aria-label="Not sent yet" data-testid="pending"><CloudUpload className="size-3.5" /></span>}
      {hidden && (
        <span className="inline-flex shrink-0 items-center gap-1 rounded border border-line px-1.5 text-[12px] font-medium leading-[18px] text-fg-3" data-slot="hidden" data-testid="row-hidden"
          title={task.hidden ? "Hidden: out of every list until you unhide it (its menu, or todo unhide)" : "Under a hidden task: out of every list until that one is unhidden"}>
          <EyeOff className="size-3" />Hidden
        </span>
      )}
      {context && (
        <span className="inline-flex min-w-0 items-center gap-1 truncate text-[13px] text-fg-3"><CornerDownRight className="size-3.5 shrink-0" />{context}</span>
      )}
      {(showList || finer) && list && <span className="inline-flex items-center gap-1 text-[13px] text-fg-3" data-slot="list"><Folder className="size-3.5" />{list}</span>}
      {task.repeat && (
        <span className="inline-flex items-center gap-1 text-[13px] text-fg-3 tnum" data-slot="repeat" title={`Repeats every ${task.repeat.every}`}><Repeat2 className="size-3.5" />{repeatShort(task.repeat.every)}</span>
      )}
      <ProgressBadge {...p} />
      {task.tags.filter((t) => !t.startsWith("model:") && t !== "needs-alex").slice(0, 2).map((t) => (
        <span key={t} className="text-[13px] text-fg-3" data-slot="tag">#{t}</span>
      ))}
      {(task.artifacts ?? 0) > 0 && (
        <span className="inline-flex items-center gap-0.5 text-[12.5px] text-fg-3 tnum" title={`${task.artifacts} ${task.artifacts === 1 ? "deliverable" : "deliverables"}: open the task to view`} aria-label={`${task.artifacts} deliverables`} data-testid="artifact-count">
          <Paperclip className="size-3.5" />{task.artifacts! > 1 && task.artifacts}
        </span>
      )}
      <RowTime task={task} />
      {cost >= 0.01 && (
        <span className="text-[12.5px] text-fg-3 tnum" title="Claude usage, its subtasks' included (API-equivalent dollars)" data-testid="claude-cost">{usd(cost)}</span>
      )}
    </>
  );
  const blockedNote = block && block.blockers.length > 0
    ? `Blocked by ${block.blockers.map((b) => b.title).join(", ")}${block.via.id !== task.id ? ` (on “${block.via.title}”)` : ""}` : undefined;
  const shape = status === "blocked" ? "bar" : status === "snoozed" ? "dash" : "circle";
  // A circle is Alex's to tick; Claude's finished work is a lime check that opens.
  const ticks = STATUS[status].ticks && !(status === "done" && !!run && !task.chat);

  if (size) {
    const mini = size === "mini";
    const done = task.status === "done";
    const canDrag = online && !readOnly && !done && !task.archived && !(mini && past);
    return (
      <div role="row" data-testid={mini ? "cal-month-title" : "cal-chip"} data-kind={mini ? "due" : undefined} data-chip={task.id} data-task={task.id} data-status={status} data-selected={isSel || undefined}
        onPointerDown={(e) => { if (canDrag && e.pointerType === "mouse") armDrag(e, task.id, task.title); }}
        onClick={(e) => { if (e.metaKey || e.ctrlKey) ui.toggleSelect(task.id); else ui.open(task.id); }}
        className={cn("flex cursor-pointer gap-1 text-left", mini ? "min-w-0 items-center overflow-hidden rounded bg-raised pl-0.5 pr-1" : "items-start rounded-lg border bg-raised py-1.5 pl-1 pr-2", !mini && (isSel ? "border-accent bg-accent/[0.08]" : "border-line"), mini && isSel && "bg-accent/[0.08]", dragging && "opacity-40", (done || past) && "opacity-60")}>
        {ticks
          ? <CheckCircle task={task} late={late} onDone={() => complete(task.id)} size={mini ? 14 : 20} shape={shape} label={blockedNote} className={mini ? "!size-5 pointer-fine:!size-5" : "!size-6 pointer-fine:!size-6"} />
          : <ClaudeGlyph status={status} unread={unread} size={mini ? 11 : 15} className={mini ? "!size-5 pointer-fine:!size-5" : "!size-6 pointer-fine:!size-6"} />}
        <span className="min-w-0 flex-1 pt-px">
          <span className={cn("break-words leading-[1.25] text-fg", mini ? "block truncate text-[12px]" : "line-clamp-2 text-[13px]", chipLate > 0 && mini && "text-late", done && "line-through decoration-fg-4")}>{task.title}</span>
          {!mini && (task.repeat || list || (chipLate > 0 && task.due)) && (
            <span className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-1.5 text-[11.5px] text-fg-3">
              {task.repeat && <span className="inline-flex items-center gap-1 text-fg-3 tnum" data-slot="repeat"><Repeat2 className="size-3" />{repeatShort(task.repeat.every)}</span>}
              {list && <span className="truncate">{list}</span>}
              {chipLate > 0 && <span className="text-late" data-when>late {chipLate}d</span>}
            </span>
          )}
        </span>
      </div>
    );
  }

  return (
    <div className={cn("relative overflow-hidden", dragging && "opacity-40", isSel && depth > 0 && "bg-accent/[0.07]")} style={{ paddingLeft: depth ? depth * (phone ? 20 : 26) : undefined }}
      {...(drag ? { "data-drop-task": task.id, "data-parent": task.parent ?? "", "data-depth": depth } : {})}>
      {(active || isSel) && !phone && <span className={cn("absolute inset-y-1.5 left-0 z-[1] w-[3px] rounded-r-full", isSel ? "bg-accent" : "bg-fg")} />}
      <SwipeReveal dx={dx} sides={sides} />
      <div
        ref={sw.rowRef}
        role="row"
        data-task={task.id}
        data-status={status}
        data-priority={task.priority ?? undefined}
        data-selected={isSel || undefined}
        data-cursor={isCursor || undefined}
        aria-selected={active || isSel}
        onClick={(e) => {
          if (lp.fired.current) { lp.fired.current = false; return; }
          if (selecting) return ui.toggleSelect(task.id);
          if (sw.swiped()) return;
          if (!phone && (e.metaKey || e.ctrlKey)) return ui.toggleSelect(task.id);
          if (!phone && e.shiftKey) return ui.selectRange(task.id);
          ui.open(task.id);
        }}
        onMouseMove={(e) => { if (!phone && ui.cursor !== task.id && pointerMoved(e)) ui.setCursor(task.id); }}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={onUp}
        onContextMenu={lp.onContextMenu}
        onPointerCancel={() => { lp.end(); sw.cancel(); }}
        style={sw.style}
        className={cn(
          "group relative flex cursor-pointer items-center bg-canvas",
          phone ? (depth ? "min-h-[52px] gap-1 py-1 pl-2 pr-4" : "min-h-[54px] gap-1 py-[3px] pl-2 pr-4") : desk ? "min-h-[44px] gap-1 py-1 pl-2.5 pr-3" : "min-h-[56px] gap-1.5 py-2 pl-3 pr-4",
          (isCursor || active) && "bg-[#111114]",
          isSel && "bg-accent/[0.07]",
          task.status === "done" && "[&_[role=checkbox]]:opacity-60",
          (dim || status === "archived") && "[&>*:not(.snz)]:opacity-60",
        )}
      >
        {fold !== undefined && (
          <button type="button" data-track="row-fold" aria-label={fold?.open ? "Collapse" : "Expand"} disabled={!fold}
            onClick={(e) => { e.stopPropagation(); fold?.toggle(); }}
            className={cn("-mr-1.5 grid w-5 shrink-0 place-items-center self-stretch text-fg-3 hover:text-fg", !fold && "invisible")}>
            <ChevronRight className={cn("size-3.5 transition-transform duration-150", fold?.open && "rotate-90")} />
          </button>
        )}
        {selecting ? (
          <SelectCircle on={isSel} label={task.title} />
        ) : ticks ? (
          <CheckCircle task={task} late={late} onDone={() => complete(task.id)} size={desk ? 18 : 22} shape={shape} label={blockedNote} />
        ) : (
          <ClaudeGlyph status={status} unread={unread} size={desk ? 15 : 18} />
        )}

        <div className="min-w-0 flex-1">
          <div className={cn("flex gap-x-3", desk ? "items-center" : "items-start")}>
            <div className={cn("min-w-0 max-w-full flex-1 font-[450] text-fg [overflow-wrap:anywhere]", task.priority === "high" && "font-semibold before:mr-1 before:font-extrabold before:content-['!']", task.priority === "low" && "text-fg-3", desk ? "truncate" : lines === 3 ? "line-clamp-3" : "line-clamp-2", phone && !depth ? "text-[16px] leading-[22px]" : "text-[15px] leading-5", (task.status === "done" || status === "archived") && "text-fg-3")}>
              {task.title}
            </div>
            {desk && <div className="flex min-w-0 max-w-[40%] shrink items-center gap-3 overflow-hidden whitespace-nowrap" data-testid="row-meta">{meta}</div>}
            {!desk && when && <span className="pt-[3px]">{whenEl}</span>}
          </div>
          {message ? (
            <div className={cn("truncate text-[13.5px] leading-[19px]", status === "needs" ? "text-fg-2" : "text-fg-3")} data-testid="row-message">{message}</div>
          ) : !desk ? (
            <div className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1 empty:hidden">{meta}</div>
          ) : null}
        </div>

        {desk && <div className="flex min-w-[96px] shrink-0 justify-end">{whenEl}</div>}
        {desk && task.status === "open" && SURFACES.hover.map((id) => {
          // The hover buttons (desktop): SURFACES.hover in src/verbs.ts.
          const Icon = verbIcon(id);
          return (
            <button key={id} type="button" aria-label={shortName(id)} title={verb(id).name} data-track={id === "snooze" ? "row-not-today" : `row-${id}`} data-write data-hover-verb={id}
              onClick={(e) => { e.stopPropagation(); if (!readOnly) runVerb(id, [task.id]); }}
              className="snz grid size-7 place-items-center rounded-md text-fg-3 opacity-0 transition-opacity hover:bg-white/[0.07] hover:text-fg group-hover:opacity-100">
              <Icon className="size-4" />
            </button>
          );
        })}
        {selecting && drag && online && !task.archived && <DragHandle id={task.id} title={task.title} />}
        {ui.layout === "tablet" && !selecting && <ChevronRight className="size-4 shrink-0 text-fg-4" />}
      </div>
    </div>
  );
}

/** A group of rows: lines between hairlines, not a card (design 4.11, UI 19). */
export function RowGroup({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("border-y border-line [&>*+*]:border-t [&>*+*]:border-line", className)}>
      {children}
    </div>
  );
}

/** A section's header: sentence case, the count beside it. `tone` is kept for callers but draws no colour: colour
 *  belongs to the glyph column, the when slot and the primary button (design 4.11, UI 19). */
export function SectionHeader({ title, count, right, sub, refv }: { title: string; count?: number; tone?: "late" | "today" | "claude" | "accent"; right?: React.ReactNode; sub?: React.ReactNode;
  /** The section's ref (`section:<view>/<slug>`): a "..." on hover (a long-press on touch) with Hide and Copy link (design-panes F1). */
  refv?: PaneRef | null }) {
  const [open, setOpen] = useState(false);
  const lp = useLongPress(() => setOpen(true), !!refv);
  return (
    <div className="group/inside flex items-end justify-between gap-3 px-1 pb-2 pt-1 max-md:pb-1.5 max-md:pt-0.5" data-testid="section-header"
      {...(refv ? { onPointerDown: (e: PointerEvent) => { if (!(e.target as HTMLElement).closest("button, a")) lp.down(e); }, onPointerMove: lp.move, onPointerUp: lp.end, onPointerCancel: lp.end, onContextMenu: lp.onContextMenu } : {})}>
      <div className="flex min-w-0 items-baseline gap-2">
        <h2 className="text-[13px] font-semibold text-fg-2">{title}</h2>
        {count !== undefined && <span className="text-[13px] font-medium text-fg-3 tnum">{count}</span>}
        {sub && <span className="truncate text-[13px] text-fg-3">{sub}</span>}
        {refv && <InsideMenu refv={refv} open={open} onOpenChange={setOpen} label={title} className="-my-2 self-center" />}
      </div>
      {right}
    </div>
  );
}

/** The row for the other kinds of item (design 4.3, UI 17): a change, a ticket, a question, a job. The same slots as a
 *  task's row, in the same order and sizes: glyph, title, second line, when; then the item's own buttons (a change's
 *  inverse, a job's Pause). Tap opens (`onOpen`); no tick, since none of them is done by a tap. */
export function ItemRow({ kind, id, glyph, title, second, when, whenTone, onOpen, active, dim, strike, buttons, lines = 2, testid, data, swipeLeft }: {
  kind: "change" | "ticket" | "job" | "file"; id: string;
  glyph: React.ReactNode; title: React.ReactNode; second?: React.ReactNode; when?: string | null; whenTone?: "late" | "today" | "claude";
  onOpen?: () => void; active?: boolean; dim?: boolean; strike?: boolean; buttons?: React.ReactNode; lines?: 1 | 2;
  testid?: string; data?: Record<string, string | boolean | undefined>;
  /** A swipe left (touch), as on a task's row (design 4.3, MTD-4nvrc3): a change's inverse. The row stays (it acts
   *  at once and snaps back). `null`: the row could swipe but can't now (an undone change); the row is laid out the
   *  same either way. Left out: the row has no swipe at all. */
  swipeLeft?: { label: string; icon: React.ReactNode; act: () => void } | null;
}) {
  const ui = useUI();
  const sides: SwipeSides = swipeLeft ? { left: { label: swipeLeft.label, icon: swipeLeft.icon, leaves: false } } : {};
  const sw = useSwipe(sides, () => swipeLeft?.act());
  const phone = ui.layout === "phone";
  const desk = ui.layout === "desktop";
  const whenEl = when && (
    <span className={cn("shrink-0 whitespace-nowrap text-[13px] tnum", whenTone === "late" ? "text-late" : whenTone === "today" ? "text-today" : whenTone === "claude" ? "text-claude" : "text-fg-3")} data-testid="row-when">{when}</span>
  );
  const dataAttrs = Object.fromEntries(Object.entries(data ?? {}).filter(([, v]) => v !== undefined && v !== false).map(([k, v]) => [`data-${k}`, v === true ? "" : v]));
  const swipes = swipeLeft !== undefined;
  const row = (
    <div role="row" data-kind={kind} data-item={id} data-testid={testid} aria-selected={active || undefined} {...dataAttrs}
      // The title is plain text (a button inside would keep the line clamp and the strike-through off it): the row
      // opens on a tap, and on Enter or Space when focused.
      tabIndex={onOpen ? 0 : undefined}
      onClick={onOpen || swipes ? (e) => { if (sw.swiped() || !onOpen || (e.target as HTMLElement).closest("button,a")) return; onOpen(); } : undefined}
      {...(swipes ? { ref: sw.rowRef, onPointerDown: sw.down, onPointerMove: sw.move, onPointerUp: sw.up, onPointerCancel: sw.cancel, style: sw.style } : {})}
      onKeyDown={onOpen ? (e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onOpen(); } } : undefined}
      className={cn(
        "group relative flex items-center bg-canvas",
        onOpen && "cursor-pointer hover:bg-[#101013]",
        phone ? "min-h-[54px] gap-1 py-[3px] pl-2 pr-2" : desk ? "min-h-[44px] gap-1 py-1 pl-2.5 pr-2" : "min-h-[56px] gap-1.5 py-2 pl-3 pr-2",
        active && "bg-[#111114]",
      )}>
      {active && <span className="absolute inset-y-1.5 left-0 z-[1] w-[3px] rounded-r-full bg-fg" />}
      <span className={cn("grid size-11 shrink-0 place-items-center pointer-fine:size-8 [&_svg]:size-[18px] pointer-fine:[&_svg]:size-4", dim && "opacity-60")} data-testid="item-glyph">{glyph}</span>
      <div className="min-w-0 flex-1">
        <div className={cn("flex gap-x-3", desk ? "items-center" : "items-start")}>
          <div className={cn("min-w-0 max-w-full flex-1 font-[450] [overflow-wrap:anywhere]", desk || lines === 1 ? "truncate" : "line-clamp-2",
            phone ? "text-[16px] leading-[22px]" : "text-[15px] leading-5", dim ? "text-fg-3" : "text-fg", strike && "line-through decoration-fg-4")}>
            {title}
          </div>
          {desk && second && <div className="flex min-w-0 max-w-[45%] shrink items-center gap-3 truncate text-[13px] text-fg-3">{second}</div>}
          {!desk && whenEl && <span className="pt-[3px]">{whenEl}</span>}
        </div>
        {!desk && second && <div className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1 text-[13px] leading-[18px] text-fg-3">{second}</div>}
      </div>
      {desk && <div className="flex min-w-[96px] shrink-0 justify-end">{whenEl}</div>}
      {buttons}
    </div>
  );
  if (!swipes) return row;
  return (
    <div className="relative overflow-hidden">
      <SwipeReveal dx={sw.dx} sides={sides} />
      {row}
    </div>
  );
}
