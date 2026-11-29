// The pace card graph's geometry (todo vffj), in hours since the week's start and %; drawn by
// components/UsageGraph.tsx. Pure, so tests/usagegraph.test.ts can run it under node.
import type { Usage } from "@/data/types";
import { clock, parse, weekday } from "./dates";

export const WEEK_H = 168;

const hoursBetween = (a: string, b: string) => (parse(b).getTime() - parse(a).getTime()) / 3.6e6;

/** "Thu 3 PM" for `h` hours after `start`. */
export function atLabel(start: string, h: number): string {
  const d = new Date(parse(start).getTime() + h * 3.6e6);
  const s = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return `${weekday(s)} ${clock(s)}`;
}

export type GraphModel = {
  start: string;
  points: [number, number][];            // [hours since start, used %], ending at the current reading
  nowH: number;
  projection: [[number, number], [number, number]] | null;   // now -> the reset (or the run-out, capped at 100)
  days: { h: number; label: string; mid: number }[];          // local midnights inside the week, label centred on its day
  reserve: number | null;
};

/** Everything the graph draws, in hours and %, or null with nothing to draw. Pure (tests/usagegraph.test.ts). */
export function graphModel(u: Usage, reservePct: number | null = 90): GraphModel | null {
  const hist = u.history;
  if (!hist || u.used_pct == null) return null;
  const start = hist.start;
  const nowH = Math.max(0, Math.min(WEEK_H, (u.elapsed_pct / 100) * WEEK_H));
  const points = hist.points.filter(([h]) => h <= nowH + 0.01).map(([h, v]) => [h, Math.min(100, v)] as [number, number]);
  if (!points.length || points[points.length - 1][0] < nowH - 0.01) points.push([nowH, Math.min(100, u.used_pct)]);
  if (points[0][0] > 0.01) points.unshift([0, 0]);   // every week starts at 0%
  let projection: GraphModel["projection"] = null;
  if (u.projected_pct != null && u.used_pct < 100 && nowH < WEEK_H) {
    const end: [number, number] = u.runs_out
      ? [Math.min(WEEK_H, hoursBetween(start, u.runs_out)), 100]
      : [WEEK_H, Math.min(100, u.projected_pct)];
    if (end[0] > nowH) projection = [[nowH, Math.min(100, u.used_pct)], end];
  }
  const s = parse(start);
  const days: GraphModel["days"] = [];
  const mid = new Date(s.getFullYear(), s.getMonth(), s.getDate() + 1);
  let prev = 0;
  for (; ; mid.setDate(mid.getDate() + 1)) {
    const h = Math.min(WEEK_H, (mid.getTime() - s.getTime()) / 3.6e6);
    const dayStart = new Date(mid.getTime() - 3.6e6);   // any time in the day before this midnight
    if (h - prev >= 10) days.push({ h, label: weekday(`${dayStart.getFullYear()}-${String(dayStart.getMonth() + 1).padStart(2, "0")}-${String(dayStart.getDate()).padStart(2, "0")}`), mid: (prev + h) / 2 });
    if (h >= WEEK_H) break;
    prev = h;
  }
  return { start, points, nowH, projection, days, reserve: reservePct };
}
