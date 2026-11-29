# Panes: Hide, Pop out, Full screen, Link on everything; chat inside the task

Todo v11m, 2026-11-25. Alex asked: "everything should have a hide option and a pop out and a full
screen and a perma link, deeply done at the backend/data model level. the 'chat within a task' flow
feels awkward."

This is the design. Section 9 is the build order: steps 1 to 9 are the MVP to build now, the rest are
follow-up tickets. Every product and wording call is made here (section 8); nothing waits on Alex.

## 1. In one page

- **One address for everything: a ref.** `kind:id`, for example `task:ab12`, `ticket:mtd:MTD-7ln4cv`,
  `job:nightly-review`, `doc:mtd:docs/chat.md`, `view:today`, `pane:sidebar`. Python `magictodo/refs.py`
  and TypeScript `web2/src/lib/pane.ts` parse the same grammar.
- **One link for everything.** `https://<app>/#/i/<kind>/<id>`. It never depends on the screen it was
  copied from. In a normal window it resolves to the item's home (list beside it, item open). `todo link
  REF` prints it; `GET /api/refs/<ref>` resolves it.
- **One table for per-ref state.** `ref_state(ref, scope, hidden, state, updated)` in SQLite (migration
  25), synced to every device by a `refs` event on the live stream, exported to `data/refs.json`.
  `todo hide`, `todo unhide`, `todo hidden` are the CLI side.
- **Hide is one concept:** out of sight until you unhide it, and it never changes the thing. A hidden
  task stays open and due, a hidden Claude task still runs. Snooze (comes back on a day) and Archive
  (finished with it) stay what they are.
- **Full screen and Pop out are one layout,** "solo": the app with the chrome removed and one column.
  Full screen is solo in this window (`?full=1`, Esc leaves). Pop out is solo in its own window
  (`window.open`, named `mtd-pop:<ref>`). The popped-out window is the whole app, so it has its own
  live stream and stays current.
- **One control.** The four actions are four rows in the "⋯" menu every item and screen already has,
  from one component (`PaneItems`). No new buttons on screen. Keys: `H` hide, `F` full screen,
  `O` pop out, `Y` copy link.
- **Chat inside the task.** The Chat button no longer leaves the task. The chat appears as a thread in
  a new Chats part of the task's page, the composer switches to it, and later messages are plain Enter.
  A task's earlier chats are listed there. Data model unchanged (a chat is a task with `chat.about`).

## 2. Today's state (diagnosis)

### 2.1 Hide

Four unrelated mechanisms, no shared model, no one place to see what is hidden:

| What | Where | Stored |
|---|---|---|
| Sidebar fold, key `[` | `web2/src/lib/prefs.ts:61` (`side.folded`), `web2/src/keyboard.ts:153` | this device (localStorage); synced in `ref_state` since F2 |
| Detail pane hide, key `]`, desktop only, one open item | `prefs.ts:69` (`detail.hidden`), `web2/src/App.tsx:337-369`, `keyboard.ts:154-158` | this device |
| Sidebar More / Lists / Tags folds, Tasks-tree folds | `prefs.ts:63-65`, `web2/src/lib/fold.ts` | this device |
| Pebble project `hidden` | `magictodo/pebble.py:437-472`, `web2/src/data/types.ts:194,212` | server (pebble settings) |
| Task `hide_until` (Snooze) and `archived` | `magictodo/model.py:127`, `web2/src/data/selectors.ts:39` | server (task) |

There is no way to hide a ticket, a job, a chat (short of archiving it), a section of a screen or a part
of the detail. The word is also taken twice: `is:hidden` in the filter language means "snoozed or
resting, parent chain included" (`magictodo/query.py:540-557`), and `isHidden()` in `selectors.ts:39`
means snoozed. `docs/design-ground-up-ui.md` 3.4 retired "hidden / hide until" as the screen word for
Snooze, which leaves "Hide" free for this.

### 2.2 Full screen

None. No `requestFullscreen` anywhere in `web2/src`. The nearest things: "Open full" on long Markdown
opens a right-side sheet (`web2/src/components/MarkdownViewer.tsx:41-43,120-159`); under 1200 px the
detail is already a page (`web2/src/components/Frame.tsx:37`); on desktop the detail pane can only be
dragged wider (`prefs.ts:44`).

### 2.3 Pop out

None for items. `window.open` exists only for a file (`web2/src/screens/Files.tsx:52`) and the
dashboard (`web2/src/components/Browse.tsx:133`). The Android shell cannot open a second window at all:
`setSupportMultipleWindows(false)` at `android/mobile/src/main/kotlin/com/magictodo/MainActivity.kt:77`.

### 2.4 Permalink

- "Copy link" exists for tasks and chats only (`web2/src/screens/TaskPage.tsx:218-221,232`,
  `web2/src/components/CommandPalette.tsx:263`). It builds `#/<the screen you are on>/t/<id>`, so the
  same task has a different link from every screen.
- A ticket is `?pt=<project key>:<id>` on whatever screen is open, a job `?pt=job:<name>`
  (`web2/src/lib/router.ts:7`), a doc `?doc=<project key>:<path>` (`web2/src/lib/docs.ts`), a saved view
  `#/all?view=<name>`. None has a "Copy link".
- The server has no resolver and the CLI prints no URL. The app's base URL is a constant written twice
  (`magictodo/dispatch.py:1944`, `magictodo/review.py:35`); notifications build `#/claude/t/<id>` by hand
  (`dispatch.py:1951,2032`).
- `web2/src/lib/refs.ts:19` already has `type Ref = {kind: "task"...} | {kind: "ticket"...}` for ids
  found in Markdown. The new ref type lives in a new file and that one keeps its job.

### 2.5 Chat within a task

What happens today, from the code:

1. **Three entry points all leave the task.** "Chat with Claude" in the task's menu
   (`TaskPage.tsx:229`), `Shift+C`, and the composer's Chat button with nothing typed
   (`web2/src/components/ChatAbout.tsx`, `useChatAbout`) all go to `#/chat?about=<id>`. That screen
   replaces both columns on desktop (`App.tsx:280`, `wideScreen`) and covers the phone
   (`App.tsx:297`). It shows only an "About this task" card and a box (`web2/src/screens/Chat.tsx:246-251`).
2. **Sending jumps again.** A new, separate chat task is made and the app goes to `#/claude/t/<chat id>`
   (`Chat.tsx:313`; the Chat button with text does the same in `ChatAbout.tsx`). The task, its place in
   its list and its screen are gone.
3. **The way back is wrong.** The chat's "About: <title>" link always opens Today (`TaskPage.tsx:700`,
   `href("today", id)`), whatever screen the task was on. Otherwise it is browser Back, twice.
4. **The task never shows its chats.** Only the chat knows the task (`chat.about`, read at
   `TaskPage.tsx:679` and `web2/src/data/map.ts:40`). The task's page has nothing. So every click
   starts another chat, and the earlier ones are only on the Chats screen.
5. **Two conversations, two places.** A Claude task's page has its own conversation and composer
   (Reply). The Chat button beside Send forks to a different page with a different conversation about
   the same thing (`TaskPage.tsx:711,728`).

## 3. The ref

### 3.1 Grammar

A ref is the string `kind:id`. `kind` is one of the words below; `id` is everything after the first
colon, kept exactly as the owning module stores it (it may hold `:` and `/`).

