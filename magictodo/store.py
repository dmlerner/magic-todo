"""The store: one SQLite database, exported to data/ in Drive after every change.

Where the database lives:
- the live store (data dir = <project>/data, which is in Google Drive) keeps it at
  ~/.local/share/magic-todo/todo.db, because a live SQLite file inside a synced folder
  risks corruption;
- any other store dir (tests, restores, todo-nl's dry runs) keeps it at <dir>/todo.db.

Every writer goes through Store.transaction(source): BEGIN IMMEDIATE (SQLite's write lock,
so the CLI, the server and the pollers can all write at once safely), load the tasks, let the
caller change them, write back the tasks that changed and the events, COMMIT. A transaction
opened inside another one on the same thread (dispatch does this) becomes a SAVEPOINT. After
the outermost COMMIT the store exports data/tasks.json + data/events.jsonl (the v1 formats;
events are appended; a file whose bytes did not change is left alone) and touches
<db>.changed, which todo-dispatch.path watches. data/todo-backup.db (a copy made with the
SQLite backup API, ~100 MB) is not remade per change: Insync re-uploaded it whole every time,
~130 GB/day (MTD-jfuy25). todo-backup.timer refreshes it hourly, and only when the database
changed since the last copy (export(backup=True)); a change only makes it when it is missing.

A new, empty database next to a tasks.json / events.jsonl imports them (that is how a
restore or a copied data dir becomes a store). The schema is versioned with
PRAGMA user_version; MIGRATIONS below is the ordered list. README.md (Database) has more.
"""

from __future__ import annotations

import atexit
import contextlib
import copy
import datetime as dt
import fcntl
import gzip
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

from .model import FIELDS, SOURCES, TodoError, normalise, now_stamp
from .builtin_views import seed_builtins

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _main_root(root: Path) -> Path:
    """The main checkout (life/personal/magic-todo in Drive). A parallel job runs this code from a
    Sapling share outside Drive (share.py), whose .sl/sharedpath names the main copy's .sl; anything
    found relative to life/ (Pebble projects, devtools, served files) is found from there."""
    try:
        shared = (root / ".sl" / "sharedpath").read_text().strip()
    except OSError:
        return root
    return Path(shared).parent if shared else root


MAIN_ROOT = _main_root(PROJECT_ROOT)
LIVE_DB = Path.home() / ".local/share/magic-todo/todo.db"
BACKUP_NAME = "todo-backup.db"   # the .db copy in data/ (not "todo.db": that name means "use me")
STEP_KEEP_DAYS = 14   # trim_steps: older tool/thinking/text steps keep only small data (MTD-qm4a31)
STEP_TRIM_KINDS = ("tool", "thinking", "text")   # 94% of step data; result/start/error stay whole
STEP_TRIM_CHARS = 200   # a trimmed step's strings are cut to this; bigger lists/dicts go
EXPORT_FILES = ("tasks.json", "events.jsonl", "jobs.json", "views.json", "states.json", "refs.json")

# Task fields with a column of their own; tags, repeat and capture are JSON text; anything else
# (or a value of an unexpected type) goes into `extra`, so nothing is ever dropped.
JSON_OBJECTS = ("repeat", "capture")   # a JSON object or NULL
NUMBERS = ("position", "estimate")    # a number (REAL) or NULL
LISTS = ("tags", "blocked_by")          # a JSON array, never NULL
SCALARS = [k for k in FIELDS if k not in ("id", *LISTS, *JSON_OBJECTS, *NUMBERS)]

# The Today record's sections as migration 15 seeded them (migration 17 replaces them when Alex has not changed them).
_TODAY_SECTIONS_15 = [
    {"name": "Just added", "query": "who:me created:<1d", "cap": 5},
    {"name": "Important", "query": "who:me p:high", "cap": 5},
    {"name": "Overdue", "query": "who:me due:overdue", "cap": 0},
    {"name": "Due today", "query": "who:me due:today", "cap": 0},
    {"name": "Upkeep", "query": "#upkeep due:overdue,today", "cap": 0},
    {"name": "Housekeeper", "query": "who:housekeeper due:overdue,today", "cap": 0},
    {"name": "Next up", "query": "who:me due:+1d..+7d start:none,due", "cap": 0},
    {"name": "No date", "query": "who:me due:none is:top", "cap": 5},
]


def _claude_unread_24(conn) -> None:
    """Chats with an unread reply match is:unread now (todo 4v87, Catch up); the Claude record's Unread section
    keeps them out, as claudeGroups does (they have the Chats tab). Only the shipped query is replaced."""
    conn.execute("UPDATE saved_views SET sections = replace(sections, '\"query\": \"is:unread\"', "
                 "'\"query\": \"is:unread -is:chat\"') WHERE slug = 'claude' AND builtin = 1")


def _catchup_view_23(conn) -> None:
    """The Catch up view (todo h87e, docs/triage.md): the new built-in, pinned after the others."""
    seed_builtins(conn, only="catchup")


def _files_view_21(conn) -> None:
    """The Files view (UI 17b): the new built-in, pinned after the others."""
    seed_builtins(conn, only="files")


def _claude_finished_18(conn) -> None:
    """Claude on the engine (UI 10): a subtask never gets a row in Finished, as claudeGroups had it; and the record
    does not say who:claude, because a job handed back to Alex (needs-alex) is no longer assigned to Claude."""
    conn.execute("UPDATE saved_views SET query = '' WHERE slug = 'claude' AND builtin = 1 AND query = 'who:claude'")
    conn.execute("UPDATE saved_views SET sections = replace(sections, '\"query\": \"is:finished\"', '\"query\": \"is:finished is:top\"') "
                 "WHERE slug = 'claude' AND builtin = 1")


def _today_sections_17(conn) -> None:
    from .builtin_views import BUILTINS
    today = next(b for b in BUILTINS if b["slug"] == "today")
    conn.execute("UPDATE saved_views SET sections = ? WHERE slug = 'today' AND builtin = 1 AND sections = ?",
                 (json.dumps(today["sections"]), json.dumps(_TODAY_SECTIONS_15)))


def _view_slugs_27(conn) -> None:
    """Every saved view gets a slug (design-panes F6): one made from its name, in view order. A Hide or a hidden
    section that named the view (`view:This week`, `section:This week/home`) moves to the slug. Safe to rerun."""
    from .savedviews import unique_slug
    for (name,) in conn.execute("SELECT name FROM saved_views WHERE slug = '' ORDER BY position, name").fetchall():
        slug = unique_slug(conn, name)
        conn.execute("UPDATE saved_views SET slug = ? WHERE name = ?", (slug, name))
        moves = [(f"view:{name}", f"view:{slug}")]
        moves += [(ref, f"section:{slug}/{ref[len('section:' + name + '/'):]}") for (ref,) in conn.execute(
            "SELECT DISTINCT ref FROM ref_state WHERE substr(ref, 1, ?) = ?", (len(f"section:{name}/"), f"section:{name}/"))
            if "/" not in ref[len(f"section:{name}/"):]]   # a section slug has no '/', so the view part is all before the last
        for old, new in moves:
            conn.execute("INSERT OR REPLACE INTO ref_state (ref, scope, hidden, state, updated) "
                         "SELECT ?, scope, hidden, state, updated FROM ref_state WHERE ref = ?", (new, old))
            conn.execute("DELETE FROM ref_state WHERE ref = ?", (old,))


