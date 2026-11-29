// Touch pieces shared by task rows and subtask rows: the long-press, the sideways swipe, the
// Select-mode tick circle and the reorder handle (docs/design-v3-phone-watch.md 3.4).
import { Check, GripVertical } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { track } from "@/lib/metrics";
import { armTouchDrag } from "./DragLayer";

export const LONG_PRESS_MS = 450;
const MOVE_PX = 8;

/** A long-press on a row (touch only): `down` / `move` / `end` go on the row's pointer handlers.
 *  Movement past 8 px cancels it (that is a scroll or a swipe). `fired` is true from the moment it
 *  fires until the next pointerdown, so the click that ends the press can be ignored.
 *  `onContextMenu` stops the browser's own menu after a touch. */
export function useLongPress(fire: () => void, enabled = true) {
  const st = useRef<{ x: number; y: number; t: number } | null>(null);
  const fired = useRef(false);
  const touched = useRef(false);
  const fireRef = useRef(fire);
  fireRef.current = fire;
  const end = useCallback(() => {
    if (st.current) { clearTimeout(st.current.t); st.current = null; }
  }, []);
  const down = (e: PointerEvent) => {
    fired.current = false;
    touched.current = e.pointerType === "touch";
    end();
    if (!enabled || e.pointerType !== "touch" || (e.target as HTMLElement).closest("[role=checkbox], input, textarea, [data-handle]")) return;
    // Fire a frame after the timer: the browser hands pointermove to the page at the next frame, so on a busy page
    // the timer can run before a move or lift that came first; waiting the frame lets those cancel it (MTD-plc73b).
    const t = window.setTimeout(() => requestAnimationFrame(() => {
      if (st.current !== press) return;
      st.current = null;
      fired.current = true;
      track("gesture", "long-press");
      navigator.vibrate?.(12);
      fireRef.current();
    }), LONG_PRESS_MS);
    const press = { x: e.clientX, y: e.clientY, t };
    st.current = press;
  };
  const move = (e: PointerEvent) => {
    const s = st.current;
    if (s && Math.hypot(e.clientX - s.x, e.clientY - s.y) > MOVE_PX) end();
  };
  useEffect(() => end, [end]);
  const onContextMenu = (e: React.MouseEvent) => { if (touched.current || fired.current) e.preventDefault(); };
  return { down, move, end, fired, onContextMenu };
}

/** Select mode's tick circle, where a row's check circle was. */
export function SelectCircle({ on, label }: { on: boolean; label: string }) {
  return (
    <span className="grid size-11 shrink-0 place-items-center" data-testid="select-circle" data-on={on || undefined} aria-label={on ? `Selected: ${label}` : `Select: ${label}`}>
      <span className={cn("grid size-[22px] place-items-center rounded-full border-[1.75px] transition-colors duration-150", on ? "border-accent bg-accent" : "border-fg-4")}>
        {on && <Check className="size-3.5 text-accent-ink" strokeWidth={3.4} />}
      </span>
    </span>
  );
}

/** Select mode's reorder handle: dragging it moves the task (the same placement as the mouse drag). */
export function DragHandle({ id, title }: { id: string; title: string }) {
  return (
    <button type="button" data-handle data-testid="drag-handle" aria-label={`Reorder: ${title}`}
      onPointerDown={(e) => armTouchDrag(e, id, title)}
      onClick={(e) => e.stopPropagation()}
      onContextMenu={(e) => e.preventDefault()}
      className="-mr-2 grid size-11 shrink-0 touch-none place-items-center rounded-lg text-fg-3 active:bg-white/[0.07]">
      <GripVertical className="size-5" />
    </button>
  );
}

/** Px past which a swipe acts. */
export const SWIPE = 96;
export type SwipeDir = 1 | -1; // 1 = right, -1 = left
type SwipeSide = { label: string; icon: ReactNode; leaves?: boolean } | null | undefined;
export type SwipeSides = { right?: SwipeSide; left?: SwipeSide };

/** A sideways swipe on a row (touch only). `sides` says what each direction does (none: that way
 *  does not move). Past SWIPE a short buzz marks the threshold; on release a side that `leaves`
 *  slides the row out and then acts (the row usually leaves the list; if it stays, it slides back),
 *  any other acts at once and the row snaps back. `down` / `move` / `up` / `cancel` go on the row's
 *  pointer handlers, `style` on the row; `swiped()` is true once for the click that ends a swipe. */
