// The filter language (docs/design-calendar-filters.md section 6.2): parse a query to terms, match tasks.
//
// The same language is implemented in magictodo/query.py; both run the cases in tests/cases/query.json
// (web2/tests/query.test.ts, tests/test_query.py). Change one, change both. Pure functions, no React,
// and no imports but types, so node's test runner loads it as it is.
//
// Public API
//   parse(q): Term[]              terms {neg, key, values, raw}. key is one of KEYS or "text" (a text word or
//                                 phrase; a term with a known key but a bad value, like `is:foo` or `due:xyz`,
//                                 is a text term too, so a typo shows as a text chip and finds nothing).
//   new Ctx(tasks, today, files?, opts?) what matching needs: the tasks, today as YYYY-MM-DD, and optionally
//                                 `files`, the ids of tasks that carry attachments or deliverables (has:files; without
//                                 it a task's `artifacts` count is used), and `opts.projects`, the project folders
//                                 and their keys (data/lists.ts FolderKey; see listOf). Caches per-query work: make
//                                 one per render. `opts.hideChores` (todo k030): a task tagged `chore` (itself or
//                                 through a parent) matches no query that does not name `#chore` itself.
//                                 `opts.hideSubtasks` (todo 49fc): a task with a parent matches no query unless it
//                                 needs Alex or the query searches (words, a regex) or names subtasks (`-is:top`, `under:`).
//   ctx.listOf(t): string|null    the task's derived list (UI 20): own list, else its folder's project, else null (the
//                                 Inbox). `list:` and its alias `project:` match it.
//   matches(q, ctx, id): boolean  q is a query string or the terms from parse().
//   select(q, ctx, ids?): Set     the ids that match (of `ids`, default all tasks).
//   overridesBase(q): boolean     true when the query has a status (is:open|done|any|archived) or `who:` term:
//                                 the screen then drops its own base (Today's sections, Ready's rule).
//   termsToString(terms): string  the terms back as typed (their `raw`).
//
// Defaults: with no status term a task must be open and not archived (snoozed ones included). A task hidden with
// Hide (docs/design-panes.md 4.5), or under one, matches only when the query says `is:hidden`. Chats match
// only a query with a plain `is:chat` or `is:unread` (a reply Alex has not read, todo 4v87). Terms are ANDed; `-` negates; a comma inside a value is "or".
//
// Regex terms (todo z83k, lib/regex.ts): a token starting with "/" is a regular expression over the title
// and notes, case ignored: `/clean (toilet|sink)s?/ list:house`. It runs to a "/" followed by a space or
// the end (or to the end, while it is still being typed), so it may hold spaces; `\/` is a literal slash.
// Its key is "regex" (not one of KEYS: there is no `regex:` to type). A bad pattern matches nothing.
import type { Task } from "@/data/types";
import { listOfChain, type FolderKey } from "@/data/lists";
import { matchWord } from "./fuzzy.ts";
import { compileRegex, hasRegex, regexSource } from "./regex.ts";

/** A filter has no ranking to push loose matches down (Search does), so a scattered-letters word must
 *  score this much (lib/fuzzy.ts: 0.1 to 0.6). Measured 2026-11-17: "cln" and "tlts" in "Clean
 *  toilets" score 0.38 and 0.31, "mtd" in "magic-todo" 0.37; letters strewn across a long title 0.12 to 0.20. */
export const FUZZY_FILTER_MIN = 0.25;

export const KEYS = ["list", "tag", "who", "p", "is", "due", "done", "created", "every", "est", "under", "project", "has", "title", "needs", "start", "kind", "by"] as const;
export const WHO = ["me", "claude", "housekeeper"];
export const PRIORITY = ["high", "low", "none"];
export const IS = ["open", "done", "any", "archived", "active", "hidden", "due", "ready", "blocked", "repeating", "top", "leaf",
  "unread", "running", "queued", "failed", "stopped", "finished", "chat", "snoozed", "question"];
const STATUS_IS = ["open", "done", "any", "archived"];
/** Also name a status (see dropsBase): the Claude states. */
const RUN_IS = ["unread", "running", "queued", "failed", "stopped", "finished", "chat"];
export const NEEDS = ["me", "phone", "watch"];
export const KIND = ["task", "ticket", "change", "job", "file", "project", "chat"];
export const BY = ["me", "claude"];
/** The tag a task waiting on Alex carries (selectors.NEEDS_ALEX; no imports here). */
const NEEDS_ALEX = "needs-alex";
/** capture: Alex entered it (typed in the app, said, added to Keep): it has a capture record. */
export const HAS = ["notes", "subtasks", "files", "capture"];