# Ordered schema migrations. Migration i (0-based) takes user_version from i to i + 1.
# Never edit one that has shipped; append a new one.
MIGRATIONS: list[list] = [  # a step is a SQL string or a function of the connection
    [  # 1: tasks, the event log, Claude runs, key/value meta (2026-11-09, from the v1 JSON files)
        """CREATE TABLE tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
            parent TEXT, list TEXT,
            tags TEXT NOT NULL DEFAULT '[]',   -- JSON array
            due TEXT, hide_until TEXT,
            repeat TEXT,                       -- JSON object or NULL
            status TEXT NOT NULL DEFAULT 'open',
            created TEXT, completed TEXT, archived TEXT,
            assignee TEXT, assignee_cwd TEXT, assignee_result TEXT,
            extra TEXT NOT NULL DEFAULT '{}'   -- JSON: fields without a column
        )""",
        "CREATE INDEX tasks_parent ON tasks(parent)",
        """CREATE TABLE events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            id TEXT NOT NULL, time TEXT NOT NULL, source TEXT NOT NULL, op TEXT NOT NULL,
            task TEXT,
            body TEXT NOT NULL                 -- the whole event, one events.jsonl line
        )""",
        # Every task an event touched (its `task` and the keys of `changes`), for history lookups.
        """CREATE TABLE event_tasks (
            task TEXT NOT NULL, seq INTEGER NOT NULL REFERENCES events(seq),
            PRIMARY KEY (task, seq)
        ) WITHOUT ROWID""",
        """CREATE TABLE runs (
            id INTEGER PRIMARY KEY,
            key TEXT NOT NULL UNIQUE,          -- the cycle: <task id>@<last completion or 'new'>
            task TEXT NOT NULL,
            status TEXT NOT NULL,              -- running finishing done handed_back failed interrupted
            started TEXT, finished TEXT,       -- last start, and when it ended
            body TEXT NOT NULL                 -- the whole run record as JSON (dispatch.py)
        )""",
        "CREATE INDEX runs_task ON runs(task)",
        "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)",
    ],
    [  # 2: tasks.capture, what capture saved and what Claude did with it (2026-11-09, MTD-b43v6x)
        "ALTER TABLE tasks ADD COLUMN capture TEXT",   # JSON object or NULL (magictodo/capture.py)
    ],
    [  # 3: the live activity of Claude runs (2026-11-09, MTD-ajmybi): every step of a run, and a
       # change counter (meta live_rev) that steps and runs carry, so /api/events can send what changed.
        """CREATE TABLE steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rev INTEGER NOT NULL,              -- meta live_rev when last written (a tool step is
                                               -- rewritten when its result arrives)
            task TEXT NOT NULL,
            run TEXT NOT NULL,                 -- runs.key
            turn INTEGER NOT NULL DEFAULT 0,   -- 0 = the job itself, n = Alex's n-th reply
            time TEXT NOT NULL,
            kind TEXT NOT NULL,                -- start text tool result error message
            summary TEXT NOT NULL DEFAULT '',  -- one line
            data TEXT NOT NULL DEFAULT '{}'    -- JSON, by kind (README: Claude tasks)
        )""",
        "CREATE INDEX steps_task ON steps(task, id)",
        "CREATE INDEX steps_rev ON steps(rev)",
        "ALTER TABLE runs ADD COLUMN rev INTEGER NOT NULL DEFAULT 0",
        "CREATE INDEX runs_rev ON runs(rev)",
    ],
    [  # 4: tasks.position, the manual order among siblings (drag and drop; 2026-11-09, MTD-p6m3zp)
        "ALTER TABLE tasks ADD COLUMN position REAL",
    ],
    [  # 5: the jobs registry (2026-11-10, MTD-wy7mpp; docs/claude-automations-design.md, Registry).
       # Additive only: code that is already running keeps working. runs.job / steps.job name the
       # job a run or step belongs to (NULL for dispatch tasks); a job run has task = ''.
        """CREATE TABLE jobs (
            name TEXT PRIMARY KEY,
            purpose TEXT NOT NULL DEFAULT '', cwd TEXT NOT NULL,
            tickets TEXT,                        -- Pebble project dir for its Ask Alex tickets (NULL = cwd)
            kind TEXT NOT NULL DEFAULT 'managed',   -- managed | external
            prompt_file TEXT, model TEXT,
            triggers TEXT NOT NULL DEFAULT '{}',    -- JSON: {"mail": QUERY, "every": "1d"}
            uses TEXT NOT NULL DEFAULT '[]',        -- JSON array: chrome9333 gmail fax ...
            writes TEXT NOT NULL DEFAULT '[]',      -- JSON array of extra writable folders
            sites TEXT NOT NULL DEFAULT '[]',       -- JSON array of money-site domains it may open
            deny TEXT,                              -- tool deny rules, or NULL
            max_runtime TEXT NOT NULL DEFAULT '2h', budget_usd REAL, max_per_day INTEGER NOT NULL DEFAULT 6,
            expect_every TEXT,                      -- stale after this gap without a good run or check
            ends TEXT,                              -- finished after this date
            paused TEXT,                            -- when/why paused: JSON {"time", "by"} or NULL
            retired TEXT,                           -- when retired, or NULL
            created TEXT NOT NULL,
            last_run TEXT, last_outcome TEXT, last_summary TEXT,   -- newest report or run
            last_good TEXT,                         -- newest done/nothing report, or check
            last_check TEXT,                        -- newest `todo job check`
            extra TEXT NOT NULL DEFAULT '{}'
        )""",
        """CREATE TABLE job_due (                    -- follow-ups (DUE: lines, `todo job due`)
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job TEXT NOT NULL, due TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', created TEXT NOT NULL
        )""",
        "CREATE INDEX job_due_job ON job_due(job)",
        """CREATE TABLE job_seen (                   -- acknowledged input (mail ids, answered tickets)
            job TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, time TEXT NOT NULL,
            PRIMARY KEY (job, kind, key)
        ) WITHOUT ROWID""",
        "ALTER TABLE runs ADD COLUMN job TEXT",
        "CREATE INDEX runs_job ON runs(job)",
        "ALTER TABLE steps ADD COLUMN job TEXT",
    ],
    [  # 6: artifacts, the deliverables of Claude runs that the app lists (2026-11-10, MTD-xgwht3;
       # magictodo/artifacts.py). task is the steps' id (a task id, or job:NAME); a file or URL
       # appears once per task (re-reporting it updates the label and run).
        """CREATE TABLE artifacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task TEXT NOT NULL, run TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL,                 -- file | url
            target TEXT NOT NULL,               -- absolute path (kind file) or https URL
            label TEXT NOT NULL DEFAULT '',
            time TEXT NOT NULL,
            UNIQUE (task, target)
        )""",
        "CREATE INDEX artifacts_task ON artifacts(task)",
    ],
    [  # 7: client ops, the writes the app queued while offline and has sent since (2026-11-11,
       # MTD-khk7q7; server.py, "Offline writes"). A write sent again with the same X-Todo-Op id gets
       # the stored answer instead of being applied twice. Rows older than CLIENT_OP_DAYS are pruned.
        """CREATE TABLE client_ops (
            id TEXT PRIMARY KEY,
            time TEXT NOT NULL,
            status INTEGER NOT NULL,
            body TEXT NOT NULL                  -- the JSON answer as sent
        ) WITHOUT ROWID""",
    ],
    [  # 8: an artifact file's Google Drive id, looked up once (2026-11-12, task sgax; drive.py), so the
       # app can open it in the Drive app.
        "ALTER TABLE artifacts ADD COLUMN drive_id TEXT",
    ],
    [  # 9: runs.seen, when Alex saw a finished run (2026-11-13, MTD-la9368; POST /api/tasks/ID/seen).
       # Runs that finished before this count as seen, so day one does not show every old job as unread.
        "ALTER TABLE runs ADD COLUMN seen TEXT",
        "UPDATE runs SET seen = coalesce(finished, started, '1970-01-01T00:00:00') "
        "WHERE status NOT IN ('running', 'finishing')",
    ],
    [  # 10: tasks.priority: 'high' (Important), 'low' (Someday) or NULL (2026-11-13, MTD-5jmti3)
        "ALTER TABLE tasks ADD COLUMN priority TEXT",
    ],
    [  # 11: artifacts.attached: 1 for a file Alex attached (a photo, recording or any file, sent from
       # the app or `todo attach`; magictodo/attachments.py, 2026-11-13, task fmpa), 0 for a deliverable.
        "ALTER TABLE artifacts ADD COLUMN attached INTEGER NOT NULL DEFAULT 0",
    ],
    [  # 12: tasks.blocked_by: ids of tasks to finish first, a JSON array (2026-11-15, todo task v9sa,
       # docs/dependencies.md)
        "ALTER TABLE tasks ADD COLUMN blocked_by TEXT NOT NULL DEFAULT '[]'",
    ],
    [  # 13: how long tasks take (2026-11-15, docs/timing.md): tasks.estimate, minutes someone expects it to
       # take; tasks.started, when Alex pressed Start (completing then records took_s on the done event)
        "ALTER TABLE tasks ADD COLUMN estimate REAL",
        "ALTER TABLE tasks ADD COLUMN started TEXT",
    ],
    [  # 14: saved views, a name + filter + layout + sort + pinned (2026-11-17, MTD-6q1y0i;
       # docs/design-calendar-filters.md 6.5, magictodo/savedviews.py). Three are made once, here, to be
       # edited or removed (a deleted one stays gone: this runs once per database).
        """CREATE TABLE saved_views (
            name TEXT PRIMARY KEY COLLATE NOCASE,
            query TEXT NOT NULL DEFAULT '',
            layout TEXT NOT NULL DEFAULT 'list',   -- list | week | month
            sort TEXT NOT NULL DEFAULT '',         -- '' (the screen's own order) or a sort key
            pinned INTEGER NOT NULL DEFAULT 0,
            position INTEGER NOT NULL DEFAULT 0,   -- display order: oldest first
            updated TEXT NOT NULL
        ) WITHOUT ROWID""",
        "INSERT INTO saved_views (name, query, layout, sort, pinned, position, updated) VALUES "
        "('This week', 'who:me', 'week', '', 1, 1, strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')), "
        "('Upkeep ahead', '#upkeep', 'month', '', 1, 2, strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')), "
        "('Did this week', 'done:<7d who:me', 'list', '', 1, 3, strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))",
    ],
    [  # 15: views as data (2026-11-18, MTD-m4prwm; docs/design-ground-up-ui.md 4.1): a slug (the address),
       # a chord key, an icon, sections (JSON list of {name, query, cap}), a group, a header, a badge and a
       # built-in flag. The built-ins (builtin_views.py) are seeded here and by `todo view reset`.
        "ALTER TABLE saved_views ADD COLUMN slug TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE saved_views ADD COLUMN key TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE saved_views ADD COLUMN icon TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE saved_views ADD COLUMN sections TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE saved_views ADD COLUMN group_by TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE saved_views ADD COLUMN header TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE saved_views ADD COLUMN badge TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE saved_views ADD COLUMN builtin INTEGER NOT NULL DEFAULT 0",
        "CREATE UNIQUE INDEX saved_views_slug ON saved_views (slug) WHERE slug != ''",
        seed_builtins,
    ],
    [  # 16: the engine (2026-11-18, MTD-8rladv): Recently added is what Alex entered (has:capture), top-level, done
       # ones too, as its screen listed it; the shipped query said only created:<14d. A query Alex changed stays.
        "UPDATE saved_views SET query = 'is:any is:top has:capture created:<14d' "
        "WHERE slug = 'recent' AND builtin = 1 AND query = 'created:<14d'",
    ],
    [  # 17: Today on the engine (2026-11-18, MTD-jsrznm): the Today record's section queries state the screen's
       # own rules (active only, Alex's own, upkeep and Someday kept out of the sections they do not belong in).
       # Only a built-in whose sections are still exactly the ones migration 15 shipped is replaced.
        _today_sections_17,
    ],
    [  # 18: Claude on the engine (2026-11-18, MTD-ab3n27): the Finished section lists top-level jobs only
        _claude_finished_18,
    ],
    [  # 19: navigation from pins (2026-11-18, MTD-8oqqgo; docs/design-ground-up-ui.md 4.2): the nine built-ins are all
       # pinned (the bar is the first four, the rail and sidebar show every pin). Done once, so a pin Alex removed
       # afterwards stays removed.
        "UPDATE saved_views SET pinned = 1 WHERE builtin = 1 AND slug IN ('calendar', 'ready', 'blocked', 'recent', 'history')",
    ],
    [  # 20: History on the engine (2026-11-19, MTD-k6qnao): its filter says the old default, Alex's own changes;
       # the Mine / Claude's / Everyone chip is a typed by: over it. Only the shipped query is replaced.
        "UPDATE saved_views SET query = 'kind:change by:me' WHERE builtin = 1 AND slug = 'history' AND query = 'kind:change'",
    ],
    [  # 21: the Files view (2026-11-19, MTD-n18ad3; docs/design-skimmable-output.md 2.3): every ARTIFACT, newest first
        _files_view_21,
    ],
    [  # 22: one State doc per project (2026-11-19, MTD-eo2dia; magictodo/projstate.py, docs/project-state.md):
       # short markdown for Alex, rewritten by a cheap claude -p after a job's commits land. Not a repo file.
        """CREATE TABLE IF NOT EXISTS project_state (   -- IF NOT EXISTS: tests that wind user_version back rerun it
            path TEXT PRIMARY KEY,                -- the project's main copy (repo root)
            body TEXT NOT NULL DEFAULT '',        -- the State doc, markdown
            updated_at TEXT,                      -- when body was last written
            run TEXT,                             -- the run whose result the last refresh folded in
            task TEXT,                            -- its task
            node TEXT,                            -- the main copy's commit at the last refresh
            cost REAL,                            -- that refresh's claude -p cost (USD equivalent)
            pending TEXT NOT NULL DEFAULT '[]',   -- jobs that ended since: [{run, task, title, result, commits, at}]
            error TEXT,                           -- the last refresh's failure, if it failed
            error_at TEXT
        ) WITHOUT ROWID""",
    ],
    [  # 23: the Catch up view (2026-11-25, todo h87e; docs/triage.md): the backlog by importance
        _catchup_view_23,
    ],
    [  # 24: chats in Catch up (2026-11-25, todo 4v87; docs/triage.md): a chat whose newest reply Alex has not read
       # matches is:unread; the Claude record's Unread section says -is:chat so it stays as claudeGroups has it
        _claude_unread_24,
    ],
    [  # 25: per-ref state (2026-11-25, todo v11m; docs/design-panes.md, magictodo/refs.py). One row per
       # ref and scope that differs from the default; a row back at the default is deleted.
        """CREATE TABLE IF NOT EXISTS ref_state (
            ref     TEXT NOT NULL,              -- "kind:id" (refs.py)
            scope   TEXT NOT NULL DEFAULT '',   -- '' every device; 'phone' | 'tablet' | 'desktop' for chrome
            hidden  INTEGER NOT NULL DEFAULT 0,
            state   TEXT NOT NULL DEFAULT '{}', -- JSON for later: {"full": true, "pop": {"w": 560, "h": 860}}
            updated TEXT NOT NULL,
            PRIMARY KEY (ref, scope)
        ) WITHOUT ROWID""",
    ],
    [  # 26: offline alerts (2026-11-25; magictodo/offline.py, docs/offline-log.md): one row per "spell" the app
       # was offline, uploaded by the device, judged once a day (or on the Analyze now button) as bug / not_bug
        """CREATE TABLE IF NOT EXISTS offline_events (
            id          TEXT PRIMARY KEY,       -- made by the device (random), so an upload is idempotent
            device      TEXT NOT NULL DEFAULT '',  -- metrics.device_of(user agent): phone, desktop/...
            started     TEXT NOT NULL,          -- ISO, the device's clock
            ended       TEXT,                   -- NULL: still offline when the page went away
            duration_s  REAL,
            detail      TEXT NOT NULL DEFAULT '{}',  -- JSON: first failed request, failure kind, build, user agent ...
            created     TEXT NOT NULL,          -- when the server first heard of it
            verdict     TEXT,                   -- NULL | bug | not_bug | unclear
            reason      TEXT,
            analyzed_at TEXT,
            analyzing_at TEXT,                  -- set while a background analysis runs
            ticket      TEXT,                   -- Pebble id, if a bug ticket was filed or commented on
            touched_at  TEXT                    -- last Analyze now tap (the button stays 7 days after this or created)
        ) WITHOUT ROWID""",
        "CREATE INDEX IF NOT EXISTS offline_events_started ON offline_events(started)",
    ],
    [  # 27: a slug for every saved view (2026-11-26, MTD-o4x5pi; docs/design-panes.md 10 F6): `view:<slug>` links
       # and hides hold through a rename; savedviews.save gives a new view one from then on
        _view_slugs_27,
    ],
]

