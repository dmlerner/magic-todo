"""The built-in views as data (docs/design-ground-up-ui.md 4.1, 4.2). Seeded into `saved_views` with
builtin = 1 by the schema migration (store.py) and by `todo view reset NAME`. The queries state the
intent of today's screens; the engine tickets (UI 5, 6, 7) pin each one against the old function.
Sorts are left '' (the screen's own order) so that nothing looks different until a screen is ported.
A section is {"name", "query", "cap"} (cap 0 = no cap); a view's own `query` narrows every section."""

from __future__ import annotations

# slug, name, key (chord `g` + key), icon, query, sections, group, layout, header, badge, pinned
BUILTINS: tuple[dict, ...] = (
    {"slug": "today", "name": "Today", "key": "t", "icon": "sun", "query": "", "group": "", "layout": "list",
     "header": "week", "badge": "Overdue", "pinned": True, "sections": [
         {"name": "Just added", "query": "who:me is:top is:active has:capture created:<1d", "cap": 5},
         {"name": "Important", "query": "who:me p:high is:active", "cap": 5},
         {"name": "Overdue", "query": "who:me due:overdue is:active -#upkeep", "cap": 0},
         {"name": "Due today", "query": "who:me due:today is:active -#upkeep", "cap": 0},
         {"name": "Upkeep", "query": "who:me #upkeep due:overdue,today is:active", "cap": 0},
         {"name": "Housekeeper", "query": "who:housekeeper due:overdue,today is:active", "cap": 0},
         {"name": "Next up", "query": "who:me due:+1d..+7d start:none,due -#upkeep", "cap": 0},
         {"name": "No date", "query": "who:me due:none is:top is:active -p:low -#upkeep", "cap": 5}]},
    {"slug": "tasks", "name": "Tasks", "key": "e", "icon": "list", "query": "is:active", "group": "list",
     "layout": "list", "header": "", "badge": "", "pinned": True, "sections": []},
    {"slug": "claude", "name": "Claude", "key": "c", "icon": "sparkles", "query": "", "group": "",
     "layout": "list", "header": "usage", "badge": "Needs you", "pinned": True, "sections": [
         {"name": "Needs you", "query": "needs:me", "cap": 7},
         {"name": "Unread", "query": "is:unread -is:chat", "cap": 5},   # chats: the Chats tab and Catch up
         {"name": "Questions", "query": "kind:ticket is:question", "cap": 3},
         {"name": "Running", "query": "is:running", "cap": 0},
         {"name": "Queued", "query": "is:queued", "cap": 3},
         {"name": "Finished", "query": "is:finished is:top", "cap": 5}]},
    {"slug": "chats", "name": "Chats", "key": "m", "icon": "message-circle", "query": "is:chat", "group": "",
     "layout": "list", "header": "", "badge": "", "pinned": True, "sections": []},
    {"slug": "calendar", "name": "Calendar", "key": "", "icon": "calendar", "query": "", "group": "day",
     "layout": "week", "header": "", "badge": "", "pinned": True, "sections": []},
    {"slug": "ready", "name": "Ready", "key": "r", "icon": "circle-check", "query": "is:ready", "group": "list",
     "layout": "list", "header": "", "badge": "", "pinned": True, "sections": []},
    {"slug": "blocked", "name": "Blocked", "key": "b", "icon": "hourglass", "query": "", "group": "",
     "layout": "list", "header": "", "badge": "", "pinned": True, "sections": [
         {"name": "Blocked", "query": "is:blocked", "cap": 0},
         {"name": "Snoozed", "query": "is:snoozed", "cap": 0}]},
    {"slug": "recent", "name": "Recently added", "key": "", "icon": "clock", "query": "is:any is:top has:capture created:<14d",
     "group": "", "layout": "list", "header": "", "badge": "", "pinned": True, "sections": []},
    {"slug": "history", "name": "History", "key": "h", "icon": "history", "query": "kind:change by:me",
     "group": "day", "layout": "list", "header": "", "badge": "", "pinned": True, "sections": []},
    {"slug": "files", "name": "Files", "key": "f", "icon": "file-text", "query": "kind:file",
     "group": "", "layout": "list", "header": "", "badge": "", "pinned": True, "sections": []},
    # Catch up (todo h87e, docs/triage.md): what Alex should have looked at by now, important first. `todo triage`
    # judges each item once and writes the tier to its priority (high = important, low = Someday: tinkering).
    {"slug": "catchup", "name": "Catch up", "key": "u", "icon": "inbox", "query": "", "group": "", "layout": "list",
     "header": "", "badge": "Important: to read", "pinned": True, "sections": [
         {"name": "Important: needs you", "query": "needs:me p:high", "cap": 0},
         {"name": "Important: to read", "query": "is:unread p:high", "cap": 0},
         {"name": "Needs you", "query": "needs:me p:none", "cap": 10},
         {"name": "To read", "query": "is:unread p:none", "cap": 10},
         {"name": "Someday: needs you", "query": "needs:me p:low", "cap": 5},
         {"name": "Someday: to read", "query": "is:unread p:low", "cap": 5}]},
)


def seed_builtins(conn, only: str | None = None) -> None:
    """Insert the built-in views that are missing (or, with `only`, put that one back as shipped).
    Inside a transaction. A built-in sits before Alex's own views (negative position)."""
    import json
    stamp = "strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')"
    for i, b in enumerate(BUILTINS):
        if only is not None and b["slug"] != only:
            continue
        vals = (b["name"], b["query"], b["layout"], "", int(b["pinned"]), i - 100, b["slug"], b["key"],
                b["icon"], json.dumps(b["sections"]), b["group"], b["header"], b["badge"])
        if conn.execute("SELECT 1 FROM saved_views WHERE slug = ?", (b["slug"],)).fetchone():
            if only is None:
                continue
            conn.execute(f"UPDATE saved_views SET name = ?, query = ?, layout = ?, sort = ?, pinned = ?, position = ?, "
                         f"slug = ?, key = ?, icon = ?, sections = ?, group_by = ?, header = ?, badge = ?, "
                         f"updated = {stamp} WHERE slug = ?", (*vals, b["slug"]))
        else:
            # a view of Alex's that already has the name keeps it; the built-in waits for a rename
            conn.execute(f"INSERT OR IGNORE INTO saved_views (name, query, layout, sort, pinned, position, slug, key, "
                         f"icon, sections, group_by, header, badge, builtin, updated) "
                         f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, {stamp})", vals)
