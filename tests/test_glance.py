"""GET /api/glance and the android / watch sources."""

import json

from tests.test_server import api, claude_run, env  # noqa: F401  (fixtures)


def test_glance_is_alexs_only(api):
    api.post("/api/tasks", json={"title": "Late one", "due": "2026-11-01", "every": "3w"})
    api.post("/api/tasks", json={"title": "Today one", "due": "today"})
    api.post("/api/tasks", json={"title": "Later", "due": "2026-12-01"})
    api.post("/api/tasks", json={"title": "Scrub", "due": "today", "list": "housekeeper"})
    job = api.post("/api/tasks", json={"title": "Claude job", "assignee": "claude", "due": "today"}).json()
    api.post("/api/tasks", json={"title": "Job step", "parent": job["id"], "due": "today"},
             headers={"X-Todo-Source": "claude"})   # a step the run added
    g = api.get("/api/glance").json()
    assert g["today"] == "2026-11-09"
    assert [d["title"] for d in g["due"]] == ["Late one", "Today one"]
    assert g["due"][0]["late_days"] == 8 and g["due"][0]["repeat"]["every"] == "3w"
    assert g["due"][1]["late_days"] == 0
    assert set(g["due"][0]) >= {"id", "title", "due", "late_days", "repeat", "list", "context"}
    assert g["queued"] == 1 and g["running"] == 0 and g["finished_unread"] == []
    assert g["text"] == "2 due: Late one, Today one"


def test_glance_needs_you_has_the_question(env, api):
    store, task, key, _ = claude_run(env[2])
    from magictodo import ops
    with store.transaction("claude") as txn:
        ops.edit(txn, task["id"], assignee=None, tags=["needs-alex"],
                 assignee_result="## Need X\n\nWhich **garage** door? See [the log](http://x/y).")
    g = api.get("/api/glance").json()
    assert len(g["needs_you"]) == 1
    n = g["needs_you"][0]
    assert n["id"] == task["id"] and n["asked"] == "2026-11-09T10:05:00"
    assert n["question"] == "Need X Which garage door? See the log."
    assert "needs you" in g["text"]


def test_glance_etag(api):
    r = api.get("/api/glance")
    etag = r.headers["etag"]
    assert api.get("/api/glance", headers={"If-None-Match": etag}).status_code == 304
    t = api.post("/api/tasks", json={"title": "Tick me", "due": "today"}).json()
    r2 = api.get("/api/glance", headers={"If-None-Match": etag})
    assert r2.status_code == 200 and r2.headers["etag"] != etag
    etag2 = r2.headers["etag"]
    assert api.get("/api/glance", headers={"If-None-Match": etag2}).status_code == 304
    api.post(f"/api/tasks/{t['id']}/done")
    r3 = api.get("/api/glance", headers={"If-None-Match": etag2})
    assert r3.status_code == 200 and r3.headers["etag"] != etag2


def test_glance_needs_token(env):
    from fastapi.testclient import TestClient
    app = env[0]
    c = TestClient(app, headers={"X-Forwarded-For": "1.2.3.4"})
    assert c.get("/api/glance").status_code == 401


def test_capture_sources(api, env):
    for src in ("watch", "android"):
        t = api.post("/api/capture", json={"text": f"from {src}"}, headers={"X-Todo-Source": src}).json()
        assert t["capture"]["source"] == src
    events = [json.loads(x) for x in (env[2] / "data" / "events.jsonl").read_text().splitlines()]
    adds = [e for e in events if e["op"] == "add"]
    assert [e["source"] for e in adds] == ["watch", "android"]
    assert api.post("/api/capture", json={"text": "x"}, headers={"X-Todo-Source": "toaster"}).status_code == 400


def test_upkeep_is_left_out_of_the_due_lists(api, env):
    """Tag `upkeep` (README "Upkeep"): due upkeep stays out of glance, summary, Keep and Ready,
    subtasks included, and is only counted."""
    api.post("/api/tasks", json={"title": "Pay rent", "due": "today"})
    coffee = api.post("/api/tasks", json={"title": "Replace coffee maker filter", "due": "2026-11-01", "every": "2w",
                                        "tags": ["upkeep"]}).json()
    api.post("/api/tasks", json={"title": "Order filters", "parent": coffee["id"], "due": "today"})
    g = api.get("/api/glance").json()
    assert [d["title"] for d in g["due"]] == ["Pay rent"] and g["upkeep"] == 2
    s = api.get("/api/summary").json()
    assert s["titles"] == ["Pay rent"] and s["upkeep"] == 2
    from magictodo import keepsync, views
    from magictodo.store import Store
    tasks = Store(env[2] / "data").read()
    td = views.today()
    assert [line for _, line, _ in keepsync.desired(tasks, td)] == ["Pay rent"]
    assert {tasks[i]["title"] for i in views.ready(tasks, td)} == {"Pay rent"}
    assert {tasks[i]["title"] for i in views.upkeep_due(tasks, td)} == {"Replace coffee maker filter", "Order filters"}


