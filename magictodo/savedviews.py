"""Saved views (docs/design-calendar-filters.md 6.5): a name, a filter (query.py), a layout, a sort and
whether it is pinned. Kept in the database (table saved_views), exported to data/views.json, and sent
live to open apps (the `views` event on /api/events). `todo view`, GET/PUT/DELETE /api/views and
`--view` on `todo list` / `todo agenda` all call the functions here."""

from __future__ import annotations

import json
import re

from .builtin_views import seed_builtins
from .model import NotFound, TodoError, now_stamp
from .store import Store

LAYOUTS = ("list", "week", "month")
# The app's sort fields (web2/src/lib/sort.ts); "-due" is the same field the other way round.
SORT_FIELDS = ("due", "created", "modified", "completed", "title", "priority", "cost")
SORTS = ("", *SORT_FIELDS, *(f"-{f}" for f in SORT_FIELDS))
NAME_MAX = 60


def _bump(conn) -> None:
    conn.execute("INSERT INTO meta (key, value) VALUES ('views_rev', '1') ON CONFLICT(key) "
                 "DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)")


def list_views(store: Store) -> dict:
    return {"views": store.views(), "layouts": list(LAYOUTS), "sorts": [s for s in SORTS if s]}


def find(store: Store, name: str, *, loose: bool = True) -> dict:
    """The view called `name` (any case); with `loose`, a unique prefix or fragment also does."""
    name = (name or "").strip()
    views = store.views()
    low = name.lower()
    for v in views:   # a slug first (it is the address), then a name
        if v["slug"] and v["slug"] == low:
            return v
    for v in views:
        if v["name"].lower() == low:
            return v
    if loose and low:
        hits = [v for v in views if v["name"].lower().startswith(low)] or \
               [v for v in views if low in v["name"].lower()]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise TodoError(f"{name!r} matches several views: " + ", ".join(v["name"] for v in hits))
    raise NotFound(f"no saved view {name!r}" + (": " + ", ".join(v["name"] for v in views) if views else ""))


EXTRA = ("slug", "key", "icon", "sections", "group", "header", "badge")   # the fields of a view record beyond the first five
GROUPS = ("", "list", "status", "due", "who", "priority", "tag", "day")
SLUG_RE = r"[a-z0-9][a-z0-9-]{0,29}"
# Never a saved view's own slug: the app's screen names and address words (web2/src/lib/hash.ts, lib/pane.ts SCREENS),
# so `view:<slug>` can't be read as a screen. A built-in's slug is taken by the built-in itself.
RESERVED_SLUGS = frozenset(("all", "settings", "search", "projects", "chat", "cal", "hidden", "i", "t", "new"))


def slugify(name: str) -> str:
    """A view's address from its name: lowercase letters, digits and dashes, at most 30 ("This week" -> this-week)."""
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:30].rstrip("-")
    return s or "view"


def unique_slug(conn, name: str) -> str:
    """slugify(name), with -2, -3 ... when another view or a reserved word has it (F6, docs/design-panes.md 10)."""
    base = slugify(name)
    taken = {r[0] for r in conn.execute("SELECT slug FROM saved_views WHERE slug != ''")} | RESERVED_SLUGS
    slug, n = base, 1
    while slug in taken:
        n += 1
        slug = f"{base[:30 - len(str(n)) - 1].rstrip('-')}-{n}"
    return slug


def _clean_sections(sections) -> list[dict]:
    if not isinstance(sections, list):
        raise TodoError("sections must be a list of {name, query, cap}")
    out = []
    for s in sections:
        if not isinstance(s, dict) or not str(s.get("name", "")).strip():
            raise TodoError("every section needs a name")
        cap = s.get("cap") or 0
        if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
            raise TodoError("a section's cap is a whole number, 0 for none")
        out.append({"name": str(s["name"]).strip(), "query": str(s.get("query") or "").strip(), "cap": cap})
    return out


def _check_extra(extra: dict) -> dict:
    """Validate and normalise the extra fields given (None means 'not given' and is dropped)."""
    extra = {k: v for k, v in extra.items() if v is not None}
    unknown = set(extra) - set(EXTRA)
    if unknown:
        raise TodoError("unknown view field " + ", ".join(sorted(unknown)))
    if "slug" in extra:
        extra["slug"] = str(extra["slug"]).strip().lower()
        if not extra["slug"]:
            del extra["slug"]   # a view keeps the slug it has (F6): an empty one means "not given"
        elif not re.fullmatch(SLUG_RE, extra["slug"]):
            raise TodoError("a slug is lowercase letters, digits and dashes (at most 30)")
        elif extra["slug"] in RESERVED_SLUGS:
            raise TodoError(f"{extra['slug']!r} is one of the app's own addresses; pick another slug")
    if "key" in extra:
        extra["key"] = str(extra["key"]).strip().lower()
        if len(extra["key"]) > 1:
            raise TodoError("a view's key is one letter (the chord g then it)")
    if "group" in extra and extra["group"] not in GROUPS:
        raise TodoError(f"group must be one of {', '.join(g for g in GROUPS if g)} (or empty)")
    if "sections" in extra:
        extra["sections"] = _clean_sections(extra["sections"])
    for k in ("icon", "header", "badge"):
        if k in extra:
            extra[k] = str(extra[k]).strip()
    return extra


