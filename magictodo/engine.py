"""The list engine (docs/design-ground-up-ui.md 4.1) in Python: a view record in, sections of rows out.
The same rules as the app's web2/src/lib/engine.ts, over query.py; tests/cases/engine.json is run by both
(tests/test_engine.py, web2/tests/engine.test.ts) so the two agree. `todo view show NAME --items` and
GET /api/views/{name}/items call `items()`.

The rules it keeps:
  - The view's filter, and what was typed, narrow every section (terms ANDed, query.py).
  - Sections are tried in order; an item appears in the first one it matches (nothing is listed twice).
  - `group` is shorthand for one section per value of a facet, in the facet's own order. A view narrowed to
    one value of its group facet (`list:house` grouped by list) is grouped by status instead.
  - Inside a section an item whose ancestor is there too is drawn under it (depth); one whose parent is not
    there shows alone with the parent's title as context.
  - A cap shows the first rows; `section` (the address) focuses one section, uncapped.
  - An empty section is not returned.

Not ported: the app's chosen sort (a view's `sort`, web2/src/lib/sort.ts). Sections come in the view's own
order (own_order), as every built-in view has no sort."""

from __future__ import annotations

import datetime as dt
import re
from functools import cmp_to_key

from . import query, refs
from .model import priority_rank

GROUPS = ("list", "status", "due", "who", "priority", "tag", "day")
INBOX = "inbox"
LIST_ORDER = ("inbox", "house", "home", "health", "errands", "family", "work", "projects")   # web2/src/data/lists.ts ORDER
FACET_KEY = {"list": "list", "tag": "tag", "who": "who", "priority": "p"}


def section_slug(name: str) -> str:
    """viewparams.sectionSlug: the section's name in the address."""
    return re.sub(r"^-|-$", "", re.sub(r"[^a-z0-9]+", "-", name.lower()))


def list_name(lid: str | None) -> str:
    return "Inbox" if not lid or lid == INBOX else lid[0].upper() + lid[1:]


def _list_id(t: dict, projects: dict | None) -> str:
    """A subtask counts in its own list (or the Inbox); a top-level task in its derived one (UI 20: own list, else
    its folder's project)."""
    own = t.get("list") or (None if t.get("parent") else query.project_of(t.get("assignee_cwd"), projects))
    return (own or INBOX).lower()


def derive_lists(tasks: dict, projects: dict | None = None) -> list[str]:
    """lists.deriveLists: the list ids in their own order (the known ones first, then a to z). `projects`: project
    folder -> key (pebble.folder_keys); None: a folder's list is its own name."""
    ids = {INBOX, *(_list_id(t, projects) for t in tasks.values() if not t.get("archived") and not t.get("chat"))}
    rank = {k: i for i, k in enumerate(LIST_ORDER)}
    return sorted(ids, key=lambda i: (rank.get(i, len(LIST_ORDER)), i))


# --- orders (selectors.ts, engine.ts) ----------------------------------------------------------

def _cmp(a, b) -> int:
    return (a > b) - (a < b)


def _rank(t: dict) -> int:
    return priority_rank(t.get("priority"))


class Orders:
    """The comparators of engine.ts, reading each task's `order` (its place in the app's task list: tree order)
    and `modified` from the maps given."""

    def __init__(self, order: dict[str, int], modified: dict[str, str] | None = None):
        self.order, self.modified = order, modified or {}

    def o(self, t: dict) -> int:
        return self.order.get(t["id"], 0)

    def flat(self, a: dict, b: dict) -> int:
        """selectors.flatCmp: priority, dated before undated, due, then the list's order."""
        return (_rank(a) - _rank(b) or ((-1 if a["due"] else 1) if bool(a["due"]) != bool(b["due"]) else _cmp(a["due"] or "", b["due"] or ""))
                or self.o(a) - self.o(b))

    def sibling(self, a: dict, b: dict) -> int:
        """selectors.siblingCmp: hand order first, then priority, dated first, due, the list's order."""
        pa, pb = a.get("position"), b.get("position")
        if (pa is None) != (pb is None):
            return 1 if pa is None else -1
        if pa is not None and pb is not None and pa != pb:
            return _cmp(pa, pb)
        if _rank(a) != _rank(b):
            return _rank(a) - _rank(b)
        if bool(a["due"]) != bool(b["due"]):
            return -1 if a["due"] else 1
        if a["due"] and b["due"] and a["due"] != b["due"]:
            return _cmp(a["due"], b["due"])
        return self.o(a) - self.o(b)

    def newest(self, a: dict, b: dict) -> int:
        return _cmp(b["created"], a["created"]) or self.o(b) - self.o(a)

    def tasks(self, a: dict, b: dict) -> int:
        """Open before done, then sibling order."""
        return (a["status"] == "done") - (b["status"] == "done") or self.sibling(a, b)

    def activity(self, a: dict, b: dict) -> int:
        ma = self.modified.get(a["id"]) or a.get("modified") or a["created"]
        mb = self.modified.get(b["id"]) or b.get("modified") or b["created"]
        return _cmp(mb, ma) or self.o(b) - self.o(a)

    def by_due(self, a: dict, b: dict) -> int:
        return _cmp(a["due"] or "", b["due"] or "") or _rank(a) - _rank(b) or self.o(a) - self.o(b)

    def important(self, a: dict, b: dict) -> int:
        if (not a["due"]) != (not b["due"]):
            return -1 if a["due"] else 1
        return self.by_due(a, b)

    def queued(self, a: dict, b: dict) -> int:
        return _cmp(a["created"], b["created"]) or self.o(a) - self.o(b)

    def own(self, view: dict, section: dict):
        """engine.ownOrder: a view's own order when no sort is chosen."""
        slug, name = view.get("slug"), section.get("name")
        if slug == "recent":
            return self.newest
        if slug == "tasks":
            return self.tasks
        if slug == "today":
            return self.newest if name in ("Just added", "No date") else self.important if name == "Important" else self.by_due
        if slug == "claude":
            return self.queued if name == "Queued" else self.activity
        if any(t["key"] == "is" and not t["neg"] and "snoozed" in t["values"] for t in query.parse(section.get("query") or "")):
            def back(a: dict, b: dict) -> int:
                return _cmp((a.get("hide_until") or "")[:10], (b.get("hide_until") or "")[:10]) or self.flat(a, b)
            return back
        return self.flat