def test_glance_view_rows(api):
    """?view=NAME: a saved view's rows in the glance shape (docs/design-calendar-filters.md 8)."""
    api.post("/api/tasks", json={"title": "Late one", "due": "2026-11-01"})
    api.post("/api/tasks", json={"title": "Friday", "due": "2026-11-13"})
    api.post("/api/tasks", json={"title": "Far off", "due": "2026-12-20"})
    api.post("/api/tasks", json={"title": "Undated car", "tags": ["car"]})
    api.post("/api/tasks", json={"title": "Car wash", "tags": ["car"], "due": "2026-11-20"})
    g = api.get("/api/glance", params={"view": "this week"}).json()
    assert g["view"] == {"name": "This week", "slug": "this-week", "layout": "week", "builtin": False}   # every view has a slug (F6)
    assert [r["title"] for r in g["due"]] == ["Late one", "Friday"]   # a week: overdue and the next 6 days
    assert g["text"] == "This week: Late one, Friday"
    assert set(g["due"][0]) >= {"id", "title", "due", "late_days", "repeat", "list", "context"}
    api.put("/api/views/Car", json={"query": "#car", "sort": "title"})
    g = api.get("/api/glance", params={"view": "Car"}).json()
    assert [r["title"] for r in g["due"]] == ["Car wash", "Undated car"]   # a list: undated too, in its sort
    assert api.get("/api/glance", params={"view": "nope"}).status_code == 404


def test_glance_view_today_is_the_plain_glance(api):
    api.post("/api/tasks", json={"title": "Today one", "due": "today"})
    plain_ = api.get("/api/glance").json()
    g = api.get("/api/glance", params={"view": "Today"}).json()
    assert g["view"]["slug"] == "today" and g["due"] == plain_["due"] and g["text"] == plain_["text"]


def test_glance_done_rows_are_marked(api):
    t = api.post("/api/tasks", json={"title": "Swept", "due": "today"}).json()
    api.post(f"/api/tasks/{t['id']}/done", json={"at": "2026-11-08"})
    api.put("/api/views/Done lately", json={"query": "is:done done:<7d"})
    g = api.get("/api/glance", params={"view": "Done lately"}).json()
    assert [(r["title"], r.get("done")) for r in g["due"]] == [("Swept", True)]


def test_glance_pinned_views_and_week_for_the_watch(api):
    api.post("/api/tasks", json={"title": "Today one", "due": "today"})
    api.post("/api/tasks", json={"title": "Friday", "due": "2026-11-13"})
    g = api.get("/api/glance").json()
    names = [v["name"] for v in g["views"]]
    assert names[0] == "Today" and "This week" in names
    assert g["week"]["name"] == "This week"
    assert [r["title"] for r in g["week"]["rows"]] == ["Friday"]   # what is already in `due` is left out
    api.delete("/api/views/This week")
    assert api.get("/api/glance").json()["week"] is None


def test_glance_week_puts_the_coming_days_before_overdue_upkeep(api):
    """Overdue upkeep (not in `due`) sorts before the week's own rows by date; the phone keeps only the first
    rows for the watch, so the coming days go first (todo f4k8)."""
    for n in range(3):
        api.post("/api/tasks", json={"title": f"Old chore {n}", "due": f"2026-11-0{n + 1}", "tags": ["upkeep"]})
    api.post("/api/tasks", json={"title": "Friday", "due": "2026-11-13"})
    api.post("/api/tasks", json={"title": "Thursday", "due": "2026-11-12"})
    rows = api.get("/api/glance").json()["week"]["rows"]
    assert [r["title"] for r in rows] == ["Thursday", "Friday", "Old chore 0", "Old chore 1", "Old chore 2"]
    assert [r["late_days"] > 0 for r in rows] == [False, False, True, True, True]


def test_todo_glance_view(capsys):
    from tests.test_cli_tasks import add, run
    add(capsys, "Friday", "--due", "2026-11-13")
    code, g = run(capsys, "glance", "--view", "This week")
    assert code == 0 and [r["title"] for r in g["due"]] == ["Friday"] and g["view"]["name"] == "This week"