def save(store: Store, name: str, query: str | None = None, layout: str | None = None,
         sort: str | None = None, pinned: bool | None = None, **extra) -> tuple[dict, bool]:
    """Make or update the view `name`; a field left None keeps its value (new views: '', list, '', unpinned).
    `extra`: slug, key, icon, sections, group, header, badge (see EXTRA). A new view with no slug gets one made from
    its name (unique_slug); an existing one keeps its slug unless a new one is given. Returns (view, created)."""
    name = " ".join((name or "").split())
    if not name:
        raise TodoError("a view needs a name")
    if len(name) > NAME_MAX:
        raise TodoError(f"a view name is at most {NAME_MAX} characters")
    if layout is not None and layout not in LAYOUTS:
        raise TodoError(f"layout must be one of {', '.join(LAYOUTS)}")
    if sort is not None and sort not in SORTS:
        raise TodoError(f"sort must be one of {', '.join(s for s in SORTS if s)} (or empty)")
    extra = _check_extra(extra)
    cols = {k: (json.dumps(v) if k == "sections" else v) for k, v in extra.items()}
    if "group" in cols:
        cols["group_by"] = cols.pop("group")
    with store.write() as conn:
        if "slug" in cols and cols["slug"] and conn.execute(
                "SELECT 1 FROM saved_views WHERE slug = ? AND name != ? COLLATE NOCASE", (cols["slug"], name)).fetchone():
            raise TodoError(f"another view already has the slug {cols['slug']!r}")
        row = conn.execute("SELECT * FROM saved_views WHERE name = ?", (name,)).fetchone()
        if row:
            vals = {"query": query if query is not None else row["query"], "layout": layout or row["layout"],
                    "sort": sort if sort is not None else row["sort"],
                    "pinned": int(pinned) if pinned is not None else row["pinned"], **cols}
            conn.execute(f"UPDATE saved_views SET {', '.join(k + ' = ?' for k in vals)}, updated = ? WHERE name = ?",
                         (*vals.values(), now_stamp(), name))
            name = row["name"]   # keeps the spelling it was made with
        else:
            cols.setdefault("slug", unique_slug(conn, name))   # every view has an address; it keeps it after (F6)
            pos = conn.execute("SELECT coalesce(max(position), 0) + 1 FROM saved_views").fetchone()[0]
            vals = {"name": name, "query": (query or "").strip(), "layout": layout or "list", "sort": sort or "",
                    "pinned": int(bool(pinned)), "position": pos, "updated": now_stamp(), **cols}
            conn.execute(f"INSERT INTO saved_views ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})",
                         tuple(vals.values()))
        _bump(conn)
        store.touch_export()
    return next(v for v in store.views() if v["name"] == name), row is None   # by name: another view's slug may match it


def pin(store: Store, name: str, pinned: bool = True, position: int | None = None) -> dict:
    """Pin or unpin a view; `position` (1 = first) puts it there among all views, the others keep their order."""
    v = find(store, name)
    with store.write() as conn:
        conn.execute("UPDATE saved_views SET pinned = ?, updated = ? WHERE name = ?", (int(pinned), now_stamp(), v["name"]))
        if position is not None:
            names = [r["name"] for r in conn.execute("SELECT name FROM saved_views ORDER BY position, name")]
            names.remove(v["name"])
            names.insert(max(0, min(position - 1, len(names))), v["name"])
            for i, n in enumerate(names):
                conn.execute("UPDATE saved_views SET position = ? WHERE name = ?", (i - 100, n))
        _bump(conn)
        store.touch_export()
    return find(store, v["name"], loose=False)


def reset(store: Store, name: str) -> dict:
    """Put a built-in view back as shipped (edits to it are lost)."""
    v = find(store, name)
    if not v["builtin"]:
        raise TodoError(f"{v['name']} is not a built-in view; nothing to reset")
    with store.write() as conn:
        seed_builtins(conn, only=v["slug"])
        _bump(conn)
        store.touch_export()
    return find(store, v["slug"], loose=False)


def remove(store: Store, name: str) -> dict:
    v = find(store, name, loose=False)
    if v["builtin"]:
        raise TodoError(f"{v['name']} is a built-in view: edit it, or `todo view reset`; it can't be removed")
    with store.write() as conn:
        conn.execute("DELETE FROM saved_views WHERE name = ?", (v["name"],))
        _bump(conn)
        store.touch_export()
    return v


def combine(store: Store, view: str | None, q: str | None) -> str | None:
    """The filter a request means: the view's query, then `q` after it (later status or who: words
    win, as in query.py). No view: `q` unchanged."""
    if not view:
        return q
    vq = find(store, view)["query"]
    return " ".join(x for x in (vq, q) if x and x.strip()) or None