# --- groups ---------------------------------------------------------------------------------------

def _spec(name: str, q: str) -> dict:
    return {"name": name, "query": q, "cap": 0}


def group_specs(group: str, cands: list[str], ctx: query.Ctx, lists: list[str] | None) -> list[dict]:
    """The sections a group stands for, over the candidate task ids."""
    if group == "list":
        def list_of(tid):   # the derived list (UI 20): Claude's work in a project folder is under that project
            return (query.list_of(ctx, tid) or INBOX).lower()
        ids = [i.lower() for i in lists or []]
        for i in sorted({list_of(t) for t in cands}):
            if i not in ids:
                ids.append(i)
        return [_spec(list_name(i), f'list:"{i}"') for i in ids]
    if group == "status":
        return [_spec("Needs you", "needs:me"), _spec("Running", "is:running"), _spec("Queued", "is:queued"),
                _spec("Blocked", "is:blocked"), _spec("Snoozed", "is:snoozed"), _spec("Open", "is:open"),
                _spec("Done", "is:done"), _spec("Other", "is:any")]
    if group == "due":
        return [_spec("Overdue", "due:overdue"), _spec("Today", "due:today"), _spec("Next 7 days", "due:tomorrow..+7d"),
                _spec("Later", "due:>7d"), _spec("No date", "due:none")]
    if group == "who":
        return [_spec("Me", "who:me"), _spec("Claude", "who:claude"), _spec("Housekeeper", "who:housekeeper")]
    if group == "priority":
        return [_spec("Important", "p:high"), _spec("Normal", "p:none"), _spec("Someday", "p:low")]
    if group == "tag":
        tags = sorted({g.lower() for t in cands for x in ctx.chain(t) for g in x["tags"]})
        return [*(_spec(f"#{g}", f'#"{g}"') for g in tags), _spec("No tag", "")]
    if group == "day":
        days = sorted({(ctx.tasks[t]["due"] or "")[:10] for t in cands} - {""})
        return [*(_spec(d, f"due:{d}") for d in days), _spec("No date", "due:none")]
    raise ValueError(group)


def _narrowed_to_one(group: str, terms: list[dict]) -> bool:
    k = FACET_KEY.get(group)
    return bool(k) and any(t["key"] == k and not t["neg"] and len(t["values"]) == 1 for t in terms)


def _arrange(items: list[str], ctx: query.Ctx, key) -> list[dict]:
    """Nest each item under its nearest ancestor in the same section; sort roots and siblings; flatten."""
    here = set(items)
    kids: dict[str, list[str]] = {}
    roots: list[str] = []
    for tid in items:
        up = next((a["id"] for a in ctx.chain(tid)[1:] if a["id"] in here), None)
        if up:
            kids.setdefault(up, []).append(tid)
        else:
            roots.append(tid)
    out: list[dict] = []
    order = lambda ids: sorted(ids, key=lambda i: key(ctx.tasks[i]))

    def walk(tid: str, depth: int, root: bool) -> None:
        t = ctx.tasks[tid]
        parent = ctx.tasks.get(t["parent"]) if root and t["parent"] else None
        out.append({"id": tid, "depth": depth, "context": parent["title"] if parent else None})
        for k in order(kids.get(tid, [])):
            walk(k, depth + 1, False)

    for r in order(roots):
        walk(r, 0, True)
    return out


# --- the engine -----------------------------------------------------------------------------------

def _widens(t: dict) -> bool:
    return query._drops_base(t) or (t["key"] == "is" and not t["neg"] and any(v in ("hidden", "snoozed") for v in t["values"]))


