// Refs: one address for anything the app shows (docs/design-panes.md 3, 5, 6.1). `kind:id`, a permalink
// `#/i/<kind>/<id>`, where an item's "home" is in a normal window, and the pop-out window rules.
// Pure (no React, no DOM at import), so node's test runner loads it: web2/tests/pane.test.ts.
// It is `pane.ts`, not `refs.ts`: lib/refs.ts finds task and ticket ids in Markdown and keeps that job.
import type { Screen } from "./hash.ts";

export type PaneKind = "task" | "run" | "ticket" | "job" | "project" | "state" | "doc" | "view" | "screen" | "pane" | "section" | "part";
export type PaneRef = { kind: PaneKind; id: string };

export const PANE_KINDS: readonly PaneKind[] = ["task", "run", "ticket", "job", "project", "state", "doc", "view", "screen", "pane", "section", "part"];
/** The kinds that can be Hidden (docs/design-panes.md 3.2): tasks (chats too), tickets, jobs, docs (F12: out of the
 *  project's doc list); a screen's section and a part of the detail (F1). */
export const HIDEABLE_KINDS: readonly PaneKind[] = ["task", "ticket", "job", "doc", "section", "part", "view"];
/** What a ref names, whether it has a permalink, a window of its own (Pop out) or a full screen: a section and a part
 *  live inside a screen or an item, so neither pops out or goes full screen; a part and a pane have no link. */
export const inside = (k: PaneKind): boolean => k === "section" || k === "part" || k === "pane";
export const linkable = (k: PaneKind): boolean => k !== "part" && k !== "pane";

/** `section:<view>/<section slug>` (3.1): `view` is the view ref's id (a built-in view's slug, a saved view's name). */
export const sectionRef = (view: string, slug: string): PaneRef => ({ kind: "section", id: `${view}/${slug}` });
/** The kinds of detail frame (Frame.tsx): a task, a Claude task (its run), a chat, a Pebble ticket, a registered job. */
export type FrameKind = "task" | "claude" | "chat" | "ticket" | "job";
export const FRAME_NAMES: Record<FrameKind, string> = { task: "tasks", claude: "Claude's tasks", chat: "chats", ticket: "tickets", job: "jobs" };
/** `part:<frame>/<part>` (3.1): hides that part in every detail of that frame. */
export const partRef = (frame: FrameKind, part: string): PaneRef => ({ kind: "part", id: `${frame}/${part}` });
/** "today/upkeep" -> ["today", "upkeep"]; the view (a saved view's name) may hold `/`, the slug does not. */
export const splitInner = (id: string): [string, string] => {
  const i = id.lastIndexOf("/");
  return i < 0 ? [id, ""] : [id.slice(0, i), id.slice(i + 1)];
};
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/** A readable name for a section or part ref: "Upkeep, on Today", "History, in tasks". `names` gives the screen's and
 *  section's names where the app knows them. */
export function insideLabel(r: PaneRef, names: { view?: string; section?: string } = {}): string {
  const [outer, inner] = splitInner(r.id);
  if (r.kind === "part") return `${cap(inner)}, in ${FRAME_NAMES[outer as FrameKind] ?? outer}`;
  return `${names.section ?? cap(inner.replace(/-/g, " "))}, on ${names.view ?? cap(outer)}`;
}
const SCREENS: readonly string[] = ["today", "all", "claude", "settings", "history", "projects", "chat", "ready", "blocked", "recent", "cal", "files", "catchup", "hidden"];

/** The built-in views whose slug is not their screen's name. */
const VIEW_SCREENS: Record<string, string> = { tasks: "all", calendar: "cal", chats: "chat" };
/** The view ref of a screen (`#/all` is `view:tasks`); null: it is not a view (Settings, Projects, Files, Hidden...). */
export const viewSlugOf = (screen: string): string | null =>
  Object.entries(VIEW_SCREENS).find(([, v]) => v === screen)?.[0] ?? (["today", "claude", "ready", "blocked", "recent", "history"].includes(screen) ? screen : null);

/** `kind:id` -> a ref; null when the kind is unknown or the id is empty, over 300 characters or has a control character
 *  (the server's refs.parse says the same). The id is everything after the first colon: it may hold `:` and `/`. */
export function parseRef(s: string): PaneRef | null {
  const i = s.indexOf(":");
  if (i < 0) return null;
  const kind = s.slice(0, i) as PaneKind, id = s.slice(i + 1);
  if (!PANE_KINDS.includes(kind) || id.length < 1 || id.length > 300 || /[\u0000-\u001f\u007f]/.test(id)) return null;
  return { kind, id };
}

/** "task:ab12" */
export const fmtRef = (r: PaneRef): string => `${r.kind}:${r.id}`;

/** The id percent-encoded, with `/` and `:` left readable (a doc path, a ticket's project key). `!'()*` are encoded too,
 *  as the server's refs.route (Python's quote) does, so both make the same link and the Android app's route check
 *  (core Routes.hash) takes it as it is. */
