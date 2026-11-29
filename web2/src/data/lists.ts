// Lists are free-form names on tasks (`todo add --list house`); a task with no list is in the
// Inbox. The app shows the lists that exist, Inbox first, then the usual household ones in a
// fixed order, then the rest alphabetically. The id of the Inbox is "inbox"; sending it to the
// server means list = null.
import type { ListDef, Task } from "./types";

export const INBOX = "inbox";
const ORDER = ["inbox", "house", "home", "health", "errands", "family", "work", "projects"];

export const listId = (t: Pick<Task, "list">) => t.list || INBOX;
export const listName = (id: string | null) => (!id || id === INBOX ? "Inbox" : id.charAt(0).toUpperCase() + id.slice(1));
/** What PATCH wants: null for the Inbox. */
export const listValue = (id: string | null) => (!id || id === INBOX ? null : id);

// UI 20 (docs/design-ground-up-ui.md 3.5): list and project are one concept. A task's list is derived: its own
// list (or the nearest above it), else the project of its Claude folder, else none (the Inbox). Nothing stored
// changes; a list with a folder is what the app called a project. magictodo/query.py list_of is the same rule.

/** A project folder and its key (GET /api/pebble's projects): the lists that have a folder. */
export type FolderKey = { key: string; path: string };

const norm = (f: string) => f.replace(/\/+$/, "") || "/";
/** The part after `/life/` ("" for life/ itself), so ~/gdrive/life/x and the Insync path to life/x are one folder;
 *  null for a folder not under life/. */
export const lifeRel = (f: string): string | null => {
  const i = f.indexOf("/life/");
  if (i >= 0) return norm(f.slice(i + 6)).replace(/^\/$/, "");
  return norm(f).endsWith("/life") ? "" : null;
};
/** One name per folder: `life` or `life/<rel>` under life/ (any path to it), else the path itself. */
const canon = (f: string) => { const n = norm(f), r = lifeRel(n); return r === null ? n : r ? `life/${r}` : "life"; };

/** The list a Claude folder files its tasks under: the key of the deepest project at or above it, else null.
 *  With no projects known (none given, or not loaded yet) the folder's own name. life/ is a project itself (key
 *  `life`), the shallowest one (todo bj8h: its root path once beat every deeper project). */
export function projectOf(folder: string | null | undefined, projects?: FolderKey[] | null): string | null {
  if (!folder) return null;
  const f = norm(folder);
  if (!projects?.length) return f.split("/").pop() || null;
  const cf = canon(f);
  let best: string | null = null, depth = -1;
  for (const p of projects) {
    const cp = canon(p.path);
    if ((cf === cp || cf.startsWith(cp + "/")) && cp.length > depth) { best = p.key; depth = cp.length; }
  }
  return best;
}

export const GENERIC = new Set(["docs", "media", "notes", "misc", "tmp", "scratch", "attachments"]); // billing.py GENERIC

/** A folder's project as a row shows it (todo bj8h): its project's name, but for a folder under life/ in an area
 *  with no project of its own (it files under the `life` project) the area/subfolder it is in, as
 *  billing.folder_project names it ("house/lawn"), else the area. Null outside life/ with no project. */
export function folderProjectLabel(folder: string | null | undefined, projects: FolderKey[] | null | undefined): string | null {
  if (!folder) return null;
  const key = projectOf(folder, projects);
  const rel = lifeRel(norm(folder));
  const root = projects?.find((p) => canon(p.path) === "life");
  if (rel && root && key === root.key) {
    const parts = rel.split("/");
    if (!parts[0].startsWith("_") && !parts[0].startsWith(".")) {
      return parts.length >= 2 && !/^[_.]/.test(parts[1]) && !GENERIC.has(parts[1]) ? `${parts[0]}/${parts[1]}` : parts[0];
    }
  }
  return key ? listName(key) : null;
}

/** A billed project (metrics.db billed_projects: a life/-relative folder or a short category) as a row shows it:
 *  the project that folder is in, else the folder or category itself. */
export function billedLabel(billed: string, projects: FolderKey[] | null | undefined): string {
  if (billed.includes("/") || projects?.some((p) => lifeRel(norm(p.path)) === billed)) {
    return folderProjectLabel(`/life/${billed}`, projects) ?? billed;
  }
  return billed;
}

