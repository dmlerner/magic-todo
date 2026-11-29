"""GET /api/history and reverting events from further back (MTD-2x92vl)."""

import pytest
from fastapi.testclient import TestClient

from magictodo.server import create_app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    monkeypatch.delenv("MAGICTODO_SOURCE", raising=False)
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<h1>hi</h1>")
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def hist(api, **q):
    r = api.get("/api/history", params=q)
    assert r.status_code == 200
    return r.json()


def test_order_texts_and_paging(api):
    t = api.post("/api/tasks", json={"title": "Clean toilets", "repeat": {"every": "3w"}, "due": "2026-11-09"}).json()
    u = api.post("/api/tasks", json={"title": "Call mum", "due": "2026-11-09"}).json()
    api.post(f"/api/tasks/{t['id']}/done")
    api.post(f"/api/tasks/{u['id']}/snooze", json={"until": "2026-11-14"})
    api.patch(f"/api/tasks/{u['id']}", json={"list": "house"})
    api.patch(f"/api/tasks/{u['id']}", json={"priority": "high"})
    api.patch(f"/api/tasks/{u['id']}", json={"assignee": "claude"})
    api.post(f"/api/tasks/{u['id']}/archive")
    h = hist(api)
    texts = [e["text"] for e in h["events"]]
    assert texts == [
        "Archived · Call mum", "Given to Claude · Call mum", "Important · Call mum", "Moved to house · Call mum",
        "Snoozed until Sat Nov 14 · Call mum", "Done · Clean toilets", "Added · Call mum", "Added · Clean toilets",
    ]
    assert all(e["undoable"] and not e["undone"] for e in h["events"]) and not h["more"]
    assert h["events"][0]["source"] == "web" and h["events"][0]["task"] == u["id"]
    # paging: newest first, `before` continues after a row
    p1 = hist(api, limit=3)
    assert [e["text"] for e in p1["events"]] == texts[:3] and p1["more"]
    p2 = hist(api, limit=3, before=p1["events"][-1]["id"])
    assert [e["text"] for e in p2["events"]] == texts[3:6] and p2["more"]
    p3 = hist(api, limit=3, before=p2["events"][-1]["id"])
    assert [e["text"] for e in p3["events"]] == texts[6:] and not p3["more"]


def test_capture_and_moves_have_words(api):
    api.post("/api/capture", json={"text": "buy stamps"})
    p = api.post("/api/tasks", json={"title": "P"}).json()
    c = api.post("/api/tasks", json={"title": "C"}).json()
    api.post(f"/api/tasks/{c['id']}/move", json={"parent": p["id"]})
    api.post("/api/unorder", json={"list": None})
    texts = [e["text"] for e in hist(api)["events"]]
    assert texts[0] == "Sorted by due date" and texts[1] == "Moved under P · C"
    assert texts[-1] == "Added · buy stamps"


def test_mine_filter(api):
    api.post("/api/tasks", json={"title": "mine"})
    api.post("/api/tasks", json={"title": "jobs"}, headers={"X-Todo-Source": "claude"})
    api.post("/api/tasks", json={"title": "tick"}, headers={"X-Todo-Source": "housekeeper"})
    api.post("/api/tasks", json={"title": "phone"}, headers={"X-Todo-Source": "android"})
    assert [e["title"] for e in hist(api, mine=1)["events"]] == ["phone", "mine"]
    assert len(hist(api)["events"]) == 4


def test_reversals_are_not_rows_and_mark_the_original(api):
    t = api.post("/api/tasks", json={"title": "A", "due": "2026-11-09"}).json()
    r = api.post(f"/api/tasks/{t['id']}/done")
    ev = r.headers["X-Todo-Event"]
    assert api.post(f"/api/events/{ev}/revert").status_code == 200
    rows = hist(api)["events"]
    assert [e["op"] for e in rows] == ["done", "add"]
    assert rows[0]["undone"] and not rows[0]["undoable"]
    assert api.post(f"/api/events/{ev}/revert").status_code == 409
    # an unsnooze (the older undo) marks its snooze too
    api.post(f"/api/tasks/{t['id']}/snooze", json={"until": "2026-11-12"})
    api.post(f"/api/tasks/{t['id']}/unsnooze")
    top = hist(api)["events"][0]
    assert top["op"] == "snooze" and top["undone"]