| kind | id | example | what it is |
|---|---|---|---|
| `task` | task id (4 chars) | `task:ab12` | a task, a Claude task, a chat (a chat is a task) |
| `run` | run key (`runs.py`): `<task id>@<completed\|new>` (runner.py), `job:<name>@<time>[#n]` (jobrun.py) | `run:ab12@new` | one Claude run; resolves to its task, or its job (`refs.run_owner`, `pane.ts` `runOwner`) |
| `ticket` | `<project key>:<ticket id>`, the value `?pt=` carries today | `ticket:mtd:MTD-7ln4cv` | a Pebble ticket or question |
| `job` | job name, as in `?pt=job:<name>` | `job:nightly-review` | a registered job |
| `project` | project key | `project:mtd` | a project's page |
| `state` | project key | `state:mtd` | a project's State doc |
| `doc` | `<project key>:<path>`, the value `?doc=` carries today | `doc:mtd:docs/chat.md` | a Markdown doc |
| `view` | the view's slug (every view has one since F6; a name still resolves) | `view:today`, `view:this-week` | a saved view (the built-in screens are views) |
| `screen` | screen name | `screen:settings` | a screen that is not a view (settings, projects, files, chat, hidden) |
| `pane` | `sidebar` or `detail` | `pane:sidebar` | app chrome |
| `section` | `<view slug>/<section slug>` | `section:today/upkeep` | one section of a screen |
| `part` | `<frame>/<part>`, frame is `task`, `claude` (Claude's task), `chat`, `ticket` or `job` (a registered job); part is one of `Frame.tsx` `PARTS` but `header` | `part:job/history` | one part of the detail |

Rules:

- Valid: kind is in the list, id is 1 to 300 characters with no control characters. Anything else is a
  `TodoError` (HTTP 400).
- The existing values are reused on purpose (`?pt=`, `?doc=`), so no id is converted anywhere.
- The CLI also takes short forms (`refs.from_word`): a bare task id or title words go through
  `model.resolve` to `task:<id>`; a ticket id like `MTD-7ln4cv` becomes `ticket:<key>:<id>` by its
  project prefix (pebble); anything containing a known `kind:` is taken as written.

### 3.2 What each kind can do

| kind | Hide means | Pop out | Full screen | Link |
|---|---|---|---|---|
| task, chat | Leaves every list, count and badge (app and `todo`), with its subtasks. Still opens by link, is found with `is:hidden`, and is listed under Hidden. | yes (not an incognito chat) | yes | yes |
| run | (no state of its own; use the task) | as its task | as its task | yes |
| ticket | Leaves the Projects lists, the Questions list and the Claude tab. | yes | yes | yes |
| job | Leaves the Jobs strip and section. | yes | yes | yes |
| doc | Leaves the project's doc list (F12: a quiet "N hidden" line at its foot opens Hidden). | yes | yes | yes |
| project, state | Leaves Projects (`project:<key>` is what Pebble reads since F3; `state` has no effect of its own yet). | yes | yes | yes |
| view, screen | Leaves the sidebar and Browse. | yes | yes | yes |
| section | Not drawn on its screen; a quiet "2 hidden" line at the foot of the screen opens Hidden. | no | no | yes (`?section=`) |
| part | Not drawn in any detail of that frame. | no | no | no |
| pane | Collapsed to its strip (what `[` and `]` do now). | no | no | no |

The MVP applies Hide to task (chat), ticket and job, and Pop out, Full screen and Link to task (chat),
ticket, job, doc, and every screen. The rest are follow-ups (section 10); the model already covers them.

## 4. Data model, API, CLI

### 4.1 Table (migration 25)

Append to `MIGRATIONS` in `magictodo/store.py` after block `# 24`. `IF NOT EXISTS`, as `project_state`
does (`store.py:328-339`), because tests wind `user_version` back.

```sql
-- 25: per-ref state (2026-11-25, todo v11m; docs/design-panes.md, magictodo/refs.py). One row per
-- ref and scope that differs from the default; a row back at the default is deleted.
CREATE TABLE IF NOT EXISTS ref_state (
    ref     TEXT NOT NULL,              -- "kind:id" (refs.py)
    scope   TEXT NOT NULL DEFAULT '',   -- '' every device; 'phone' | 'tablet' | 'desktop' for chrome
    hidden  INTEGER NOT NULL DEFAULT 0,
    state   TEXT NOT NULL DEFAULT '{}', -- JSON for later: {"full": true, "pop": {"w": 560, "h": 860}}
    updated TEXT NOT NULL,
    PRIMARY KEY (ref, scope)
) WITHOUT ROWID
```

No data to migrate. A `meta` key `refs_rev` is bumped on every change, the way `savedviews._bump` bumps
`views_rev` (`magictodo/savedviews.py:22`).

`scope` exists so chrome can be per layout class: hiding the sidebar on the desktop must not hide the
phone's. Items use `''`. The MVP writes only `''`; the column is there so F2 needs no migration.

`state` is unused in the MVP (always `{}`). It is where "always open this full screen" and a pop-out
window's size go (F11, built 2026-11-25: `{"full": true}`, `{"pop": {"w", "h", "x", "y"}}`, scoped) without another migration.

Store methods, next to `views()` / `views_rev()` / `render_views()` (`store.py:1002-1031`):

- `ref_rows() -> list[dict]`: every row, `state` decoded, ordered by `updated` descending.
- `refs_rev() -> str`.
- `render_refs() -> bytes`: `data/refs.json`, `{"version": 1, "refs": [...]}`. Add `"refs.json"` to
  `EXPORT_FILES` (`store.py:64`) and one `write_if_changed` line in `export()` (`store.py:1128`).

### 4.2 Shared layer: `magictodo/refs.py` (new)

Modelled on `savedviews.py`. Everything the routes and the CLI do goes through it.

```python
KINDS = ("task", "run", "ticket", "job", "project", "state", "doc", "view", "screen", "pane", "section", "part")
HIDEABLE = tuple(k for k in KINDS if k != "run")
SCOPES = ("", "phone", "tablet", "desktop")
APP_URL = os.environ.get("MTD_APP_URL", "https://desktop.example.ts.net:8445/")

parse(ref: str) -> tuple[str, str]            # ("task", "ab12"); TodoError when malformed
fmt(kind: str, id: str) -> str
from_word(store, word: str) -> str            # CLI short forms (3.1)
route(ref: str) -> str                        # "#/i/task/ab12"; id percent-encoded, "/" and ":" kept
url(ref: str) -> str                          # APP_URL + route
resolve(store, ref: str) -> dict              # see below
set_state(store, ref: str, *, hidden: bool | None = None, scope: str = "", state: dict | None = None) -> dict
rows(store, hidden: bool | None = None) -> dict   # {"rev": ..., "refs": [resolved rows]}
hidden_ids(store, kind: str = "task") -> set[str] # ids with a hidden row, scope ''
read(store) -> dict                           # store.read(), with t["hidden"] = True on hidden tasks
```

- `resolve` returns `{"ref", "kind", "id", "title", "exists", "status", "url", "route", "hidden", "state"}`.
  `task`: title and `status` (`open` / `done` / `archived`) from `store.read()`; archived and done tasks
  resolve like any other. `run`: its task's row, plus `"task": <id>`. `view`: by slug, then by name
  (`savedviews.find`). `job`: from the job registry. `ticket`, `project`, `state`, `doc`: title from
  pebble when the lookup is cheap (the cached `pebble.view(kick=False)`), else the id; `exists` is
  `None` when it was not checked. Chrome kinds: title is a fixed word ("Sidebar"), `exists` true.
- `set_state`: validates kind (`HIDEABLE`), scope (`SCOPES`); a `task` ref must exist (`NotFound`).
  Upserts inside `with store.write() as conn:`, deletes the row when it is back at the default
  (`hidden = 0` and `state = '{}'`), bumps `refs_rev`, calls `store.touch_export()`. For a `task` ref it
  also calls `bump_tasks(conn)` (`store.py:1183`) so `/api/tasks` (ETag and memo keyed on the tasks
  revision, `server.py:239-262`) and every client's lists refresh.
- `read` is for the view layer only (4.5). Dispatch, ops and actions keep calling `store.read()`: Hide
  must never change what Claude runs.
- Move the app's base URL here: `dispatch.py:1944` and `review.py:35` import `APP_URL` from `refs`
  (two one-line edits, no behaviour change).

### 4.3 Routes

| Route | Does | `todo` |
|---|---|---|
| `GET /api/refs` (`?hidden=1` for hidden rows only) | `refs.rows` | `todo hidden` |
| `GET /api/refs/{ref:path}` | `refs.resolve`; 400 malformed | `todo link REF` |
| `PUT /api/refs/{ref:path}` body `{"hidden": bool, "scope": "", "state": {...}}` (each optional) | `refs.set_state`, returns the resolved row and `rev` | `todo hide REF` (and `todo unhide REF`) |

Register in `magictodo/server.py` beside the views routes (`server.py:464-498`). Add the three rows to
`CLI` in `tests/test_parity.py`: `("GET", "/api/refs"): "hidden"`, `("GET", "/api/refs/{ref:path}"):
"link"`, `("PUT", "/api/refs/{ref:path}"): "hide"`.

Live stream: in `magictodo/runs_api.py` `sse_stream` (lines 45-68) poll `store.refs_rev()` beside
`views_rev()` and yield `runs.sse("refs", {"rev": rev})`.

There is no `/i/<ref>` path route on the server. The service worker answers every navigation with the
cached shell (`web2/sw.template.js:37`), so a server redirect would only work on a first visit; the
hash form works offline, in the Android app's deep link (`magictodo://open#/i/task/ab12` passes
`Routes.hash` in `android/core/.../Server.kt:156-169`) and in a browser alike.

