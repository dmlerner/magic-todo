import { ArrowUpRight, Check, TriangleAlert, Undo2, X } from "lucide-react";
import { useEffect } from "react";
import { useStore } from "@/data/store";
import { TookChips } from "@/components/Timing";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

/** The pop-up for failures and notes. A failure (a write refused, a change that couldn't be applied) is a red bar
 *  that stays until it is dismissed: a failed save must be seen. A brief "copied" note goes away
 *  by itself. A change that worked gets the Undo pill below instead; History undoes anything. */
export function Notice({ className }: { className?: string }) {
  const { notice, dismissNotice, frozen } = useStore();
  const error = notice?.tone === "error";
  useEffect(() => {
    if (!notice || error || frozen) return;
    const h = setTimeout(dismissNotice, 2500);
    return () => clearTimeout(h);
  }, [notice, error, dismissNotice, frozen]);
  if (!notice) return null;
  return (
    <div key={notice.id} role={error ? "alert" : "status"} data-testid={error ? "error-bar" : "note"}
      className={cn("pointer-events-auto flex min-h-[52px] items-center gap-3 rounded-2xl border py-1.5 pl-3 pr-1.5 shadow-[0_24px_60px_-12px_rgba(0,0,0,1)] animate-fade-up",
        "border-line-strong bg-overlay", className)}>
      <span className={cn("grid size-7 shrink-0 place-items-center rounded-full [&_svg]:size-4", error ? "bg-well text-late" : "bg-well text-fg-2")}>
        {error ? <TriangleAlert strokeWidth={2} /> : <Check strokeWidth={2.4} />}
      </span>
      <div className="min-w-0 flex-1 leading-tight">
        <div className="truncate text-[14px] font-medium text-fg">{notice.title}</div>
        {notice.detail && <div className="line-clamp-2 text-[12.5px] text-fg-3 tnum">{notice.detail}</div>}
      </div>
      {error && <button type="button" onClick={dismissNotice} aria-label="Dismiss" className="grid size-10 place-items-center rounded-xl text-fg-3 hover:bg-white/[0.06] hover:text-fg"><X className="size-4" /></button>}
    </div>
  );
}

const UNDO_MS = 8000;

/** The Undo pill (todo bgxn): after a tick, a "not today" or an archive made here, a small pill in
 *  the corner offers it back for a few seconds. It covers no more than the end of one row, takes no
 *  taps but its own, and a new change replaces it. u and Ctrl+Z press it while it shows.
 *  After a capture it says "Added" and the title and also offers Open (todo n46f: the new task was hard to find). */
export function UndoPill({ className }: { className?: string }) {
  const { lastAction: a, undoAction, dismissAction, readOnly, frozen } = useStore();
  const ui = useUI();
  useEffect(() => {
    if (!a || frozen) return;
    const h = setTimeout(dismissAction, UNDO_MS);
    return () => clearTimeout(h);
  }, [a, dismissAction, frozen]);
  if (!a) return null;
  return (
    <>
    {a.took && <div key={`took-${a.id}`} className="pointer-events-auto flex h-9 self-end rounded-full border border-line bg-overlay pr-1 animate-fade-up"><TookChips id={a.took} /></div>}
    <div key={a.id} role="status" data-testid="undo-pill"
      className={cn("pointer-events-auto flex h-10 max-w-[min(400px,100%)] items-center gap-1 self-end rounded-full border border-line-strong bg-overlay pl-3.5 pr-1 shadow-[0_12px_32px_-8px_rgba(0,0,0,0.9)] animate-fade-up", className)}>
      <span className="min-w-0 truncate text-[13.5px] text-fg-2">
        <span className="font-medium text-fg">{a.what}</span>{a.title && <span className="ml-1.5">{a.title}</span>}
      </span>
      {a.open && (
        <button type="button" data-testid="undo-pill-open" onClick={() => { const id = a.open!; dismissAction(); ui.open(id); }}
          className="inline-flex h-8 shrink-0 items-center gap-1 rounded-full px-2.5 text-[13.5px] font-semibold text-fg hover:bg-white/[0.06]">
          <ArrowUpRight className="size-4" />Open
        </button>
      )}
      <button type="button" data-write data-testid="undo-pill-undo" disabled={readOnly} onClick={undoAction}
        className="inline-flex h-8 shrink-0 items-center gap-1 rounded-full px-2.5 text-[13.5px] font-semibold text-fg-2 hover:bg-white/[0.06] hover:text-fg disabled:opacity-50">
        <Undo2 className="size-4" />Undo
      </button>
    </div>
    </>
  );
}
