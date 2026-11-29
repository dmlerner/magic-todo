"""The filter language (docs/design-calendar-filters.md section 6.2): parse a query to terms, match tasks.

The same language is implemented in web2/src/lib/query.ts; both run the cases in
tests/cases/query.json (tests/test_query.py, web2/tests/query.test.ts). Change one, change both.

Public API
    parse(q) -> list[dict]          terms: {"neg": bool, "key": str, "values": [str], "raw": str}.
                                    key is one of KEYS or "text" (a text word or phrase; a term with a
                                    known key but a bad value, like `is:foo` or `due:xyz`, is a text term
                                    too, so a typo shows as a text chip and finds nothing).
    Ctx(tasks, today, files=None, runs=None, projects=None)
                                    what matching needs: tasks (id -> task dict), today (date), and
                                    optionally `files`, the ids of tasks that carry attachments or
                                    deliverables (has:files; without it a task's `artifacts` count is used),
                                    and `projects`, project folder -> key (pebble.folder_keys(); the list a
                                    folder belongs to, see list_of). Caches per-query work, so make one per
                                    request and reuse it.
    list_of(ctx, tid) -> str|None   the task's list (UI 20, docs/design-ground-up-ui.md 3.5): its own list
                                    (or the nearest above it), else the project of its folder, else None
                                    (the Inbox). Derived: no stored data says it. `list:` and its alias
                                    `project:` match it; a value with a slash (`list:life/house`) is a
                                    folder and covers its subtree (folder_in, todo 84aj).
    matches(q, ctx, tid) -> bool    q is a query string or the terms from parse().
    select(q, ctx, ids=None) -> set the ids that match (of `ids`, default all tasks).
    names_hidden(q) -> bool         True when the query has an un-negated `is:hidden` term: only then does a task
                                    hidden with Hide (model.out_of_sight) match, unless it waits on Alex
                                    (out_of_sight, docs/design-panes.md 4.5 and F4).
    overrides_base(q) -> bool       True when the query has a status (is:open|done|any|archived) or `who:`
                                    term: the caller then drops its own base (Today's sections, Ready's rule).
    to_string(terms) -> str         the terms back as the text typed (their `raw`).

A task hidden with Hide (or under one) matches only a query with an un-negated `is:hidden`, except while its
Claude run is waiting on Alex or failed: hiding never swallows a question (F4). `is:hidden` is also true for it.
Defaults: with no status term a task must be open and not archived (hidden ones included). Chats
(tasks with a `chat` dict) match only a query with a plain `is:chat` or `is:unread` (a reply Alex
has not read: Catch up and the Claude tab's Unread show it, todo 4v87). Terms are ANDed; `-` negates; a comma inside a value is "or".
"""

from __future__ import annotations

import datetime as dt
import re

from . import dates, model, textmatch

KEYS = ("list", "tag", "who", "p", "is", "due", "done", "created", "every", "est", "under", "project",
        "has", "title", "needs", "start", "kind", "by")
WHO = ("me", "claude", "housekeeper")
PRIORITY = ("high", "low", "none")
IS = ("open", "done", "any", "archived", "active", "hidden", "due", "ready", "blocked", "repeating", "top", "leaf",
      "unread", "running", "queued", "failed", "stopped", "finished", "chat", "snoozed", "question")   # question: a ticket asking Alex (lib/items.ts); never a task
STATUS_IS = ("open", "done", "any", "archived")
RUN_IS = ("unread", "running", "queued", "failed", "stopped", "finished", "chat")   # also name a status: see _drops_base
NEEDS = ("me", "phone", "watch")
KIND = ("task", "ticket", "change", "job", "file")
BY = ("me", "claude")
NEEDS_ALEX = "needs-alex"   # the tag a task waiting on Alex carries (selectors.NEEDS_ALEX)
HAS = ("notes", "subtasks", "files", "capture")   # capture: Alex entered it (app, voice, Keep): model "capture"
_CHECK_DAY = dt.date(2026, 1, 7)   # a Wednesday: any day will do to check that a day word parses
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUM_RE = re.compile(r"^\d+$")
_DAYS = {"d": 1, "w": 7, "m": 30, "y": 365}


# --- parsing ----------------------------------------------------------------------