def _view(r) -> dict:
    """A saved_views row as the API shows it: `group` for group_by, `sections` decoded, flags as booleans."""
    v = dict(r)
    v["group"] = v.pop("group_by")
    v["sections"] = json.loads(v["sections"] or "[]")
    v["pinned"], v["builtin"] = bool(v["pinned"]), bool(v["builtin"])
    return v


CLIENT_OP_DAYS = 60
EXPORT_SETTLE = 0.5   # seconds a deferred export waits for more writes (Store.defer_exports)


def default_data_dir() -> Path:
    env = os.environ.get("MAGICTODO_DATA")
    return Path(env) if env else PROJECT_ROOT / "data"


def is_live(data_dir: Path) -> bool:
    """The real data dir: this checkout's data/, or the main copy's when this code runs from a
    Sapling share (a parallel job; its MAGICTODO_DATA names the main copy's data/, and without
    this it would build a stray todo.db there instead of using LIVE_DB)."""
    d = Path(data_dir).resolve()
    return d in ((PROJECT_ROOT / "data").resolve(), (MAIN_ROOT / "data").resolve())


def db_path_for(data_dir: Path) -> Path:
    return LIVE_DB if is_live(data_dir) else Path(data_dir) / "todo.db"


# --- row <-> task ------------------------------------------------------------------

def task_to_row(task: dict) -> dict:
    row, extra = {"id": task["id"]}, {}
    for k, v in task.items():
        if k == "id":
            continue
        if k in SCALARS and (v is None or isinstance(v, str)):
            row[k] = v
        elif k in LISTS and isinstance(v, list):
            row[k] = json.dumps(v, ensure_ascii=False)
        elif k in JSON_OBJECTS and (v is None or isinstance(v, dict)):
            row[k] = None if v is None else json.dumps(v, ensure_ascii=False)
        elif k in NUMBERS and (v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))):
            row[k] = v
        else:
            extra[k] = v
    for k in SCALARS:
        row.setdefault(k, None)
    for k in LISTS:
        row.setdefault(k, "[]")
    for k in (*JSON_OBJECTS, *NUMBERS):
        row.setdefault(k, None)
    if row["title"] is None:
        row["title"] = ""
    if row["notes"] is None:
        row["notes"] = ""
    if row["status"] is None:
        row["status"] = "open"
    row["extra"] = json.dumps(extra, ensure_ascii=False)
    return row


def row_to_task(row: sqlite3.Row) -> dict:
    extra = json.loads(row["extra"])
    out = {}
    for k in FIELDS:
        if k in extra:
            out[k] = extra.pop(k)
        elif k in LISTS:
            out[k] = json.loads(row[k])
        elif k in JSON_OBJECTS:
            out[k] = json.loads(row[k]) if row[k] is not None else None
        elif k in NUMBERS and isinstance(row[k], float) and row[k].is_integer():
            out[k] = int(row[k])   # REAL gives 3.0 back for 3; keep whole numbers whole
        else:
            out[k] = row[k]
    out.update(extra)
    return out


TASK_COLS = ["id", *SCALARS, *LISTS, *JSON_OBJECTS, *NUMBERS, "extra"]
UPSERT_TASK = (f"INSERT INTO tasks ({', '.join(TASK_COLS)}) VALUES ({', '.join(':' + c for c in TASK_COLS)}) "
               f"ON CONFLICT(id) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in TASK_COLS[1:])}")


class BulkRow(tuple):
    """A row from fetch_all: r[0], r["id"], tuple(r), dict(r) and keys(), like sqlite3.Row."""
    __slots__ = ()
    _names: dict = {}   # column name -> index (the first, as sqlite3.Row)
    _keys: tuple = ()

    def __getitem__(self, k):
        return tuple.__getitem__(self, self._names[k] if isinstance(k, str) else k)

    def keys(self):
        return list(self._keys)


_BULK: dict[str, tuple[str, type]] = {}


def fetch_all(conn: sqlite3.Connection, sql: str, args=()) -> list:
    """conn.execute(sql, args).fetchall(), the whole result in one SQLite step (MTD-pw99pi).

    Python's sqlite3 lets go of the GIL around every row's step and must win it back from whatever
    thread holds it, up to the 5 ms switch interval. With one other busy thread in the server, the
    6k task rows took 57 s instead of 22 ms, so every request reading a table waited behind every
    other. Here SQLite packs the rows into one JSON array (json_group_array keeps the query's
    order) and json.loads unpacks it: ~0.1 s, busy or not. REAL values come back to 15 significant
    digits; no BLOB columns."""
    shape = _BULK.get(sql)
    if shape is not None:
        try:
            got = conn.execute(shape[0], args).fetchone()[0]
        except sqlite3.OperationalError:   # SELECT * of a table whose columns changed since (a migration)
            shape = None
    if shape is None:
        cur = conn.execute(sql, args)   # for the column names; steps to the first row only
        names = [d[0] for d in cur.description]
        cur.close()
        cols = ", ".join(f"c{i}" for i in range(len(names)))
        row = type("BulkRow", (BulkRow,), {"__slots__": (), "_keys": tuple(names),
                                            "_names": {n: i for i, n in reversed(list(enumerate(names)))}})
        if len(_BULK) > 500:   # IN (?, ?, ...) lists make many shapes
            _BULK.clear()
        shape = _BULK[sql] = (f"WITH q({cols}) AS ({sql}) SELECT json_group_array(json_array({cols})) FROM q", row)
        got = conn.execute(shape[0], args).fetchone()[0]
    return [shape[1](v) for v in json.loads(got)]


