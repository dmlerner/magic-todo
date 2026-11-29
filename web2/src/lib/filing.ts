// Add inherits the view (docs/design-ground-up-ui.md 4.7, UI 16). Two pure functions:
//   viewChips(q)    the open view's filing terms: the positive, one-valued terms of its filter that can be set on a
//                   task (list, tag, priority, one due day, parent). `who:` never comes along, nor anything else.
//   typedTerms(s)   the explicit terms typed in the app's Add box (`#tag`, `list:house`, `due:fri`, `p:high`,
//                   `every:3w`), taken out of the text. Nothing is guessed: "tomorrow" in a sentence is not a date.
//                   Only the app's Add box calls it; voice, the watch and the Keep note are never parsed (7.2).
// A term means the same thing everywhere: the filter's word for it (query.ts) is the chip's raw text.
import { friendlyDay } from "./dates";
import { day, interval, parse, PRIORITY } from "./query";

export type ChipKey = "list" | "tag" | "p" | "due" | "under" | "every";
export type Chip = { key: ChipKey; value: string; raw: string };

/** What Add sends for a set of chips (later chips win for list, due, priority, every and parent; tags add up). */
export type Filing = { list: string | null; tags: string[]; priority: "high" | "low" | null; due: string | null; parent: string | null; every: string | null };

const PRIO = new Set(PRIORITY.filter((p) => p !== "none"));

/** One filter term as a chip, or null when it is not something Add can set. `today`: for day words (due:fri). */
function chipOf(key: string, value: string, raw: string, today: string): Chip | null {
  const v = value.trim();
  if (!v) return null;
  switch (key) {
    case "list": return { key: "list", value: v.toLowerCase(), raw };
    case "tag": return { key: "tag", value: v.replace(/^#/, ""), raw };
    case "p": return PRIO.has(v.toLowerCase()) ? { key: "p", value: v.toLowerCase(), raw } : null;
    case "due": { const d = day(v, today); return d ? { key: "due", value: d, raw } : null; }
    case "under": return { key: "under", value: v, raw };
    case "every": { const iv = interval(v); return iv ? { key: "every", value: iv, raw } : null; }
    default: return null;
  }
}

/** The view's filing terms (q: its filter). Negated, many-valued and unknown terms stay behind, and so does `who:`. */
export function viewChips(q: string, today: string): Chip[] {
  const out: Chip[] = [];
  for (const t of parse(q)) {
    if (t.neg || t.values.length !== 1 || t.key === "every") continue;   // a view of repeating chores files nothing as a repeat
    const c = chipOf(t.key, t.values[0], t.raw, today);
    if (c && !out.some((o) => o.key === c.key && (c.key !== "tag" || o.value === c.value))) out.push(c);
  }
  return out;
}

// A typed term is a whole word: `#` and a tag with a letter in it (so "#4471" is a ticket number, not a tag), or key:value.
const TYPED = /(^|[ \t])(#[\p{L}\p{N}_\-/]*\p{L}[\p{L}\p{N}_\-/]*|(?:list|due|p|every):[^\s,"]+)(?=[ \t]|$)/gmu;

/** The terms typed in the text and the text without them. `keep`: raws to leave as words (their chip was removed).
 *  When nothing but terms was typed, the text is kept whole (there would be no title). */
export function typedTerms(text: string, today: string, keep: ReadonlySet<string> = new Set()): { text: string; chips: Chip[] } {
  const chips: Chip[] = [];
  const rest = text.replace(TYPED, (whole, lead: string, raw: string) => {
    if (keep.has(raw)) return whole;
    const at = raw.indexOf(":");
    const c = raw.startsWith("#") ? chipOf("tag", raw.slice(1), raw, today) : chipOf(raw.slice(0, at), raw.slice(at + 1), raw, today);
    if (!c) return whole;
    chips.push(c);
    return lead;
  });
  const clean = rest.split("\n").map((ln) => ln.replace(/[ \t]{2,}/g, " ").trim()).join("\n").trim();
  return clean ? { text: clean, chips } : { text, chips: [] };
}

/** The fields a set of chips files a task under (in order: a later list, due, priority, repeat or parent wins). */
export function filingOf(chips: Chip[]): Filing {
  const f: Filing = { list: null, tags: [], priority: null, due: null, parent: null, every: null };
  for (const c of chips) {
    if (c.key === "list") f.list = c.value;
    else if (c.key === "tag") { if (!f.tags.includes(c.value)) f.tags.push(c.value); }
    else if (c.key === "p") f.priority = c.value as "high" | "low";
    else if (c.key === "due") f.due = c.value;
    else if (c.key === "under") f.parent = c.value;
    else if (c.key === "every") f.every = c.value;
  }
  return f;
}

/** The chip's words: "House", "#cleaning", "Fri", "! High", "under Plan the party", "every 3w". */
export function chipLabel(c: Chip, today: string, title?: (name: string) => string | null): string {
  switch (c.key) {
    case "list": return c.value === "inbox" ? "Inbox" : c.value.charAt(0).toUpperCase() + c.value.slice(1);
    case "tag": return "#" + c.value;
    case "p": return c.value === "high" ? "Important" : "Someday";
    case "due": return "Due " + friendlyDay(c.value, today);
    case "under": return "Under " + (title?.(c.value) ?? c.value);
    case "every": return "Every " + c.value;
  }
}