def _tokens(q: str) -> list[str]:
    """Split on spaces outside double quotes and /regexes/; the quotes and slashes stay in the token.
    A regex token (todo z83k) starts with "/" and runs to a "/" followed by a space or the end."""
    out, cur, inq, inre = [], [], False, False
    i = 0
    while i < len(q):
        ch = q[i]
        i += 1
        if inre:
            cur.append(ch)
            if ch == "\\" and i < len(q):
                cur.append(q[i])
                i += 1
            elif ch == "/" and (i == len(q) or q[i].isspace()):
                inre = False
            continue
        if ch == "/" and not inq and "".join(cur) in ("", "-"):
            cur.append(ch)
            inre = True
            continue
        if ch == '"':
            inq = not inq
        if ch.isspace() and not inq:
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def _unquote_split(s: str, split: bool) -> list[str]:
    """Values of a term: split on commas outside quotes (if `split`), quote marks removed, empties dropped."""
    out, cur, inq = [], [], False
    for ch in s:
        if ch == '"':
            inq = not inq
        elif ch == "," and not inq and split:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [v for v in out if v]


def _valid(key: str, v: str) -> bool:
    lv = v.lower()
    if key == "who":
        return lv in WHO
    if key == "p":
        return lv in PRIORITY
    if key == "is":
        return lv in IS
    if key == "has":
        return lv in HAS
    if key == "needs":
        return lv in NEEDS
    if key == "kind":
        return lv in KIND
    if key == "by":
        return lv in BY
    if key == "start":
        return lv == "due" or _date_range(v, _CHECK_DAY, True, key) is not None
    if key in ("due", "done", "created"):
        return _date_range(v, _CHECK_DAY, key == "due", key) is not None
    if key == "every":
        return _every_range(v) is not None
    if key == "est":
        return _est_range(v) is not None
    return True


def parse(q: str) -> list[dict]:
    terms = []
    for raw in _tokens(q or ""):
        neg = raw.startswith("-") and len(raw) > 1
        body = raw[1:] if neg else raw
        key, values = "text", None
        if body.startswith("/"):
            src = textmatch.regex_source(body)
            if src:
                terms.append({"neg": neg, "key": "regex", "values": [src], "raw": raw})
            continue
        if body.startswith('"'):
            pass
        elif body.startswith("#"):
            key, values = "tag", _unquote_split(body[1:], True)
        else:
            i = body.find(":")
            k = body[:i].lower() if i > 0 else ""
            if k in KEYS:
                key = k
                values = _unquote_split(body[i + 1:], k != "title")
        if values is not None and (not values or not all(_valid(key, v) for v in values)):
            key, values = "text", None
        if values is None:
            key, values = "text", _unquote_split(body, False)
            if not values:
                continue
        terms.append({"neg": neg, "key": key, "values": values, "raw": raw})
    return terms


def to_string(terms: list[dict]) -> str:
    return " ".join(t["raw"] for t in terms)


def _terms(q) -> list[dict]:
    return parse(q) if isinstance(q, str) else q


def _drops_base(t: dict) -> bool:
    """A term that names a status, so the default "open and not archived" no longer applies: is:open|done|any|archived,
    and (not negated) the Claude states is:unread|running|queued|failed|stopped|finished|chat."""
    return t["key"] == "is" and any(v.lower() in STATUS_IS or (not t["neg"] and v.lower() in RUN_IS) for v in t["values"])


def overrides_base(q) -> bool:
    return any(t["key"] == "who" or _drops_base(t) for t in _terms(q))


# --- days, intervals, ranges --------------------------------------------------------

def _shift(d: dt.date, interval: str, sign: int) -> dt.date:
    every = dates.parse_interval(interval)
    n, unit = int(every[:-1]) * sign, every[-1]
    if unit == "d":
        return d + dt.timedelta(days=n)
    if unit == "w":
        return d + dt.timedelta(weeks=n)
    return dates.add_months(d, n if unit == "m" else 12 * n)


def _weekday(w: str) -> int | None:
    w = w.lower()
    if len(w) >= 3:
        for i, name in enumerate(dates.WEEKDAYS):
            if name.startswith(w):
                return i
    return None


def _day(word: str, today: dt.date) -> dt.date:
    """A day word: today, tomorrow, yesterday, +3d, -3d, mon..sun (next one, today counts), YYYY-MM-DD."""
    w = word.lower()
    if _ISO_RE.match(w):
        return dt.date.fromisoformat(w)
    if w.startswith("-"):
        return _shift(today, w[1:], -1)
    if w[:1].isdigit():
        raise dates.DateError(f"bad day {word!r}")
    return dates._parse_day(w, today)