### 4.4 CLI

In `magictodo/cli_admin.py` (the `view` command at line 36 / `cmd_view` at 183 is the pattern; add the
four words to the dispatch tuple at `magictodo/cli.py:513`):

```
todo hide REF...        hide each; prints "Hidden: <title> (<ref>)". Unhide with todo unhide.
todo unhide REF...      prints "Shown again: <title> (<ref>)"
todo hidden [--json]    what is hidden: one line each, "<ref>  <title>  <when>"; "Nothing is hidden." when empty
todo link REF [--json]  prints the permalink; --json prints refs.resolve
```

`REF` takes the short forms: `todo hide ab12`, `todo hide "vacuum"`, `todo link MTD-7ln4cv`,
`todo hide job:nightly-review`. `--scope` on hide / unhide for chrome (default `''`).

### 4.5 Hidden tasks in the lists (both engines)

One rule, stated once on each side: **a task hidden with Hide, or under one, matches a filter only
when the filter says `is:hidden`.** It sits beside the chat rule ("chats match only with `is:chat`").

Python:

- `magictodo/model.py`: `out_of_sight(tasks, tid) -> bool`: the task or any ancestor has
  `t.get("hidden")`. `model.is_hidden` and `model.is_active` do not change (dispatch uses them).
- `magictodo/query.py`: in `matches()` (line 583), after the chat check: return False when
  `model.out_of_sight(ctx.tasks, tid)` and no un-negated `is:` term has the value `hidden`. In `_is`
  (line 556), `hidden` becomes `_hidden(ctx, tid) or model.out_of_sight(ctx.tasks, tid)`. Add
  `names_hidden(q) -> bool` to the public API. Update the module docstring's Defaults paragraph.
- `magictodo/views.py`: `select()` (line 26) ends with: unless `all` or `q` names hidden, drop ids that
  are `out_of_sight`. The other builders use `is_active` from model (7 uses): shadow it at the top of
  `views.py` with `def is_active(tasks, tid, td): return model.is_active(tasks, tid, td) and not
  model.out_of_sight(tasks, tid)`.
- View-layer readers switch from `store.read()` to `refs.read(store)`: `views.py:208,224,238,346`,
  `engine.py:284`, `agenda.py:236`, and the two in `keepsync.py`. Because `list_rows` spreads the task
  dict into each row, `GET /api/tasks` rows carry `"hidden": true` with no further change, and
  `todo show` can say "Hidden".

TypeScript (same cases file, `tests/cases/query.json`):

- `web2/src/data/types.ts`: `Task.hidden?: boolean`.
- `web2/src/lib/query.ts`: the same rule in `matches()` (line 580); `is:hidden` also true for a hidden
  chain; `namesHidden(terms)`.
- `web2/src/data/selectors.ts`: `isActive` (line 42) gains `&& !t.hidden`. `isHidden` (snoozed) does not
  change. `openChats` drops hidden chats.
- `web2/src/components/FilterBar.tsx:335`: the `is:hidden` chip's label becomes "Hidden and snoozed".

`is:snoozed` stays the precise Snooze word. `is:hidden` was already the broad "not in the normal lists"
word; it now also covers Hide.

## 5. Permalink

- Form: `<origin>/#/i/<kind>/<id>`, id percent-encoded with `/` and `:` left readable. Examples:
  `#/i/task/ab12`, `#/i/ticket/mtd:MTD-7ln4cv`, `#/i/doc/mtd:docs/chat.md`, `#/i/view/today`.
- Stable: it holds only the kind and the id. A task keeps its id through renames, moves, done and
  archive, and its page already draws archived tasks with an Unarchive banner (`TaskPage.tsx:766-771`).
  A view's link holds through a rename only when the view has a slug (F6 gives every view one). A doc's
  link breaks if the file is moved; that is the file's identity.
- In a normal window the app replaces `#/i/...` with the item's home address, so the list is beside it
  and Back behaves:

| ref | home |
|---|---|
| task that is a chat or Claude's | `#/claude/t/<id>` |
| any other task (or one the store does not know yet) | `#/all/t/<id>` |
| run | its task's home with `?run=<key>` (the transcript scrolls to that run, F12); a job's run: `#/claude?pt=job:<name>&run=<key>` |
| ticket | `#/claude?pt=<id>` |
| job | `#/claude?pt=job:<name>` |
| doc | `#/projects?doc=<id>` |
| project, state | `#/claude?project=<key>` |
| view | the address the sidebar's pin for it opens (built-in: `#/<screen>`; saved: `#/all?view=<name>`) |
| screen | `#/<name>` |
| section | its view's home with `?section=<slug>` |

- "Copy link" everywhere copies the `#/i/` form (`refUrl(ref)`), replacing `copyLink` at
  `TaskPage.tsx:218-221` and the palette's at `CommandPalette.tsx:263`.

## 6. Frontend architecture

### 6.1 `web2/src/lib/pane.ts` (new, pure; node-tested)

```ts
export type PaneKind = "task" | "run" | "ticket" | "job" | "project" | "state" | "doc" | "view" | "screen" | "pane" | "section" | "part";
export type PaneRef = { kind: PaneKind; id: string };
export const parseRef: (s: string) => PaneRef | null;
export const fmtRef: (r: PaneRef) => string;                 // "task:ab12"
export const refPath: (r: PaneRef) => string;                // "/i/task/ab12"
export const refUrl: (r: PaneRef, origin?: string) => string;
export const homeOf: (r: PaneRef, o: { claude?: boolean; viewHref?: string | null }) => { screen: Screen; task: string | null; params: Record<string, string> } | null;
export const POP_PREFIX = "mtd-pop:";
export const isPopWindow: () => boolean;                     // window.name starts with POP_PREFIX
export const canPopOut: (layout: string, ua: string) => boolean;   // not the phone layout, not an Android WebView ("; wv)")
export const popFeatures: (r: PaneRef) => string;            // "popup=yes,width=560,height=860"; 1100x800 for doc, view, screen
```

It is named `pane.ts` because `lib/refs.ts` (ids in Markdown) keeps its name and job.

### 6.2 Router (`web2/src/lib/router.ts`)

- `Route` gains `ref: PaneRef | null`. `parseHash` (line 10) handles `parts[0] === "i"` first:
  `kind = parts[1]`, `id = decodeURIComponent(parts.slice(2).join("/"))`, and returns
  `{ screen: "today", task: null, params, ref }` (before the `t` lookup, since a doc path may contain a
  `t` segment).
- Add `"hidden"` to `Screen` and to the list at line 15.
- `full` is an ordinary param (`?full=1`), set with `setParam`.

### 6.3 Store slice and hook

In `web2/src/data/store.tsx`, copy the saved-views slice (lines 495-504) and its live hook-up
(`live.ts:163-165`, `store.tsx:281`):

- `refStates: RefRow[]` from `GET /api/refs`, fetched when live and on the `refs` event; cached in
  localStorage `mtd.refs` so the first paint is right.
- `isHiddenRef(ref: string, scope = "") => boolean`.
- `setHidden(ref: string, hidden: boolean, scope = "") => Promise<void>`: updates the slice at once,
  marks the entry dirty in `mtd.refs.dirty`, sends `PUT /api/refs/<ref>`; dirty entries are sent again
  when the connection comes back, before the refetch (last write wins).