def event_tasks(ev: dict) -> set[str]:
    out = set(ev.get("changes", {}))
    if ev.get("task"):
        out.add(ev["task"])
    return out


def insert_event(conn: sqlite3.Connection, ev: dict, body: str | None = None) -> int:
    body = body if body is not None else json.dumps(ev, ensure_ascii=False)
    seq = conn.execute("INSERT INTO events (id, time, source, op, task, body) VALUES (?, ?, ?, ?, ?, ?)",
                       (ev["id"], ev["time"], ev["source"], ev["op"], ev.get("task"), body)).lastrowid
    conn.executemany("INSERT OR IGNORE INTO event_tasks (task, seq) VALUES (?, ?)",
                     [(t, seq) for t in event_tasks(ev)])
    return seq


def render_tasks(tasks: list[dict]) -> bytes:
    """tasks.json, byte for byte as v1 wrote it."""
    body = json.dumps({"version": 1, "tasks": tasks}, indent=1, ensure_ascii=False)
    return (body + "\n").encode()


def task_chunk(task: dict) -> bytes:
    """One task as it sits inside render_tasks' list (indent=1, two levels deep). JSON strings
    hold no raw newline, so indenting each line is exact."""
    return "\n".join("  " + ln for ln in json.dumps(task, indent=1, ensure_ascii=False).split("\n")).encode()


def render_chunks(chunks: list[bytes]) -> bytes:
    """render_tasks(tasks), byte for byte, from task_chunk of each."""
    if not chunks:
        return render_tasks([])
    return b'{\n "version": 1,\n "tasks": [\n' + b",\n".join(chunks) + b"\n ]\n}\n"


def render_events(bodies: list[str]) -> bytes:
    return "".join(b + "\n" for b in bodies).encode()


def write_atomic(path: Path, data: bytes, mode: int = 0o600) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def write_if_changed(path: Path, data: bytes, mode: int = 0o600) -> bool:
    """write_atomic, unless path already holds exactly these bytes. True if it wrote."""
    with contextlib.suppress(OSError):
        if path.stat().st_size == len(data) and path.read_bytes() == data:
            return False
    write_atomic(path, data, mode)
    return True


def read_v1(data_dir: Path) -> tuple[list[dict], list[str]]:
    """The v1 files in a dir: (tasks, event lines). Missing files are empty."""
    tasks_path, events_path = Path(data_dir) / "tasks.json", Path(data_dir) / "events.jsonl"
    tasks = []
    if tasks_path.exists():
        tasks = [normalise(t) for t in json.loads(tasks_path.read_text() or "{}").get("tasks", [])]
    lines = []
    if events_path.exists():
        lines = [ln for ln in events_path.read_text().splitlines() if ln.strip()]
    return tasks, lines


# --- the transaction ---------------------------------------------------------------

class Txn:
    """An open transaction: `tasks` is {id: task}; change it through set()."""

    def __init__(self, tasks: dict, source: str):
        self.tasks = tasks
        self.source = source
        self.events: list[dict] = []
        self._changes: dict[str, dict] = {}

    def set(self, tid: str, **fields) -> None:
        """Change fields on a task, remembering old and new values for the event."""
        task = self.tasks[tid]
        for k, v in fields.items():
            old = task.get(k)
            if old == v:
                continue
            ch = self._changes.setdefault(tid, {})
            if k in ch:
                ch[k][1] = v
            else:
                ch[k] = [old, v]
            task[k] = v

    def insert(self, task: dict) -> None:
        self.tasks[task["id"]] = task

    def emit(self, op: str, task: str, **extra) -> dict:
        """Close off the changes made since the last emit as one event."""
        ev = {
            "id": secrets.token_hex(4),
            "time": now_stamp(),
            "source": self.source,
            "op": op,
            "task": task,
            **extra,
            "changes": self._changes,
        }
        self._changes = {}
        self.events.append(ev)
        return ev