def _try(fn, *a):
    try:
        return fn(*a)
    except (dates.DateError, ValueError):
        return None


def _date_range(v: str, today: dt.date, forward: bool, key: str):
    """('none',) | ('any',) | ('range', lo, hi) with lo/hi ISO days or None (open end); None if v is bad.

    `due` looks forward: `<2w` is up to two weeks from today (overdue included), `>1m` is beyond a month.
    `done` and `created` look back: `<7d` is the last seven days, `>1m` is longer ago than a month."""
    lv = v.lower()
    if lv in ("none", "any"):
        return (lv,)
    if lv == "overdue":
        return ("range", None, (today - dt.timedelta(days=1)).isoformat()) if key == "due" else None
    if lv[:1] in "<>" and len(lv) > 1:
        within = lv[0] == "<"
        if not _try(dates.parse_interval, lv[1:]):
            return None
        if forward:
            edge = _shift(today, lv[1:], 1)
            return ("range", None, edge.isoformat()) if within else ("range", (edge + dt.timedelta(days=1)).isoformat(), None)
        edge = _shift(today, lv[1:], -1)
        return ("range", edge.isoformat(), None) if within else ("range", None, (edge - dt.timedelta(days=1)).isoformat())
    if ".." in lv:
        a, b = lv.split("..", 1)
        if not a and not b:
            return None
        lo = _try(_day, a, today) if a else None
        if a and lo is None:
            return None
        hi = None
        if b:
            wd = _weekday(b)
            if wd is not None and lo is not None:   # an end weekday: the first one on or after the start
                hi = lo + dt.timedelta(days=(wd - lo.weekday()) % 7)
            else:
                hi = _try(_day, b, today)
            if hi is None:
                return None
        return ("range", lo.isoformat() if lo else None, hi.isoformat() if hi else None)
    d = _try(_day, lv, today)
    return ("range", d.isoformat(), d.isoformat()) if d else None


def _number_range(v: str, parse_one):
    """Shared by est (minutes) and every (days): none, any, N, A..B, ..B, A.., <N (at most), >N (more than).
    Returns ('none',) | ('any',) | ('range', lo, hi); the ends are inclusive and None when open."""
    lv = v.lower()
    if lv in ("none", "any"):
        return (lv,)
    if lv[:1] in "<>" and len(lv) > 1:
        n = parse_one(lv[1:])
        if n is None:
            return None
        return ("range", None, n) if lv[0] == "<" else ("range", n + 1e-9, None)
    if ".." in lv:
        a, b = lv.split("..", 1)
        lo, hi = (parse_one(a) if a else None), (parse_one(b) if b else None)
        if (not a and not b) or (a and lo is None) or (b and hi is None):
            return None
        return ("range", lo, hi)
    n = parse_one(lv)
    return None if n is None else ("range", n, n)


def _est_one(s: str):
    return int(s) if _NUM_RE.match(s) else None


def _every_one(s: str):
    iv = _try(dates.parse_interval, s)
    return None if iv is None else int(iv[:-1]) * _DAYS[iv[-1]]


def _est_range(v: str):
    return _number_range(v, _est_one)


def _every_range(v: str):
    r = _number_range(v, _every_one)
    if r and r[0] == "range" and r[1] is not None and r[1] == r[2] and ".." not in v and v.lower()[:1] not in "<>":
        return ("exact", dates.parse_interval(v))   # `every:1m` is that interval, not 30 days
    return r


def _in(r, x) -> bool:
    """r from a *_range function; x is the value or None (not set)."""
    if r[0] == "none":
        return x is None
    if x is None:
        return False
    if r[0] == "any":
        return True
    return (r[1] is None or x >= r[1]) and (r[2] is None or x <= r[2])


# --- matching ---------------------------------------------------------------------