def evaluate(view: dict, ctx: query.Ctx, *, typed: str | list | None = None, group: str | None = None,
             section: str | None = None, lists: list[str] | None = None, order: dict[str, int] | None = None,
             modified: dict[str, str] | None = None) -> dict:
    """engine.evaluate: {sections: [{name, slug, query, cap, rows, shown}], total, ids, group, focused}; a row is
    {id, depth, context}. `typed`: terms typed on the spot (`q`); `group`, `section`: the address's; `lists`: the
    list ids in their own order (default derive_lists); `order`: each task's place in the list (default tree order)."""
    typed_terms = query.parse(typed) if isinstance(typed, str) else list(typed or [])
    own = query.parse(view.get("query") or "")
    if any(_widens(t) for t in typed_terms):   # Show done (is:any), Snoozed (is:hidden) replace the view's is:active
        own = [t for t in own if not (t["key"] == "is" and not t["neg"] and "active" in t["values"])]
    base = [*own, *typed_terms]
    if order is None:
        order = default_order(ctx.tasks)
    orders = Orders(order, modified)
    lists = derive_lists(ctx.tasks, ctx.projects) if lists is None else lists
    chosen: str | None = None
    within = None
    if view.get("sections"):
        specs = view["sections"]
    else:
        want = group or view.get("group") or ""
        g = want if want in GROUPS else None
        # Tasks keeps its list header on one list's page (the hand-order reset and the drop target live on it)
        chosen = "status" if g and _narrowed_to_one(g, base) and not (view.get("slug") == "tasks" and g == "list") else g
        if chosen:
            within = query.select(base, ctx)   # a group only splits what the view lists (its status words must not widen it)
            specs = group_specs(chosen, sorted(within, key=lambda i: order.get(i, 0)), ctx, lists)
        else:
            specs = [_spec(view.get("name") or "", "")]
    taken: set[str] = set()
    sections: list[dict] = []
    focused = None
    for sp in specs:
        hit = query.select([*base, *query.parse(sp.get("query") or "")], ctx, within)
        items = [i for i in sorted(hit, key=lambda i: order.get(i, 0)) if i not in taken]
        taken.update(items)
        if not items:
            continue
        slug = section_slug(sp["name"])
        rows = _arrange(items, ctx, cmp_to_key(orders.own(view, sp)))
        if section and slug == section:
            focused = slug
        cap = sp.get("cap") or 0
        sections.append({"name": sp["name"], "slug": slug, "query": sp.get("query") or "", "cap": cap, "rows": rows,
                         "shown": rows[:cap] if cap > 0 and not (section and slug == section) else rows})
    drawn = [s for s in sections if s["slug"] == focused] if focused else sections
    return {"sections": drawn, "total": sum(len(s["rows"]) for s in sections),
            "ids": [r["id"] for s in drawn for r in s["shown"]], "group": chosen, "focused": focused}


def count_line(view: dict, r: dict) -> str:
    """engine.countLine: "2 blocked, 1 snoozed" from named sections, else "17 tasks"."""
    if view.get("sections") and not r["focused"]:
        parts = [f"{len(s['rows'])} {s['name'].lower()}" for s in r["sections"]]
        return ", ".join(parts) if parts else "nothing"
    n = len(r["sections"][0]["rows"]) if r["focused"] and r["sections"] else 0 if r["focused"] else r["total"]
    return f"{n} {'task' if n == 1 else 'tasks'}"


def default_order(tasks: dict) -> dict[str, int]:
    """Each task's place in the app's task list (GET /api/tasks?all=1: views.tree over every task)."""
    from .views import tree
    return {t["id"]: i for i, (_, t, _) in enumerate(tree(tasks, set(tasks)))}


def items(store, view: dict, today: dt.date, *, typed: str | None = None, group: str | None = None,
          section: str | None = None) -> dict:
    """GET /api/views/{name}/items and `todo view show NAME --items`: the view evaluated over the live store, each
    row carrying the task's title, list, due, priority, status and assignee. {view, sections, total, count, group,
    focused}; a section's `rows` are only those shown (cap or focus applied), `count` its full size."""
    from .pebble import folder_keys
    from .views import run_states
    tasks = refs.read(store)
    ctx = query.Ctx(tasks, today, files=set(store.artifact_counts()), runs=run_states(tasks, store.runs()),
                    projects=folder_keys())
    r = evaluate(view, ctx, typed=typed, group=group, section=section, modified=store.modified_times())
    keep = ("title", "list", "due", "priority", "status", "assignee", "parent")
    sections = [{"name": s["name"], "slug": s["slug"], "query": s["query"], "cap": s["cap"], "count": len(s["rows"]),
                 "rows": [{**row, **{k: tasks[row["id"]].get(k) for k in keep}} for row in s["shown"]]}
                for s in r["sections"]]
    return {"view": view["name"], "slug": view.get("slug") or "", "sections": sections, "total": r["total"],
            "group": r["group"], "focused": r["focused"], "count": count_line(view, r)}