export type RunStatus = "queued" | "running" | "waiting" | "done" | "failed" | "stopped";
const FINISHED: string[] = ["done", "failed", "stopped"];
const CHAT_IS = ["chat", "unread"]; // the plain is: words that let chats match (matches())
/** The part of selectors' Run this file reads. */
export type RunState = { task: string; status: RunStatus; run: { seen: string | null; finished: string | null } | null };

export type Term = { neg: boolean; key: (typeof KEYS)[number] | "text" | "regex"; values: string[]; raw: string };

// --- parsing --------------------------------------------------------------------

/** Split on spaces outside double quotes and /regexes/; the quotes and slashes stay in the token. */
function tokens(q: string): string[] {
  const out: string[] = [];
  let cur = "", inq = false, inre = false;
  for (let i = 0; i < q.length; i++) {
    const ch = q[i];
    if (inre) {
      cur += ch;
      if (ch === "\\" && i + 1 < q.length) cur += q[++i];
      else if (ch === "/" && (i + 1 === q.length || /\s/.test(q[i + 1]))) inre = false;
      continue;
    }
    if (ch === "/" && !inq && (cur === "" || cur === "-")) { cur += ch; inre = true; continue; }
    if (ch === '"') inq = !inq;
    if (/\s/.test(ch) && !inq) {
      if (cur) out.push(cur);
      cur = "";
    } else cur += ch;
  }
  if (cur) out.push(cur);
  return out;
}

/** Values of a term: split on commas outside quotes (if `split`), quote marks removed, empties dropped. */
function unquoteSplit(s: string, split: boolean): string[] {
  const out: string[] = [];
  let cur = "", inq = false;
  for (const ch of s) {
    if (ch === '"') inq = !inq;
    else if (ch === "," && !inq && split) { out.push(cur); cur = ""; }
    else cur += ch;
  }
  out.push(cur);
  return out.filter((v) => v);
}

const CHECK_DAY = "2026-01-07"; // a Wednesday: any day will do to check that a day word parses

function valid(key: string, v: string): boolean {
  const lv = v.toLowerCase();
  if (key === "who") return WHO.includes(lv);
  if (key === "p") return PRIORITY.includes(lv);
  if (key === "is") return IS.includes(lv);
  if (key === "has") return HAS.includes(lv);
  if (key === "needs") return NEEDS.includes(lv);
  if (key === "kind") return KIND.includes(lv);
  if (key === "by") return BY.includes(lv);
  if (key === "start") return lv === "due" || dateRange(v, CHECK_DAY, true, key) !== null;
  if (key === "due" || key === "done" || key === "created") return dateRange(v, CHECK_DAY, key === "due", key) !== null;
  if (key === "every") return everyRange(v) !== null;
  if (key === "est") return estRange(v) !== null;
  return true;
}

export function parse(q: string): Term[] {
  const terms: Term[] = [];
  for (const raw of tokens(q || "")) {
    const neg = raw.startsWith("-") && raw.length > 1;
    const body = neg ? raw.slice(1) : raw;
    let key: Term["key"] = "text";
    let values: string[] | null = null;
    if (body.startsWith("/")) {
      const src = regexSource(body);
      if (src) terms.push({ neg, key: "regex", values: [src], raw });
      continue;
    }
    if (body.startsWith('"')) {
      // a quoted word is text, whatever is inside
    } else if (body.startsWith("#")) {
      key = "tag";
      values = unquoteSplit(body.slice(1), true);
    } else {
      const i = body.indexOf(":");
      const k = i > 0 ? body.slice(0, i).toLowerCase() : "";
      if ((KEYS as readonly string[]).includes(k)) {
        key = k as Term["key"];
        values = unquoteSplit(body.slice(i + 1), k !== "title");
      }
    }
    if (values !== null && (!values.length || !values.every((v) => valid(key, v)))) { key = "text"; values = null; }
    if (values === null) {
      key = "text";
      values = unquoteSplit(body, false);
      if (!values.length) continue;
    }
    terms.push({ neg, key, values, raw });
  }
  return terms;
}