class Ctx:
    def __init__(self, tasks: dict, today: dt.date, files=None, runs=None, projects: dict | None = None):
        self.tasks, self.today, self.files = tasks, today, files
        self.projects = projects   # project folder -> key; None: a folder's list is its own name (project_of)
        self._lists: dict = {}
        # runs: the Claude job states, [{"task", "status": running|queued|waiting|done|failed|stopped,
        # "run": {"seen", "finished"} | None}], as web2's deriveRuns makes them; a task with none is derived from itself.
        self.runs = {r["task"]: r for r in runs or []}
        self._ready = self._waiting = None
        self._ranges: dict = {}
        self._under: dict = {}

    @property
    def ready(self) -> set[str]:
        if self._ready is None:
            from . import views   # views will call select() below; imported late to avoid a cycle
            self._ready = views.ready(self.tasks, self.today)
        return self._ready

    @property
    def waiting(self) -> set[str]:
        if self._waiting is None:
            from . import views
            self._waiting = views.waiting_on_tasks(self.tasks, self.today)
        return self._waiting

    def chain(self, tid: str) -> list[dict]:
        return [self.tasks[tid], *model.ancestors(self.tasks, tid)]

    def under(self, name: str) -> set[str] | None:
        """The task `name` resolves to (an id, or a name as `todo show` takes it) and all beneath it;
        empty when it is unknown or ambiguous."""
        k = name.lower()
        if k not in self._under:
            try:
                root = model.resolve(self.tasks, name)["id"]
            except (model.NotFound, model.Conflict):
                self._under[k] = set()
            else:
                self._under[k] = {root, *(d["id"] for d in model.descendants(self.tasks, root))}
        return self._under[k]

    def range(self, kind: str, v: str):
        k = (kind, v)
        if k not in self._ranges:
            if kind in ("due", "done", "created", "start"):
                self._ranges[k] = _date_range(v, self.today, kind in ("due", "start"), kind)
            else:
                self._ranges[k] = _every_range(v) if kind == "every" else _est_range(v)
        return self._ranges[k]


def _day_of(s) -> str | None:
    return s[:10] if s else None


FINISHED = ("done", "failed", "stopped")
CHAT_IS = {"chat", "unread"}   # the plain is: words that let chats match (matches())


def run_state(ctx: Ctx, tid: str) -> str | None:
    """Where the task is as a Claude job: running | queued | waiting | done | failed | stopped, or None. The given
    run state if there is one, else what selectors.deriveRuns makes of a task with no run record."""
    t = ctx.tasks[tid]
    if t.get("chat"):
        return None
    r = ctx.runs.get(tid)
    if r:
        return r["status"]
    if t["status"] == "open" and NEEDS_ALEX in t["tags"]:
        return "waiting"
    if t["status"] == "open" and t["assignee"] == "claude":
        return "queued"
    if t["status"] == "done" and t["assignee"] == "claude":
        return "done"
    return None


def start_day(ctx: Ctx, tid: str) -> str | None:
    """The day it may start when that is after today: the latest hide_until of it and its parents (selectors.startsOn)."""
    days = [x["hide_until"][:10] for x in ctx.chain(tid) if x.get("hide_until") and x["hide_until"][:10] > ctx.today.isoformat()]
    return max(days) if days else None


def _resting(t: dict, today: dt.date) -> bool:
    """A repeating chore put away until it is next due (hide_until on or before its due day)."""
    return bool(t.get("repeat") and t.get("due") and t.get("hide_until") and t["hide_until"][:10] > today.isoformat()
                and t["hide_until"][:10] <= t["due"][:10])


def _unread(ctx: Ctx, tid: str) -> bool:
    """A top-level task whose newest finished Claude run Alex has not seen. A chat's run is its newest turn:
    each reply finishing makes it unread again (store.dispatch_state), opening the chat marks it read."""
    r = ctx.runs.get(tid)
    state = r and r["status"] if ctx.tasks[tid].get("chat") else run_state(ctx, tid)
    return bool(r and r.get("run") and not ctx.tasks[tid]["parent"] and state in FINISHED
                and not r["run"].get("seen") and r["run"].get("finished"))