class Store:
    def __init__(self, data_dir: str | Path | None = None, db: str | Path | None = None):
        self.dir = Path(data_dir) if data_dir else default_data_dir()
        self.db_path = Path(db) if db else db_path_for(self.dir)
        self.tasks_path = self.dir / "tasks.json"     # exports
        self.events_path = self.dir / "events.jsonl"
        self.backup_path = self.dir / BACKUP_NAME
        self.changed_path = self.db_path.with_suffix(".changed")
        self._local = threading.local()   # the open write connection of this thread, if any
        self._ready = False
        self._init_lock = threading.Lock()   # one thread runs _init at a time
        # Parse caches keyed by a tasks row's raw values (MTD-pw99pi): the JSON of row_to_task(row)
        # and its tasks.json chunk. Turning 5k rows into dicts and re-rendering them all cost ~1 s
        # of CPU per write; an unchanged row now costs a dict lookup.
        self._row_json: dict[tuple, str] = {}
        self._row_chunk: dict[tuple, bytes] = {}
        # (version, ids, JSON strings, {JSON: its dict, never handed out}) of every tasks row as last read
        # or committed here (_task_rows); reused while _tasks_ver is unchanged.
        self._tasks_cache: tuple | None = None
        self._export_due: threading.Event | None = None   # set by defer_exports()

    # --- connections ---------------------------------------------------------------

    def _open(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not self.db_path.exists()
        conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        if fresh:
            os.chmod(self.db_path, 0o600)
        if not self._ready:
            self._init(conn)
        return conn

    def _init(self, conn: sqlite3.Connection) -> None:
        """First open by this Store: switch to WAL and bring the schema up to date, once.

        Switching a database to WAL needs an exclusive lock, and two connections that both
        hold a shared lock while asking for it deadlock: SQLite fails one at once with
        "database is locked" without waiting out busy_timeout (MTD-vpdza5: several threads or
        processes opening one fresh test database). So threads of this Store take a lock,
        and processes (and other Stores) serialize the switch on a flock'd file beside the
        database. A database already in WAL skips both: it stays in WAL for good."""
        with self._init_lock:
            if self._ready:
                return
            if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                with open(self.db_path.with_name(self.db_path.name + ".lock"), "a+") as lockf:
                    fcntl.flock(lockf, fcntl.LOCK_EX)
                    conn.execute("PRAGMA journal_mode = WAL")
                    self._setup(conn)
            else:
                self._setup(conn)
            self._ready = True

    def _setup(self, conn: sqlite3.Connection) -> None:
        """Bring the schema up to date and, for a new empty database, import the v1 files."""
        if conn.execute("PRAGMA user_version").fetchone()[0] >= len(MIGRATIONS) and \
                conn.execute("SELECT 1 FROM meta WHERE key = 'created'").fetchone():
            return
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            for i in range(version, len(MIGRATIONS)):
                for stmt in MIGRATIONS[i]:
                    conn.execute(stmt) if isinstance(stmt, str) else stmt(conn)
                conn.execute(f"PRAGMA user_version = {i + 1}")
            if not conn.execute("SELECT 1 FROM meta WHERE key = 'created'").fetchone():
                imported = self._import_v1(conn) if version == 0 else None
                conn.execute("INSERT INTO meta (key, value) VALUES ('created', ?)",
                             (json.dumps({"time": now_stamp(), "imported": imported}),))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

    def _import_v1(self, conn: sqlite3.Connection) -> dict | None:
        tasks, lines = read_v1(self.dir)
        if not tasks and not lines:
            return None
        import_into(conn, tasks, lines)
        msg = {"from": str(self.dir), "tasks": len(tasks), "events": len(lines)}
        print(f"magictodo: new database {self.db_path}: imported {msg['tasks']} tasks and "
              f"{msg['events']} events from {self.dir}", file=sys.stderr)
        return msg

    @contextlib.contextmanager
    def _reader(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:   # inside a write transaction: see its changes
            yield conn
            return
        conn = self._open()
        try:
            yield conn
        finally:
            conn.close()

    @contextlib.contextmanager
    def write(self):
        """A write transaction (BEGIN IMMEDIATE), re-entrant per thread: nested = SAVEPOINT.
        After the outermost COMMIT, task changes are exported and announced."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            name = f"sp{self._local.depth}"
            self._local.depth += 1
            conn.execute(f"SAVEPOINT {name}")
            try:
                yield conn
            except BaseException:
                conn.execute(f"ROLLBACK TO {name}")
                conn.execute(f"RELEASE {name}")
                self._local.pending_tasks = None
                raise
            else:
                conn.execute(f"RELEASE {name}")
            finally:
                self._local.depth -= 1
            return
        conn = self._open()
        self._local.conn, self._local.depth, self._local.tasks_changed = conn, 0, False
        self._local.pending_tasks = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            changed = self._local.tasks_changed
            if self._local.pending_tasks is not None:   # only what committed may be cached
                self._tasks_cache = self._local.pending_tasks
        finally:
            self._local.conn = self._local.pending_tasks = None
            conn.close()
        if changed:
            self.after_change()

    # --- reading -------------------------------------------------------------------

    def _task_json(self, rows) -> list[str]:
        """json.dumps(row_to_task(row)) of each row, through the row cache. json.loads of one
        gives a fresh dict equal to row_to_task(row), key order included, at a third of the cost."""
        cache, out = self._row_json, []
        for r in rows:
            k = tuple(r)
            s = cache.get(k)
            if s is None:
                s = cache[k] = json.dumps(row_to_task(r), ensure_ascii=False)
            out.append(s)
        if len(cache) > 2 * len(rows) + 256:   # drop rows that changed since: keep only these
            self._row_json = {tuple(r): s for r, s in zip(rows, out)}
        return out

    def _tasks_ver(self, conn: sqlite3.Connection) -> tuple:
        """What _tasks_cache is keyed by: tasks_rev (every task commit bumps it), the row count and
        top rowid, and the file (a database made again at the same path starts over)."""
        r = conn.execute("SELECT (SELECT value FROM meta WHERE key = 'tasks_rev'), count(*), max(rowid) "
                         "FROM tasks").fetchone()
        st = self.db_path.stat()
        return (r[0], r[1], r[2], st.st_ino, st.st_dev)

    def _task_rows(self, conn: sqlite3.Connection) -> tuple[list, list, dict]:
        """(ids, JSON strings, {JSON: dict}) of every tasks row in rowid order. The rows are read
        only when the version moved (MTD-pw99pi: ~0.1 s a write otherwise). Inside a write
        transaction a fresh read is kept only once it commits (write()), so a rolled-back state is
        never reused; outside one, the version and the rows come from one snapshot."""
        in_write = conn is getattr(self._local, "conn", None)
        if not in_write:
            conn.execute("BEGIN")
        try:
            ver = self._tasks_ver(conn)
            c = self._tasks_cache
            if c is not None and c[0] == ver:
                return c[1], c[2], c[3]
            rows = fetch_all(conn, "SELECT * FROM tasks ORDER BY rowid")
        finally:
            if not in_write:
                conn.execute("COMMIT")
        strs = self._task_json(rows)
        old = c[3] if c is not None else {}
        entry = (ver, [r["id"] for r in rows], strs, {s: old.get(s) or json.loads(s) for s in strs})
        if in_write:
            self._local.pending_tasks = entry
        else:
            self._tasks_cache = entry
        return entry[1], entry[2], entry[3]

    def _load_tasks(self, conn: sqlite3.Connection) -> tuple[dict, dict]:
        """({id: task}, {id: its JSON as loaded}) of every tasks row; fresh dicts each call."""
        ids, strs, _ = self._task_rows(conn)
        return {i: json.loads(s) for i, s in zip(ids, strs)}, dict(zip(ids, strs))

    def read(self) -> dict:
        with self._reader() as conn:
            return self._load_tasks(conn)[0]

    def subtree(self, tid: str) -> dict | None:
        """{id: task} of task `tid` and all its descendants (a tasks-dict that `children`, `descendants`
        work on for that part), or None when there is no such id. One indexed query, not read()."""
        with self._reader() as conn:
            rows = conn.execute(
                "WITH RECURSIVE sub(id) AS (SELECT id FROM tasks WHERE id = ? UNION "
                "SELECT t.id FROM tasks t JOIN sub ON t.parent = sub.id) "
                "SELECT t.* FROM tasks t JOIN sub ON t.id = sub.id ORDER BY t.rowid", (tid,)).fetchall()
        return {r["id"]: row_to_task(r) for r in rows} or None

    def events(self, task: str | None = None) -> list[dict]:
        with self._reader() as conn:
            if task:
                rows = fetch_all(conn, "SELECT e.body FROM events e JOIN event_tasks t ON t.seq = e.seq "
                                          "WHERE t.task = ? ORDER BY e.seq", (task,))
            else:
                rows = fetch_all(conn, "SELECT body FROM events ORDER BY seq")
            return [json.loads(r[0]) for r in rows]

    def version(self) -> str:
        """Changes whenever a task transaction commits (the server's ETag)."""
        with self._reader() as conn:
            r = conn.execute("SELECT value FROM meta WHERE key = 'tasks_rev'").fetchone()
        return r[0] if r else "0"

    # --- writing tasks ---------------------------------------------------------------

    @contextlib.contextmanager
    def transaction(self, source: str):
        if source not in SOURCES:
            raise TodoError(f"unknown source {source!r}; one of {', '.join(SOURCES)}")
        with self.write() as conn:
            ids, strs, parsed = self._task_rows(conn)
            before = dict(zip(ids, strs))
            txn = Txn({i: json.loads(s) for i, s in zip(ids, strs)}, source)
            yield txn
            if txn._changes:
                raise RuntimeError("transaction ended with changes not emitted as an event")
            if not txn.events:
                return
            written = []
            for tid, t in txn.tasks.items():
                b = before.get(tid)
                if b is not None and t == parsed[b]:   # untouched: a dict compare, not a dumps of every task
                    continue
                # Same dumps as _task_json, so a task changed and changed back matches byte for byte.
                # A changed key order alone (a field deleted and set again) just rewrites an equal row.
                if b != json.dumps(t, ensure_ascii=False):
                    conn.execute(UPSERT_TASK, task_to_row(t))
                    written.append(tid)
            for ev in txn.events:
                insert_event(conn, ev)
            bump_tasks(conn)
            self._local.tasks_changed = True
            # What the next read would find, from the rows as written (column types and key order as
            # a read gives them); new rows come last, in the order they were inserted.
            now = dict(before)
            for i in range(0, len(written), 500):
                part = written[i:i + 500]
                for r in conn.execute(f"SELECT * FROM tasks WHERE id IN ({','.join('?' * len(part))})", part):
                    now[r["id"]] = json.dumps(row_to_task(r), ensure_ascii=False)
            after = [*ids, *(tid for tid in written if tid not in before)]
            new_strs = [now[i] for i in after]
            self._local.pending_tasks = (self._tasks_ver(conn), after, new_strs,
                                         {s: parsed.get(s) or json.loads(s) for s in new_strs})

    # --- client ops: offline writes replayed by the app (server.py) ---------------

    def client_op(self, op: str) -> tuple[int, bytes] | None:
        """(status, body) of a write already answered under this op id, or None."""
        with self._reader() as conn:
            r = conn.execute("SELECT status, body FROM client_ops WHERE id = ?", (op,)).fetchone()
        return (r[0], r[1].encode()) if r else None

    def save_client_op(self, op: str, status: int, body: bytes) -> None:
        import datetime as dt
        cutoff = (dt.datetime.now().astimezone() - dt.timedelta(days=CLIENT_OP_DAYS)).isoformat(timespec="seconds")
        with self.write() as conn:
            conn.execute("DELETE FROM client_ops WHERE time < ?", (cutoff,))
            conn.execute("INSERT OR REPLACE INTO client_ops (id, time, status, body) VALUES (?, ?, ?, ?)",
                         (op, now_stamp(), status, body.decode("utf-8", "replace")))

    # --- Claude runs (dispatch.py) ------------------------------------------------

    def runs(self, task: str | None = None) -> dict:
        """{cycle key: run record}, oldest first; only `task`'s when given (runs_task index)."""
        q, args = "SELECT key, body, seen FROM runs", ()
        if task:
            q, args = q + " WHERE task = ?", (task,)
        with self._reader() as conn:
            return {r["key"]: with_seen(r) for r in fetch_all(conn, q + " ORDER BY coalesce(started, ''), id", args)}

    def set_seen(self, task: str, seen: bool) -> str | None:
        """Mark the task's newest finished run seen now (or unseen). Returns its key, or None when
        the task has no finished run. Bumps the run's rev so /api/events sends it."""
        with self.write() as conn:
            row = conn.execute("SELECT key FROM runs WHERE task = ? AND job IS NULL AND status NOT IN "
                               "('running', 'finishing') ORDER BY coalesce(started, '') DESC, id DESC LIMIT 1",
                               (task,)).fetchone()
            if not row:
                return None
            conn.execute("UPDATE runs SET seen = ?, rev = ? WHERE key = ?",
                         (now_stamp() if seen else None, bump_live(conn), row["key"]))
            return row["key"]

    def dispatch_meta(self, name: str, default=None):
        """One part of the dispatch state other than the runs (state[name], e.g. "intake"), read only."""
        with self._reader() as conn:
            r = conn.execute("SELECT value FROM meta WHERE key = ?", (f"dispatch.{name}",)).fetchone()
        return json.loads(r["value"]) if r else default

    @contextlib.contextmanager
    def dispatch_state(self):
        """Read-modify-write of the dispatch state in one write transaction. Yields
        box = {"state": {"runs": {key: record}, "cap_noted": ...}}; changed runs are written
        back at the end. Set box["state"] = None to write nothing."""
        # Read every run body BEFORE taking the write lock (MTD-yqqzb5: 5k runs cost ~170 ms of parse,
        # and every server write queues at BEGIN IMMEDIATE behind it). Inside the lock only the runs whose
        # rev moved since (or that are new) are read again; the order query returns keys and revs only.
        with self._reader() as rconn:
            pre = {r["key"]: (r["rev"], r["body"]) for r in fetch_all(
                rconn, "SELECT key, rev, body FROM runs ORDER BY coalesce(started, ''), id")}
        pre_recs = {k: (rev, json.loads(b), json.loads(b)) for k, (rev, b) in pre.items()}
        del pre
        with self.write() as conn:
            order = fetch_all(conn, "SELECT key, rev FROM runs ORDER BY coalesce(started, ''), id")
            stale = [k for k, rev in order if k not in pre_recs or pre_recs[k][0] != rev]
            fresh = {}
            for i in range(0, len(stale), 500):
                part = stale[i:i + 500]
                for k, b in fetch_all(conn, f"SELECT key, body FROM runs WHERE key IN ({','.join('?' * len(part))})", part):
                    fresh[k] = (json.loads(b), json.loads(b))
            runs, runs_before = {}, {}
            for k, _rev in order:
                cur, old = fresh[k] if k in fresh else pre_recs[k][1:]
                runs[k], runs_before[k] = cur, old
            state = {"runs": runs}
            for r in conn.execute("SELECT key, value FROM meta WHERE key LIKE 'dispatch.%'"):
                state[r["key"][len("dispatch."):]] = json.loads(r["value"])
            before = {k: v for k, v in state.items() if k != "runs"}
            before = {**copy.deepcopy(before), "runs": runs_before}
            box = {"state": state}
            yield box
            if box["state"] is None:
                return
            for key, rec in box["state"]["runs"].items():
                if before["runs"].get(key) != rec:
                    save_run(conn, key, rec)
                    old = before["runs"].get(key) or {}
                    if old.get("status") in ("running", "finishing") and rec["status"] not in ("running", "finishing"):
                        conn.execute("UPDATE runs SET seen = NULL WHERE key = ?", (key,))   # finished again (a reply): unread
            for k, v in box["state"].items():
                if k != "runs" and before.get(k) != v:
                    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) "
                                 "DO UPDATE SET value = excluded.value", (f"dispatch.{k}", json.dumps(v)))

    # --- live activity of Claude runs (steps; dispatch.py writes, /api/events reads) ----

    def add_step(self, task: str, run: str, kind: str, summary: str = "", data: dict | None = None,
                 turn: int = 0, job: str | None = None) -> dict:
        if job is None and task.startswith("job:"):   # a job run's steps are filed under job:NAME
            job = task[4:]
        with self.write() as conn:
            rev = bump_live(conn)
            sid = conn.execute("INSERT INTO steps (rev, task, run, turn, time, kind, summary, data, job) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (rev, task, run, turn, now_stamp(), kind, summary[:300],
                                json.dumps(data or {}, ensure_ascii=False), job)).lastrowid
            return step_dict(conn.execute("SELECT * FROM steps WHERE id = ?", (sid,)).fetchone())

    def update_step(self, step_id: int, data: dict, summary: str | None = None) -> dict | None:
        """Merge `data` into a step's data (a tool step gets its result) and bump its rev;
        `summary` replaces its line."""
        with self.write() as conn:
            row = conn.execute("SELECT data, summary FROM steps WHERE id = ?", (step_id,)).fetchone()
            if row is None:
                return None
            merged = {**json.loads(row["data"]), **data}
            conn.execute("UPDATE steps SET data = ?, summary = ?, rev = ? WHERE id = ?",
                         (json.dumps(merged, ensure_ascii=False),
                          row["summary"] if summary is None else summary[:300], bump_live(conn), step_id))
            return step_dict(conn.execute("SELECT * FROM steps WHERE id = ?", (step_id,)).fetchone())

    def steps(self, task: str | None = None, after: int = 0, since_rev: int = 0,
              run: str | None = None) -> list[dict]:
        """Steps in order of id: of one task (or run), with id > after, written after since_rev."""
        q, args = "SELECT * FROM steps WHERE id > ? AND rev > ?", [after, since_rev]
        if task:
            q, args = q + " AND task = ?", [*args, task]
        if run:
            q, args = q + " AND run = ?", [*args, run]
        with self._reader() as conn:
            return [step_dict(r) for r in fetch_all(conn, q + " ORDER BY id", args)]

    def add_artifact(self, task: str, run: str, kind: str, target: str, label: str = "",
                     attached: bool = False) -> dict:
        """Record a deliverable (artifacts.record validates it first), or with `attached` a file
        Alex attached (attachments.py). Re-adding the same target to a task updates its label and run."""
        with self.write() as conn:
            conn.execute("INSERT INTO artifacts (task, run, kind, target, label, time, attached) VALUES (?, ?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT(task, target) DO UPDATE SET run = excluded.run, "
                         "label = CASE WHEN excluded.label != '' THEN excluded.label ELSE label END",
                         (task, run, kind, target, label[:200], now_stamp(), int(attached)))
            bump_live(conn)   # so the app's watched pages refetch
            bump_tasks(conn)  # task rows carry a count of them (server.py list_tasks)
            return dict(conn.execute("SELECT * FROM artifacts WHERE task = ? AND target = ?",
                                     (task, target)).fetchone())

    def artifacts(self, task: str | None = None, tasks=None) -> list[dict]:
        """All artifacts, or those of `task`, or of any task id in `tasks`; oldest first."""
        with self._reader() as conn:
            q, args = "SELECT * FROM artifacts", []
            if task:
                q, args = q + " WHERE task = ?", [task]
            elif tasks is not None:
                tasks = list(tasks)
                q, args = q + f" WHERE task IN ({','.join('?' * len(tasks))})", tasks
            return [dict(r) for r in fetch_all(conn, q + " ORDER BY id", args)]

    def recent_artifacts(self, limit: int = 200) -> tuple[list[dict], bool]:
        """Claude's deliverables everywhere (not Alex's attachments), newest first, and whether there are more."""
        with self._reader() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM artifacts WHERE attached = 0 ORDER BY time DESC, id DESC LIMIT ?",
                                                  (limit + 1,))]
        return rows[:limit], len(rows) > limit

    def artifact(self, aid: int) -> dict | None:
        with self._reader() as conn:
            r = conn.execute("SELECT * FROM artifacts WHERE id = ?", (aid,)).fetchone()
            return dict(r) if r else None

    def erase(self, ids) -> int:
        """Erase incognito chats (store-level erase_tasks, inside the caller's transaction if any).
        Refuses anything that is not one. Re-exports: the data/ copies never held them, but the
        .db copy is rewritten from the scrubbed database."""
        ids = list(ids)
        with self.write() as conn:
            inc = set(incognito_ids(conn))
            bad = [t for t in ids if t not in inc]
            if bad:
                raise TodoError(f"not an incognito chat: {', '.join(bad)}")
            n = erase_tasks(conn, ids)
            bump_live(conn)
            bump_tasks(conn)
            self._local.tasks_changed = True
        return n

    def checkpoint(self) -> None:
        """Fold the WAL into the database and truncate it (after an erase, so the old pages go).
        Best effort: a reader holding a snapshot makes it a no-op until the next one."""
        conn = self._open()
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()

    def remove_artifact(self, aid: int) -> bool:
        with self.write() as conn:
            n = conn.execute("DELETE FROM artifacts WHERE id = ?", (aid,)).rowcount
            bump_live(conn)
            bump_tasks(conn)
            return bool(n)

    def artifact_counts(self) -> dict[str, int]:
        """{task id: number of artifacts filed under it}."""
        with self._reader() as conn:
            return {r[0]: r[1] for r in fetch_all(conn, "SELECT task, count(*) FROM artifacts GROUP BY task")}

    def modified_times(self) -> dict[str, str]:
        """{task id: time of the last event that touched it} (the app's "date modified" sort)."""
        with self._reader() as conn:
            return {r[0]: r[1] for r in fetch_all(
                conn, "SELECT et.task, max(e.time) FROM event_tasks et JOIN events e ON e.seq = et.seq GROUP BY et.task")}

    def run_costs(self) -> dict[str, float]:
        """{task id: API-equivalent USD of all its Claude runs, replies included} (runner api_equiv_usd)."""
        with self._reader() as conn:
            return {r[0]: r[1] for r in fetch_all(
                conn, "SELECT task, sum(coalesce(json_extract(body, '$.api_equiv_usd'), 0)) FROM runs GROUP BY task")
                if r[1]}

    def repair_run_costs(self, costs: dict[str, float]) -> list[tuple[str, float | None, float]]:
        """Set each run's api_equiv_usd to `costs[key]` (metrics.run_costs: the own cost of its calls). Runs
        written before MTD-k75sc1 summed claude's total_cost_usd, which on --resume is the session's running
        total, so replies and status resumes counted earlier turns again (MTD-ngj6kn). Runs not in `costs`
        are left alone. Idempotent. Returns [(key, old, new)] of the runs changed."""
        changed = []
        with self.dispatch_state() as box:
            for key, rec in box["state"]["runs"].items():
                new = costs.get(key)
                if new is None:
                    continue
                new, old = round(new, 6), rec.get("api_equiv_usd")
                if old is None or abs(old - new) > 1e-6:
                    rec["api_equiv_usd"] = new
                    changed.append((key, old, new))
        return changed

    def set_artifact_drive(self, aid: int, drive_id: str) -> None:
        with self.write() as conn:
            conn.execute("UPDATE artifacts SET drive_id = ? WHERE id = ?", (drive_id, aid))
            bump_live(conn)

    def step_counts(self, task: str | None = None) -> dict:
        """{run key: number of steps}; of one task's runs when `task` is given (steps_task index)."""
        q, args = "SELECT run, count(*) FROM steps", ()
        if task:
            q, args = q + " WHERE task = ?", (task,)
        with self._reader() as conn:
            return {r[0]: r[1] for r in fetch_all(conn, q + " GROUP BY run", args)}

    def runs_since(self, rev: int) -> list[tuple[str, int, dict]]:
        """[(key, rev, run record)] of runs written after live rev `rev`, in rev order."""
        with self._reader() as conn:
            return [(r["key"], r["rev"], with_seen(r))
                    for r in fetch_all(conn, "SELECT key, rev, body, seen FROM runs WHERE rev > ? ORDER BY rev", (rev,))]

    def last_steps(self, task: str | None = None) -> dict:
        """{run key: its newest step}, a coordinator review step aside (MTD-hw6kd1: it is not
        what Claude is doing, so it is never the run's live line); of one task's runs when `task`
        is given (steps_task index; the full GROUP BY over every step is ~0.2 s)."""
        where, args = "", ()
        if task:
            where, args = "task = ? AND ", (task,)
        with self._reader() as conn:
            return {r["run"]: step_dict(r) for r in fetch_all(
                conn, "SELECT s.* FROM steps s JOIN (SELECT run, max(id) AS id FROM steps "
                f"WHERE {where}json_extract(data, '$.review') IS NULL GROUP BY run) m ON m.id = s.id", args)}

    def cursor(self) -> tuple[int, int]:
        """(live_rev, last event seq): where /api/events starts from."""
        with self._reader() as conn:
            r = conn.execute("SELECT value FROM meta WHERE key = 'live_rev'").fetchone()
            seq = conn.execute("SELECT coalesce(max(seq), 0) FROM events").fetchone()[0]
        return (int(r[0]) if r else 0), seq

    def changed_since(self, seq: int) -> tuple[int, list[str]]:
        """(last event seq, ids of the tasks events after `seq` touched)."""
        with self._reader() as conn:
            rows = conn.execute("SELECT DISTINCT e.seq, t.task FROM events e JOIN event_tasks t "
                                "ON t.seq = e.seq WHERE e.seq > ? ORDER BY e.seq", (seq,)).fetchall()
            last = conn.execute("SELECT coalesce(max(seq), 0) FROM events").fetchone()[0]
        ids = list(dict.fromkeys(r[1] for r in rows))
        return max(last, seq), ids

    def poke(self) -> None:
        """Touch the change stamp, so todo-dispatch.path runs a poll (a reply was queued)."""
        try:
            self.changed_path.write_text(now_stamp() + "\n")
        except OSError as e:
            print(f"magictodo: could not touch {self.changed_path}: {e}", file=sys.stderr)

    # --- export to Drive -------------------------------------------------------------

    def after_change(self) -> None:
        """Export to the data dir and touch the change stamp. Never fails the write that
        triggered it: the next change (or todo-snapshot) exports again. After defer_exports()
        the export runs in the background and the write returns at once."""
        if self._export_due is not None:
            self._export_due.set()
        else:
            self._export_logged()
        try:
            self.changed_path.write_text(now_stamp() + "\n")
        except OSError as e:
            print(f"magictodo: could not touch {self.changed_path}: {e}", file=sys.stderr)

    def _export_logged(self) -> None:
        try:
            self.export()
        except Exception as e:  # e.g. Drive folder briefly unavailable
            print(f"magictodo: export to {self.dir} failed: {type(e).__name__}: {e}", file=sys.stderr)

    def defer_exports(self, settle: float = EXPORT_SETTLE) -> None:
        """Export from one background thread instead of inside each write (todo-server, MTD-pw99pi:
        the export held every POST for ~0.6 s). Writes in a burst share one export, `settle`
        seconds after the first; data/ lags the database by about that much. Pending work is
        flushed at exit; if the process dies first, the next change (or todo-backup) exports."""
        if self._export_due is not None:
            return
        due = self._export_due = threading.Event()

        def loop() -> None:
            while True:
                due.wait()
                time.sleep(settle)
                due.clear()
                self._export_logged()

        threading.Thread(target=loop, name="todo-export", daemon=True).start()
        atexit.register(self.flush_exports)

    def flush_exports(self) -> None:
        """Run a pending deferred export now (at exit, and for tests)."""
        if self._export_due is not None and self._export_due.is_set():
            self._export_due.clear()
            self._export_logged()

    def dump(self) -> tuple[list[dict], list[tuple[int, str]]]:
        """(tasks, [(seq, event line)]) read in one consistent snapshot."""
        with self._reader() as conn:
            own = conn is not getattr(self._local, "conn", None)
            if own:
                conn.execute("BEGIN")
            # An incognito chat (chat.py) never leaves the live database: not in data/, not in a snapshot.
            tasks = [row_to_task(r) for r in fetch_all(conn, f"SELECT * FROM tasks WHERE NOT {INCOGNITO} ORDER BY rowid")]
            events = [(r[0], r[1]) for r in fetch_all(
                conn, f"SELECT seq, body FROM events WHERE seq NOT IN (SELECT seq FROM event_tasks WHERE task IN "
                f"(SELECT id FROM tasks WHERE {INCOGNITO})) ORDER BY seq")]
            if own:
                conn.execute("COMMIT")
        return tasks, events

    def render_jobs(self) -> bytes:
        """data/jobs.json: the registry (jobs, follow-ups, acknowledged input), for reading in Drive."""
        with self._reader() as conn:
            out = {"version": 1}
            for table, order in (("jobs", "name"), ("job_due", "id"), ("job_seen", "job, kind, key")):
                out[table] = [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]
        return (json.dumps(out, indent=1, ensure_ascii=False) + "\n").encode()

    def render_views(self) -> bytes:
        """data/views.json: the saved views, in display order."""
        return (json.dumps({"version": 1, "views": self.views()}, indent=1, ensure_ascii=False) + "\n").encode()

    def views(self) -> list[dict]:
        """The saved views, in display order (savedviews.py)."""
        with self._reader() as conn:
            return [_view(r) for r in conn.execute(
                "SELECT name, query, layout, sort, pinned, position, updated, slug, key, icon, sections, "
                "group_by, header, badge, builtin FROM saved_views ORDER BY position, name")]

    STATE_COLS = ("path", "body", "updated_at", "run", "task", "node", "cost", "pending", "error", "error_at")

    def states(self) -> dict[str, dict]:
        """Every project's State doc row (projstate.py), by path; `pending` decoded."""
        with self._reader() as conn:
            rows = conn.execute(f"SELECT {', '.join(self.STATE_COLS)} FROM project_state ORDER BY path").fetchall()
        return {r["path"]: {**dict(r), "pending": json.loads(r["pending"] or "[]")} for r in rows}

    def render_states(self) -> bytes:
        """data/states.json: each project's State doc, for reading in Drive."""
        out = [{k: v for k, v in r.items() if k != "pending"} | {"pending": len(r["pending"])}
               for r in self.states().values()]
        return (json.dumps({"version": 1, "states": out}, indent=1, ensure_ascii=False) + "\n").encode()

    def ref_rows(self) -> list[dict]:
        """Every ref_state row (refs.py), newest change first, `state` decoded."""
        with self._reader() as conn:
            rows = conn.execute("SELECT ref, scope, hidden, state, updated FROM ref_state "
                                "ORDER BY updated DESC, ref, scope").fetchall()
        return [{"ref": r["ref"], "scope": r["scope"], "hidden": bool(r["hidden"]),
                 "state": json.loads(r["state"] or "{}"), "updated": r["updated"]} for r in rows]

    def refs_rev(self) -> str:
        """Changes whenever a ref's state does (the live stream's `refs` event)."""
        with self._reader() as conn:
            r = conn.execute("SELECT value FROM meta WHERE key = 'refs_rev'").fetchone()
        return r[0] if r else "0"

    def render_refs(self) -> bytes:
        """data/refs.json: the per-ref state (hidden items and the like), for reading in Drive."""
        return (json.dumps({"version": 1, "refs": self.ref_rows()}, indent=1, ensure_ascii=False) + "\n").encode()

    def views_rev(self) -> str:
        """Changes whenever a view does (the live stream's `views` event)."""
        with self._reader() as conn:
            r = conn.execute("SELECT value FROM meta WHERE key = 'views_rev'").fetchone()
        return r[0] if r else "0"

    def touch_export(self) -> None:
        """Inside write(): export to data/ after this transaction commits (a registry change)."""
        self._local.tasks_changed = True

    def backup(self, dest: Path, steps: bool = True) -> None:
        """A consistent copy of the database at dest, made with the SQLite backup API.
        steps=False leaves the steps table empty and vacuums the copy: the hourly data/ copy,
        ~70% smaller (MTD-qm4a31); the daily snapshot copy keeps them."""
        dest = Path(dest)
        tmp = dest.with_name("." + dest.name + ".tmp")
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()
        with self._reader() as src:
            out = sqlite3.connect(tmp)
            try:
                src.backup(out)
                erase_tasks(out, incognito_ids(out))   # incognito chats stay out of every copy
                if not steps:
                    out.execute("DELETE FROM steps")
                out.commit()
                if not steps:
                    out.execute("VACUUM")
            finally:
                out.close()
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)

    def trim_steps(self, keep_days: int = STEP_KEEP_DAYS, now: dt.datetime | None = None) -> int:
        """Shrink the data of tool/thinking/text steps older than keep_days (MTD-qm4a31): each
        whole row is first appended to steps-archive/steps-YYYY-MM.jsonl.gz beside the database
        (outside Drive, in borg), then its data keeps only small values (flags, tool name, file),
        long strings cut to STEP_TRIM_CHARS, and `"trimmed": true`. The summary line stays.
        Vacuums when a quarter of the file is free. Returns how many steps were trimmed."""
        cutoff = now_stamp((now or dt.datetime.now()) - dt.timedelta(days=keep_days))
        kinds = ",".join("?" * len(STEP_TRIM_KINDS))
        archive = self.db_path.parent / "steps-archive"
        with self.write() as conn:
            rows = conn.execute(
                f"SELECT id, task, run, turn, time, kind, summary, data, job FROM steps "
                f"WHERE time < ? AND kind IN ({kinds}) AND json_extract(data, '$.trimmed') IS NULL "
                f"ORDER BY id", (cutoff, *STEP_TRIM_KINDS)).fetchall()
            if not rows:
                return 0
            by_month: dict[str, list] = {}
            for r in rows:
                by_month.setdefault(r["time"][:7], []).append(r)
            archive.mkdir(parents=True, exist_ok=True)
            for month, rs in by_month.items():   # archived (and fsynced) before the data goes
                body = b"".join(json.dumps({k: r[k] for k in r.keys()}, ensure_ascii=False).encode() + b"\n"
                                for r in rs)
                path = archive / f"steps-{month}.jsonl.gz"
                with open(path, "ab") as fh:   # gzip members concatenate: zcat reads them all
                    fh.write(gzip.compress(body))
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(path, 0o600)
            conn.executemany("UPDATE steps SET data = ? WHERE id = ?",
                             [(json.dumps(trim_step_data(json.loads(r["data"])), ensure_ascii=False), r["id"])
                              for r in rows])
        with self._reader() as conn:
            free, total = (conn.execute(f"PRAGMA {p}").fetchone()[0] for p in ("freelist_count", "page_count"))
        if total and free / total > 0.25:
            c = sqlite3.connect(self.db_path, timeout=30)
            try:
                c.execute("VACUUM")
            finally:
                c.close()
        return len(rows)

    def db_stamp(self) -> str:
        """Changes whenever the database file does: the mtimes and sizes of todo.db and its WAL
        (every commit writes the WAL; a checkpoint writes todo.db). Tells backup_due() whether
        the .db copy is stale without opening the database."""
        parts = []
        for p in (self.db_path, self.db_path.with_name(self.db_path.name + "-wal")):
            with contextlib.suppress(FileNotFoundError):
                st = p.stat()
                parts.append(f"{st.st_mtime_ns}:{st.st_size}")
        return "/".join(parts)

    def _export_read(self, after: int | None) -> tuple[bytes, list[tuple[int, str]], int]:
        """(tasks.json bytes, [(seq, event line)] after `after` (all when None), last exported
        seq) in one read snapshot, incognito chats left out as in dump(). tasks.json is the
        bytes render_tasks would give, built from cached per-row chunks."""
        with self._reader() as conn:
            own = conn is not getattr(self._local, "conn", None)
            if own:
                conn.execute("BEGIN")
            rows = fetch_all(conn, f"SELECT * FROM tasks WHERE NOT {INCOGNITO} ORDER BY rowid")
            visible = (f"seq NOT IN (SELECT seq FROM event_tasks WHERE task IN "
                       f"(SELECT id FROM tasks WHERE {INCOGNITO}))")
            last = conn.execute(f"SELECT coalesce(max(seq), 0) FROM events WHERE {visible}").fetchone()[0]
            events = [(r[0], r[1]) for r in fetch_all(
                conn, f"SELECT seq, body FROM events WHERE seq > ? AND {visible} ORDER BY seq",
                (-1 if after is None else after,))]
        cache, chunks = self._row_chunk, []
        for r in rows:
            k = tuple(r)
            c = cache.get(k)
            if c is None:
                c = cache[k] = task_chunk(row_to_task(r))
            chunks.append(c)
        if len(cache) > 2 * len(rows) + 256:
            self._row_chunk = {tuple(r): c for r, c in zip(rows, chunks)}
        return render_chunks(chunks), events, last

    def export(self, dest: Path | None = None, backup: bool = False) -> None:
        """Write tasks.json + events.jsonl (v1 formats) and the other JSON exports into dest
        (default: this store's data dir), leaving a file whose bytes did not change alone (so
        Insync has nothing to upload). events.jsonl is appended to when it still holds exactly
        what was exported last time, else rewritten. The .db copy is made when dest has none,
        or with backup=True when the database changed since the last copy (todo-backup.timer,
        todo-snapshot); never on every change (MTD-jfuy25)."""
        dest = Path(dest) if dest else self.dir
        dest.mkdir(parents=True, exist_ok=True)
        state_path = dest / ".export.json"
        with open(dest / ".export.lock", "a+") as lockf:
            fcntl.flock(lockf, fcntl.LOCK_EX)
            ev_path = dest / "events.jsonl"
            try:
                st = json.loads(state_path.read_text())
            except (OSError, ValueError):
                st = {}
            size = ev_path.stat().st_size if ev_path.exists() else -1
            same = st.get("db") == str(self.db_path) and st.get("size") == size and "seq" in st
            # Read only the events after the last export when the file can be appended to
            # (MTD-pw99pi); tasks and events in one consistent snapshot, as dump() does.
            tasks_bytes, events, last = self._export_read(st["seq"] if same else None)
            write_if_changed(dest / "tasks.json", tasks_bytes)
            write_if_changed(dest / "jobs.json", self.render_jobs())
            write_if_changed(dest / "views.json", self.render_views())
            write_if_changed(dest / "states.json", self.render_states())
            write_if_changed(dest / "refs.json", self.render_refs())
            if same and st["seq"] <= last:
                new = [b for s, b in events if s > st["seq"]]
                if new:
                    with open(ev_path, "ab") as fh:
                        fh.write(render_events(new))
                        fh.flush()
                        os.fsync(fh.fileno())
            else:
                if same:   # read only a tail, but the file is ahead of this database: rewrite it all
                    _, events, last = self._export_read(None)
                write_atomic(ev_path, render_events([b for _, b in events]))
            size = ev_path.stat().st_size
            stamp = st.get("backup") if st.get("db") == str(self.db_path) else None
            copy_path = dest / BACKUP_NAME
            if not copy_path.exists() or (backup and stamp != self.db_stamp()):
                stamp = self.db_stamp()   # taken before the copy: a write during it makes the next one due
                self.backup(copy_path, steps=False)   # step logs only in the daily snapshot copy
            write_if_changed(state_path, json.dumps(
                {"db": str(self.db_path), "seq": last, "size": size, "backup": stamp}).encode(), 0o644)


