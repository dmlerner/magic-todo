// The line's Due… pick (docs/design-ground-up-ui.md 4.6): what Alex types after the verb chip, read as days.
// "fri" offers this Friday and the next one, "tom" tomorrow, "3d" / "2w" / "in 3 days" a span from today,
// "nov 20" / "20 nov" / "11/20" / "2026-11-20" a date, a bare "20" the next 20th; a time may follow or lead
// ("fri 5pm", "17:30 tomorrow"). Pure and local, so the cases in tests/pickday.test.ts pin it.
import { addDays, iso, parse } from "./dates";

const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];
const MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];

/** A prefix of `full` at least `min` letters long. */
const prefix = (w: string, full: string, min: number) => w.length >= min && full.startsWith(w);

/** "5pm", "5:30pm", "17:00", "at 9am" -> "HH:MM"; null when the word is no time. */
function readTime(w: string): string | null {
  const m = /^(\d{1,2})(?::(\d{2}))?\s*(am|pm|a|p)?$/.exec(w);
  if (!m || (!m[2] && !m[3])) return null;   // a bare number is a day of the month, not an hour
  let h = Number(m[1]);
  const min = Number(m[2] ?? 0);
  const ap = m[3]?.[0];
  if (ap === "p" && h < 12) h += 12;
  if (ap === "a" && h === 12) h = 0;
  if (h > 23 || min > 59) return null;
  return `${String(h).padStart(2, "0")}:${String(min).padStart(2, "0")}`;
}

/** The next date on or after `today` with this month and day (this year, else next). */
function nextOf(today: string, month: number, day: number): string | null {
  const y = parse(today).getFullYear();
  for (const year of [y, y + 1]) {
    const d = new Date(year, month, day);
    if (d.getMonth() !== month) return null;   // Feb 30
    const s = iso(d);
    if (s >= today) return s;
  }
  return null;
}

/** The days a phrase names, best first (at most a few); [] when it names none. */
function readDays(text: string, today: string): string[] {
  const w = text.trim().toLowerCase().replace(/^(on|in|next|this)\s+(?=\S)/, (m) => m.startsWith("next") ? "next " : m.startsWith("in") ? "in " : "");
  if (!w) return [];
  const dow = parse(today).getDay();
  if (prefix(w, "today", 3) || w === "tod" || w === "now") return [today];
  if (prefix(w, "tomorrow", 3) || w === "tmr" || w === "tmrw") return [addDays(today, 1)];
  if (w === "next week" || w === "nw") return [addDays(today, ((1 - dow + 7) % 7) || 7)];
  if (w === "weekend" || w === "this weekend") return [addDays(today, ((6 - dow + 7) % 7) || 7)];
  // spans: 3d, 2w, 1m, in 3 days, in 2 weeks
  const span = /^(?:in\s+)?(\d{1,3})\s*(d|day|days|w|wk|wks|week|weeks|m|mo|month|months)$/.exec(w);
  if (span) {
    const n = Number(span[1]);
    const u = span[2][0];
    if (u === "d") return [addDays(today, n)];
    if (u === "w") return [addDays(today, 7 * n)];
    const d = parse(today);
    const want = d.getMonth() + n;
    const out = new Date(d.getFullYear(), want, d.getDate());
    if (out.getMonth() !== ((want % 12) + 12) % 12) out.setDate(0);   // Jan 31 + 1m = the last of Feb
    return [iso(out)];
  }
  // a weekday: the next one (not today), then the one after; "next fri" puts the later one first
  const next = w.startsWith("next ");
  const name = next ? w.slice(5) : w;
  const wd = WEEKDAYS.findIndex((d) => prefix(name, d, 2));   // two letters are enough: mo tu we th fr sa su
  if (wd >= 0) {
    const first = addDays(today, ((wd - dow + 7) % 7) || 7);
    const both = [first, addDays(first, 7)];
    return next ? [both[1], both[0]] : both;
  }
  // ISO
  const isoM = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(w);
  if (isoM) {
    const d = new Date(Number(isoM[1]), Number(isoM[2]) - 1, Number(isoM[3]));
    return d.getMonth() === Number(isoM[2]) - 1 ? [iso(d)] : [];
  }
  // 11/20 (month first, as in the US)
  const slash = /^(\d{1,2})\/(\d{1,2})$/.exec(w);
  if (slash) { const d = nextOf(today, Number(slash[1]) - 1, Number(slash[2])); return d ? [d] : []; }
  // nov 20, 20 nov, november 20th
  const md = /^([a-z]+)\.?\s*(\d{1,2})(?:st|nd|rd|th)?$/.exec(w) ?? null;
  const dm = /^(\d{1,2})(?:st|nd|rd|th)?\s*([a-z]+)$/.exec(w) ?? null;
  const pair = md ? { mon: md[1], day: Number(md[2]) } : dm ? { mon: dm[2], day: Number(dm[1]) } : null;
  if (pair) {
    const m = MONTHS.findIndex((x) => prefix(pair.mon, x, 3));
    if (m >= 0) { const d = nextOf(today, m, pair.day); return d ? [d] : []; }
  }
  // a bare day of the month: this month's if still ahead, else next month's
  const bare = /^(\d{1,2})(?:st|nd|rd|th)?$/.exec(w);
  if (bare) {
    const n = Number(bare[1]);
    if (n < 1 || n > 31) return [];
    const d = parse(today);
    for (let k = 0; k < 3; k++) {
      const c = new Date(d.getFullYear(), d.getMonth() + k, n);
      if (c.getDate() === n && iso(c) >= today) return [iso(c)];
    }
  }
  return [];
}

/** What a typed phrase names: days, each with the time if one was given ("2026-11-20T17:00"). */
export function pickDays(text: string, today: string): string[] {
  const words = text.trim().toLowerCase().replace(/\s+at\s+/, " ").split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  // a time may be the last word or the first ("fri 5pm", "5pm fri", "5:30 pm tomorrow")
  let time: string | null = null;
  let rest = words;
  const tryTime = (ws: string[]) => readTime(ws.join(""));
  if (words.length >= 2 && tryTime(words.slice(-2))) { time = tryTime(words.slice(-2)); rest = words.slice(0, -2); }
  else if (tryTime(words.slice(-1))) { time = tryTime(words.slice(-1)); rest = words.slice(0, -1); }
  else if (words.length >= 2 && tryTime(words.slice(0, 2))) { time = tryTime(words.slice(0, 2)); rest = words.slice(2); }
  else if (tryTime(words.slice(0, 1))) { time = tryTime(words.slice(0, 1)); rest = words.slice(1); }
  const days = rest.length ? readDays(rest.join(" "), today) : time ? [today] : [];
  return days.map((d) => (time ? `${d}T${time}` : d));
}