def _term_matches(term: dict, ctx: Ctx, tid: str) -> bool:
    t = ctx.tasks[tid]
    key, values = term["key"], term["values"]
    low = [v.lower() for v in values]
    if key == "text":
        w = low[0]
        return w in t["title"].lower() or w in (t.get("notes") or "").lower()
    if key == "title":
        return low[0] in t["title"].lower()
    if key == "regex":
        rx = textmatch.compile_regex(values[0])
        return not isinstance(rx, str) and bool(rx.search(t["title"]) or rx.search(t.get("notes") or ""))
    if key in ("list", "project"):   # project: is an alias of list: (UI 20)
        have = (list_of(ctx, tid) or "").lower()
        cwds = None
        for v in low:
            if v == "inbox" and not have or have and have == v:
                return True
            if "/" in v:   # a folder's path or its end ("code/noisedose", "life/house"), as project: took before UI 20,
                # covering the folder's whole subtree (todo 84aj, the app's folder tree): a task whose folder is in
                # it, or whose list is a project whose folder is in it
                cwds = cwds if cwds is not None else [_norm(x["assignee_cwd"]).lower() for x in ctx.chain(tid) if x.get("assignee_cwd")]
                w = v.rstrip("/")
                if any(folder_in(c, w) for c in cwds):
                    return True
                if have and any(k.lower() == have and folder_in(_norm(path).lower(), w) for path, k in (ctx.projects or {}).items()):
                    return True
        return False
    if key == "tag":
        have = {g.lower() for x in ctx.chain(tid) for g in x["tags"]}
        return any(v in have for v in low)
    if key == "who":
        for v in low:
            if v == "claude" and model.is_claudes(ctx.tasks, tid):
                return True
            hk = any((x["list"] or "").lower() == "housekeeper" for x in ctx.chain(tid))
            if v == "housekeeper" and hk:
                return True
            if v == "me" and not model.is_claudes(ctx.tasks, tid) and not hk:
                return True
        return False
    if key == "p":
        return any((t.get("priority") or "none") == v for v in low)
    if key == "is":
        return any(_is(v, ctx, tid) for v in low)
    if key in ("due", "done", "created"):
        x = _day_of({"due": t["due"], "done": t["completed"], "created": t["created"]}[key])
        return any(_in(ctx.range(key, v), x) for v in values)
    if key == "start":
        x = start_day(ctx, tid)
        return any(_resting(t, ctx.today) if v.lower() == "due" else _in(ctx.range("start", v), x) for v in values)
    if key == "needs":
        have = {g.lower() for g in t["tags"]}
        return any(run_state(ctx, tid) == "waiting" if v == "me" else v in have for v in low)
    if key == "kind":
        return "task" in low   # a task is a task; the other kinds are not tasks (a section naming one stands apart)
    if key == "by":
        return False           # who made a change: tasks have none
    if key == "every":
        rep = (t.get("repeat") or {}).get("every")
        for v in values:
            r = ctx.range("every", v)
            if r[0] == "exact":
                if rep and dates.parse_interval(rep) == r[1]:
                    return True
            elif _in(r, None if not rep else _every_one(rep)):
                return True
        return False
    if key == "est":
        return any(_in(ctx.range("est", v), t.get("estimate")) for v in values)
    if key == "under":
        return any(tid in ctx.under(v) for v in values)
    if key == "has":
        for v in low:
            if v == "notes" and (t.get("notes") or "").strip():
                return True
            if v == "subtasks" and any(not c["archived"] for c in model.children(ctx.tasks, tid)):
                return True
            if v == "files" and (tid in ctx.files if ctx.files is not None else (t.get("artifacts") or 0) > 0):
                return True
            if v == "capture" and t.get("capture"):
                return True
        return False
    return False


def _norm(folder: str) -> str:
    return folder.rstrip("/") or "/"


def folder_in(c: str, w: str) -> bool:
    """Folder `c` is `w` or under it, `w` a whole path or the end of one ("life/house" holds ".../life/house/lawn")."""
    return c == w or c.startswith(w + "/") or c.endswith("/" + w) or ("/" + w + "/") in c


def _life_rel(folder: str) -> str | None:
    """The part after `/life/` ("" for life/ itself), so ~/gdrive/life/x and the Insync path to life/x
    are one folder; None for a folder not under life/."""
    i = folder.find("/life/")
    if i >= 0:
        return folder[i + 6:].rstrip("/")
    return "" if folder.rstrip("/").endswith("/life") else None


def _canon(folder: str) -> str:
    """One name per folder: `life` or `life/<rel>` under life/ (any path to it), else the path itself."""
    f = _norm(folder)
    rel = _life_rel(f)
    return f if rel is None else f"life/{rel}" if rel else "life"