/** The scratch folder id a chat runs in (~/.local/share/magic-todo/work/<id>; no folder at all: its own id), or
 *  null when it has a real folder. */
export function scratchId(c: Pick<Task, "id" | "assignee_cwd">): string | null {
  if (!c.assignee_cwd) return c.id;
  const m = /\/magic-todo\/work\/([^/]+)\/?$/.exec(c.assignee_cwd);
  return m ? m[1] : null;
}

/** The project a chat is in, as the Chats list shows it (todo pne2, bj8h): its folder's project (folderProjectLabel),
 *  or for an incognito chat the project it is about. A chat in a scratch folder (or none yet) gets the project its
 *  run was billed to (`billed`, GET /api/pebble's scratch id -> project), marked `guess`. Null while nothing is
 *  known, or before the projects are loaded (a bare folder name could then be a scratch id). */
export function chatProjectOf(c: Pick<Task, "id" | "assignee_cwd" | "chat">, projects: FolderKey[] | null | undefined,
  billed?: Record<string, string> | null): { label: string; guess: boolean } | null {
  if (!projects?.length) return null;
  const folder = c.chat?.incognito ? c.chat.project : c.assignee_cwd;
  const sid = c.chat?.incognito ? null : scratchId(c);
  if (sid !== null) { const b = billed?.[sid]; return b ? { label: billedLabel(b, projects), guess: true } : null; }
  const label = folderProjectLabel(folder, projects);
  return label ? { label, guess: false } : null;
}

/** chatProjectOf's label alone. */
export function chatProject(c: Pick<Task, "id" | "assignee_cwd" | "chat">, projects: FolderKey[] | null | undefined,
  billed?: Record<string, string> | null): string | null {
  return chatProjectOf(c, projects, billed)?.label ?? null;
}

/** The derived list of a task given its chain (the task, then its parents): own list, else the folder's project. */
export function listOfChain(chain: Pick<Task, "list" | "assignee_cwd">[], projects?: FolderKey[] | null): string | null {
  const own = chain.find((x) => x.list)?.list;
  return own || projectOf(chain.find((x) => x.assignee_cwd)?.assignee_cwd, projects);
}

/** A folder as shown beside its list: the part under life/ (else the path with ~ for the home folder). */
export const folderLabel = (folder: string) => { const f = norm(folder); const i = f.indexOf("/life/"); return i >= 0 ? f.slice(i + 6) : f.replace(/^\/home\/[^/]+/, "~"); };

/** The derived list id of a top-level task (Inbox when none): what the pickers tick. */
export const shownListId = (t: Pick<Task, "list" | "assignee_cwd">, projects?: FolderKey[] | null) => listOfChain([t], projects) || INBOX;

/** The folder of a list that is a project, if any. */
export const folderOf = (id: string, projects?: FolderKey[] | null) => projects?.find((p) => p.key.toLowerCase() === id.toLowerCase())?.path ?? null;

/** Every list a task can be moved to: the lists there are, then each project (a list with a folder) not yet among
 *  them, by name (UI 20: Move… offers the lists with folders). */
export function movableLists(lists: ListDef[], projects?: FolderKey[] | null): ListDef[] {
  const have = new Set(lists.map((l) => l.id.toLowerCase()));
  const more = (projects ?? []).filter((p) => !have.has(p.key.toLowerCase()))
    .sort((a, b) => a.key.localeCompare(b.key)).map((p) => ({ id: p.key, name: listName(p.key), folder: p.path }));
  return [...lists, ...more];
}

export function deriveLists(tasks: Task[], projects?: FolderKey[] | null): ListDef[] {
  const ids = new Set<string>([INBOX]);
  // a subtask is in its parent's list, so the top-level tasks say which lists there are; chats are in none
  for (const t of tasks) if (!t.archived && !t.chat) ids.add(t.parent ? listId(t) : listOfChain([t], projects) || INBOX);
  const rank = (id: string) => { const i = ORDER.indexOf(id); return i < 0 ? ORDER.length : i; };
  return [...ids]
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
    .map((id) => ({ id, name: listName(id), folder: folderOf(id, projects) }));
}