export function useSwipe(sides: SwipeSides, act: (dir: SwipeDir) => void) {
  const [dx, setDxState] = useState(0);
  const dxRef = useRef(0); // the latest offset, for a pointerup that comes before a re-render (a fast flick)
  const setDx = (x: number) => { dxRef.current = x; setDxState(x); };
  const [leaving, setLeaving] = useState<0 | SwipeDir>(0);
  const start = useRef<{ x: number; y: number; lock?: "x" | "y"; armed?: boolean } | null>(null);
  const swipedRef = useRef(false);
  const rowRef = useRef<HTMLDivElement & HTMLButtonElement>(null);
  const can = !!(sides.right || sides.left);
  const down = (e: PointerEvent) => {
    if (e.pointerType !== "touch" || !can || leaving) return;
    start.current = { x: e.clientX, y: e.clientY };
  };
  const move = (e: PointerEvent) => {
    const s = start.current;
    if (!s) return;
    const mx = e.clientX - s.x, my = e.clientY - s.y;
    if (!s.lock && Math.hypot(mx, my) > MOVE_PX) s.lock = Math.abs(mx) > Math.abs(my) * 1.2 ? "x" : "y";
    if (s.lock !== "x") return;
    const x = Math.max(sides.left ? -200 : 0, Math.min(sides.right ? 200 : 0, mx));
    const past = Math.abs(x) > SWIPE;
    if (past !== !!s.armed) { s.armed = past; if (past) navigator.vibrate?.(8); }
    setDx(x);
  };
  const up = () => {
    const s = start.current;
    start.current = null;
    if (!s || s.lock !== "x") return setDx(0);
    swipedRef.current = true;
    setTimeout(() => { swipedRef.current = false; }, 400);
    const x = dxRef.current;
    const dir: SwipeDir = x > 0 ? 1 : -1;
    const side = dir > 0 ? sides.right : sides.left;
    if (Math.abs(x) <= SWIPE || !side) return setDx(0);
    track("gesture", dir > 0 ? "swipe-right" : "swipe-left");
    if (!side.leaves) { act(dir); return setDx(0); }
    setLeaving(dir);
    setDx(dir * (rowRef.current?.offsetWidth ?? 400));
    setTimeout(() => {
      act(dir);
      setTimeout(() => { setLeaving(0); setDx(0); }, 350);
    }, 190);
  };
  const cancel = () => { start.current = null; if (!leaving) setDx(0); };
  /** Drop a swipe in progress (a long-press took over). */
  const reset = () => { start.current = null; setDx(0); };
  const swiped = () => { if (!swipedRef.current) return false; swipedRef.current = false; return true; };
  const style = { transform: dx ? `translateX(${dx}px)` : undefined, transition: leaving ? "transform 190ms var(--ease-out)" : dx ? "none" : "transform 220ms var(--ease-out)", touchAction: "pan-y" } as const;
  return { dx, leaving, rowRef, down, move, up, cancel, reset, swiped, style, sides };
}

/** What shows behind a row being swiped: right is the accent (Done, Read), left is grey. */
export function SwipeReveal({ dx, sides }: { dx: number; sides: SwipeSides }) {
  const side = dx > 0 ? sides.right : dx < 0 ? sides.left : null;
  if (!side) return null;
  const past = Math.abs(dx) > SWIPE;
  return (
    <div data-testid="swipe-reveal" className={cn("absolute inset-0 flex items-center px-6 text-[14px] font-semibold transition-colors duration-150",
      dx > 0 ? (past ? "justify-start bg-accent text-accent-ink" : "justify-start bg-accent/25 text-accent") : (past ? "justify-end bg-fg-2 text-black" : "justify-end bg-well text-fg-3"))}>
      <span className={cn("flex items-center gap-2 transition-transform duration-150 [&_svg]:size-5", past && "scale-110")}>
        {dx > 0 ? <>{side.icon}{side.label}</> : <>{side.label}{side.icon}</>}
      </span>
    </div>
  );
}
