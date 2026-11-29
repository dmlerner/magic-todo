// "Report a bug" (todo yhtg): which Pebble project a report is for, and the context attached to it.
// Pure, for node tests (tests/report.test.ts). The server (magictodo/pebble.py `report`) has the same
// folder rule and is the fallback when the Pebble view is not loaded.

export type ProjectLite = { key: string; name: string; path: string; rel: string; hidden?: boolean };

/** magic-todo itself: where a report goes when nothing else is relevant. */
export const SELF_REL = "personal/magic-todo";
export const SELF_KEY = "magic-todo";

const SHARE = /\/\.local\/share\/magic-todo\/shares\/([^/]+)(?:\/|$)/;
const trim = (p: string) => p.replace(/\/+$/, "");

/** The project a folder belongs to: a parallel-job share path counts as its main project (the share
 *  directory is the project's rel with `/` as `-`); else the project whose path is the longest prefix, on
 *  path-segment boundaries. Null when none. */
export function projectForFolder<P extends ProjectLite>(projects: P[], folder: string | null | undefined): P | null {
  if (!folder) return null;
  const f = trim(folder);
  const share = SHARE.exec(f);
  if (share) return projects.find((p) => p.rel.replace(/\//g, "-") === share[1]) ?? null;
  let best: P | null = null;
  for (const p of projects) {
    const pp = trim(p.path);
    if (!pp || !(f === pp || f.startsWith(pp + "/"))) continue;
    if (!best || pp.length > trim(best.path).length) best = p;
  }
  return best;
}

/** The folder a report from an open task is about: where its Claude run actually ran (a routed top-level
 *  task, a parallel job's share), else the folder it is assigned to (MTD-dpj2xj). */
export const reportFolder = (task: { assignee_cwd?: string | null } | null, run?: { cwd?: string | null } | null): string | null =>
  run?.cwd || task?.assignee_cwd || null;

/** magic-todo's own project, if the view has it. */
export const selfProject = <P extends ProjectLite>(projects: P[]): P | null =>
  projects.find((p) => p.key === SELF_KEY) ?? projects.find((p) => p.rel === SELF_REL) ?? null;

/** The project a report from this screen is most likely about: the Pebble project in view (`project`, a key),
 *  else the one the open task's folder is in, else magic-todo. Null when there are no projects. */
export function relevantProject<P extends ProjectLite>(projects: P[], at: { project?: string | null; folder?: string | null }): P | null {
  const named = at.project ? projects.find((p) => p.key === at.project) : null;
  return named ?? projectForFolder(projects, at.folder) ?? selfProject(projects);
}

/** The Pebble project a route has in view: an open ticket (`?pt=<key>:<id>`), else the Claude view narrowed
 *  to one (`q` has `project:<key>`). */
export function routeProject(params: URLSearchParams): { project: string | null; ticket: string | null } {
  const pt = params.get("pt");
  // a job's frame is ?pt=job:<name>, not a ticket
  if (pt && pt.includes(":") && !pt.startsWith("job:")) { const i = pt.indexOf(":"); return { project: pt.slice(0, i), ticket: pt.slice(i + 1) }; }
  const m = /(?:^|\s)project:(\S+)/.exec(params.get("q") ?? "");
  return { project: m ? m[1] : null, ticket: null };
}

const SCREENS: Record<string, string> = {
  today: "Today", all: "Tasks", claude: "Claude", settings: "Settings", history: "History", chat: "Chats",
  ready: "Ready", blocked: "Blocked", recent: "Recent", cal: "Calendar", catchup: "Catch up",
};

/** A short device description from a user agent: "Pixel 8, Chrome 130" or "Linux, Firefox 133". */
export function shortDevice(ua: string): string {
  const os = /Android[^;)]*;\s*([^;)]+)/.exec(ua)?.[1]?.trim() || (/Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Windows/.test(ua) ? "Windows" : /Mac OS X/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "");
  const br = /(Firefox|Edg|Chrome|Version)\/(\d+)/.exec(ua);
  const name = br ? ({ Edg: "Edge", Version: "Safari" } as Record<string, string>)[br[1]] ?? br[1] : "";
  return [os, name && `${name} ${br![2]}`].filter(Boolean).join(", ") || ua.slice(0, 60);
}

export type ReportScene = {
  screen: string;
  url: string;
  ua: string;
  build?: string;
  task?: { id: string; title: string; cwd?: string | null } | null;
  ticket?: string | null;
  project?: string | null;   // the Pebble project in view (its display name)
};

/** What is attached to a report; `page` is the human label, empty values are left out. */
export function reportContext(s: ReportScene): Record<string, string> {
  let page = SCREENS[s.screen] ?? s.screen;
  if (s.ticket) page = `Pebble${s.project ? `: ${s.project}` : ""} ticket ${s.ticket}`;
  else if (s.task) page = `Task ${s.task.id}: ${s.task.title}`;
  else if (s.screen === "claude" && s.project) page = `Pebble: ${s.project}`;
  const c: Record<string, string> = { page, url: s.url, device: shortDevice(s.ua), via: "to-do app" };
  if (s.task) { c.task = `${s.task.id} ${s.task.title}`; if (s.task.cwd) c.folder = s.task.cwd; }
  if (s.ticket) c.ticket = s.ticket;
  if (s.build) c.build = s.build;
  return c;
}

/** The first line is the ticket's title; the rest is its description (the server does the split). */
export const reportTitle = (text: string) => text.trim().split("\n", 1)[0];