# SQL: whether a tasks row is an incognito chat (chat.py, docs/chat.md "Incognito").
INCOGNITO = "coalesce(json_extract(extra, '$.chat.incognito'), 0)"


def incognito_ids(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute(f"SELECT id FROM tasks WHERE {INCOGNITO}")]


def erase_tasks(conn: sqlite3.Connection, ids) -> int:
    """Delete every row about these tasks: the task, each event that touched it, its steps, runs
    and artifacts. secure_delete zeroes the freed pages. For incognito chats only (chat.purge and
    the copies in backup()); a real task is never deleted. Returns how many tasks went."""
    ids = list(ids)
    if not ids:
        return 0
    conn.execute("PRAGMA secure_delete = ON")
    n = 0
    for tid in ids:
        seqs = [(r[0],) for r in conn.execute("SELECT seq FROM event_tasks WHERE task = ?", (tid,))]
        conn.executemany("DELETE FROM event_tasks WHERE seq = ?", seqs)
        conn.executemany("DELETE FROM events WHERE seq = ?", seqs)
        for table in ("steps", "runs", "artifacts"):
            conn.execute(f"DELETE FROM {table} WHERE task = ?", (tid,))
        n += conn.execute("DELETE FROM tasks WHERE id = ?", (tid,)).rowcount
    return n


