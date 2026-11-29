import { CalendarDays, Moon } from "lucide-react";
import { useState } from "react";
import { addDays, dayOf } from "@/lib/dates";
import { snoozeChoices, useStore } from "@/data/store";
import { useUI } from "@/ui-state";
import { remember } from "@/lib/lastverb";
import { Dialog, DialogContent, SheetContent } from "./ui/sheet";
import { Kbd } from "./ui/kbd";

/** "Snooze" picker for one task or the selection: bottom sheet on phone, small dialog
 *  elsewhere. Keys t / w / n / 3. */
export function SnoozePicker() {
  const ui = useUI();
  const { task, snoozeMany, now } = useStore();
  const ids = (ui.snoozeFor ?? []).filter((id) => task(id));
  const t = ids.length ? task(ids[0]) : undefined;
  const choices = snoozeChoices(now);
  const [day, setDay] = useState("");
  const tomorrow = addDays(dayOf(now), 1);
  const pick = (until: string) => {
    if (ids.length) { snoozeMany(ids, until); remember("snooze", (x, st) => st.snoozeMany(x, until)); }
    if (ids.length > 1) ui.clearSelect();
    ui.setSnoozeFor(null);
    setDay("");
  };

  const body = (
    <div className="p-2">
      <div className="flex items-center gap-3 px-3 pb-3 pt-3">
        <Moon className="size-5 text-fg-2" />
        <div className="min-w-0">
          <div className="text-[16px] font-semibold text-fg">Snooze</div>
          <div className="truncate text-[13px] text-fg-3">{ids.length > 1 ? `${ids.length} tasks` : t?.title}, stays due, comes back late</div>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-1" onKeyDown={(e) => { const c = choices.find((c) => c.key === e.key); if (c) pick(c.until); }}>
        {choices.map((c) => (
          <button key={c.key} type="button" onClick={() => pick(c.until)} className="flex h-12 items-center gap-3 rounded-lg px-3 text-left text-[15px] text-fg hover:bg-white/[0.06] focus-visible:bg-white/[0.06] pointer-coarse:h-14">
            {c.label}
            <span className="ml-auto text-[13px] text-fg-3 tnum">{c.hint}</span>
            <Kbd>{c.key.toUpperCase()}</Kbd>
          </button>
        ))}
        <form className="flex h-12 items-center gap-3 rounded-lg px-3 pointer-coarse:h-14" onSubmit={(e) => { e.preventDefault(); if (day >= tomorrow) pick(day); }}>
          <CalendarDays className="size-4 shrink-0 text-fg-3" />
          <span className="text-[15px] text-fg-2">Pick a day</span>
          <input type="date" aria-label="Back on" min={tomorrow} value={day} onChange={(e) => setDay(e.target.value)} onKeyDown={(e) => e.stopPropagation()}
            className="ml-auto h-10 rounded-lg bg-well px-2.5 text-[14px] text-fg outline-none shadow-[inset_0_0_0_1px_var(--color-line-strong)] [color-scheme:dark]" />
          <button type="submit" disabled={!day || day < tomorrow} className="h-10 rounded-lg bg-accent px-3 text-[14px] font-semibold text-accent-ink disabled:bg-well disabled:text-fg-4">Set</button>
        </form>
      </div>
    </div>
  );

  return (
    <Dialog open={!!t} onOpenChange={(o) => !o && ui.setSnoozeFor(null)}>
      {ui.layout === "phone" ? (
        <SheetContent side="bottom" title="Snooze">
          <div className="mx-auto mt-2 h-1 w-10 rounded-full bg-line-strong" />
          {body}
          <div className="h-3" />
        </SheetContent>
      ) : (
        <DialogContent title="Snooze" className="top-[22vh] w-[380px]">{body}</DialogContent>
      )}
    </Dialog>
  );
}
