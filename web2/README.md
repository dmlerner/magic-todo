# web2: the v2 front end

React 19 + TypeScript + Vite + Tailwind 4 + shadcn-style components on Radix, lucide icons, cmdk
for the command palette, react-markdown + remark-gfm for notes and Claude results, remark-math + rehype-katex for maths (lazy chunk). Design and
the reasons behind it: `docs/design-v2/README.md` (screenshots of every screen are next to it).

It runs on the server's API (README.md "Server", "Capture"); the server serves the built app from
`web2/dist/` at `/`. The fixture data the mockups were made with is in `_archive/web2-fixtures-2026-11-09/`.

## Building: node_modules lives outside Google Drive

This folder is inside the Insync-synced Drive folder, and a `node_modules/` (8,000+ files) here
would choke the sync client. So nothing is ever installed here. `web2/run` mirrors this folder
(rsync, sources only) into a build directory outside Drive and runs every tool there:

```
~/.local/share/magic-todo/web2-build/      # MTD_WEB2_BUILD overrides
  node_modules/                            # npm ci, only when package-lock.json changes
  .installed-lock                          # copy of the lock it was installed from
  src/ index.html package.json ...         # rsync copy of web2/ (overwritten every run)
```

Node is `~/.nvm/versions/node/v22.17.0/bin` (the script puts it on PATH).

| Command | What it does |
|---|---|
| `web2/run build` | type-check (`tsc -b`) + production build into **`web2/dist/`** (committed: see below) |
| `web2/run typecheck` | `tsc` only |
| `web2/run dev` | Vite dev server on `:5173`, all interfaces, `/api` proxied to the live server on `:8377`; re-syncs sources every second, so edits here hot-reload |
| `web2/run preview` | build, then serve `web2/dist` on `:4173` |
| `web2/run shots [name ...] [--size phone]` | build, seed a temp data dir with a realistic list (through `bin/todo`), run `bin/todo-server` on it, and screenshot every screen at 412x915, 800x1280 and 1440x900 into `docs/design-v2/` (Playwright from the repo `venv/`). `--url URL --out DIR` shoots another server instead |
| `web2/run npm install foo` | run npm in the build dir, then copy `package.json` + `package-lock.json` back here |

Edit sources here, never in the build dir (it is overwritten).

**`dist/` is committed** (decided in MTD-bppl7x). It is small (~1 MB: `assets/app.js`, `assets/app.css`,
fonts, icons, `sw.js`, `build.json`) and the file names are stable, so a rebuild changes files rather
than piling up new hashed ones. Committing it means the server never needs node, a fresh checkout
or a reboot serves the app with no build step, and nothing depends on the build dir outside Drive.
The rule: **run `web2/run build` and commit `web2/dist/` with every source change**. Jobs in parallel shares
need not merge `dist/` by hand: landing rebuilds it on the merged sources when both sides changed `web2/`
(MTD-0ftmgt, docs/parallel-jobs.md "Landing").
`dist/build.json` has a SHA-256 of the sources (`SOURCE_ROOTS` in `vite.config.ts`), and
`tests/test_web.py::test_dist_is_built_from_sources` fails if dist doesn't match them.