def bump_tasks(conn: sqlite3.Connection) -> None:
    """Next value of meta tasks_rev, the task list's ETag (inside the caller's write transaction)."""
    conn.execute("INSERT INTO meta (key, value) VALUES ('tasks_rev', '1') ON CONFLICT(key) "
                 "DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)")


def bump_live(conn: sqlite3.Connection) -> int:
    """Next value of meta live_rev (inside the caller's write transaction)."""
    conn.execute("INSERT INTO meta (key, value) VALUES ('live_rev', '1') ON CONFLICT(key) "
                 "DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)")
    return int(conn.execute("SELECT value FROM meta WHERE key = 'live_rev'").fetchone()[0])


def trim_step_data(data: dict) -> dict:
    """A step's data without its bulk (Store.trim_steps): flags, numbers and short strings stay,
    long strings are cut to STEP_TRIM_CHARS, lists and dicts bigger than that are dropped."""
    out = {}
    for k, v in data.items():
        if isinstance(v, str):
            out[k] = v if len(v) <= STEP_TRIM_CHARS else v[:STEP_TRIM_CHARS] + "\u2026"
        elif not isinstance(v, (dict, list)) or len(json.dumps(v, ensure_ascii=False)) <= STEP_TRIM_CHARS:
            out[k] = v
    out["trimmed"] = True
    return out