export const termsToString = (terms: Term[]) => terms.map((t) => t.raw).join(" ");

/** The ".*" button (todo z83k): with a /regex/ in the query, each one goes back to plain words; else the
 *  words become one /regex/, first (as typed, so it is ready to edit; a "/" in them escaped), with no words
 *  an open "/" at the end to type a pattern into. Other terms stay as they are. */
export function toggleRegex(q: string): string {
  const terms = parse(q);
  if (hasRegex(q)) return terms.map((t) => (t.key === "regex" ? (t.neg ? "-" : "") + t.values[0].replace(/\\\//g, "/") : t.raw)).join(" ");
  const isWord = (t: Term) => t.key === "text" && !t.neg;
  const src = terms.filter(isWord).map((t) => t.values[0]).join(" ").replace(/\//g, "\\/");
  const rest = terms.filter((t) => !isWord(t)).map((t) => t.raw);
  return src ? [`/${src}/`, ...rest].join(" ") : [...rest, "/"].join(" ");
}

/** Why a /regex/ in the query doesn't compile (the first bad one), or null. */
export function badRegex(q: string): string | null {
  for (const t of parse(q)) {
    if (t.key !== "regex") continue;
    const re = compileRegex(t.values[0]);
    if (typeof re === "string") return re;
  }
  return null;
}
const asTerms = (q: string | Term[]) => (typeof q === "string" ? parse(q) : q);
/** A term that names a status, so the default "open and not archived" no longer applies: is:open|done|any|archived,
 *  and (not negated) the Claude states is:unread|running|queued|failed|stopped|finished|chat. */
export const dropsBase = (t: Term) => t.key === "is" && t.values.some((v) => STATUS_IS.includes(v.toLowerCase()) || (!t.neg && RUN_IS.includes(v.toLowerCase())));
export const overridesBase = (q: string | Term[]) => asTerms(q).some((t) => t.key === "who" || dropsBase(t));

// --- days, intervals, ranges -------------------------------------------------------
// Days are YYYY-MM-DD strings (they compare as text); arithmetic goes through UTC dates so a time zone
// or a daylight-saving change never moves a day.

const DAY_MS = 86_400_000;
const WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
const UNITS: Record<string, string> = {
  d: "d", day: "d", days: "d", w: "w", wk: "w", wks: "w", week: "w", weeks: "w",
  m: "m", mo: "m", month: "m", months: "m", y: "y", yr: "y", yrs: "y", year: "y", years: "y",
};
const UNIT_DAYS: Record<string, number> = { d: 1, w: 7, m: 30, y: 365 };
const ISO_RE = /^\d{4}-\d{2}-\d{2}$/;

const toUtc = (s: string) => { const [y, m, d] = s.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d)); };
const fmt = (d: Date) => d.toISOString().slice(0, 10);
const addDays = (s: string, n: number) => fmt(new Date(toUtc(s).getTime() + n * DAY_MS));
const weekdayOf = (s: string) => (toUtc(s).getUTCDay() + 6) % 7; // Monday = 0

function addMonths(s: string, n: number): string {
  const d = toUtc(s);
  const total = d.getUTCFullYear() * 12 + d.getUTCMonth() + n;
  const y = Math.floor(total / 12), m = ((total % 12) + 12) % 12;
  const last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
  return fmt(new Date(Date.UTC(y, m, Math.min(d.getUTCDate(), last))));
}

function isoDay(s: string): string | null {
  if (!ISO_RE.test(s)) return null;
  const d = toUtc(s);
  return Number.isNaN(d.getTime()) || fmt(d) !== s ? null : s;
}

/** '3w', '3 weeks', '2mo', 'weekly' -> normalised '3w'; null if it is not an interval (dates.parse_interval). */
export function interval(text: string): string | null {
  const t = text.trim().toLowerCase();
  const word: Record<string, string> = { daily: "1d", weekly: "1w", monthly: "1m", yearly: "1y" };
  if (word[t]) return word[t];
  const m = /^(\d+)\s*([a-z]+)$/.exec(t);
  if (!m || !(m[2] in UNITS) || Number(m[1]) === 0) return null;
  return `${Number(m[1])}${UNITS[m[2]]}`;
}

function shift(s: string, iv: string, sign: number): string | null {
  const e = interval(iv);
  if (!e) return null;
  const n = Number(e.slice(0, -1)) * sign, unit = e.slice(-1);
  if (unit === "d") return addDays(s, n);
  if (unit === "w") return addDays(s, 7 * n);
  return addMonths(s, unit === "m" ? n : 12 * n);
}

function weekdayIndex(w: string): number | null {
  w = w.toLowerCase();
  if (w.length >= 3) for (let i = 0; i < 7; i++) if (WEEKDAYS[i].startsWith(w)) return i;
  return null;
}

/** A day word: today, tomorrow, yesterday, +3d, -3d, mon..sun (next one, today counts), YYYY-MM-DD. */
export function day(word: string, today: string): string | null {
  const w = word.toLowerCase();
  if (ISO_RE.test(w)) return isoDay(w);
  if (w.startsWith("-")) return shift(today, w.slice(1), -1);
  if (/^\d/.test(w)) return null;
  if (w === "today") return today;
  if (w === "tomorrow") return addDays(today, 1);
  if (w === "yesterday") return addDays(today, -1);
  if (w.startsWith("+")) return shift(today, w.slice(1), 1);
  const wd = weekdayIndex(w);
  return wd === null ? null : addDays(today, (wd - weekdayOf(today) + 7) % 7);
}

type Range<T> = { k: "none" } | { k: "any" } | { k: "range"; lo: T | null; hi: T | null } | { k: "exact"; every: string };

/** `due` looks forward: `<2w` is up to two weeks from today (overdue included), `>1m` is beyond a month.
 *  `done` and `created` look back: `<7d` is the last seven days, `>1m` is longer ago than a month. */
export function dateRange(v: string, today: string, forward: boolean, key: string): Range<string> | null {
  const lv = v.toLowerCase();
  if (lv === "none" || lv === "any") return { k: lv };
  if (lv === "overdue") return key === "due" ? { k: "range", lo: null, hi: addDays(today, -1) } : null;
  if ((lv[0] === "<" || lv[0] === ">") && lv.length > 1) {
    const within = lv[0] === "<";
    if (!interval(lv.slice(1))) return null;
    if (forward) {
      const edge = shift(today, lv.slice(1), 1)!;
      return within ? { k: "range", lo: null, hi: edge } : { k: "range", lo: addDays(edge, 1), hi: null };
    }
    const edge = shift(today, lv.slice(1), -1)!;
    return within ? { k: "range", lo: edge, hi: null } : { k: "range", lo: null, hi: addDays(edge, -1) };
  }
  if (lv.includes("..")) {
    const at = lv.indexOf("..");
    const a = lv.slice(0, at), b = lv.slice(at + 2);
    if (!a && !b) return null;
    const lo = a ? day(a, today) : null;
    if (a && lo === null) return null;
    let hi: string | null = null;
    if (b) {
      const wd = weekdayIndex(b);
      // an end weekday: the first one on or after the start
      hi = wd !== null && lo !== null ? addDays(lo, (wd - weekdayOf(lo) + 7) % 7) : day(b, today);
      if (hi === null) return null;
    }
    return { k: "range", lo, hi };
  }
  const d = day(lv, today);
  return d === null ? null : { k: "range", lo: d, hi: d };
}

/** Shared by est (minutes) and every (days): none, any, N, A..B, ..B, A.., <N (at most), >N (more than). */
function numberRange(v: string, one: (s: string) => number | null): Range<number> | null {
  const lv = v.toLowerCase();
  if (lv === "none" || lv === "any") return { k: lv };
  if ((lv[0] === "<" || lv[0] === ">") && lv.length > 1) {
    const n = one(lv.slice(1));
    if (n === null) return null;
    return lv[0] === "<" ? { k: "range", lo: null, hi: n } : { k: "range", lo: n + 1e-9, hi: null };
  }
  if (lv.includes("..")) {
    const at = lv.indexOf("..");
    const a = lv.slice(0, at), b = lv.slice(at + 2);
    const lo = a ? one(a) : null, hi = b ? one(b) : null;
    if ((!a && !b) || (a && lo === null) || (b && hi === null)) return null;
    return { k: "range", lo, hi };
  }
  const n = one(lv);
  return n === null ? null : { k: "range", lo: n, hi: n };
}

const estOne = (s: string) => (/^\d+$/.test(s) ? Number(s) : null);
const everyOne = (s: string) => { const iv = interval(s); return iv === null ? null : Number(iv.slice(0, -1)) * UNIT_DAYS[iv.slice(-1)]; };
const estRange = (v: string) => numberRange(v, estOne);

function everyRange(v: string): Range<number> | null {
  const r = numberRange(v, everyOne);
  if (r && r.k === "range" && r.lo !== null && r.lo === r.hi && !v.includes("..") && v[0] !== "<" && v[0] !== ">") {
    return { k: "exact", every: interval(v)! }; // `every:1m` is that interval, not 30 days
  }
  return r;
}

function within<T extends string | number>(r: Range<T>, x: T | null): boolean {
  if (r.k === "none") return x === null;
  if (x === null) return false;
  if (r.k === "any") return true;
  if (r.k !== "range") return false;
  return (r.lo === null || x >= r.lo) && (r.hi === null || x <= r.hi);
}

// --- matching -------------------------------------------------------------------

const LIMIT = 50; // a loop guard for parent chains

/** A folder `c` is `w` or under it, `w` being a whole path or the end of one ("life/house" is in ".../life/house/lawn"). */
export const folderIn = (c: string, w: string) => c === w || c.startsWith(w + "/") || c.endsWith("/" + w) || c.includes("/" + w + "/");

export class Ctx {
  readonly byId: Map<string, Task>;
  private _ready: Set<string> | null = null;
  private _waiting: Set<string> | null = null;
  private ranges = new Map<string, unknown>();
  private unders = new Map<string, Set<string>>();

  readonly tasks: Task[];
  readonly today: string;
  readonly files?: Set<string>;
  /** The Claude job states (selectors.deriveRuns' Run[], or the cases' `runs`); a task with none is derived from itself. */
  readonly runs: Map<string, RunState>;
  /** Text words also match as scattered letters in the title (lib/fuzzy.ts), as every search box in
   *  the app does. The app turns it on; the CLI, the server and tests/cases/query.json do not. */
  readonly fuzzy: boolean;

  /** Project folders and their keys: where a Claude folder files its task (listOf). None: the folder's own name. */
  readonly projects?: FolderKey[] | null;
  private lists = new Map<string, string | null>();
  /** Chores are hidden (Settings > Show chores off, todo k030): see `matches`. */
  readonly hideChores: boolean;
  /** Subtasks are hidden (Settings > Show subtasks off, todo 49fc): see `matches`. */
  readonly hideSubtasks: boolean;

  constructor(tasks: Task[], today: string, files?: Set<string>, opts?: { fuzzy?: boolean; runs?: RunState[]; projects?: FolderKey[] | null; hideChores?: boolean; hideSubtasks?: boolean }) {
    this.tasks = tasks;
    this.projects = opts?.projects;
    this.runs = new Map((opts?.runs ?? []).map((r) => [r.task, r]));
    this.today = today;
    this.files = files;
    this.fuzzy = !!opts?.fuzzy;
    this.hideChores = !!opts?.hideChores;
    this.hideSubtasks = !!opts?.hideSubtasks;
    this.byId = new Map(tasks.map((t) => [t.id, t]));
  }

  /** The task's list (UI 20): its own (or the nearest above it), else its folder's project, else null (the Inbox). */
  listOf(t: Task): string | null {
    if (!this.lists.has(t.id)) this.lists.set(t.id, listOfChain(this.chain(t), this.projects));
    return this.lists.get(t.id)!;
  }

  /** The task, then its parents up to the top. */
  chain(t: Task): Task[] {
    const out: Task[] = [];
    for (let x: Task | undefined = t; x && out.length < LIMIT; x = x.parent ? this.byId.get(x.parent) : undefined) out.push(x);
    return out;
  }

  hidden(t: Task): boolean {
    return this.chain(t).some((x) => !!x.hide_until && x.hide_until.slice(0, 10) > this.today);
  }

  /** Hidden with Hide (`Task.hidden`), or under a task that is, and not waiting on Alex: out of every list unless `is:hidden`
   *  is asked (docs/design-panes.md 4.5). A hidden task whose run is waiting or failed is drawn anyway, so it stays in Needs
   *  you (F4; the server's query.out_of_sight). */
  outOfSight(t: Task): boolean {
    return this.hiddenChain(t) && !NEEDS_YOU_STATES.includes(this.runState(t) ?? "");
  }

  /** Hidden with Hide, itself or through a parent (`is:hidden` is true for it whatever its run does). */
  hiddenChain(t: Task): boolean {
    return this.chain(t).some((x) => !!x.hidden);
  }

  active(t: Task): boolean {
    return this.chain(t).every((x) => x.status === "open" && !x.archived && !(x.hide_until && x.hide_until.slice(0, 10) > this.today));
  }

  openBlockers(t: Task): Task[] {
    return (t.blocked_by ?? []).map((id) => this.byId.get(id)).filter((b): b is Task => !!b && b.status === "open" && !b.archived);
  }

  /** Where the task is as a Claude job: the given run state, else what selectors.deriveRuns makes of a task with no run record. */
  runState(t: Task): RunStatus | null {
    if (t.chat) return null;
    const r = this.runs.get(t.id);
    if (r) return r.status;
    if (t.status === "open" && t.tags.includes(NEEDS_ALEX)) return "waiting";
    if (t.status === "open" && t.assignee === "claude") return "queued";
    if (t.status === "done" && t.assignee === "claude") return "done";
    return null;
  }

  /** The day it may start when that is after today: the latest hide_until of it and its parents (selectors.startsOn). */
  startDay(t: Task): string | null {
    const days = this.chain(t).map((x) => dayOf(x.hide_until)).filter((d): d is string => !!d && d > this.today);
    return days.length ? days.sort().at(-1)! : null;
  }

  /** A repeating chore put away until it is next due (hide_until on or before its due day). */
  resting(t: Task): boolean {
    const h = dayOf(t.hide_until), d = dayOf(t.due);
    return !!(t.repeat && d && h && h > this.today && h <= d);
  }

  /** A top-level task whose newest finished Claude run Alex has not seen. A chat's run is its newest turn: each
   *  reply finishing makes it unread again, opening the chat marks it read. */
  unread(t: Task): boolean {
    const r = this.runs.get(t.id);
    const state = t.chat ? r?.status : this.runState(t);
    return !!(r?.run && !t.parent && FINISHED.includes(state ?? "") && !r.run.seen && r.run.finished);
  }

  claudes(t: Task) { return this.chain(t).some((x) => x.assignee === "claude"); }
  housekeepers(t: Task) { return this.chain(t).some((x) => (x.list ?? "").toLowerCase() === "housekeeper"); }

  /** views.ready: active, not a parent of an active task, not Claude's, the housekeeper's, upkeep or blocked. */
  get ready(): Set<string> {
    if (!this._ready) {
      const act = this.tasks.filter((t) => this.active(t));
      const parents = new Set(act.map((t) => t.parent));
      this._ready = new Set(act.filter((t) => !parents.has(t.id) && !this.claudes(t) && !this.housekeepers(t)
        && !this.chain(t).some((x) => this.openBlockers(x).length) && !this.chain(t).some((x) => x.tags.some((g) => g.toLowerCase() === "upkeep"))).map((t) => t.id));
    }
    return this._ready;
  }

  /** views.waiting_on_tasks: active tasks with open blockers of their own. */
  get waiting(): Set<string> {
    if (!this._waiting) this._waiting = new Set(this.tasks.filter((t) => this.active(t) && this.openBlockers(t).length).map((t) => t.id));
    return this._waiting;
  }

  /** The task `name` resolves to (an id, or a name as `todo show` takes it) and all beneath it; empty when
   *  it is unknown or ambiguous (model.resolve). */
  under(name: string): Set<string> {
    const k = name.toLowerCase();
    let got = this.unders.get(k);
    if (!got) {
      got = new Set();
      const root = this.resolve(name);
      if (root) for (const t of this.tasks) if (this.chain(t).some((x) => x.id === root.id)) got.add(t.id);
      this.unders.set(k, got);
    }
    return got;
  }

  private resolve(name: string): Task | null {
    const key = name.trim().toLowerCase();
    if (!key) return null;
    const byId = this.byId.get(key);
    if (byId) return byId;
    const live = this.tasks.filter((t) => !t.archived);
    for (const m of [live.filter((t) => t.title.toLowerCase() === key), live.filter((t) => t.title.toLowerCase().includes(key))]) {
      if (m.length === 1) return m[0];
      if (m.length > 1) return null;
    }
    return null;
  }

  range<T>(kind: string, v: string): T {
    const k = `${kind}\0${v}`;
    if (!this.ranges.has(k)) {
      this.ranges.set(k, kind === "due" || kind === "done" || kind === "created" || kind === "start" ? dateRange(v, this.today, kind === "due" || kind === "start", kind)
        : kind === "every" ? everyRange(v) : estRange(v));
    }
    return this.ranges.get(k) as T;
  }
}

const dayOf = (s: string | null | undefined) => (s ? s.slice(0, 10) : null);

function isIs(v: string, ctx: Ctx, t: Task): boolean {
  switch (v) {
    case "open": return t.status === "open" && !t.archived;
    case "done": return t.status === "done" && !t.archived;
    case "any": return !t.archived;
    case "archived": return !!t.archived;
    case "active": return !ctx.hidden(t);
    case "hidden": return ctx.hidden(t) || ctx.hiddenChain(t);
    case "due": return !!t.due && t.due.slice(0, 10) <= ctx.today && ctx.active(t);
    case "ready": return ctx.ready.has(t.id);
    case "blocked": return ctx.waiting.has(t.id);
    case "repeating": return !!t.repeat;
    case "top": return !t.parent;
    case "leaf": return !ctx.tasks.some((c) => c.parent === t.id && c.status === "open" && !c.archived);
    case "chat": return !!t.chat && !t.archived;
    case "snoozed": return !!t.hide_until && dayOf(t.hide_until)! > ctx.today && !ctx.resting(t) && !ctx.chain(t).slice(1).some((a) => !!a.hide_until && dayOf(a.hide_until)! > ctx.today);
    case "unread": return !t.archived && ctx.unread(t);
    case "finished": return !t.archived && FINISHED.includes(ctx.runState(t) ?? "");
    case "running": case "queued": case "failed": case "stopped": return !t.archived && ctx.runState(t) === v;
  }
  return false;
}

function termMatches(term: Term, ctx: Ctx, t: Task): boolean {
  const { key, values } = term;
  const low = values.map((v) => v.toLowerCase());
  switch (key) {
    case "text": {
      const title = t.title.toLowerCase();
      return title.includes(low[0]) || (t.notes ?? "").toLowerCase().includes(low[0]) || (ctx.fuzzy && (matchWord(low[0], t.title, title)?.score ?? 0) >= FUZZY_FILTER_MIN);
    }
    case "title": return t.title.toLowerCase().includes(low[0]);
    case "regex": {
      const re = compileRegex(values[0]);
      return typeof re !== "string" && (re.test(t.title) || re.test(t.notes ?? ""));
    }
    case "list":
    case "project": { // project: is an alias of list: (UI 20)
      const have = (ctx.listOf(t) ?? "").toLowerCase();
      // a value with a slash is a folder's path or its end ("code/noisedose", "life/house"), as project: took before
      // UI 20, and it covers the folder's whole subtree (todo 84aj, the sidebar's folder tree): a task whose folder is
      // in it, or whose list is a project whose folder is in it
      const cwds = () => ctx.chain(t).filter((x) => x.assignee_cwd).map((x) => x.assignee_cwd!.replace(/\/+$/, "").toLowerCase());
      const projectIn = (w: string) => !!have && !!ctx.projects?.some((p) => p.key.toLowerCase() === have && folderIn(p.path.replace(/\/+$/, "").toLowerCase(), w));
      return low.some((v) => (v === "inbox" && !have) || (!!have && have === v)
        || (v.includes("/") && (cwds().some((c) => folderIn(c, v.replace(/\/+$/, ""))) || projectIn(v.replace(/\/+$/, "")))));
    }
    case "tag": {
      const have = new Set(ctx.chain(t).flatMap((x) => x.tags.map((g) => g.toLowerCase())));
      return low.some((v) => have.has(v));
    }
    case "who":
      return low.some((v) => (v === "claude" && ctx.claudes(t)) || (v === "housekeeper" && ctx.housekeepers(t))
        || (v === "me" && !ctx.claudes(t) && !ctx.housekeepers(t)));
    case "p": return low.some((v) => (t.priority ?? "none") === v);
    case "is": return low.some((v) => isIs(v, ctx, t));
    case "due": case "done": case "created": {
      const x = dayOf(key === "due" ? t.due : key === "done" ? t.completed : t.created);
      return values.some((v) => within(ctx.range<Range<string>>(key, v), x));
    }
    case "every": {
      const rep = t.repeat?.every ?? null;
      return values.some((v) => {
        const r = ctx.range<Range<number>>("every", v);
        if (r.k === "exact") return !!rep && interval(rep) === r.every;
        return within(r, rep ? everyOne(rep) : null);
      });
    }
    case "start": {
      const x = ctx.startDay(t);
      return values.some((v) => (v.toLowerCase() === "due" ? ctx.resting(t) : within(ctx.range<Range<string>>("start", v), x)));
    }
    case "needs": return low.some((v) => (v === "me" ? ctx.runState(t) === "waiting" : t.tags.some((g) => g.toLowerCase() === v)));
    case "kind": return low.includes("task"); // a task is a task; the other kinds are not tasks (a section naming one stands apart)
    case "by": return false; // who made a change: tasks have none
    case "est": return values.some((v) => within(ctx.range<Range<number>>("est", v), t.estimate ?? null));
    case "under": return values.some((v) => ctx.under(v).has(t.id));
    case "has":
      return low.some((v) => (v === "notes" && !!(t.notes ?? "").trim())
        || (v === "subtasks" && ctx.tasks.some((c) => c.parent === t.id && !c.archived))
        || (v === "files" && (ctx.files ? ctx.files.has(t.id) : (t.artifacts ?? 0) > 0))
        || (v === "capture" && !!t.capture));
  }
  return false;
}

/** The tag of household chores (todo k030): fighting entropy around the house, about monthly or more often
 *  (laundry, toilets, towels; not the rare upkeep like the water heater). Hidden from the lists unless
 *  Settings > Show chores is on or the filter names `#chore`. The server's views.CHORE_TAG. */
export const CHORE = "chore";

/** A hidden task in one of these run states still shows (F4; the server's query.NEEDS_YOU_STATES). */
const NEEDS_YOU_STATES: readonly string[] = ["waiting", "failed"];

/** The terms ask for chores themselves (`#chore`, `tag:chore`): hiding them would show nothing. */
export function namesChore(terms: Term[]): boolean {
  return terms.some((x) => x.key === "tag" && !x.neg && x.values.some((v) => v.toLowerCase() === CHORE));
}

/** The terms search (words, a regex) or ask for subtasks (`-is:top`, `under:`): hiding subtasks would hide what is asked for. */
export function namesSubtasks(terms: Term[]): boolean {
  return terms.some((x) => x.key === "text" || x.key === "regex" || (x.key === "under" && !x.neg) || (x.key === "is" && x.neg && x.values.some((v) => v.toLowerCase() === "top")));
}

/** The terms ask for hidden tasks (`is:hidden`, not negated): without it a task hidden with Hide matches nothing. */
export function namesHidden(terms: Term[]): boolean {
  return terms.some((x) => x.key === "is" && !x.neg && x.values.some((v) => v.toLowerCase() === "hidden"));
}

export function matches(q: string | Term[], ctx: Ctx, id: string): boolean {
  const t = ctx.byId.get(id);
  if (!t) return false;
  const terms = asTerms(q);
  if (t.chat && typeof t.chat === "object" && !terms.some((x) => x.key === "is" && !x.neg && x.values.some((v) => CHAT_IS.includes(v.toLowerCase())))) return false;
  if (ctx.outOfSight(t) && !namesHidden(terms)) return false;
  if (!terms.some(dropsBase) && (t.status !== "open" || t.archived)) return false;
  if (ctx.hideChores && !namesChore(terms) && ctx.chain(t).some((x) => x.tags.some((g) => g.toLowerCase() === CHORE))) return false;
  if (ctx.hideSubtasks && t.parent && !t.tags.includes("needs-alex") && !namesSubtasks(terms)) return false;
  return terms.every((x) => termMatches(x, ctx, t) !== x.neg);
}

export function select(q: string | Term[], ctx: Ctx, ids?: Iterable<string>): Set<string> {
  const terms = asTerms(q);
  const out = new Set<string>();
  for (const id of ids ?? ctx.byId.keys()) if (matches(terms, ctx, id)) out.add(id);
  return out;
}