def project_of(folder: str | None, projects: dict | None) -> str | None:
    """The list a Claude folder files its tasks under: the key of the deepest project folder at or above
    it (pebble.folder_keys), else None. With no project registry (None or empty) the folder's own name.
    life/ is a project itself (key `life`), the shallowest: a folder in an area with no project of its
    own files under it (todo bj8h: its root path once beat every deeper project)."""
    if not folder:
        return None
    f = _norm(folder)
    if not projects:
        return f.rsplit("/", 1)[-1] or None
    cf = _canon(f)
    best, depth = None, -1
    for path, key in projects.items():
        cp = _canon(path)
        if (cf == cp or cf.startswith(cp + "/")) and len(cp) > depth:
            best, depth = key, len(cp)
    return best


def list_of(ctx: Ctx, tid: str) -> str | None:
    """The task's list: its own (or the nearest above it), else its folder's project (the nearest
    folder above it), else None, the Inbox (UI 20, docs/design-ground-up-ui.md 3.5)."""
    if tid not in ctx._lists:
        chain = ctx.chain(tid)
        own = next((x["list"] for x in chain if x["list"]), None)
        cwd = None if own else next((x["assignee_cwd"] for x in chain if x.get("assignee_cwd")), None)
        ctx._lists[tid] = own or project_of(cwd, ctx.projects)
    return ctx._lists[tid]


def _hidden(ctx: Ctx, tid: str) -> bool:
    return any(model.is_hidden(x, ctx.today) for x in ctx.chain(tid))


NEEDS_YOU_STATES = ("waiting", "failed")   # a hidden task in one of these still shows (F4)


def names_hidden(q) -> bool:
    return any(x["key"] == "is" and not x["neg"] and "hidden" in {v.lower() for v in x["values"]} for x in _terms(q))


def out_of_sight(ctx: Ctx, tid: str) -> bool:
    """Hidden with Hide, itself or through a parent, and not waiting on Alex: a hidden task whose run is
    waiting (a question, a hand-back) or failed is drawn anyway (docs/design-panes.md F4)."""
    return model.out_of_sight(ctx.tasks, tid) and run_state(ctx, tid) not in NEEDS_YOU_STATES


def _is(v: str, ctx: Ctx, tid: str) -> bool:
    t = ctx.tasks[tid]
    if v == "open":
        return t["status"] == "open" and not t["archived"]
    if v == "done":
        return t["status"] == "done" and not t["archived"]
    if v == "any":
        return not t["archived"]
    if v == "archived":
        return bool(t["archived"])
    if v == "active":
        return not _hidden(ctx, tid)
    if v == "hidden":
        return _hidden(ctx, tid) or model.out_of_sight(ctx.tasks, tid)
    if v == "due":
        return model.is_due(ctx.tasks, tid, ctx.today)
    if v == "ready":
        return tid in ctx.ready
    if v == "blocked":
        return tid in ctx.waiting
    if v == "repeating":
        return bool(t.get("repeat"))
    if v == "top":
        return not t["parent"]
    if v == "leaf":
        return not any(c["status"] == "open" and not c["archived"] for c in model.children(ctx.tasks, tid))
    if v == "chat":
        return bool(t.get("chat")) and not t["archived"]
    if v == "snoozed":
        return (bool(t.get("hide_until")) and t["hide_until"][:10] > ctx.today.isoformat() and not _resting(t, ctx.today)
                and not any(model.is_hidden(a, ctx.today) for a in model.ancestors(ctx.tasks, tid)))
    if v in RUN_IS:
        if t["archived"]:
            return False
        s = run_state(ctx, tid)
        return _unread(ctx, tid) if v == "unread" else s in FINISHED if v == "finished" else s == v
    return False


def matches(q, ctx: Ctx, tid: str) -> bool:
    terms = _terms(q)
    t = ctx.tasks[tid]
    if isinstance(t.get("chat"), dict) and not any(x["key"] == "is" and not x["neg"] and CHAT_IS & {v.lower() for v in x["values"]}
                                                     for x in terms):
        return False
    if not any(_drops_base(x) for x in terms):
        if t["status"] != "open" or t["archived"]:
            return False
    if out_of_sight(ctx, tid) and not names_hidden(terms):
        return False
    return all(_term_matches(x, ctx, tid) != x["neg"] for x in terms)


def select(q, ctx: Ctx, ids=None) -> set[str]:
    terms = _terms(q)
    return {i for i in (ctx.tasks if ids is None else ids) if matches(terms, ctx, i)}