The build uses `base: "/"`: the app always lives at `/` (the PWA's id, start_url and scope).
`sw.template.js` becomes `dist/sw.js` with the build's file list and hash (see `docs/install.md`).

## Layout of the code

```
src/
  index.css            design tokens (@theme), keyframes, Markdown styles
  main.tsx, App.tsx    providers; the three layouts (phone / tablet / desktop). Desktop: sidebar | list |
                       detail, both edges draggable (components/Resizer.tsx); the detail pane only while
                       a task or ticket is open, so the list widens (todo q462: show less by default).
                       Under 1200 px the open item is a full-screen page (DetailPage), never a dialog.
                       Advance (lib/advance.ts): after Done, Archive, a reply or an answer the next item
                       of its section opens (Settings, This device, can turn it off)
  ui-state.tsx         layout, route, keyboard cursor, multi-select, palette, help, the Snooze and
                       Move pickers' targets, the Search screen's text, editor requests (keys -> task page)
  verbs.ts             the verb table (name, kinds, value, key, CLI word, inverse); keymap, palette and long-press sheet read their words from it (tests/verbs.test.ts)
  keymap.ts            the keyboard map (one list: the ? sheet, Settings and, with Keyboard hints on, the empty detail pane)
  keyboard.ts          the keys themselves (docs/design-v2.md has the table)
  lib/                 dates (due/lateness/repeat maths and labels), hash router (setParam; old ?list=/?tag= links are rewritten to ?q=),
                       engine.ts (the list engine: a view record in, sections of rows out; docs/design-ground-up-ui.md 4.1),
                       query.ts (the filter language) + filter.ts (what the filter bar does with it: toggle terms, completion, When dates), media, cn(),
                       fuzzy.ts + frecency.ts (every search box's matching and recent-first order),
                       prefs.ts (per-device: Keyboard hints, off by default; the desktop's column widths; Width and Padding),
                       spacing.ts (Settings > This device > Width / Padding as the CSS variables --content-max, --content-solo,
                       --page-max, --wide-max, --pad-x that every screen's container uses instead of fixed caps; todo 696d),
                       tabtitle.ts + use-tab-title.ts (the browser tab's title, "<what's open> – Magic to-do": an open task,
                       chat, ticket, job or doc beats the screen's header, which beats the route's name; todo pfhq)
  screens/Calendar.tsx the `cal` screen (#/cal?v=week&d=&q=): the phone week agenda (data/agenda.ts is its day rule, same cases as magictodo/agenda.py); the week and, for `v=month`, MonthScreen (CalendarMonth.tsx: the phone grid over the picked day's list, and the wide month; both draw projected repeats hollow with a `~`)
  data/                api.ts (fetch, 401/offline detection), live.ts (keeps it current: the
                       /api/events stream, one per device shared by its windows over a BroadcastChannel
                       with a Web Lock picking the window that holds it, polling as the fallback, plus
                       the offline copy), outbox.ts
                       (task writes stored on the device and sent in order, once each: README Offline), map.ts
                       (server JSON -> types, timestamps to local time), store.tsx (the data and every
                       action, optimistic, Undo through the server; run records and the activity of
                       jobs on screen, replies), selectors.ts (Today groups, Claude jobs from tasks +
                       runs, visibility, sibling order), order.ts (hand order: where a task can go,
                       the move API body, the same placement the server makes, for the optimistic list),
                       pebble.tsx (the Pebble view: /api/pebble, Ask Alex answers and Take back),
                       builtins.ts (the built-in view records as shipped, until /api/views answers),
                       lists.ts, types.ts
  sw-register.ts       registers the service worker; reloads into a new build
  components/ui/       primitives: button, kbd, sheet/dialog, menu/popover, switch, tooltip
  components/          FilterBar (useFilter(): q in the address, terms, Ctx; the box + chips + phone sheet every list screen shares), TaskRow (+ CheckCircle, RowGroup, SectionHeader), badges, CaptureBar
                       (+ TidiedLine), Checklist, Activity (feed, files), ReplyBox, Frame (the detail frame's parts,
                       DetailBar with position / previous / next, openItem, afterPaint), Thread (the transcript),
                       Markdown (sanitised), Toast, Snooze
                       picker, RowSheet (long-press actions on touch), touch.tsx (long-press hook, Select tick circle,
                       reorder handle), CommandPalette (the line's Do and Pick: a verb chip, then the value),
                       LinePicks (the pick bodies: due, list, tags, priority, move, blocked by, folder,
                       save view), HelpSheet (?), DragLayer (mouse drag and drop),
                       Nav (bottom tabs, rail, sidebar), Editors (the task page's repeat / model / title /
                       notes editors), Pebble (Ask Alex
                       groups, Projects, TicketPane: a ticket or question in the detail frame)
  screens/             ViewScreen (draws any view record: Tasks, Ready, Blocked, Recently added), Today, Claude, Search (data/search.ts does the matching), TaskPage
                       (+ EmptyDetail), Settings, History (undo any change), ScreenHeader
scripts/shots.py       the screenshot run (seeds tasks through bin/todo and Claude runs + steps into the
                       database; ?freeze stops the clock and keeps notes up)
sw.template.js         the service worker source
```

Routes are hash URLs: `#/today`, `#/all?q=list%3Ahouse` (any screen with a FilterBar keeps its filter in `q`, e.g. `q=%23car` or `q=list%3Ahouse+due%3A%3C2w`; the old `?list=` and `?tag=` are rewritten to it), `#/claude`, `#/history`, `#/settings`, `#/ready`, `#/blocked`, `#/recent` (`?section=<slug>` shows one section of a view, uncapped; the old `#/all?recent=1` is rewritten to `#/recent`),
and `/t/<id>` on any of them for a task (`#/claude/t/7k2m`). Add `?freeze` before the hash to stop
the clock and note timers (screenshots).
