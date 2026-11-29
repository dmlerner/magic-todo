# Find, filter and sort: the rough edges (2026-11-17)

Written for Alex's todo task 826q:

> I feel like magic to do has some rough ends and inconsistencies on how to actually find things and
> filter things and sort things. Find like superpowers for Claude code on front end design or maybe
> there's a similar official thing for Anthropic […] do any tweaking or even significant redos you like

It builds on `docs/design-calendar-filters.md` §6 (one filter language, the filter bar, saved views),
which shipped the day before. That design is sound. This pass fixes where the screens drifted from it,
and from each other.

## What the guidance says

- **Anthropic's own skill**, `frontend-design` (the official Claude Code plugin, installed here under
  `~/.claude/plugins/marketplaces/claude-plugins-official/plugins/frontend-design`), is about visual
  identity: typography, palette, avoiding the generated look. Only its writing rules apply to this
  task: one name per thing through the whole flow, and "an empty screen is an invitation to act",
  so an empty state explains what happened and offers the way out.
- **Vercel's Web Interface Guidelines** (`vercel-labs/web-interface-guidelines`, the most used
  correctness checklist for AI-built UIs, also packaged as a Claude Code skill) apply directly:
  *URL as state*, *deep-link everything (filters, tabs…)*, *all states designed (empty, sparse,
  dense, error)*, *error messages guide the exit*.
- **Linear and Todoist**, the usual models for this, split a list's controls into *filter* (which
  rows), *display* (order and grouping) and *saved views* (both, named). The active filter and
  order are always visible on the list, and a view remembers both.

## What the audit found (all screens, 2026-11-17)

The full inventory was done by reading every screen. The ones that bother daily use:

1. **A filter could empty a screen and the screen blamed something else.** Ready said "Nothing is
   ready: everything is done, waiting or Claude's"; Blocked said "Nothing is snoozed"; Today said
   "Nothing else today". Only Tasks said "Nothing matches", with no way to clear it.
2. **The count did not say it was filtered.** "3 tasks" with a filter on looked like "you have 3".
   Today's count also added up the sections wrongly (Important counted twice, Upkeep and the
   housekeeper's left out).
3. **The Tasks filter lost fuzzy matching.** p87y (2026-11-15) made "cln tlts" find "Clean toilets" in
   every search box, Tasks' filter included. The filter language (2026-11-17) replaced that box with
   plain substrings, so it worked in Search and the palette but not in Tasks. The old matcher was left
   behind, unused, in `data/selectors.ts`.
4. **A non-default sort was nearly invisible on the phone** (the icon changed colour), and on Tasks it
   silently switched off drag-to-reorder.
5. **Saved views forgot their sort.** The server keeps a sort per view; the app never sent or applied
   it.
6. **The phone's filter sheet offered choices that cannot work on Today, Ready and Blocked.**
   "Resting" and "Done too" widen the set, but those screens' sets are fixed, so the result was empty
   or unchanged.

## Decisions

- **One empty state for a filtered screen** (`FilterEmpty` in `components/FilterBar.tsx`). When the
  filter hides everything: "The filter hides all N" with **Clear filter**, **Open in Tasks** (on a
  screen with its own fixed set, when the filter asks for something only Tasks shows: done, resting,
  Claude's) and **Search everything for "…"** when there are words. A section emptied by the filter
  says so instead of its usual "nothing" line.
- **Counts say "N of M"** when a filter is on, everywhere the bar is (Tasks, Today, Ready, Blocked).
- **Screens with a fixed set never drop it.** `overridesBase()` stays unused on Today, Ready and
  Blocked: a status or `who:` term narrows them like any other term. This replaces the line in
  `design-calendar-filters.md` §6.2 that said the screen drops its base; on those screens the sheet
  no longer offers Resting and Done too, and "Open in Tasks" is the way to the wider list. Tasks and
  the calendar keep the documented behaviour.
- **Filter words match fuzzily in the app.** A text word matches as a substring of the title or
  notes, or as scattered letters in the title (3+ letters, `lib/fuzzy.ts`, the same rule as Search
  and the palette). This is an app option on `Ctx` (`fuzzy`); the CLI, the server and the shared case
  file keep plain substrings, so `todo list -f` is unchanged. The dead `selectors.matches` is gone.
- **The sort shows as a chip in the filter row** ("Sorted: due date ↑ ×"), on phone and desktop, and ×
  puts the screen back in its own order. On Tasks its hover text says drag is off while sorted.
- **A saved view keeps its sort.** "Save as view…" stores the current sort, opening a view applies it,
  and "Update view" appears when either the filter or the sort has changed.

## Left for later (filed as tickets)

- **Search text in the address** (`#/search?q=…`), so a search survives reload and can be linked like
  a filter. It needs care: the box must not lag behind fast typing.
- ~~**Find on the Claude, Pebble and History screens.**~~ Done: History and the Claude view got the shared
  find line in UI 17 (MTD-k6qnao); the Pebble project list (System page, `#/claude?seg=system`) got one in
  MTD-9w4hc1. It is a plain line (words only, no `list:`/`due:` terms, which tickets lack), its text is `q`
  in the address; words match the project name and folder, the ticket id and title (fuzzy) or the
  description (substrings only), through `lib/ticketfind.ts` on `lib/fuzzy.ts`. Matching projects unfold;
  Enter opens the first match; nothing found says so with Clear find.
- **One word for hidden tasks.** The app says Resting (filter sheet), snoozed (Blocked), "Not today…"
  (the action) and hide-until (code). Pick one and use it everywhere.
- **The palette does not search notes.** That is on purpose (it jumps by name, and notes made it
  noisy), but it is the one box that differs; Search is one key away.
