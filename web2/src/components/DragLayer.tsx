// Drag and drop with a mouse (desktop, or a tablet with a mouse): reorder and reparent tasks.
//
// A row that can be dragged calls armDrag() on pointerdown; past 5 px of movement the drag starts.
// Drop targets are found under the pointer: a task row (`data-drop-task`) splits into three bands,
// the top quarter = before it, the bottom quarter = after it, the middle = into it (a subtask);
// a list (`data-drop-list`: sidebar links, Tasks' list headers) = the end of that list.
// "After" a row whose subtasks are showing means "first among those subtasks", which is where the
// line is drawn. Esc cancels. The list near the top or bottom edge scrolls by itself.
// DragLayer draws the ghost and the drop line and makes the move through the store.
import { track } from "@/lib/metrics";
import { CornerDownRight, MoveRight } from "lucide-react";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { useStore } from "@/data/store";
import { canPlace, type Spot } from "@/data/order";
import { listName } from "@/data/lists";
import type { Task } from "@/data/types";
import { parse, weekday } from "@/lib/dates";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

type Target =
  | { kind: "row"; id: string; mode: "before" | "after" | "into"; spot: Spot; rect: DOMRect; indent: number }
  | { kind: "list"; list: string; spot: Spot; rect: DOMRect }
  | { kind: "day"; day: string; rect: DOMRect };
type Drag = { id: string; title: string; x: number; y: number; target: Target | null; touch?: boolean };

let drag: Drag | null = null;
let armed: { id: string; title: string; x: number; y: number } | null = null;
const subs = new Set<() => void>();
const set = (d: Drag | null) => { drag = d; subs.forEach((f) => f()); };
const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };

/** Is this task being dragged? (Re-renders only when the answer changes.) */
export const useDragging = (id: string) => useSyncExternalStore(subscribe, () => drag?.id === id);
const useDrag = () => useSyncExternalStore(subscribe, () => drag);

// Set by DragLayer: how to read the tasks and make the move.
const hooks: { tasks: () => Task[]; drop: (id: string, spot: Spot) => void; day: (id: string, day: string) => void; today: () => string } =
  { tasks: () => [], drop: () => {}, day: () => {}, today: () => "" };

const INDENT = 26; // px per depth in the Tasks tree (Row)
const EDGE = 56; // auto-scroll band

function resolve(x: number, y: number): Target | null {
  if (!drag) return null;
  const el = document.elementFromPoint(x, y) as HTMLElement | null;
  const tasks = hooks.tasks();
  const row = el?.closest<HTMLElement>("[data-drop-task]");
  if (row) {
    const id = row.dataset.dropTask!;
    const rect = row.getBoundingClientRect();
    const rel = (y - rect.top) / rect.height;
    const depth = Number(row.dataset.depth ?? 0);
    let mode: "before" | "after" | "into" = rel < 0.28 ? "before" : rel > 0.72 ? "after" : "into";
    let spot: Spot = mode === "before" ? { before: id } : mode === "after" ? { after: id } : { into: id };
    let indent = depth;
    if (mode === "after") {
      // The row's subtasks are showing right under it: "after" it means first among them.
      const rows = [...(row.closest("[data-drop-scope]") ?? document).querySelectorAll<HTMLElement>("[data-drop-task]")];
      const next = rows[rows.indexOf(row) + 1];
      if (next?.dataset.parent === id) { spot = { before: next.dataset.dropTask! }; indent = depth + 1; }
    }
    if (mode === "into" && tasks.find((t) => t.id === drag!.id)?.parent === id) return null; // already there
    if (!canPlace(tasks, drag.id, spot)) {
      if (mode === "into") return null;
      mode = "into";
      spot = { into: id };
      if (!canPlace(tasks, drag.id, spot)) return null;
    }
    return { kind: "row", id, mode, spot, rect, indent };
  }
  // A day (the calendar's columns, Today's week strip): a third kind of target. A past day takes nothing.
  const day = el?.closest<HTMLElement>("[data-drop-day]");
  if (day) return day.dataset.dropDay! >= hooks.today() ? { kind: "day", day: day.dataset.dropDay!, rect: day.getBoundingClientRect() } : null;
  const list = el?.closest<HTMLElement>("[data-drop-list]");
  if (list) return { kind: "list", list: list.dataset.dropList!, spot: { end: list.dataset.dropList! }, rect: list.getBoundingClientRect() };
  return null;
}

let scrollRaf = 0;
function autoScroll() {
  cancelAnimationFrame(scrollRaf);
  if (!drag) return;
  const box = document.getElementById("main-scroll");
  if (!box) return;
  const r = box.getBoundingClientRect();
  const dy = drag.y < r.top + EDGE ? -(r.top + EDGE - drag.y) : drag.y > r.bottom - EDGE ? drag.y - (r.bottom - EDGE) : 0;
  if (!dy) return;
  box.scrollTop += Math.sign(dy) * Math.min(18, 4 + Math.abs(dy) / 3);
  set({ ...drag, target: resolve(drag.x, drag.y) });
  scrollRaf = requestAnimationFrame(autoScroll);
}

function onMove(e: PointerEvent) {
  if (armed && !drag) {
    if (Math.hypot(e.clientX - armed.x, e.clientY - armed.y) < 5) return;
    document.body.classList.add("dragging");
    window.getSelection()?.removeAllRanges();
    set({ id: armed.id, title: armed.title, x: e.clientX, y: e.clientY, target: null });
  }
  if (!drag) return;
  e.preventDefault();
  set({ ...drag, x: e.clientX, y: e.clientY, target: resolve(e.clientX, e.clientY) });
  autoScroll();
}