- The `tasks` memo sets `hidden: true` on tasks whose `task:<id>` is hidden in the slice (the slice is
  the client's one source; the flag in `/api/tasks` rows is for other clients and the CLI).

`web2/src/lib/usePane.ts` (new): `usePane(ref: PaneRef | null)` returns
`{ hidden, hide, unhide, canHide, link, copyLink, popOut, canPop, full, toggleFull, canFull }`.

- `copyLink`: clipboard, then `notify({ tone: "info", title: "Link copied", detail: url })` (today's
  wording).
- `popOut`: `window.open("#" + refPath(ref), POP_PREFIX + fmtRef(ref), popFeatures(ref))`, no
  `noopener` (the name must stick). Null means the browser blocked it: `notify` "The browser blocked the
  window" with the link. On success the main window closes the item's detail.
- `toggleFull`: in a popped-out window it toggles the browser's Fullscreen API on
  `document.documentElement`; anywhere else it toggles `?full=1`.
- `canFull`: false when the thing already fills the window (an open item under 1200 px, a screen on
  the phone). `canPop`: `canPopOut(...)` and not an incognito chat. `canHide`: kind is hideable in this
  build (task, ticket, job) and not an incognito chat.

### 6.4 Solo layout (Full screen and Pop out)

`web2/src/ui-state.tsx`: `solo: null | "full" | "pop"` = `isPopWindow() ? "pop" : route.params.has("full") ? "full" : null`.

`web2/src/App.tsx`:

- First: `if (route.ref) return <RefRoute refv={route.ref} />`. `RefRoute` draws nothing and, in an
  effect, replaces the address with `homeOf(...)` (it has the store: `claude` is `!!task.chat ||
  task.assignee === "claude"`). An unknown or malformed ref goes to Today with a notice "That link
  doesn't point at anything here".
- Then: `if (ui.solo) return <Solo />` before the three layouts (line 283). `Solo` is one column,
  `h-dvh`, `data-testid="solo"` `data-solo="full|pop"`: the open item (the same switch `DetailPage`
  uses at 153-163: TaskPage / JobPane / TicketPane) or, with no item, `<ScreenView />`; plus
  `<Overlays />`. No sidebar, tabs or capture bar.
- `onClose` in solo: `pop` closes the window (`window.close()`); `full` drops `full` and keeps the item.

`web2/src/components/Frame.tsx` `DetailBar` (62-81): when `ui.solo === "full"` the Close button becomes
"Exit full screen" (Minimize2 icon, `data-testid="full-exit"`, title "Exit full screen (F or Esc)").
`web2/src/screens/ScreenHeader.tsx` draws the same button at its right end when solo is `full` and no
item is open. `DocSheet` (`MarkdownViewer.tsx:120-159`) takes the full width when solo.

Why the popped-out window stays live: it is the same bundle booted again, so `StoreProvider` opens its
own `EventSource` (`web2/src/data/live.ts:138`) and reads the shared localStorage snapshot for its first
paint. Nothing new is needed. (Since F8 the windows share one stream; `live.ts` leads one and relays.)

Inside a popped-out window, links to other items just navigate; `window.name` keeps the window solo.

### 6.5 The control: `web2/src/components/PaneMenu.tsx` (new)

- `PaneItems({ refv, onHidden? })`: four `MenuItem`s in this order, each drawn only when its `can...`
  is true: **Full screen** / **Exit full screen**, **Pop out**, **Copy link**, **Hide** / **Unhide**.
  Names and key hints come from `verbs.ts` (6.6).
- `PaneMenu({ refv })`: a "⋯" button (`MoreHorizontal`, `aria-label="More"`,
  `data-testid="pane-menu"`) holding only `PaneItems`, for bars that have no menu yet.
- Where it goes (no new always-visible control anywhere):

| Surface | Change |
|---|---|
| Task and chat page, `TaskPage.tsx` `TopBar` 222-236 | `<PaneItems>` replaces the "Copy link" row; after Hide, `ui.arm(id)` then close, like Archive |
| Ticket pane, `Pebble.tsx:402-403` | `menu` = the Chat button plus `<PaneMenu>` |
| Job pane, `Jobs.tsx:129` | `menu={<PaneMenu>}` |
| Doc sheet, `MarkdownViewer.tsx` `DocSheet` `actions` | `<PaneMenu>` (no Hide in the MVP) |
| Every list screen, `ScreenHeader.tsx` `HeaderMenu` 46-63 | `<PaneItems>` for the screen's `view:` / `screen:` ref above Refresh (no Hide in the MVP; Hide on a view since F6) |
| Rows | `H` on the cursor row; the long-press sheet and the palette list Hide from the verb table |

- A hidden item's page shows a banner under its header, like the archived one (`TaskPage.tsx:766-771`):
  "Hidden. It is out of your lists; nothing else about it changed." with an **Unhide** button
  (`data-testid="hidden-banner"`, `unhide-ref`).

### 6.6 Verbs and keys

Add to `VERBS` in `web2/src/verbs.ts` (surfaces must read the names from here;
`web2/tests/verbs.test.ts` enforces it, so `TaskPage.tsx:232` and `CommandPalette.tsx:263` stop
spelling "Copy link" themselves):

| id | name | kinds | keys | cli | inverse |
|---|---|---|---|---|---|
| `hide` | Hide | any item | `H` | `todo hide` | Unhide, `todo unhide` |
| `full` | Full screen | any item, any screen | `F` | (none) | Exit full screen, `F` / `Esc` |
| `popout` | Pop out | any item, any screen | `O` | (none) | (none) |
| `link` | Copy link | any item, any screen | `Y` | `todo link` | (none) |

`h`, `f`, `o`, `y` are free today (`keyboard.ts`; `g o` is a chord and unaffected). In
`web2/src/keyboard.ts`: the target is the open item, else the cursor row (Hide, Copy link), else the
screen (Full screen, Pop out, Copy link). `Escape` (line 163) leaves full screen first. Add the four to
`web2/src/keymap.ts` (Hide under "Act"; the other three under "Move around" beside `[` and `]`).

### 6.7 The Hidden screen

`#/hidden`, `web2/src/screens/Hidden.tsx` (new): `ScreenHeader` "Hidden", then the rows of
`GET /api/refs?hidden=1` grouped by kind (Tasks and chats, Tickets, Jobs), each: title, when it was
hidden, and an **Unhide** button; the title opens the item by its link. Empty: "Nothing is hidden."
Reached from the sidebar's More fold (`web2/src/components/Nav.tsx`; the entry is drawn only while
something is hidden, with the count) and from the palette ("Hidden").

## 7. Chat inside the task

### 7.1 Data model

Unchanged. A chat is a top-level task with `chat: {about: <task id>, ...}`, made by `POST /api/chats`,
continued by `POST /api/tasks/<id>/reply`. No migration, no new route. A task's chats are found on the
client: `tasks.filter(t => t.chat?.about === id)`.

### 7.2 What changes on screen

1. **A Chats part on every task's page.** `PARTS` in `Frame.tsx:26` gains `"chats"` after
   `"conversation"`. `web2/src/components/TaskChats.tsx` (new) draws it for a task that is not itself a
   chat, only when the task has a chat about it that is not archived, hidden or incognito:
   - a small heading "Chats" with the count, and a "New chat" ghost button (Plus);
   - the **active** chat (the newest by `chat.said`, else created) expanded in place: one line with its
     title, a running / unread dot and a `<PaneMenu refv={{kind: "task", id: chat.id}}>` (Full screen
     opens the chat as the item with `?full=1`; Pop out, Copy link and Hide as everywhere), then the
     same transcript the chat page draws;
   - older chats as one-line rows (title, when); a click makes that one active.
   The transcript is today's `ChatFrame` conversation (`TaskPage.tsx:690-692`) moved into an exported
   `ChatThread({ task })`, used by both. The part loads and watches the active chat (`loadDetail`,
   `watchActivity`) and marks it read while it is expanded, as `TaskPage` does for itself (744-746).
   `TaskPage` passes the part to `JobFrame` and `ChoreFrame` through the `Shell` props (`head`, `foot`
   already travel that way).
2. **The composer talks to the chat, in place.** `Composer` (`TaskPage.tsx:707-733`) gets a chat mode,
   state held by `TaskPage` (`chatMode`, `activeChat`):
   - **Chat button with text** (beside Send): continues the active chat (`reply(chat.id, text)`), or
     starts one (`startChat(text, { about })`) when the task has none. No navigation. Chat mode turns
     on, the Chats part scrolls into view.
   - **Chat button with nothing typed, the menu's "Chat with Claude", `Shift+C`:** chat mode turns on
     and the caret goes into the box. No navigation.
   - **In chat mode:** a chip above the box reads "Chat about this task" with a close "×"
     (`data-testid="chat-mode"`); the placeholder is "Ask Claude about this…" (no chat yet) or
     "Message…"; Send and Enter go to the chat; the Chat button is not drawn. "×" returns the composer
     to what it was (Reply, or "Say what Claude should do…").
   - **"New chat"** in the part's heading: chat mode with no active chat, so the next message starts a
     fresh one.
   - ~~Leaving the page ends chat mode. A page never opens in chat mode by itself.~~ Changed 2026-11-28
     (todo jxsx): that lost Alex's messages. He chatted about a running job, chat mode ended unseen, and
     his next two messages went to the job while the chat was still the last thing on screen. Now chat mode
     is kept per task for the app session (`storedChatMode`, sessionStorage) and a page opens in it when he
     spoke in its newest chat in the last 30 minutes, after his last reply to the job
     (`chatModeAtOpen`, `lib/composer.ts`). Outside chat mode, a page that shows a chat draws a chip
     "To the task's job, not the chat" with "Chat instead" (`data-testid="task-mode"`), so Enter never
     goes somewhere unseen.
