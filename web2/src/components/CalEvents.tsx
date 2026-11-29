// Dim, read-only lines for a day's Google Calendar events, at the top of a day in the week (MTD-28uk08).
import { CalendarDays } from "lucide-react";
import { eventWhen, type CalEvent } from "@/data/calevents";
import { cn } from "@/lib/utils";

export function EventLines({ events, compact }: { events?: CalEvent[]; compact?: boolean }) {
  if (!events?.length) return null;
  return (
    <div className={cn("grid", compact ? "gap-0.5 px-0.5" : "gap-0.5 px-1 pb-1")} data-testid="cal-events">
      {events.map((e, k) => (
        <div key={`${e.uid}-${k}`} data-testid="cal-event" title={[e.title, e.time && `${e.time}${e.end ? `–${e.end}` : ""}`, e.location, e.calendar].filter(Boolean).join(", ")}
          className={cn("flex min-w-0 items-center gap-1.5 text-fg-3", compact ? "text-[11.5px]" : "text-[12.5px]")}>
          <CalendarDays className="size-3 shrink-0 opacity-70" aria-hidden />
          {eventWhen(e) && <span className="shrink-0 tnum">{eventWhen(e)}</span>}
          <span className="truncate">{e.title}</span>
        </div>
      ))}
    </div>
  );
}