def step_dict(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "rev": row["rev"], "task": row["task"], "run": row["run"],
            "turn": row["turn"], "time": row["time"], "kind": row["kind"], "summary": row["summary"],
            "data": json.loads(row["data"])}


def with_seen(row: sqlite3.Row) -> dict:
    """A run record with its `seen` time (a column, so dispatch's read-modify-write never loses it)."""
    r = json.loads(row["body"])
    r["seen"] = row["seen"]
    return r


def save_run(conn: sqlite3.Connection, key: str, rec: dict) -> None:
    starts = rec.get("starts") or []
    old = conn.execute("SELECT json_extract(body, '$.api_equiv_usd') FROM runs WHERE key = ?", (key,)).fetchone()
    if (old[0] if old else None) != rec.get("api_equiv_usd"):
        bump_tasks(conn)   # GET /api/tasks carries each task's run cost (the app's cost sort)
    conn.execute("INSERT INTO runs (key, task, status, started, finished, body, rev, job) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET task = excluded.task, status = excluded.status, "
                 "started = excluded.started, finished = excluded.finished, body = excluded.body, "
                 "rev = excluded.rev, job = excluded.job",
                 (key, rec["task"], rec["status"], starts[-1] if starts else rec.get("at"), rec.get("finished"),
                  json.dumps(rec, ensure_ascii=False), bump_live(conn), rec.get("job")))


def import_into(conn: sqlite3.Connection, tasks: list[dict], event_lines: list[str]) -> None:
    """Load v1 tasks and event lines into an (empty) database, inside the caller's transaction."""
    for t in tasks:
        conn.execute(UPSERT_TASK, task_to_row(t))
    for line in event_lines:
        insert_event(conn, json.loads(line), line.strip())