export const encodeId = (id: string): string =>
  encodeURIComponent(id).replace(/%2F/gi, "/").replace(/%3A/gi, ":").replace(/[!'()*]/g, (c) => QUOTED[c]);
const QUOTED: Record<string, string> = { "!": "%21", "'": "%27", "(": "%28", ")": "%29", "*": "%2A" };

/** "/i/task/ab12": the part of the hash after `#`. */
export const refPath = (r: PaneRef): string => `/i/${r.kind}/${encodeId(r.id)}`;

/** The permalink: `<origin>/#/i/<kind>/<id>`. */
export const refUrl = (r: PaneRef, origin?: string): string =>
  `${origin ?? (typeof location !== "undefined" ? location.origin : "")}/#${refPath(r)}`;

/** Whose run a run key is (runner.py, jobrun.py; the server's refs.run_owner): `<task id>@<completed|new>` is the
 *  task's, `job:<name>@<time>[#n]` the job's. A key without `@` is read as `<task id>-<n>`. */
export function runOwner(key: string): { kind: "task" | "job"; id: string } {
  if (key.startsWith("job:")) return { kind: "job", id: key.slice(4).split("@")[0] };
  if (key.includes("@")) return { kind: "task", id: key.split("@")[0] };
  const i = key.lastIndexOf("-");
  return { kind: "task", id: i > 0 ? key.slice(0, i) : key };
}
/** The address parameter that names the run a transcript scrolls to (`?run=<key>`). */
export const RUN_PARAM = "run";

export type Home = { screen: Screen; task: string | null; params: Record<string, string> };

/** Where a ref lives in a normal window (design 5): the screen with the item open, so the list is beside it and Back
 *  works. `claude`: the task is a chat or Claude's. `viewHref`: the address the sidebar's pin for a view opens
 *  (`#/today`, `#/all?view=Name`), when the app knows one. null: nothing to open (a pane or part has no address). */
export function homeOf(r: PaneRef, o: { claude?: boolean; viewHref?: string | null } = {}): Home | null {
  switch (r.kind) {
    case "task": return { screen: o.claude ? "claude" : "all", task: r.id, params: {} };
    case "run": {   // the task (or job) with `?run=<key>`: its transcript scrolls to that run (F12)
      const own = runOwner(r.id);
      if (own.kind === "job") return { screen: "claude", task: null, params: { pt: `job:${own.id}`, run: r.id } };
      return { screen: o.claude ? "claude" : "all", task: own.id, params: { run: r.id } };
    }
    case "ticket": return { screen: "claude", task: null, params: { pt: r.id } };
    case "job": return { screen: "claude", task: null, params: { pt: `job:${r.id}` } };
    case "doc": return { screen: "projects", task: null, params: { doc: r.id } };
    case "project": case "state": return { screen: "claude", task: null, params: { project: r.id } };
    case "screen": return SCREENS.includes(r.id) ? { screen: r.id as Screen, task: null, params: {} } : null;
    case "view": {
      if (o.viewHref) return parseHome(o.viewHref);
      const screen = VIEW_SCREENS[r.id] ?? (SCREENS.includes(r.id) ? r.id : null);   // a built-in view is a screen; a saved one is Tasks with ?view=
      return screen ? { screen: screen as Screen, task: null, params: {} } : { screen: "all", task: null, params: { view: r.id } };
    }
    case "section": {   // `<view slug>/<section slug>`; a saved view's name may hold `/`, a section slug does not
      const [view, sec] = splitInner(r.id);
      if (!view || !sec) return null;
      const h = homeOf({ kind: "view", id: view }, o);
      return h && { ...h, params: { ...h.params, section: sec } };
    }
    default: return null;
  }
}

/** `#/all?view=x` -> a home. Kept here (not router's parseHash) so this file imports nothing at run time. */
function parseHome(href: string): Home | null {
  const [path, query = ""] = href.replace(/^#/, "").split("?");
  const parts = path.split("/").filter(Boolean);
  if (!SCREENS.includes(parts[0])) return null;
  const ti = parts.indexOf("t");
  return { screen: parts[0] as Screen, task: ti >= 0 ? parts[ti + 1] ?? null : null, params: Object.fromEntries(new URLSearchParams(query)) };
}

/** A popped-out window's name starts with this (`window.open(..., popName(layout, ref))`), so a second click focuses it. */
export const POP_PREFIX = "mtd-pop:";
/** The name of ref's pop-out window: `mtd-pop:<layout class>|<ref>`. The layout class is the opener's (the pop-out's
 *  own is often the phone's, it is narrow), so the window saves its size under the scope it is read from (F11). */
export const popName = (layout: string, ref: string): string => `${POP_PREFIX}${layout}|${ref}`;
/** What made this pop-out window: the opener's layout class and the ref. null: not a pop-out, or one named before F11. */
export function popOrigin(name: string): { scope: string; ref: string } | null {
  if (!name.startsWith(POP_PREFIX)) return null;
  const rest = name.slice(POP_PREFIX.length), bar = rest.indexOf("|");
  if (bar < 0) return null;
  const scope = rest.slice(0, bar), ref = rest.slice(bar + 1);
  return (scope === "tablet" || scope === "desktop") && parseRef(ref) ? { scope, ref } : null;
}
/** This window was made by Pop out: the app draws solo, whatever the address. */
export const isPopWindow = (): boolean => typeof window !== "undefined" && window.name.startsWith(POP_PREFIX);

/** Pop out needs a second window: not the phone layout, not the Android app's WebView (multiple windows are off there). */
export const canPopOut = (layout: string, ua: string): boolean => layout !== "phone" && !/; wv\)/.test(ua);

/** `window.open` features: the remembered window (F11: its size and, when known, its place on the screen), else a
 *  tall narrow window for one item and a wide one for a doc or a screen. */
export const popFeatures = (r: PaneRef, g?: { w: number; h: number; x?: number; y?: number } | null): string => {
  if (g) return `popup=yes,width=${g.w},height=${g.h}` + (g.x !== undefined && g.y !== undefined ? `,left=${g.x},top=${g.y}` : "");
  return ["doc", "view", "screen"].includes(r.kind) ? "popup=yes,width=1100,height=800" : "popup=yes,width=560,height=860";
};