3. **The way back is right.** `AboutLink` (`TaskPage.tsx:697-701`) links to `refPath({kind: "task",
   id})`, which resolves to the task's home with the chat inline.
4. **The chat is still its own item.** It stays on the Chats screen and opens as a page from there
   (`Chat.tsx:47`). That page is the full-screen form of the same thread, and has all four pane actions.

### 7.3 Plumbing

- `useChatAbout({ about })` in `ChatAbout.tsx` keeps its signature for tickets. For a task,
  `Composer` no longer calls it; it calls a new `useTaskChat(taskId)` in `TaskChats.tsx` that returns
  `{ chats, active, setActive, send(text, files?) }` and never navigates.
- `Shift+C` and the menu item: add `"chat"` to `EditField` in `ui-state.tsx:18`; they call
  `ui.requestEdit(id, "chat")` (opening the task first when only the cursor is on it); `TaskPage`
  reads `ui.editReq` and turns chat mode on.
- Continuing the active chat is also cheaper: a chat about a Claude task forks the task's session once,
  when it is made (`magictodo/chat.py:343`), and a continued chat reuses that.
- Kept as they are: the new-chat screen `#/chat` and `#/chat?about=<id>` (old links, a chat about a
  list, a quoted passage from `SelectionChat`), a ticket's Chat button (F10), incognito chats (made on
  the Chats screen; never inline).

## 8. Decisions

| Decision | Why |
|---|---|
| Hide is one concept, one verb, one table, for items and chrome alike. | "Collapse this pane" and "hide this item" are the same request: stop showing me this. Two words would need two places to undo them. |
| Hide never changes the thing. Snooze and Archive keep their meanings. | A hidden Claude task must keep running; `model.is_hidden` feeds dispatch, so Hide stays out of it. |
| The word is "Hide" / "Unhide", and the place is "Hidden". | Alex's word. 3.4 of the ground-up doc freed it when Snooze took over "hide until". |
| `is:hidden` covers Hide; no new filter word. | It already means "not in the normal lists". `is:snoozed` stays the precise one. |
| Hidden tasks are a flag joined on at read time, not a task column or event. | One table for every kind; no change to the event log or the export of tasks. Cost: no History entry yet (F5). F5 (2026-11-25): a task's hide / unhide on every device writes a `hide` / `unhide` event with no task changes (the flag stays in ref_state); History lists it and its revert flips the ref back in `actions.revert`, skipping it when flipped again since. Other kinds and scoped rows stay out of the log. |
| Hide state is synced (SQLite). Widths, folds and scroll stay on the device. | What you never want to see is a preference and should follow you; how wide a pane is depends on the screen in front of you. |
| `scope` column, by layout class, for chrome. | Hiding the desktop's sidebar must not touch the phone. |
| The momentary "tuck the detail away for this one item" (`]`) stays on the device for now. | It is a peek, not a preference; syncing it would collapse another desktop's pane live. F2 moves the sidebar. |
| Permalink is `#/i/<kind>/<id>`; no server path route. | The service worker serves the shell for every navigation and Android deep links carry the hash; a hash route works in all three with no server round trip. |
| A permalink resolves to the item's home address instead of a bare page. | The list beside it and a working Back are worth more than keeping the short address in the bar. |
| Refs reuse the `?pt=` and `?doc=` values as ids. | Nothing is converted or renamed; old addresses keep working. |
| Full screen fills the window (`?full=1`); the browser's Fullscreen API is used only in a popped-out window. | In a tab Alex keeps his other tabs; a pop-out already fills its window, so the only "more" there is the monitor. A URL param survives reload and Back leaves it. |
| Pop out is a named `window.open` of the same app, not an iframe or a second bundle. | Live updates, offline cache and login come for free; a second click focuses the same window. |
| No Pop out on the phone layout or in the Android app; no Full screen where the item already fills the window. | The WebView has multiple windows off; an action that changes nothing is clutter. |
| An incognito chat gets Full screen only. | Leaving its page erases it (`useChatLeave`), which popping out would trigger; a link to it would soon be dead. |
| The four actions live in the existing "⋯" menus; no new visible buttons. | Alex dislikes busy screens; declutter P3 caps a header at three controls. |
| Keys `H`, `F`, `O`, `Y`. | All free; Hide, Full, Open in a window, Yank a link. `[` and `]` keep their jobs. |
| Chats stay tasks with `chat.about`; the task's page lists and embeds them. | The awkwardness is navigation and a missing back-reference, not the data. No migration. |
| The Chat button continues the task's newest chat instead of starting another. | One side conversation per task is what he means nearly every time; "New chat" is one click when it is not. |
| Chat mode is explicit (a chip); it is the default only right after Alex chatted there (todo jxsx). | Enter must not change meaning unseen: both modes now show a chip when the page has a chat. |
| The new-chat screen and `#/chat?about=` stay. | Nothing is removed (project rule); old links and the list / quote flows still use it. |
| The doc keeps the suggested name `docs/design-panes.md`. | "Pane" is the shared idea: a thing on screen with the four actions. |

## 9. Build order: MVP (this session)

About 4.5 hours. Run `venv/bin/pytest` for the named tests after each step. If time runs short, cut
from step 7 in this order: doc sheet, job pane, screen headers. Steps 1 to 6, the task page in 7, and 8
are the core.

1. **Ref model in the store** (30 min). `magictodo/store.py`: migration 25, `ref_rows`, `refs_rev`,
   `render_refs`, `EXPORT_FILES`, the `export()` line. `magictodo/refs.py`: everything in 4.2. Move
   `APP_URL` (`dispatch.py:1944`, `review.py:35` import it).
   Tests, new `tests/test_refs.py`: parse / fmt round trip and bad refs; `from_word` (id, title words,
   explicit ref); hide then unhide leaves no row; two scopes are independent; `refs_rev` changes on
   each write; a task ref also changes `store.version()`; hiding an unknown task raises `NotFound`;
   `resolve` on an open, done and archived task and on an unknown ref (`exists` false); `url` ends
   `#/i/task/<id>`; `read` marks hidden tasks and `store.read()` does not; `data/refs.json` is written.
   In `tests/test_store.py`: a database at version 24 migrates to 25.
2. **Routes, live event, CLI, parity** (30 min). `magictodo/server.py` (three routes),
   `magictodo/runs_api.py` (`refs` event), `magictodo/cli_admin.py` + `magictodo/cli.py:513` (`hide`,
   `unhide`, `hidden`, `link`), `tests/test_parity.py` (three `CLI` rows).
   Tests: `tests/test_server.py` (GET list, GET one, PUT hide and unhide, 400 on `nokind:x`, 404 on an
   unknown task); `tests/test_cli_admin.py` (`todo hide <id>`, `todo hidden`, `todo unhide <id>`,
   `todo link <id>` prints the URL, `--json`); `tests/test_parity.py` passes.
3. **Hidden tasks leave the server's lists** (30 min). `magictodo/model.py` (`out_of_sight`),
   `magictodo/query.py`, `magictodo/views.py`, and the `refs.read` call sites in 4.5.
   Tests: new cases in `tests/cases/query.json` (a hidden task does not match `""`, a text word or
   `is:running`; matches `is:hidden`; its subtask follows it); `tests/test_views.py` (`select` drops a
   hidden task and its subtree, keeps them with `all=True`, `list_rows` rows carry `hidden`);
   `tests/test_dispatch.py` or `tests/test_core.py`: a hidden Claude task is still runnable.
4. **Frontend lib and router** (20 min). `web2/src/lib/pane.ts` (6.1), `web2/src/lib/router.ts` (6.2).
   Tests: new `web2/tests/pane.test.ts` (parse / fmt, `refPath` encoding of a doc path, `homeOf` for
   each kind, `canPopOut`); `web2/tests/route.test.ts` (`#/i/task/ab12`, `#/i/doc/mtd:docs/t/x.md`,
   `#/hidden`).
5. **Store slice and client engine** (30 min). `web2/src/data/store.tsx`, `web2/src/data/live.ts`
   (`refs` listener, `onRefs`), `web2/src/data/types.ts`, `web2/src/data/map.ts` (`hidden`),
   `web2/src/lib/query.ts`, `web2/src/data/selectors.ts`, `web2/src/components/FilterBar.tsx:335`,
   `web2/src/lib/usePane.ts`.
   Tests: `web2/tests/query.test.ts` runs the new shared cases; `web2/tests/live.test.ts` (the `refs`
   event calls its handler); a selectors case in `web2/tests/today.test.ts` (a hidden task is not in
   `todayGroups`).
