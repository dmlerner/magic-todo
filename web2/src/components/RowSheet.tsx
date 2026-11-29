import { Check, SquareCheckBig } from "lucide-react";
import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";
import { isUnread, runFor } from "@/data/selectors";
import type { Task } from "@/data/types";
import { useStore } from "@/data/store";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { priorityName, SURFACES, verb } from "@/verbs";
import { verbIcon } from "./verbIcons";
import { useVerbRun } from "./verbRun";
import { Dialog, SheetContent } from "./ui/sheet";

function Item({ icon, children, onClick, on, disabled, id }: { icon: ReactNode; children: ReactNode; onClick: () => void; on?: boolean; disabled?: boolean; id: string }) {
  return (
    <button type="button" data-testid={`sheet-${id}`} disabled={disabled} onClick={onClick}
      className="flex h-14 w-full items-center gap-4 rounded-lg px-3 text-left text-[16px] text-fg active:bg-white/[0.07] disabled:text-fg-4 [&_svg]:size-5 [&_svg]:shrink-0 [&_svg]:text-fg-2 disabled:[&_svg]:text-fg-4">
      {icon}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {on && <Check className={cn("!text-accent")} />}
    </button>
  );
}

/** One line of the sheet for a task: what it runs, its label, whether it is ticked or off; null when it does not
 *  apply to this task. The lines and their order are SURFACES.sheet (src/verbs.ts). */
function sheetItem(spec: string, t: Task, s: { mine: boolean; running: boolean; unread: boolean }): { run: string; label: string; on?: boolean; disabled?: boolean } | null {
  const open = t.status === "open";
  switch (spec) {
    case "done": return open ? { run: "done", label: verb("done").name } : { run: "notdone", label: verb("done").inverse!.name };
    case "priority:high": case "priority:low": {
      const v = spec.slice(9) as "high" | "low";
      return { run: t.priority === v ? "priority:none" : spec, label: priorityName(v), on: t.priority === v };
    }
    case "claude": return { run: "claude", label: s.mine ? verb("claude").inverse!.name : verb("claude").name, disabled: s.running };
    case "seen": return s.unread ? { run: "seen", label: verb("seen").name } : null;
    case "snooze": case "due": case "block": return open ? { run: spec, label: verb(spec).name } : null;
    default: return { run: spec, label: verb(spec).name };
  }
}

/** The long-press action sheet: everything the keyboard has for one row, within thumb reach. */
export function RowSheet() {
  const ui = useUI();
  const { task, runs, readOnly } = useStore();
  const runVerb = useVerbRun();
  const t = ui.sheetFor ? task(ui.sheetFor) : undefined;
  // The sheet opens under the finger that long-pressed; that finger lifting must not press an item, however long
  // it was held. An item takes a click only once a new press has begun since the sheet opened (keyboard clicks,
  // detail 0, always). A 450 ms timer did this before and lost the race on a slow page: hold a bit long and the
  // lift pressed the item under the finger (MTD-plc73b).
  const pressed = useRef(false);
  useEffect(() => {
    pressed.current = false;
    if (!ui.sheetFor) return;
    const on = () => { pressed.current = true; };
    document.addEventListener("pointerdown", on, true);
    return () => document.removeEventListener("pointerdown", on, true);
  }, [ui.sheetFor]);
  const liftGuard = (e: MouseEvent) => { if (!pressed.current && e.detail !== 0) { e.preventDefault(); e.stopPropagation(); } };
  const close = () => ui.setSheetFor(null);
  const run = t ? runFor(runs, t.id) : undefined;
  // Close first: a verb that opens the line or the Snooze dialog does so once the sheet has gone.
  const act = (f: () => void) => () => { close(); setTimeout(f, 0); };
  const mine = t?.assignee === "claude";
  const running = !!run && run.status !== "waiting" && run.status !== "queued";
  return (
    <Dialog open={!!t} onOpenChange={(o) => !o && close()}>
      {t && (
        <SheetContent side="bottom" title="Task actions" className="mx-auto w-full max-w-[520px]">
          <div className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-line-strong" />
          <div className="truncate px-5 pb-1 pt-3 text-[13px] text-fg-3" data-testid="sheet-title">{t.title}</div>
          <div className="min-h-0 overflow-y-auto p-2" onClickCapture={liftGuard} data-testid="row-sheet">
            {SURFACES.sheet.map((spec) => {
              const it = sheetItem(spec, t, { mine, running, unread: !!run && isUnread(run) });
              if (!it) return null;
              const Icon = verbIcon(it.run);
              const icon = spec === "priority:high" ? <span aria-hidden className="grid size-5 place-items-center text-[20px] font-extrabold leading-none text-fg-2">!</span>
                : spec === "priority:low" ? <span aria-hidden className="grid size-5 place-items-center text-[20px] leading-none text-fg-2">~</span> : <Icon />;
              return <Item key={spec} id={spec.replace("priority:", "").replace("high", "important").replace("low", "someday")} icon={icon} on={it.on}
                disabled={(readOnly && spec !== "chat") || it.disabled} onClick={act(() => runVerb(it.run, [t.id]))}>{it.label}</Item>;
            })}
            <Item id="select" icon={<SquareCheckBig />} onClick={act(() => ui.startSelect(t.id))}>Select</Item>
          </div>
        </SheetContent>
      )}
    </Dialog>
  );
}

