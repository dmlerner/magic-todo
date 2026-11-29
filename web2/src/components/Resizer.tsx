// A drag handle on the edge between two desktop columns (todo q462). Drag to resize, arrow keys
// nudge it when focused, double-click puts the column back to its default width.
import { useRef } from "react";
import { usePaneWidth, type Pane } from "@/lib/prefs";
import { cn } from "@/lib/utils";

/** `side`: which side of the handle the resized column is on ("left": the sidebar, "right": the detail pane). */
export function Resizer({ pane, side, label }: { pane: Pane; side: "left" | "right"; label: string }) {
  const [w, setW] = usePaneWidth(pane);
  const drag = useRef<{ x: number; w: number } | null>(null);
  const sign = side === "left" ? 1 : -1;
  return (
    <div role="separator" aria-orientation="vertical" aria-label={label} aria-valuenow={w} aria-valuemin={pane.min} aria-valuemax={pane.max}
      tabIndex={0} data-focus-mark data-testid={`resize-${pane.key}`} title="Drag to resize, double-click to reset"
      className={cn("group relative z-20 w-px shrink-0 cursor-col-resize bg-line outline-none",
        "before:absolute before:inset-y-0 before:-left-1 before:-right-1 before:content-['']")}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = { x: e.clientX, w };
        document.body.style.cursor = "col-resize";
        document.body.style.userSelect = "none";
      }}
      onPointerMove={(e) => { if (drag.current) setW(drag.current.w + sign * (e.clientX - drag.current.x)); }}
      onPointerUp={() => { drag.current = null; document.body.style.cursor = ""; document.body.style.userSelect = ""; }}
      onLostPointerCapture={() => { drag.current = null; document.body.style.cursor = ""; document.body.style.userSelect = ""; }}
      onDoubleClick={() => setW(null)}
      onKeyDown={(e) => {
        const step = e.shiftKey ? 64 : 16;
        if (e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); setW(w - sign * step); }
        else if (e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); setW(w + sign * step); }
      }}>
      <span className="pointer-events-none absolute inset-y-0 left-1/2 w-[3px] -translate-x-1/2 bg-accent opacity-0 transition-opacity group-hover:opacity-60 group-focus-visible:opacity-100 group-active:opacity-100" />
    </div>
  );
}