6. **The shared control and the solo layout** (45 min). `web2/src/components/PaneMenu.tsx`,
   `web2/src/verbs.ts`, `web2/src/keymap.ts`, `web2/src/keyboard.ts`, `web2/src/ui-state.tsx` (`solo`),
   `web2/src/App.tsx` (`RefRoute`, `Solo`), `web2/src/components/Frame.tsx` (`DetailBar` exit button),
   `web2/src/screens/ScreenHeader.tsx`.
   Tests: `web2/tests/verbs.test.ts` and `tests/test_verbs.py` pass with the four verbs.
7. **Apply it** (45 min). `web2/src/screens/TaskPage.tsx` (menu, hidden banner), `web2/src/components/Pebble.tsx`
   (ticket pane menu; hidden tickets leave `ProjectsSection`, `AskGroups`), `web2/src/components/Jobs.tsx`
   (job pane menu; hidden jobs leave `JobsSection`, `JobsStrip`), `web2/src/components/MarkdownViewer.tsx`
   (`DocSheet`), `web2/src/screens/ScreenHeader.tsx` (`HeaderMenu`), `web2/src/components/CommandPalette.tsx`
   (Copy link from the verb; "Hidden"), `web2/src/screens/Hidden.tsx`, `web2/src/components/Nav.tsx`,
   `ScreenView` in `App.tsx:54-70`.
   Tests in `tests/test_web.py`:
   - `test_pane_link_full_and_pop_out` (desktop): the task menu lists Full screen, Pop out, Copy link,
     Hide; Copy link's notice shows `#/i/task/<id>`; loading that address lands on the task's page;
     `F` shows `[data-solo=full]` with no sidebar and `Esc` restores it; Pop out opens a popup
     (`page.expect_popup()`) that shows the task and no navigation, and a title edit made in the main
     window appears in it; a ticket and a job pane have the same menu.
   - `test_hide_and_unhide` (phone and desktop): `H` on a row removes it from Today and Tasks; its
     subtask goes with it; `#/hidden` lists it; Unhide brings it back; `GET /api/refs?hidden=1` agrees
     at each point; the hidden task's own page shows the banner.
8. **Chat inside the task** (45 min). `web2/src/components/TaskChats.tsx` (`TaskChats`, `useTaskChat`),
   `web2/src/components/Frame.tsx` (`PARTS`), `web2/src/screens/TaskPage.tsx` (`ChatThread` extracted,
   `Composer` chat mode, the menu item, `AboutLink`, the `Shell` prop), `web2/src/ui-state.tsx`
   (`EditField` `"chat"`), `web2/src/keyboard.ts` (`Shift+C`).
   Tests: `web2/tests/composer.test.ts` if any wording moves into `lib/composer.ts`;
   `tests/test_web.py` `test_chat_inside_a_task`: on a task's page, type and press Chat: the address
   still ends `/t/<task id>`, the Chats part shows the message, the chip is shown; a second message
   sent with Enter lands in the same chat (the server has exactly one chat about the task); "×" brings
   the old placeholder back; "New chat" then a message makes a second chat and the first becomes a
   row; from the Chats screen the chat's "About" link opens the task with the chat inline; with nothing
   typed, the Chat button and `Shift+C` do not change the address.
9. **Finish** (20 min). `web2/run build` and include `web2/dist/`; the whole suite
   (`venv/bin/pytest`). Docs: `README.md` (API and CLI lists), `docs/cli-parity.md`, `docs/chat.md`
   ("From a reply box": the chat opens in the task), `docs/design-ground-up-ui.md` 3.4 (a row for
   Hide: not Snooze, not Archive). File the follow-ups below with `pb` (prefix `MTD-`).

## 10. Follow-ups (file as Pebble tickets)

