// His Google Calendar's events behind the week, read-only (MTD-28uk08; docs/design-calendar-filters.md 8).
// GET /api/calendar?from=&to= (/api/events is the live SSE stream) (magictodo/calevents.py: the server's copy is refreshed every 15 minutes).
// A dead feed or no network gives no rows: the week simply shows no events.
import { useEffect, useState } from "react";
import { get } from "@/data/api";

export type CalEvent = { day: string; time: string; end: string; title: string; location: string; all_day: boolean; calendar: string; uid: string };

const REFETCH_MS = 15 * 60 * 1000;

/** Events grouped by day; empty until loaded, and on any failure. */
export function groupByDay(rows: CalEvent[]): Map<string, CalEvent[]> {
  const out = new Map<string, CalEvent[]>();
  for (const r of rows) out.set(r.day, [...(out.get(r.day) ?? []), r]);
  return out;
}

export function useCalEvents(from: string | undefined, to: string | undefined): Map<string, CalEvent[]> {
  const [byDay, setByDay] = useState<Map<string, CalEvent[]>>(new Map());
  useEffect(() => {
    if (!from || !to) return;
    let live = true;
    const load = () => get<{ events: CalEvent[] }>(`/calendar?from=${from}&to=${to}`)
      .then((r) => { if (live) setByDay(groupByDay(r.events ?? [])); })
      .catch(() => { /* offline or no feed: no events */ });
    void load();
    const t = setInterval(load, REFETCH_MS);
    return () => { live = false; clearInterval(t); };
  }, [from, to]);
  return byDay;
}

/** "09:00 Dentist", "all day Trip"; a day an event runs on into shows just the title. */
export const eventWhen = (e: CalEvent) => (e.time ? e.time : e.all_day ? "all day" : "");
