import { ArrowDownUp, ChevronRight, Plus } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useStore } from "@/data/store";
import { children, handOrdered, progress } from "@/data/selectors";
import { SortMenu } from "@/components/SortMenu";
import { isDefault, SORT_KEYS, sortCmp } from "@/lib/sort";
import { useSort } from "@/lib/use-sort";
import { siblingCmp } from "@/data/selectors";
import { cn } from "@/lib/utils";
import { echoGuard } from "@/lib/imeEcho";
import { holdScroll } from "@/lib/autogrow";
import { useUI } from "@/ui-state";
import { armDrag, useDragging } from "./DragLayer";
import { CheckCircle } from "./Row";
import { DragHandle, SelectCircle, useLongPress } from "./touch";

/** Subtasks of a task with a progress bar and an add row. With a mouse they drag to reorder
 *  (or into one another); "Your order, sort by due" drops the hand order. `foldDone` (a Claude
 *  job that has stopped working) puts the ticked ones behind one "n done" row, so what is left
 *  for Alex is what shows (todo task 2yjh). */
export function Checklist({ parent, live, foldDone }: { parent: string; live?: boolean; foldDone?: boolean }) {
  const { tasks, toggle, addSubtask, readOnly, online, unorder } = useStore();
  const ui = useUI();
  const sort = useSort("subtasks");
  const sorted = !isDefault(sort);
  const kids0 = children(tasks, parent);
  const kids = sorted ? [...kids0].sort(sortCmp(sort, tasks, siblingCmp)) : kids0;
  const addRef = useRef<HTMLTextAreaElement>(null);
  const req = ui.editReq;
  useEffect(() => {
    if (req?.id === parent && req.field === "subtask") { ui.clearEdit(); setTimeout(() => addRef.current?.focus(), 30); }
  }, [req, parent]); // eslint-disable-line react-hooks/exhaustive-deps
  const done = kids.filter((k) => k.status === "done").length;
  const [adding, setAdding] = useState("");
  const [echo] = useState(echoGuard);   // the keyboard re-adding the last dictated phrase after Add (todo qnrg)
  // the add box wraps and grows with what is typed, up to ~8 lines, then scrolls (todo task 383n)
  useLayoutEffect(() => {
    const el = addRef.current;
    if (!el) return;
    holdScroll(el, () => {
      el.style.height = "0px";
      const h = Math.min(el.scrollHeight, 184);
      el.style.height = h + "px";
      el.style.overflowY = el.scrollHeight > h ? "auto" : "hidden";
    });
  }, [adding]);
  const submitAdd = () => {
    const t = adding.replace(/\s+/g, " ").trim(); // a title is one line: pasted newlines become spaces
    if (t) { addSubtask(parent, t); setAdding(""); echo.sent(t); }
  };
  const firstOpen = kids0.find((k) => k.status === "open");
  const pct = kids.length ? (done / kids.length) * 100 : 0;
  const [showDone, setShowDone] = useState(false);
  const folded = !!foldDone && !showDone && done > 0;
  const rows = folded ? kids.filter((k) => k.status !== "done") : kids;

  return (
    <section>
      <div className="mb-2.5 flex items-center gap-3">
        <h3 className="text-[13px] font-semibold text-fg-2">Subtasks</h3>
        {kids.length > 0 && <>
          <span className="text-[13px] text-fg-3 tnum">{done} of {kids.length}</span>
          {handOrdered(kids0) && online && !sorted && (
            <button type="button" data-write onClick={() => unorder(parent, null)} title="Drop your order: sort the subtasks by due date again"
              className="inline-flex items-center gap-1 text-[12.5px] text-fg-3 hover:text-fg">
              <ArrowDownUp className="size-3.5" />Your order <span className="underline decoration-fg-4 underline-offset-2">sort by due</span>
            </button>
          )}
          <span className="ml-auto"><SortMenu compact screen="subtasks" fields={SORT_KEYS} defaultLabel="Your order / due date" /></span>
          <div className="h-1.5 w-28 overflow-hidden rounded-full bg-well">
            <div className={cn("h-full rounded-full transition-[width] duration-500 ease-(--ease-out)", "bg-accent")} style={{ width: `${pct}%` }} />
          </div>
        </>}
      </div>
      <div className="[&>*+*]:border-t [&>*+*]:border-line" data-drop-scope>
        {rows.map((k) => {
          const working = live && k.id === firstOpen?.id;
          const sub = progress(tasks, k.id);
          return (
            <SubRow key={k.id} id={k.id} title={k.title} parent={parent} drag={online && !sorted && (ui.layout !== "phone" || ui.selectMode)} done={k.status === "done"}>
              {ui.selectMode ? <SelectCircle on={ui.selected.has(k.id)} label={k.title} /> : <CheckCircle task={k} onDone={() => toggle(k.id)} size={ui.layout === "desktop" ? 18 : 20} />}
              <button type="button" onClick={() => ui.selectMode ? ui.toggleSelect(k.id) : ui.open(k.id)} className="group flex min-h-11 min-w-0 flex-1 items-center gap-2 pr-2 text-left">
                <span className={cn("min-w-0 flex-1 text-[15px]", k.status === "done" ? "text-fg-3 line-through decoration-fg-4" : "text-fg")}>{k.title}</span>
                {sub.total > 0 && <span className="text-[12.5px] text-fg-3 tnum">{sub.done}/{sub.total}</span>}
                {working ? (
                  <span className="inline-flex shrink-0 items-center gap-1.5 text-[12px] font-medium text-fg-2">
                    <span className="size-1.5 rounded-full bg-claude animate-pulse-dot" />Working
                  </span>
                ) : !ui.selectMode && <ChevronRight className="size-4 shrink-0 text-fg-4 opacity-0 transition-opacity group-hover:opacity-100 pointer-coarse:opacity-100" />}
              </button>
              {ui.selectMode && online && !sorted && <DragHandle id={k.id} title={k.title} />}
            </SubRow>
          );
        })}
        {foldDone && done > 0 && (
          <button type="button" onClick={() => setShowDone((v) => !v)} data-testid="done-fold" aria-expanded={!folded}
            className="flex min-h-[44px] w-full items-center gap-2 pl-4 pr-3 text-left text-[13.5px] text-fg-3 hover:text-fg">
            <ChevronRight className={cn("size-3.5 transition-transform", !folded && "rotate-90")} />
            {folded ? `${done} done` : "Hide the done ones"}
          </button>
        )}
        <form
          className="flex min-h-[48px] items-start gap-1 pl-1.5 pr-3"
          onSubmit={(e) => { e.preventDefault(); submitAdd(); }}
        >
          <span className="grid size-11 shrink-0 place-items-center text-fg-3 pointer-fine:mt-1.5 pointer-fine:size-8"><Plus className="size-[18px]" /></span>
          <textarea ref={addRef} value={adding} rows={1} onChange={(e) => { if (!echo.isEcho(adding, e.target.value)) setAdding(e.target.value); }} disabled={readOnly} placeholder="Add a subtask" aria-label="Add a subtask"
            enterKeyHint="done"
            onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); submitAdd(); } }}
            className="block min-h-11 flex-1 resize-none overflow-hidden break-words bg-transparent py-3 text-[15px] leading-5 text-fg outline-none placeholder:text-fg-3" />
        </form>
      </div>
    </section>
  );
}

function SubRow({ id, title, parent, drag, done, children: kids }: { id: string; title: string; parent: string; drag: boolean; done: boolean; children: React.ReactNode }) {
  const dragging = useDragging(id);
  const ui = useUI();
  const lp = useLongPress(() => ui.setSheetFor(id), !ui.selectMode);
  return (
    <div data-subtask={id} data-done={done || undefined}
      onPointerDownCapture={lp.down} onPointerMove={lp.move} onPointerUp={lp.end} onPointerCancel={lp.end} onContextMenu={lp.onContextMenu}
      onClickCapture={(e) => { if (lp.fired.current) { lp.fired.current = false; e.stopPropagation(); e.preventDefault(); } }}
      {...(drag ? { "data-drop-task": id, "data-parent": parent, "data-depth": 0, onPointerDown: (e: React.PointerEvent) => armDrag(e, id, title) } : {})}
      className={cn("flex min-h-[48px] items-center gap-1 pl-1.5 pr-1 pointer-coarse:min-h-[56px]", dragging && "opacity-40", ui.selected.has(id) && "bg-accent/[0.07]")}>
      {kids}
    </div>
  );
}