- **F1. Hide for sections and for parts of the detail.** Give `SectionHeader`
  (`web2/src/components/Row.tsx:321`) a hover "⋯" (long-press on touch) with Hide and Copy link, skip
  hidden `section:<view>/<slug>` refs in `web2/src/screens/ViewScreen.tsx:247,293`, and draw a quiet
  "2 hidden" line at the foot of the screen that opens Hidden. Same for `part:<frame>/<part>` in
  `Frame.tsx` `Frame`. The Hidden screen gains Sections and Parts groups. Server: nothing new.
  *Built 2026-11-25 (MTD-jt17vs, todo c428).* As built:
  - `SectionHeader` takes `refv`; the "⋯" (`InsideMenu` in `PaneMenu.tsx`, `data-testid="inside-menu"`) shows on
    hover with a mouse and opens on a long-press on touch (the trigger stays laid out but untappable, as the
    menu's anchor). It holds `PaneItems`, which offer only Copy link and Hide for a section (`inside()` and
    `linkable()` in `lib/pane.ts`: a section or part never pops out or goes full screen; a part has no link).
  - Only the engine's sections get it. The Claude screen's Questions and Tickets blocks and Today's empty "Due
    today" box do not (a question waiting on Alex is never hidden, as in the MVP).
  - The view part of a section ref is the screen's view ref id (`screenRefOf`): a built-in view's slug, a saved
    view's name (so `section:This week/home`; `splitInner` splits at the last `/`, since a section slug has none).
  - A hidden section is drawn when its own link focuses it (`?section=`), so Copy link still lands somewhere.
    It also leaves the keyboard's row list and the detail's position ("3 of 7").
  - The foot line (`HiddenHere`) names what is hidden ("1 hidden: Due today"), counting only sections that hold
    rows now; it links to `#/hidden`.
  - Frames: `task` (ChoreFrame), `claude` (JobFrame, Claude's task), `chat`, `ticket` (Pebble), `job` (a
    registered job's pane). `claude` rather than `job` for Claude's task, so `part:job/...` matches the `job:`
    ref kind. Every part but `header` can be hidden. Its "⋯" sits in the gutter left of the part, so it covers
    none of the part's own buttons; a part whose pieces render nothing still takes no room
    (`:has(>[data-part-body]:empty)`). The foot line is `data-testid="hidden-parts"`.
  - Hidden screen: groups "Sections" and "Parts of the detail", titled by `insideLabel` ("Due today, on
    Today", "Notes, in tasks"); a part's row has no Open (no address).
  - Tests: `web2/tests/pane.test.ts` (refs, homes, labels), `tests/test_web.py::test_hide_sections_and_parts`
    (desktop hover and phone long-press for a section; a part on desktop).
- **F2. Sidebar and detail pane hide move into `ref_state`.** `useSidebarFolded`
  (`web2/src/lib/prefs.ts:61`) reads `pane:sidebar` with scope = layout class; carry an existing
  `mtd.pref.side.folded` over once, then drop the key; `[` in `keyboard.ts:153` calls `setHidden`.
  Decide there whether `]` (`detail.hidden`, per open item) follows or stays a device-side peek. Update
  the `[` tests in `tests/test_web.py`.
  *Built 2026-11-25 (MTD-s14ufr, todo s29w).* As built:
  - `useSidebarFolded`, `sidebarFolded` and `setSidebarFolded` moved to `web2/src/lib/usePane.ts`: the fold is
    `pane:sidebar` hidden with scope = `ui.layout` (`desktop` for the sidebar, `tablet` for the rail; the phone has
    no sidebar and never reads or writes it). Folding on the desktop folds every desktop-sized window, live (the
    `refs` event), and leaves the tablet and the phone alone. The first paint is right from the cached `mtd.refs`.
  - Carry-over: once per page load, on the first tablet or desktop layout, an old `mtd.pref.side.folded = "1"` is
    written as a fold for that layout class (unless it is folded already) and the key is removed either way.
  - `[` calls `setSidebarFolded(store, ui.layout, !folded)`; `toggleFlag` in `prefs.ts` is gone.
  - The Hidden screen and the sidebar's Hidden count still show only scope `''` rows: a folded sidebar is
    visible as its rail or strip, whose button is the way back. `todo hidden` lists it with `[desktop]`;
    `todo unhide pane:sidebar --scope desktop` unfolds it from the CLI.
  - **Decision: `]` stays a device-side peek** (`mtd.pref.detail.hidden`, per open item, as the decision table in
    section 8 says). It is a momentary "let me see the list wider for this item", not a preference; synced, it
    would collapse the pane under Alex on another desktop showing the same item, and opening another item
    already undoes it. If he wants "never show the detail pane" that is a separate `pane:detail` preference,
    not this peek.
  - Tests: `tests/test_web.py::test_sidebar_fold_is_synced_per_layout` (desktop `[` reaches the server and a second
    desktop window, the tablet untouched, live unfold, carry-over of the old key) and the tablet rail checks in
    `test_browse_mirrors_the_sidebar_and_the_tablet_rail_hides` now read `GET /api/refs`.
- **F3. Pebble project `hidden` becomes `project:<key>` in `ref_state`.** Migrate the list in the
  pebble settings (`magictodo/pebble.py:437-472`) with a migration function, make `pebble.view()` read
  `refs.hidden_ids(store, "project")`, keep the settings route answering for old clients. Also make
  `todo ticket` and `todo job` listings drop hidden tickets and jobs (the MVP hides those in the app
  only).
  - Done 2026-11-25 (MTD-l459m3, todo svcs). `pebble.py`: pebble.json keeps only `extra`; `Pebble.paths()`
    and `view()` read `refs.hidden_ids(store, "project")` (the server passes its store; elsewhere `Store()`).
    `migrate_hidden()` runs on every read and, while an old `hidden` folder list is in the file, hides
    each folder's `project:<key>` (keys over the found + added + listed folders, as the view gives them)
    and drops the key; the live file had none on the day, so it was a no-op there. `settings()` still
    answers `{"extra", "hidden": [folders]}` and `PUT /api/pebble/settings` takes the whole `hidden`
    list (shown projects left out are unhidden), so the app's Projects setting works unchanged.
    `kick()` reads a shown project that was never read at once (one just unhidden from the CLI), without
    waiting out `CHECK_S`.
  - Decisions: a project's hide follows its key, so if a second folder with the same name appears later
    the key turns into `parent-name` and the project shows again (re-hide it); accepted, it is the same
    key every other ref uses. `todo ticket list` and `todo job list` leave hidden items out with a
    count at the foot (`left_out` in `--json`) and `--hidden` lists them marked; a hidden job's
    problems still print (a broken job needs looking at). Not changed: the app reads hidden projects
    on its 60 s Pebble poll, not on the `refs` event, so a CLI hide shows within a minute.
  - Tests: `tests/test_pebble.py::test_hidden_projects_live_in_ref_state`, `::test_old_hidden_list_is_migrated`,
    `tests/test_cli_ticket.py::test_hidden_tickets_and_projects_left_out`,
    `tests/test_cli_admin.py::test_job_list_leaves_out_hidden_jobs`.
- **F4. A hidden item that needs Alex shows anyway.** Today Hide is strict, so a hidden Claude task
  that asks a question stays out of Needs you. Rule to build: while a hidden task's run is `waiting` or
  `failed`, it is drawn (with a "Hidden" pill) in the Claude tab and counts in the badge;
  `magictodo/query.py` and `web2/src/lib/query.ts` (`out_of_sight` gets the run state), plus a count
  on the sidebar's Hidden entry.
- **F5. Hide in History, with Undo.** Hide and Unhide of a task write an event so
  `web2/src/screens/History.tsx` lists them and `U` takes the last one back; `magictodo/refs.py`
  `set_state` and the event log in `magictodo/store.py`.
- **F6. A slug for every saved view; hide a view.** A migration gives each view with no slug one made
  from its name; `magictodo/savedviews.py` `save` assigns one on create and keeps it. Then `view:<slug>`
  links survive anything, and a hidden view leaves `web2/src/components/Nav.tsx` and
  `web2/src/components/Browse.tsx`.
  *Built 2026-11-26 (MTD-o4x5pi, todo 6qdg).* As built:
  - Server: `savedviews.slugify` / `unique_slug` (lowercase letters, digits and dashes, at most 30; `-2`, `-3` when
    taken; `view` when the name has no letters or digits). `save` gives a new view one when none is given and keeps
    it after; an empty `slug` on an update now means "not given" (a slug can be changed, not cleared). Slugs the app
    uses as addresses (`all settings search projects chat cal hidden i t new`, `RESERVED_SLUGS`) are refused, so
    `view:<slug>` never reads as a screen. `find` tries every slug before any name, so a view called "Car-stuff" no
    longer finds another view whose slug is `car-stuff`; `save` returns its own row by name.
  - Migration 27 (`store._view_slugs_27`): every view with no slug gets one, in view order (the seeded This week is
    `this-week`), and a hide made before it (`view:This week`, `section:This week/home`) moves to the slug.
  - App: `screenRefOf(route, allViews)` gives a saved view's slug (`findView`, `viewRefId` in `data/views.ts`). The
    address keeps `?view=<name>` (the header and "Update view" show it) and everything that reads `?view=` takes a
    slug too, so a `#/i/view/<slug>` link that opens before the views arrive still lands on the right view; the
    permalink also waits for the first views fetch when it does not know the view yet (`viewsFresh`), so it opens with
    the view's filter. It now finds unpinned views too (it looked only at pins).
  - Hide: `view` joined `HIDEABLE_KINDS`, so the screen's "⋯" has Hide on any view, a built-in included, except Today (the home every fallback opens) (Unhide is on
    the Hidden screen, group "Views", which names the view). A hidden view leaves the store's `pins` (the bar, the
    rail, the sidebar, Browse's pins, the `g` chords), Browse's unpinned list and the phone's chip row. Decisions: it
    stays findable in Ctrl-K and the filter bar's go-to list (the way back besides Hidden), and a screen open when it
    is hidden stays drawn, as a hidden task's open page does. Hidden sections of a saved view are named by the view's
    name on the Hidden screen ("Soon, on Car stuff").
  - Tests: `tests/test_savedviews.py::test_every_view_has_a_slug`, `::test_old_views_get_slugs_and_their_hides_follow`,
    `tests/test_web.py::test_hide_a_saved_view`.
- **F7. Android: full screen, pin to home screen, share a link.** In
  `android/mobile/src/main/kotlin/com/magictodo/MainActivity.kt`: immersive mode for `?full=1`
  (hide the system bars), a "Pin to home screen" action in place of Pop out
  (`ShortcutManagerCompat.requestPinShortcut` with `magictodo://open#/i/...`), and Copy link through
  the share sheet. Check `Routes.hash` in `android/core/.../Server.kt` against `#/i/` addresses with a
  test.
  **Done 2026-11-25 (MTD-09yk2b):** a JS bridge (`MainActivity.Bridge`, `web2/src/lib/android.ts`), verb `pin`;
  README "Panes in the app". Decisions: the shortcut opens the plain permalink (not `?full=1`); Copy link copies
  and opens the share sheet; Full screen is offered on the phone layout in the app (it hides the bars there);
  `encodeId` now encodes `!'()*` like the server's `quote`.
- **F8. One live stream for all windows.** Each popped-out window opens its own `EventSource`
  (`web2/src/data/live.ts:138`); the browser allows about six connections per host over HTTP/1.1. Share
  one stream between windows with a `BroadcastChannel` (one window leads, the rest listen).
  **Done 2026-11-25 (MTD-ci604l, todo xpm8).** As built, in `web2/src/data/live.ts` (comment at the top):
  - Leader election is a Web Lock (`navigator.locks`, name `mt2.live-leader`): every visible window queues on
    it; the holder opens the one `EventSource` and copies each event (kind, data, id) onto the
    `BroadcastChannel` `mt2.live`, plus its state (`up`, `fresh`, cursor). A lock instead of a hand-rolled
    heartbeat because the browser frees it by itself when a window crashes or closes.
  - Followers handle the copied events with the same code as their own stream and keep the cursor, so the next
    leader opens `/api/events?since=<cursor>` and nothing is missed. A window that joins asks (`ask`) and the
    leader answers with its state; its first `up` is fresh (the store loads runs), later ones are not.
  - A hidden leader steps down (closes the stream, says `up: false`, lets go) so a visible window takes over;
    with every window hidden there is no stream, as before. `pagehide` steps down too.
  - Each window still fetches `GET /api/tasks` itself on a `tasks` event (a 304 when nothing changed): the
    list was not the connection problem.
  - Without `navigator.locks` or `BroadcastChannel` (an `http://` LAN page: locks need a secure context) each
    window keeps its own stream, the old behaviour. The tailnet address is HTTPS and was already HTTP/2
    (`curl --http2` on :8445 says `HTTP/2 200`), so the six-connection cap never bit there; the win is one
    server-side SSE connection per device instead of one per window. `:8377` speaks HTTP/1.1.
  - Tests: `web2/tests/liveshare.test.ts` (one stream for two windows, events reach the follower, hand-off
    resumes with `?since=`, a late joiner learns `up`, the no-locks fallback). Checked in real Chromium with
    two tabs on a temp server: A opened 1 stream, B 0 and showed a new task in 0.1 s; after A closed, B opened
    `?since=0-1` and kept updating.
- **F9. Permalinks everywhere on the server side.** Notifications (`magictodo/dispatch.py:1951,2032`,
  `magictodo/quota.py:261`, `magictodo/review.py:342`) use `refs.url`; `todo show` and `todo add` print
  the link; ids that `web2/src/lib/refs.ts` turns into links point at `#/i/` addresses; Claude's
  prompts (`magictodo/chat.py`) tell it to cite items by `todo link`.
  Done 2026-11-25 (MTD-r3gfy1, todo ndz8). Decisions: the quota pause links `view:claude` (what Copy link
  gives on that screen); the weekly review keeps its search URL (`#/all?q=list:review`), a query has no ref;
  `todo add`/`show` put `  link: <url>` on a second line so the first stays `added <id> ...`; an id link's
  href is the permalink while a plain click still opens it beside the current screen; a permalink in
  Markdown (bare `#/i/...`, or a full URL on this origin or port 8445) navigates in the app instead of
  being read as a heading anchor or opening a new tab, so links Claude cites from `todo link` work.
- **F10. Inline chat for tickets, and quotes.** The ticket pane (`web2/src/components/Pebble.tsx:372-444`)
  gets the same Chats part and composer chat mode for chats with `chat.ticket`; a selected passage
  (`web2/src/components/SelectionChat.tsx`) goes into the inline chat as a quote instead of opening
  the new-chat screen (needs `quote` on `POST /api/tasks/<id>/reply`, with a `todo reply --quote`).
  Done 2026-11-25 (MTD-dcvj0d, todo eegj). How: `useItemChat` (`TaskChats.tsx`) serves a task and a ticket
  (`chatsAboutTicket` matches `chat.ticket` folder + id); items on screen register with `useChatInPlace`
  and every "Chat about this" goes through `chatHere` (`ChatAbout.tsx`), which falls back to the new-chat
  screen when nothing takes it. The quote is kept on the reply and its `message` step; `runner.reply_text`
  puts it above Alex's words in both dispatchers' reply prompts. Decisions: the quote waits as a chip
  above the box (with its own "x") and goes with the next message only, rather than being pasted into the
  box as text; on a chat's own page a selection quotes into that chat's reply; "Chat about this part" on a
  result goes inline too (same flow as a selection); an Ask Alex ticket's answer box gives way to chat
  mode while it is on (its Chat button with words starts or continues the chat in place, no navigation);
  the ticket's chat box takes no files (a plain `ReplyBox`; the chat's own page does); `todo reply --quote`
  on a task with no session puts the quote into the answer note; the client now maps `chat.ticket` and
  `chat.quote` (`data/map.ts` dropped them), and a chat's own `quote` shows above its first message.
