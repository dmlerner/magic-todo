// Helpers for the filter bar (components/FilterBar.tsx) and for the routes that carry a filter in `q`
// (docs/design-calendar-filters.md 6.3, 6.4). Pure string work on top of the parser in ./query: no React,
// so node's test runner loads it (web2/tests/filter.test.ts).
import { HAS, IS, KEYS, parse, PRIORITY, termsToString, WHO, type Term } from "./query.ts";

/** A value that needs quotes to survive the parser. */
export const quoteValue = (v: string) => (/[\s,"]/.test(v) ? `"${v.replace(/"/g, "")}"` : v);

/** The old `?list=x` / `?tag=y` params as terms (they are read as `q=list:x`, `q=#y`), added to `q`. */
export function legacyQuery(q: string | null, list: string | null, tag: string | null): string {
  return [q ?? "", list ? `list:${quoteValue(list)}` : "", tag ? `#${quoteValue(tag)}` : ""].filter((s) => s.trim()).join(" ");
}

/** The one value of the single, positive `key:` term (`list:house` or `#fun` for `tag`), else null. */
export function termValue(q: string, key: Term["key"]): string | null {
  const ts = parse(q).filter((t) => t.key === key && !t.neg);
  return ts.length === 1 && ts[0].values.length === 1 ? ts[0].values[0] : null;
}

/** True when `q` is exactly the one term `raw` (the sidebar's "you are here"). */
export const isOnly = (q: string, raw: string) => { const ts = parse(q); return ts.length === 1 && ts[0].raw === raw; };

export const hasTerm = (q: string, raw: string) => parse(q).some((t) => t.raw === raw);

/** Add the term `raw`, or remove it if it is there. `drop`: terms that cannot sit beside it (Fun / Responsibilities). */
export function toggleTerm(q: string, raw: string, drop: string[] = []): string {
  const ts = parse(q);
  if (ts.some((t) => t.raw === raw)) return termsToString(ts.filter((t) => t.raw !== raw));
  return termsToString([...ts.filter((t) => !drop.includes(t.raw)), ...parse(raw)]);
}

/** Add or remove a `key:value` choice. Choices of one key merge into one term (`list:house,coffee`: or). */
export function toggleValue(q: string, key: "list" | "tag" | "who" | "p", value: string): string {
  const ts = parse(q);
  const mine = ts.find((t) => t.key === key && !t.neg);
  const make = (vals: string[], hash: boolean) => (hash ? "#" : `${key}:`) + vals.map(quoteValue).join(",");
  if (!mine) return termsToString([...ts, ...parse(make([value], key === "tag"))]);
  const hash = mine.raw.startsWith("#");
  const has = mine.values.some((v) => v.toLowerCase() === value.toLowerCase());
  const vals = has ? mine.values.filter((v) => v.toLowerCase() !== value.toLowerCase()) : [...mine.values, value];
  const next = ts.flatMap((t) => (t !== mine ? [t.raw] : vals.length ? [make(vals, hash)] : []));
  return next.join(" ");
}

/** Is `value` one of the choices of the positive `key` term? */
export const hasValue = (q: string, key: Term["key"], value: string) =>
  parse(q).some((t) => t.key === key && !t.neg && t.values.some((v) => v.toLowerCase() === value.toLowerCase()));

/** Replace every `key:` term with `raw` (or just drop them if `raw` is null): the When chips pick one. */
export function setKey(q: string, key: Term["key"], raw: string | null): string {
  const ts = parse(q);
  const had = ts.some((t) => t.key === key && !t.neg && t.raw === raw);
  const rest = ts.filter((t) => !(t.key === key && !t.neg)).map((t) => t.raw);
  return (had || !raw ? rest : [...rest, raw]).join(" ");
}

export const removeTerm = (q: string, index: number) => parse(q).filter((_, i) => i !== index).map((t) => t.raw).join(" ");

/** A term that is text only because its key or value was not understood (`lst:house`, `is:foo`): the chip says so. */
export const looksMistyped = (t: Term) => t.key === "text" && (/^-?[^"\s:]+:/.test(t.raw) || /^-?#$/.test(t.raw));

// --- dates for the When chips -----------------------------------------------------------

const utc = (day: string) => new Date(day + "T00:00:00Z");
const fmt = (d: Date) => d.toISOString().slice(0, 10);
/** The Sunday that ends this week (Monday first), as a day. */
export function weekEnd(today: string): string {
  const d = utc(today);
  const dow = d.getUTCDay() || 7;
  d.setUTCDate(d.getUTCDate() + 7 - dow);
  return fmt(d);
}
export function monthEnd(today: string): string {
  const d = utc(today);
  return fmt(new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0)));
}

export const WHEN: { label: string; raw: string | ((today: string) => string) }[] = [
  { label: "Overdue", raw: "due:overdue" },
  { label: "Today", raw: "due:..today" },
  { label: "This week", raw: (t) => `due:..${weekEnd(t)}` },
  { label: "Two weeks", raw: "due:<2w" },
  { label: "This month", raw: (t) => `due:..${monthEnd(t)}` },
  { label: "No date", raw: "due:none" },
];
export const whenRaw = (w: (typeof WHEN)[number], today: string) => (typeof w.raw === "function" ? w.raw(today) : w.raw);

// --- completion ---------------------------------------------------------------------------

export type Suggestion = { insert: string; label: string; hint?: string };
export type SuggestData = { lists: string[]; tags: string[] };

const DAY_WORDS = ["today", "tomorrow", "yesterday", "overdue", "none", "any", "<1w", "<2w", "<1m", ">1m", "mon", "fri", "sat", "sun", "+3d", "-3d"];
const VALUES: Record<string, (d: SuggestData) => string[]> = {
  list: (d) => ["inbox", ...d.lists.filter((l) => l !== "inbox")],
  tag: (d) => d.tags,
  who: () => WHO,
  p: () => PRIORITY,
  is: () => IS,
  has: () => HAS,
  due: () => DAY_WORDS,
  done: () => DAY_WORDS.filter((w) => w !== "overdue"),
  created: () => DAY_WORDS.filter((w) => w !== "overdue"),
  every: () => ["none", "<2w", "1w", "1m", ">1m", "3w"],
  est: () => ["none", "<15", "<30", "15..30"],
};

/** What to offer for the word being typed at the end of `text`: keys first, then real values. `from` is
 *  where that word starts, so choosing one replaces it. */
export function suggest(text: string, data: SuggestData, max = 8): { from: number; items: Suggestion[] } {
  const m = /(\S*)$/.exec(text)!;
  const from = m.index;
  let word = m[1];
  if (word.includes('"') && (word.match(/"/g)!.length % 2 === 1)) return { from, items: [] }; // inside quotes
  const neg = word.startsWith("-") && word.length > 1;
  const sign = neg ? "-" : "";
  if (neg) word = word.slice(1);
  const pick = (all: string[], prefix: string, make: (v: string) => string) =>
    all.filter((v) => v.toLowerCase().startsWith(prefix.toLowerCase()) && v.toLowerCase() !== prefix.toLowerCase())
      .slice(0, max).map((v) => ({ insert: sign + make(v), label: make(v) }));
  if (word.startsWith("#")) {
    const head = word.slice(1).includes(",") ? word.slice(1, word.lastIndexOf(",") + 1) : "";
    return { from, items: pick(data.tags, word.slice(1 + head.length), (v) => "#" + head + quoteValue(v)) };
  }
  const i = word.indexOf(":");
  if (i < 0) {
    const keys = KEYS.filter((k) => k.startsWith(word.toLowerCase()) && k !== word.toLowerCase())
      .map((k) => ({ insert: `${sign}${k}:`, label: `${k}:`, hint: KEY_HINT[k] }));
    if (!word && text.trim()) return { from, items: [] }; // after a finished term: nothing in the way of the chips
    return { from, items: keys.slice(0, max) };
  }
  const key = word.slice(0, i).toLowerCase();
  const vals = VALUES[key];
  if (!vals) return { from, items: [] };
  const rest = word.slice(i + 1);
  const head = rest.includes(",") ? rest.slice(0, rest.lastIndexOf(",") + 1) : "";
  return { from, items: pick(vals(data), rest.slice(head.length), (v) => `${key}:${head}${quoteValue(v)}`) };
}

const KEY_HINT: Record<string, string> = {
  list: "in a list", tag: "has a tag", who: "me, claude, housekeeper", p: "priority", is: "status and state",
  due: "due date or range", done: "last done", created: "added", every: "repeat interval", est: "minutes",
  under: "a task and its parts", project: "a list (same as list:)", has: "notes, subtasks, files, capture", title: "words in the title",
};