function end(commit: boolean) {
  window.removeEventListener("pointermove", onMove);
  window.removeEventListener("pointerup", onUp);
  window.removeEventListener("pointercancel", onCancel);
  window.removeEventListener("keydown", onKey, true);
  cancelAnimationFrame(scrollRaf);
  armed = null;
  if (!drag) return;
  const d = drag;
  set(null);
  document.body.classList.remove("dragging");
  // The click that follows a drag is not a click on the row.
  const swallow = (e: MouseEvent) => { e.stopPropagation(); e.preventDefault(); };
  window.addEventListener("click", swallow, { capture: true, once: true });
  setTimeout(() => window.removeEventListener("click", swallow, { capture: true }), 0);
  if (commit && d.target) { track("gesture", "drag-drop"); if (d.target.kind === "day") hooks.day(d.id, d.target.day); else hooks.drop(d.id, d.target.spot); }
}
const onUp = () => end(true);
const onCancel = () => end(false);
const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && drag) { e.preventDefault(); e.stopPropagation(); end(false); } };

/** Call from a row's pointerdown: a mouse drag starts once the pointer moves. */
export function armDrag(e: React.PointerEvent, id: string, title: string) {
  if (e.pointerType !== "mouse" || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
  if ((e.target as HTMLElement).closest("[role=checkbox], input, textarea, select, [contenteditable]")) return;
  armed = { id, title, x: e.clientX, y: e.clientY };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  window.addEventListener("keydown", onKey, true);
}

/** Call from a handle's pointerdown (Select mode on touch): the drag starts at once and follows the
 *  finger (the handle has touch-action: none, so the page does not scroll). */
export function armTouchDrag(e: React.PointerEvent, id: string, title: string) {
  if (e.pointerType === "mouse" || drag) return;
  e.stopPropagation();
  armed = { id, title, x: e.clientX, y: e.clientY };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  window.addEventListener("pointercancel", onCancel);
  window.addEventListener("keydown", onKey, true);
  document.body.classList.add("dragging");
  navigator.vibrate?.(8);
  set({ id, title, x: e.clientX, y: e.clientY, target: null, touch: true });
  set({ ...drag!, target: resolve(e.clientX, e.clientY) });
  autoScroll();
}

function label(t: Target, tasks: Task[]): { icon: "into" | "move"; text: string } {
  const title = (id: string) => tasks.find((x) => x.id === id)?.title ?? "";
  if (t.kind === "day") return { icon: "move", text: `Move to ${weekday(t.day, true)} ${parse(t.day).getDate()}` };
  if (t.kind === "list") return { icon: "move", text: `To ${listName(t.list)}` };
  if (t.mode === "into") return { icon: "into", text: `Into “${title(t.id)}”` };
  const s = t.spot as { before?: string; after?: string };
  const anchor = tasks.find((x) => x.id === (s.before ?? s.after));
  const parent = anchor?.parent ? title(anchor.parent) : null;
  return { icon: "move", text: parent ? `Under “${parent}”` : `In ${listName(anchor?.list ?? null)}` };
}

export function DragLayer() {
  const store = useStore();
  const ui = useUI();
  const d = useDrag();
  const ref = useRef(store);
  ref.current = store;
  const uiRef = useRef(ui);
  uiRef.current = ui;
  useEffect(() => {
    hooks.tasks = () => ref.current.tasks;
    hooks.drop = (id, spot) => ref.current.place([id], spot);
    hooks.today = () => ref.current.now.slice(0, 10);
    // Dropping a selected chip moves the whole selection (one Undo).
    hooks.day = (id, day) => {
      const sel = uiRef.current.selected;
      const ids = sel.has(id) ? [...sel] : [id];
      ref.current.moveToDay(ids, day);
      if (ids.length > 1) uiRef.current.clearSelect();
    };
    return () => end(false);
  }, []);
  if (!d) return null;
  const t = d.target;
  const l = t ? label(t, store.tasks) : null;
  return (
    <div className="pointer-events-none fixed inset-0 z-[60]" data-testid="drag-layer">
      {t?.kind === "row" && t.mode !== "into" && (
        <div className="absolute h-[2px] rounded-full bg-accent shadow-[0_0_12px_rgba(200,241,105,0.6)]" data-testid="drop-line"
          style={{ top: (t.mode === "before" ? t.rect.top : t.rect.bottom) - 1, left: t.rect.left + 14 + t.indent * INDENT, width: t.rect.width - 22 - t.indent * INDENT }}>
          <span className="absolute -left-1.5 -top-[3px] size-2 rounded-full border-2 border-accent bg-black" />
        </div>
      )}
      {t && (t.kind === "list" || t.kind === "day" || t.mode === "into") && (
        <div className={cn("absolute rounded-lg border-2 border-accent/80 bg-accent/[0.06]")} data-testid="drop-into"
          style={{ top: t.rect.top + 1, left: t.rect.left + 1, width: t.rect.width - 2, height: t.rect.height - 2 }} />
      )}
      <div className="absolute flex max-w-[340px] items-center gap-2 rounded-xl border border-line-strong bg-overlay/95 py-1.5 pl-3 pr-3.5 text-[13.5px] text-fg shadow-[0_18px_50px_-10px_rgba(0,0,0,1)] backdrop-blur-xl"
        style={{ left: d.touch ? Math.max(8, Math.min(d.x - 120, window.innerWidth - 350)) : d.x + 14, top: d.touch ? d.y - 64 : d.y + 12 }}>
        <span className="truncate font-medium">{d.title}</span>
        {l && (
          <span className="flex shrink-0 items-center gap-1 text-[12.5px] text-fg-2">
            {l.icon === "into" ? <CornerDownRight className="size-3.5" /> : <MoveRight className="size-3.5" />}
            <span className="max-w-[160px] truncate">{l.text}</span>
          </span>
        )}
      </div>
    </div>
  );
}