- **F11. Remembered layout per ref.** Use `ref_state.state`: "always open this full screen" (a toggle
  in the menu while full), and a popped-out window's size and position (saved on `beforeunload`, read
  by `popFeatures` in `web2/src/lib/pane.ts`), scope = layout class.
  Done 2026-11-25 (todo ntf4, MTD-xxkk5t). `state.full` and `state.pop` on a row scoped to the layout class
  (`web2/src/data/refstate.ts`: `withFull`, `withPop`, `rememberedPop`; `useRememberedLayout` in
  `web2/src/lib/usePane.ts`, called by `App`). Decisions: the menu item is **Always open full screen** /
  **Stop opening full screen** (verb `fullalways`, no key), shown only in the `?full=1` layout on what fills
  it, not in a pop-out (the browser's Fullscreen API needs a click, so it cannot be applied by itself);
  "always" applies once per opening (the item or screen changing, or the layout class), with `replace` so
  Back is where it was opened from, and Exit full screen sticks until something else is opened. A pop-out
  saves its inner size (what `window.open` takes) and `screenX` / `screenY` on `beforeunload` or `pagehide`
  (once), sent with `keepalive`, only when it changed. Its scope is the opener's layout class, carried in
  the window name `mtd-pop:<layout>|<ref>` (the narrow pop-out's own layout is usually the phone's); the
  geometry is saved under the ref it was popped out for, even after it navigated. A ref never popped out
  borrows the newest window of its shape (item vs doc / view / screen) in that layout class, so a size set
  once carries over. A scoped row no longer moves `/api/tasks`' ETag (`refs.set_state`). No CLI flag: these
  are app layout, set and read only by the app (`PUT /api/refs` takes `state` for anything else).
- **F12. Runs, docs and State docs, deeper.** Done 2026-11-25 (MTD-ezf6p5, todo f1sk):
  - `#/i/run/<key>` opens the run's task with `?run=<key>`. The transcript (`web2/src/components/Thread.tsx`)
    puts a hidden `data-run-start` mark before the first item of each run (`transcript.ts` `runStarts`; every
    step-made item carries its `run`) and scrolls that run to the top once it is drawn. An earlier cycle of a
    repeating task shows every cycle's steps, and a finished task's Details fold opens. A job's run
    (`job:<name>@<time>`) opens the job pane with that run's row open and scrolled to (`Jobs.tsx`).
    The real run keys are `<task>@<completed|new>` and `job:<name>@<time>[#n]`, not the `<task>-<n>` this
    design first assumed. `refs.run_owner` (server) and `runOwner` (`pane.ts`) read both, and
    `GET /api/refs/run:<key>` gives `task` or `job`.
  - Hide on a doc: `doc` is hideable in the app (`HIDEABLE_KINDS`). Hide in the doc sheet's pane menu closes
    the sheet. `DocList` (`MarkdownViewer.tsx`) leaves hidden docs out and ends with a quiet "N hidden" line
    that opens Hidden, which has a Docs group.
  - The State doc (`ProjectFront.tsx` `StateDoc`) has a pane menu beside Rewrite, for `state:<project>`:
    Full screen, Pop out, Copy link. It has no Hide because hiding a State has no effect yet (3.2).
- **F13. Show that hidden things exist where he looks.** A "Hidden" pill on a hidden task's row when a
  filter shows it (`web2/src/components/Row.tsx`), and "3 hidden match" under a find that would have
  found them (`web2/src/components/FindLine.tsx`), opening the same find with `is:hidden`. *Built 2026-11-26 (MTD-qslk0a,
  todo em9g): the pill ("Hidden", eye-off) is the first meta slot of `Row`, for a task hidden itself or under a hidden
  parent (`selectors.hiddenIn`), so it also marks a hidden task drawn because its run waits on Alex (F4). The
  "N hidden match" line sits in `FilterBar` beside "Everywhere: N more" (where the line's other under-rows live, not in
  `FindLine`, which other screens reuse). `ViewScreen` finds the ids: the same view, section and typed terms plus
  `is:hidden`, less what is already drawn and less snoozed ones, so the count is what the click adds, scoped to the
  screen. Those ids are not counted again as "other open" in the Everywhere line. Not on the Calendar or Chats
  (Chats leave hidden chats out on their own).*
- **F14. `todo show` lists a task's chats.** `views.task_detail` (`magictodo/views.py:220`) adds
  `chats: [{id, title, said}]` for tasks with chats about them, and `todo show` prints them, so the CLI
  sees what the task's page now shows. *Built 2026-11-25 (MTD-ov3rtp, todo 22p7): `views.chats_about`, the same filter and
  order as the app's `chatsAbout` (not archived, hidden or incognito; newest `said` first).*
- **F15. Hide the list beside the open item** (todo hjw1, 2026-11-27: "all panes should be collapsable, i
  don't see a way to collapse the task pane to see just the chat"). Desktop had the sidebar fold (`[`) and the
  detail hide (`]`) but no way to put the list away. Now a second round button on the list/detail edge
  (under the detail's hide, `data-testid="list-hide"`) or `\` hides the list; the open item (a chat on the
  Claude screen, a task with its chat inline) takes the whole width, still capped by `--page-max`, and a
  strip on the left (`list-show`) or `\` again brings the list back. Decisions: it is a device pref
  (`mtd.pref.list.hidden`), not per item, so it holds while stepping through chats with Previous / Next or
  opening another; it only applies while something is open (with nothing open the list shows); the list
  is `display:none`, not unmounted, so its scroll, cursor and position survive. Phone and tablet already show
  an open item as a full page, so nothing changed there.
