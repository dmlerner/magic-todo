# Dependencies: blocked and ready (todo task v9sa, 2026-11-15)

Alex asked for dependencies between tasks, a list of blocked things and a list of ready ones, and
wondered whether "in the future" is one kind of blocked. These are the decisions, made without him
(v2 rule: "take me out of it"), and why.

## The models it copies

- **Google Issue Tracker / Buganizer** has a "Blocked by" field and "Blocking" (the reverse) on each
  issue, and a hotlist or search for `blockedby:` issues. A blocked issue keeps its status; blocked
  is derived from its blockers, not set by hand.
- **Pebble** (`pb dep add X Y`, `pb ready`, `pb blocked`): the same: an issue is ready when none of
  its blockers are open, and blocked when some are. It also has `--status blocked`, which is the
  hand-set kind used for "waiting on Alex / a date" (the `Ask Alex:` and `Watch:` tickets).

Both keep "waiting on another item" (a link, computed) apart from "waiting on something outside"
(a status or a date). Magic to-do does the same.

## The rules

- A task has `blocked_by`: a list of task ids (a DB column, JSON array; migration 12).
- A blocker **counts** while it exists, is open and is not archived.
- A task is **blocked** while it, or any task above it, has a blocker that counts. Subtasks of a
  blocked task are blocked with it (you can't pack for a move that is on hold).
- **Completing a task removes it from every other task's `blocked_by`**, in the same event. Needed
  because a repeating task reopens the moment it is done, so open/done alone could never release
  what waits on it. `todo undo` / the app's Undo put the dependency back.
- Refused: a task waiting on itself, a loop (A waits on B waits on A, at any depth), an unknown id.
- **Ready** = active (open, not archived, not hidden, nothing above it done or hidden), not blocked,
  not Claude's, not the housekeeper's, and with no active subtasks (a task with open steps gets done
  through those, so the steps are listed instead).
- **Blocked** has two sections:
  - *Waiting on a task*: active tasks with blockers of their own, each saying what it waits on.
    Subtasks blocked only through a parent are left out (they come with the parent).
  - *Waiting for a date*: snoozed or hidden-until tasks whose parents are not hidden too. This is
    the "being in the future is one kind of blocked" answer: yes, it is shown as blocked, but in its
    own section, because it clears itself on the day and needs nothing done. A repeating chore
    resting until its next due day is left out; it isn't waiting, it just isn't due.

## What else it touches

- **Claude jobs**: a blocked task assigned to Claude does not start (`model.is_runnable`); the
  Claude tab says "Starts when this is done: ...". So "do X, then have Claude do Y" works: block Y
  on X and give Y to Claude.
- **Keep note and HA summary**: a blocked task is not on Alex's due list (he can't do it yet).
  It is still on the app's Today screen, with a lock.
- **App**: Ready and Blocked screens (`g r`, `g b`; sidebar, tablet rail, phone "…" menu), a lock on
  blocked rows, a "Blocked by" / "Blocking" section on the task page (only when there is something
  in it), and "Blocked by…" in the task's "…" menu and the command palette (a picker that hides
  tasks that would make a loop).
- **CLI**: `todo block X --on Y`, `todo unblock X [--on Y]`, `todo add ... --blocked-by Y`,
  `todo ready`, `todo blocked`; `todo show` lists "waits on" and "blocks".

## Not done (ideas, not tickets)

- Saying it by voice ("paint the wall after buying paint"): `todo-nl` (by hand) may run
  `todo block` / `unblock` and knows the phrasing; capture does not parse it (captures are kept
  as typed, by Alex's rule).
- A notification when something becomes ready.