def test_revert_from_three_events_back_keeps_later_changes(api):
    a = api.post("/api/tasks", json={"title": "Plain", "due": "2026-11-09"}).json()["id"]
    b = api.post("/api/tasks", json={"title": "Water plants", "due": "2026-11-09"}).json()["id"]
    c = api.post("/api/tasks", json={"title": "Shed", "due": "2026-11-09"}).json()["id"]
    done = api.post(f"/api/tasks/{a}/done").headers["X-Todo-Event"]
    snooze = api.post(f"/api/tasks/{b}/snooze", json={"until": "2026-11-14"}).headers["X-Todo-Event"]
    edit = api.patch(f"/api/tasks/{c}", json={"title": "Shed 2", "notes": "n"}).headers["X-Todo-Event"]
    arch = api.post(f"/api/tasks/{b}/archive").headers["X-Todo-Event"]
    api.patch(f"/api/tasks/{c}", json={"notes": "later"})          # a later change to another field
    api.patch(f"/api/tasks/{a}", json={"notes": "after done"})
    # done, three or more events back: the task is open again, its later note stays
    assert api.post(f"/api/events/{done}/revert").status_code == 200
    t = api.get(f"/api/tasks/{a}").json()
    assert t["status"] == "open" and t["completed"] is None and t["notes"] == "after done"
    # the archive, then the snooze under it
    assert api.post(f"/api/events/{arch}/revert").json()["task"]["archived"] is None
    r = api.post(f"/api/events/{snooze}/revert").json()
    assert r["task"]["hide_until"] != "2026-11-14" and not r["skipped"]
    # an edit: the title goes back; the notes were changed again, so they stay and are reported
    r = api.post(f"/api/events/{edit}/revert").json()
    assert r["task"]["title"] == "Shed" and r["task"]["notes"] == "later"
    assert [s["field"] for s in r["skipped"]] == ["notes"]
    undone = {e["id"] for e in hist(api)["events"] if e["undone"]}
    assert {done, arch, snooze, edit} <= undone


def test_revert_a_capture_archives_it(api):
    ev = api.post("/api/capture", json={"text": "oops"}).headers["X-Todo-Event"]
    api.post(f"/api/events/{ev}/revert")
    assert [t for t in api.get("/api/tasks").json()["tasks"] if t["title"] == "oops"] == []
    assert hist(api)["events"][0]["undone"]


def test_detail_is_the_long_text_a_change_carries(api):
    """UI 17b: a note added, a result written, the notes a task was added with: History folds them by the brief rule."""
    t = api.post("/api/tasks", json={"title": "ZZ test notes", "notes": "First line."}).json()
    api.patch(f"/api/tasks/{t['id']}", json={"add_note": "Claude: found three dentists. **For you:** pick one."})
    api.patch(f"/api/tasks/{t['id']}", json={"notes": "Rewritten."})
    api.patch(f"/api/tasks/{t['id']}", json={"assignee_result": "Done it.\n\n**Changed:** x"})
    api.patch(f"/api/tasks/{t['id']}", json={"due": "2026-11-12"})
    ev = hist(api, limit=10)["events"]
    assert [(e["text"].split(" · ")[0], e["detail"]) for e in ev] == [
        ("Due → Thu Nov 12", ""),
        ("Claude's result", "Done it.\n\n**Changed:** x"),
        ("Notes changed", "Rewritten."),
        ("Notes changed", "Claude: found three dentists. **For you:** pick one."),
        ("Added", "First line."),
    ]


def test_find_runs_over_the_whole_log(api):
    """MTD-2plvgl: `q` finds in every change, not just the page asked for; `matched` counts them all."""
    t = api.post("/api/tasks", json={"title": "Clean toilets", "notes": "the blue brush"}).json()
    for i in range(6):
        api.post("/api/tasks", json={"title": f"Filler {i}"})
    h = hist(api, limit=3, q="toilet")
    assert [e["text"] for e in h["events"]] == ["Added · Clean toilets"] and h["matched"] == 1 and not h["more"]
    assert hist(api, q="brush")["matched"] == 1                      # the detail (notes it was added with)
    assert hist(api, q="App")["matched"] == 7                        # the source's name
    assert hist(api, q="/fill?er [0-2]/")["matched"] == 3            # a regex
    assert hist(api, q="-filler")["matched"] == 1                    # negated
    assert hist(api, q='"clean toilets"')["matched"] == 1            # a phrase
    assert hist(api, q="title:filler", limit=2)["more"]
    assert hist(api, q="created:<1d")["matched"] == 7                # since yesterday (stamps are the real clock, after it)
    assert hist(api, q="created:..2026-11-01")["matched"] == 0
    assert hist(api, q="created:<1d by:claude")["matched"] == 0
    assert hist(api, q="due:today")["matched"] == 0                  # a task-only term finds no change
    api.post(f"/api/tasks/{t['id']}/done")
    assert hist(api, q="toilet", by="me")["matched"] == 2
    assert "matched" not in hist(api)                                # no q: the plain page
