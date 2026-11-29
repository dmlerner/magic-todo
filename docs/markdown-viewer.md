# One Markdown viewer (MTD-aztc61)

From `docs/design-declutter.md` section 6. Every Markdown text in the app is shown by one component,
on phone, tablet and desktop alike.

## Parts

| Piece | File |
|---|---|
| The renderer (react-markdown + GFM, maths, task/ticket id links, heading ids, doc links) | `web2/src/components/Markdown.tsx` |
| The viewer around it: inline view + Open full, the full sheet (Raw toggle, outline), the doc route, a project's doc list | `web2/src/components/MarkdownViewer.tsx` |
| Pure helpers: link resolution, slugs, outline, "long", the `doc` param, which project a path is in | `web2/src/lib/docs.ts` (tests: `web2/tests/docs.test.ts`) |
| Which project/file the text on screen belongs to (React context) | `web2/src/components/docnav.ts` |
| Read-only API for a project's docs, with the path checks | `magictodo/projdocs.py` (tests: `tests/test_projdocs.py`) |
| CLI | `todo doc PROJECT [PATH]` (`magictodo/cli_projects.py`) |
| Deliverables and attachments (`.md` ones render; media keeps its own body) | `web2/src/components/ArtifactViewer.tsx`, now a `DocSheet` |
| Screenshot | `web2/scripts/shots.py` `doc-viewer` → `docs/design-v2/doc-viewer-{phone,tablet,desktop}.png` |

## Where it is used

- Task page: notes (`MarkdownViewer`) and Claude's result (`Thread.tsx` ResultCard: Open full beside Copy).
- Ticket pane: the description (`MarkdownViewer`, single line breaks kept) and its comments.
- Deliverables and attachments ending `.md`: the same sheet, with Raw, outline and doc links.
- Projects screen: an open project lists its **Docs** (`DocList`); a tap opens one.
- Any link to a doc, anywhere: `?doc=<project key>:<path>[#heading]` opens `DocRoute` over the current screen.

## Decisions (made without Alex, per the MVP rule)

- **Markdown.tsx stays the single renderer**; MarkdownViewer wraps it. No second Markdown path.
- **Open full only for long text** (over 1500 characters or 30 lines), so short notes and comments gain
  no new buttons. Raw and the outline live in the full sheet, not inline.
- **The outline** appears for 3+ headings in over ~2500 characters, levels 1–3: a 200 px column beside the
  text when the sheet is wide, a **Contents** fold above it on the phone. Heading ids follow GitHub's
  slugs with an `h-` prefix, so `#heading` links written for GitHub work and can't collide with app ids.
- **The route is keyed by Pebble project key**: `GET /api/pebble/{project}/docs` and `/doc?path=`
  (not `/api/docs`, which is FastAPI's own docs page). Any `.md` under the folder is readable, so
  `../README.md` links work; the list shows only the top level and `docs/`. Refused: absolute paths, `~`,
  `..`, hidden parts (`.pebble/`, `.git/`), non-Markdown, symlinks leaving the folder, over 2 MB.
  Parity: both routes map to `todo doc` in `tests/test_parity.py`.
- **A URL param, not a screen**: `?doc=` works over any screen, so following links between docs builds
  history and the phone's Back returns step by step.
- **Links**: `[x](plan.md)` follows Markdown's rule (relative to the doc's folder; `/x.md` from the
  project's top). A path in code (`docs/plan.md`) is read from the project's top, since that is how
  Claude and the docs write them, unless it starts with `./` or `../`.
- **Which project**: a task's text uses the task's folder (`assignee_cwd`, else the run's cwd), matched to
  the longest Pebble project folder; a ticket uses its project's top; an artifact uses its own path.
  Text with no known project keeps doc paths as plain text.
- **Results**: only Open full was added; the summary-first redesign of results is MTD-cymbmm.
