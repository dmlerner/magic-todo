"""API tests: the server against a temp data dir, token and state dir."""

import json

import pytest
from fastapi.testclient import TestClient

from magictodo import cli, dispatch, ops
from magictodo.server import create_app


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    monkeypatch.delenv("MAGICTODO_SOURCE", raising=False)
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<h1>hi</h1>")
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return app, token, tmp_path


@pytest.fixture
def api(env):
    app, token, _ = env
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def test_token_file_is_private(env):
    _, token, tmp = env
    assert len(token) >= 24
    assert (tmp / "cfg" / "token").stat().st_mode & 0o777 == 0o600


def test_auth(env):
    app, token, _ = env
    anon = TestClient(app)
    assert anon.get("/api/summary").status_code == 401
    assert TestClient(app, headers={"Authorization": "Bearer nope"}).get("/api/summary").status_code == 401
    assert anon.get("/").status_code == 200  # the web app's files hold no data
    assert anon.get("/login?token=nope").status_code == 401
    r = anon.get(f"/login?token={token}", follow_redirects=False)
    assert r.status_code == 303 and "magictodo=" in r.headers["set-cookie"]
    assert "Max-Age=315360000" in r.headers["set-cookie"]
    assert anon.get("/api/summary").status_code == 200  # cookie now set on the client


def test_loopback_skips_auth_but_proxied_does_not(env):
    app, _, _ = env
    local = TestClient(app, client=("127.0.0.1", 5000))
    assert local.get("/api/summary").status_code == 200
    assert local.get("/api/summary", headers={"X-Forwarded-For": "100.64.0.5"}).status_code == 401


def test_own_tailnet_devices_need_no_token(tmp_path):
    """dak1: a browser on one of Alex's tailnet devices works without the cookie."""
    from magictodo.tailnet import Owner
    me = {"Self": {"UserID": 7}, "User": {"7": {"LoginName": "me@x"}}}
    peers = {"100.64.0.10": {"UserProfile": {"LoginName": "me@x"}, "Node": {}},
             "100.80.0.1": {"UserProfile": {"LoginName": "other@x"}, "Node": {}},
             "100.80.0.2": {"UserProfile": {"LoginName": "tagged-devices"}, "Node": {"Tags": ["tag:srv"]}},
             "100.80.0.3": {"UserProfile": {"LoginName": "me@x"}, "Node": {"Tags": ["tag:srv"]}}}
    asked = []
    owner = Owner(status=lambda: me, whois=lambda ip: asked.append(ip) or peers.get(ip))
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", tailnet=owner)
    def get(host, **kw):
        return TestClient(app, client=(host, 0)).get("/api/summary", **kw).status_code
    assert get("100.64.0.10") == 200
    assert get("100.64.0.10") == 200 and asked.count("100.64.0.10") == 1   # cached
    assert get("100.80.0.1") == 401          # someone else's device shared into the tailnet
    assert get("100.80.0.2") == 401 and get("100.80.0.3") == 401   # tagged devices
    assert get("100.99.0.9") == 401          # whois knows nothing
    assert get("192.168.1.69", headers={"Tailscale-User-Login": "me@x"}) == 401   # headers are not trusted
    assert "192.168.1.69" not in asked       # not a tailnet address: tailscale isn't asked
    down = Owner(status=lambda: None, whois=lambda ip: None)
    app2 = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", tailnet=down)
    assert TestClient(app2, client=("100.64.0.10", 0)).get("/api/summary").status_code == 401


def test_add_list_show_and_cli_sees_it(api, capsys):
    r = api.post("/api/tasks", json={"title": "Clean toilets", "every": "3 weeks", "list": "house"})
    assert r.status_code == 201
    t = r.json()
    assert t["repeat"] == {"every": "3w", "from": "completion"} and t["due"] == "2026-11-09"
    sub = api.post("/api/tasks", json={"title": "Scrub bowl", "parent": "toilets"}).json()
    assert sub["parent"] == t["id"] and sub["list"] == "house"

    rows = api.get("/api/tasks").json()["tasks"]
    assert [(x["title"], x["depth"]) for x in rows] == [("Clean toilets", 0), ("Scrub bowl", 1)]
    shown = api.get(f"/api/tasks/{t['id']}").json()
    assert [s["title"] for s in shown["subtasks"]] == ["Scrub bowl"]

    assert cli.main(["--json", "list"]) == 0
    assert {x["title"] for x in json.loads(capsys.readouterr().out)["tasks"]} == {"Clean toilets", "Scrub bowl"}


def test_source_is_logged(api, env):
    _, _, tmp = env
    api.post("/api/tasks", json={"title": "a"})
    api.post("/api/tasks", json={"title": "b"}, headers={"X-Todo-Source": "ha"})
    evs = [json.loads(x) for x in (tmp / "data" / "events.jsonl").read_text().splitlines()]
    assert [e["source"] for e in evs] == ["web", "ha"]
    assert api.post("/api/tasks", json={"title": "c"}, headers={"X-Todo-Source": "evil"}).status_code == 400


def test_toilets_done_late(api, monkeypatch):
    """The acceptance case, through the API: done 2 weeks late, next due 3 weeks after that day."""
    t = api.post("/api/tasks", json={"title": "Clean toilets", "every": "3w", "due": "2026-11-09"}).json()
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-12-14")
    r = api.post(f"/api/tasks/{t['id']}/done", json={"at": "2026-12-14"}).json()
    assert r["status"] == "open" and r["due"] == "2027-01-04"
    log = api.get(f"/api/tasks/{t['id']}/log").json()
    assert [x["completed_on"] for x in log] == ["2026-12-14"]
    r = api.post(f"/api/tasks/{t['id']}/undo").json()
    assert r["due"] == "2026-11-09"
    assert api.get(f"/api/tasks/{t['id']}/log").json() == []


def test_changing_interval_reschedules_from_last_completion(api, monkeypatch):
    t = api.post("/api/tasks", json={"title": "Clean toilets", "every": "3w", "due": "2026-11-01"}).json()
    assert api.post(f"/api/tasks/{t['id']}/done", json={"at": "2026-11-09"}).json()["due"] == "2026-11-30"
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-10")
    r = api.patch(f"/api/tasks/{t['id']}", json={"every": "2w"}).json()
    assert (r["due"], r["hide_until"]) == ("2026-11-23", "2026-11-23")


def test_done_without_body_and_filters(api):
    a = api.post("/api/tasks", json={"title": "Pay rent", "due": "2026-11-01"}).json()
    api.post("/api/tasks", json={"title": "Later thing", "due": "+5d", "tags": ["x"]})
    api.post("/api/tasks", json={"title": "Research", "assignee": "claude"})
    assert [x["title"] for x in api.get("/api/tasks?due=true").json()["tasks"]] == ["Pay rent"]
    assert [x["title"] for x in api.get("/api/tasks?tag=X").json()["tasks"]] == ["Later thing"]
    assert [x["title"] for x in api.get("/api/tasks?assigned=claude").json()["tasks"]] == ["Research"]
    assert api.post(f"/api/tasks/{a['id']}/done").json()["status"] == "done"
    assert "Pay rent" not in [x["title"] for x in api.get("/api/tasks").json()["tasks"]]
    assert "Pay rent" in [x["title"] for x in api.get("/api/tasks?all=true").json()["tasks"]]


def test_patch(api):
    t = api.post("/api/tasks", json={"title": "Thing", "tags": ["a", "b"], "notes": "one"}).json()
    r = api.patch(f"/api/tasks/{t['id']}", json={
        "title": "Things to polish", "due": "friday", "every": "2w", "from": "due",
        "add_tags": ["c"], "remove_tags": ["A"], "add_note": "two"}).json()
    assert r["title"] == "Things to polish" and r["due"] == "2026-11-13"
    assert r["repeat"] == {"every": "2w", "from": "due"}
    assert r["tags"] == ["b", "c"] and r["notes"] == "one\ntwo"
    r = api.patch(f"/api/tasks/{t['id']}", json={"due": None, "every": None, "list": ""}).json()
    assert r["due"] is None and r["repeat"] is None and r["list"] is None
    assert api.patch(f"/api/tasks/{t['id']}", json={}).status_code == 400
    assert api.patch(f"/api/tasks/{t['id']}", json={"colour": "red"}).status_code == 400
    assert api.patch(f"/api/tasks/{t['id']}", json={"due": "someday"}).status_code == 400


def test_hand_order(api):
    a, b, c = (api.post("/api/tasks", json={"title": n, "list": "house"}).json() for n in "abc")
    r = api.post(f"/api/tasks/{c['id']}/move", json={"before": a["id"]})
    assert r.status_code == 200 and r.json()["position"] == 1
    assert [t["title"] for t in api.get("/api/tasks").json()["tasks"]] == ["c", "a", "b"]
    api.post(f"/api/tasks/{a['id']}/move", json={"after": b["id"]})
    assert [t["title"] for t in api.get("/api/tasks").json()["tasks"]] == ["c", "b", "a"]
    x = api.post("/api/tasks", json={"title": "x"}).json()
    r = api.post(f"/api/tasks/{x['id']}/move", json={"after": c["id"]}).json()
    assert r["list"] == "house" and r["position"] == 2   # between c (1) and b (3)
    assert api.post(f"/api/tasks/{x['id']}/move", json={"before": x["id"]}).status_code == 400
    assert api.post(f"/api/tasks/{x['id']}/move", json={}).status_code == 400
    r = api.post("/api/unorder", json={"list": "house"})
    assert r.status_code == 200 and {t["position"] for t in r.json()["tasks"]} == {None}
    assert api.post("/api/unorder", json={"parent": "nope"}).status_code == 404
    # Undo goes through the server: each write names its event, and reverting it puts it back
    ev = r.headers["X-Todo-Event"]
    r = api.post(f"/api/events/{ev}/revert")
    assert r.status_code == 200 and r.json()["reverts"] == [ev]
    assert [t["title"] for t in api.get("/api/tasks").json()["tasks"]] == ["c", "x", "b", "a"]
    assert api.post(f"/api/events/{ev}/revert").status_code == 409
    assert api.post("/api/events/nope/revert").status_code == 404
    m = api.post(f"/api/tasks/{a['id']}/move", json={"parent": c["id"]})
    api.patch(f"/api/tasks/{a['id']}", json={"title": "a2"})
    r = api.post(f"/api/events/{m.headers['X-Todo-Event']}/revert").json()
    assert r["task"]["parent"] is None and r["task"]["position"] == 4 and r["task"]["title"] == "a2"


def test_move_archive(api):
    p = api.post("/api/tasks", json={"title": "Parent"}).json()
    c = api.post("/api/tasks", json={"title": "Child"}).json()
    assert api.post(f"/api/tasks/{c['id']}/move", json={"parent": p["id"]}).json()["parent"] == p["id"]
    assert api.post(f"/api/tasks/{p['id']}/move", json={"parent": c["id"]}).status_code == 400
    assert api.post(f"/api/tasks/{c['id']}/move", json={"parent": None}).json()["parent"] is None
    api.patch(f"/api/tasks/{c['id']}", json={"parent": p["id"]})
    assert api.post(f"/api/tasks/{p['id']}/archive").json()["archived"]
    assert api.get("/api/tasks").json()["tasks"] == []
    assert api.post(f"/api/tasks/{p['id']}/unarchive").json()["archived"] is None
    assert len(api.get("/api/tasks").json()["tasks"]) == 2


def test_errors(api):
    api.post("/api/tasks", json={"title": "Wash car"})
    api.post("/api/tasks", json={"title": "Wash dog"})
    r = api.get("/api/tasks/wash")
    assert r.status_code == 409 and len(r.json()["candidates"]) == 2
    assert api.get("/api/tasks/zzzz").status_code == 404
    assert api.post("/api/tasks", json={"title": "  "}).status_code == 400
    assert api.post("/api/tasks", json=["not", "an", "object"]).status_code == 400


def test_etag(api):
    r = api.get("/api/tasks")
    etag = r.headers["etag"]
    assert api.get("/api/tasks", headers={"If-None-Match": etag}).status_code == 304
    api.post("/api/tasks", json={"title": "new"})
    r2 = api.get("/api/tasks", headers={"If-None-Match": etag})
    assert r2.status_code == 200 and r2.headers["etag"] != etag
    assert r2.json()["version"] == r2.headers["etag"].strip('"')


def test_summary(api):
    assert api.get("/api/summary").json()["text"] == "nothing due"
    api.post("/api/tasks", json={"title": "Overdue one", "due": "2026-11-01"})
    api.post("/api/tasks", json={"title": "Today one", "due": "today"})
    api.post("/api/tasks", json={"title": "Not yet", "due": "tomorrow"})
    api.post("/api/tasks", json={"title": "Research", "assignee": "claude"})
    # Claude's jobs and the steps a run adds under one are not Alex's chores, even when dated.
    job = api.post("/api/tasks", json={"title": "Look into the garage", "assignee": "claude", "due": "today"}).json()
    api.post("/api/tasks", json={"title": "Read the logs", "parent": job["id"], "due": "today"},
             headers={"X-Todo-Source": "claude"})
    s = api.get("/api/summary").json()
    assert (s["due"], s["due_today"], s["overdue"], s["claude"]) == (2, 1, 1, 2)
    assert s["titles"] == ["Overdue one", "Today one"]
    assert s["text"] == "2 due: Overdue one, Today one"


def test_say(api, env):
    _, _, tmp = env
    r = api.post("/api/say", json={"phrase": "add subtask polish the widgets to things to polish"},
                 headers={"X-Todo-Source": "ha"})
    assert r.status_code == 202
    body = r.json()
    assert body["phrase"].startswith("add subtask") and body["source"] == "ha" and body["id"]
    t = api.get(f"/api/tasks/{body['task']}").json()   # /api/say is a capture: a task, as said
    assert t["title"] == "add subtask polish the widgets to things to polish"
    assert t["capture"]["id"] == body["id"]
    assert not (tmp / "state" / "inbox.jsonl").exists()
    assert api.post("/api/say", json={"phrase": " "}).status_code == 400


def test_web_files_are_revalidated(env):
    app, _, _ = env
    r = TestClient(app).get("/")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"


def test_a_page_at_any_path_is_the_app(env):
    """todo ntes: d/todo/buy milk opens /buy%20milk; the server answers with the app, which adds it.
    Only a browser opening a page: a missing file, script or API route is still a 404, and nothing is saved here."""
    app, _, tmp = env
    c = TestClient(app)
    nav = {"Sec-Fetch-Mode": "navigate", "Accept": "text/html"}
    r = c.get("/buy%20milk", headers=nav)
    assert r.status_code == 200 and r.text == "<h1>hi</h1>"
    assert c.get("/a/b", headers={"Accept": "text/html,*/*"}).text == "<h1>hi</h1>"   # no Sec-Fetch-*: Accept says page
    assert c.get("/buy%20milk").status_code == 404                                 # not a page load
    assert c.get("/buy%20milk", headers={"Sec-Fetch-Mode": "no-cors", "Accept": "text/html"}).status_code == 404
    assert c.get("/assets/nope.js", headers=nav).status_code == 404
    assert c.get("/api/nope", headers=nav).status_code in (401, 404)
    assert c.post("/buy%20milk", headers=nav).status_code in (404, 405)
    assert not (tmp / "data" / "tasks.json").exists() or "buy milk" not in (tmp / "data" / "tasks.json").read_text()


def test_snooze_drops_task_from_due_and_summary_until_its_day(api, monkeypatch):
    t = api.post("/api/tasks", json={"title": "Clean toilets", "every": "3w"}).json()
    assert api.get("/api/summary").json()["due"] == 1
    r = api.post(f"/api/tasks/{t['id']}/snooze", json={"until": "weekend"})
    assert r.status_code == 200 and r.json()["hide_until"] == "2026-11-14" and r.json()["due"] == "2026-11-09"
    assert api.get("/api/summary").json()["text"] == "nothing due"
    assert api.get("/api/tasks?due=true").json()["tasks"] == []
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-14")
    s = api.get("/api/summary").json()
    assert s["overdue"] == 1 and s["titles"] == ["Clean toilets"]
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-09")
    assert api.post(f"/api/tasks/{t['id']}/unsnooze").json()["hide_until"] is None
    assert api.get("/api/summary").json()["due"] == 1
    r = api.post(f"/api/tasks/{t['id']}/snooze")          # no body: tomorrow
    assert r.json()["hide_until"] == "2026-11-10"
    assert api.post(f"/api/tasks/{t['id']}/snooze", json={"until": "today"}).status_code == 400


def test_settings_roundtrip(api, tmp_path, monkeypatch):
    client = api
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch.json"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    d = client.get("/api/settings").json()
    assert d["settings"]["max_parallel"] == 3 and d["running"] == []
    d = client.put("/api/settings", json={"max_parallel": 2, "model": "sonnet"}).json()
    assert d["settings"]["max_parallel"] == 2 and d["settings"]["model"] == "sonnet"
    assert client.put("/api/settings", json={"max_parallel": 99}).status_code == 400


def test_coordinator_settings(api, tmp_path, monkeypatch):
    """The app's two coordinator switches (MTD-hw6kd1): choices saved, nonsense refused, a hand-set
    "split" left alone and shown as it is."""
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch.json"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    d = api.put("/api/settings", json={"coord_review": "shadow", "coord_intake": "size"}).json()
    assert d["settings"]["coord_review"] == "shadow" and d["settings"]["coord_intake"] == "size"
    assert d["limits"]["coord_review"] == ["on", "shadow", "off"]
    for bad in ({"coord_review": "maybe"}, {"coord_review": True}, {"coord_intake": "big"}):
        assert api.put("/api/settings", json=bad).status_code == 400
    assert dispatch.config()["coord_review"] == "shadow"
    (tmp_path / "dispatch.json").write_text('{"coord_intake": "split", "coord_review": false}')
    d = api.put("/api/settings", json={"max_parallel": 2}).json()
    assert d["settings"]["coord_intake"] == "split" and d["settings"]["coord_review"] == "off"
    d = api.put("/api/settings", json={"coord_review": "on"}).json()
    assert d["settings"]["coord_review"] == "on" and d["settings"]["coord_intake"] == "split"


def test_coord_followup_setting(api, tmp_path, monkeypatch):
    """MTD-t7svgo: the follow-through switch is "on"/"off" in the app and the CLI; a hand-set true/false
    shows as on/off, and "off" really turns it off (not a truthy string). The re-reads are PUTs: a GET
    is reused for SETTINGS_TTL."""
    monkeypatch.setenv("MAGICTODO_DISPATCH_CONFIG", str(tmp_path / "dispatch.json"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))
    d = api.put("/api/settings", json={"coord_followup": "on"}).json()
    assert d["settings"]["coord_followup"] == "on" and d["limits"]["coord_followup"] == ["on", "off"]
    assert dispatch.followup_on(dispatch.config())
    d = api.put("/api/settings", json={"coord_followup": "off"}).json()
    assert d["settings"]["coord_followup"] == "off" and not dispatch.followup_on(dispatch.config())
    for bad in ({"coord_followup": True}, {"coord_followup": "maybe"}):
        assert api.put("/api/settings", json=bad).status_code == 400
    (tmp_path / "dispatch.json").write_text('{"coord_followup": true}')
    assert api.put("/api/settings", json={"max_parallel": 2}).json()["settings"]["coord_followup"] == "on"
    (tmp_path / "dispatch.json").write_text('{"coord_followup": true, "coordinator": false}')
    assert api.put("/api/settings", json={"max_parallel": 2}).json()["settings"]["coord_followup"] == "off"


# --- Claude runs: activity, replies, files, live events (runs_api.py) ---------------------

def claude_run(tmp, title="ZZ job", session="s1", status="handed_back"):
    """A task with a finished run record and a few steps, as dispatch.py leaves them."""
    from magictodo import dispatch, ops
    from magictodo.store import Store
    store = Store(tmp / "data")
    with store.transaction("test") as txn:
        t = ops.add(txn, title)
        ops.add(txn, "Step one", parent=t["id"])
    work = tmp / "work"
    work.mkdir(exist_ok=True)
    key = f"{t['id']}@new"
    with dispatch.state_lock(store) as box:
        box["state"]["runs"][key] = {"task": t["id"], "title": title, "status": status, "attempts": 1,
                                     "starts": ["2026-11-09T10:00:00"], "cwd": str(work),
                                     "unit": "u", "session_id": session, "model": "haiku",
                                     "result": "Need X", "finished": "2026-11-09T10:05:00"}
    (work / "out.md").write_text("# hi\n")
    store.add_step(t["id"], key, "start", "Started", {"attempt": 1})
    store.add_step(t["id"], key, "tool", "Write ~/x", {"tool": "Write", "file": str(work / "out.md")})
    store.add_step(t["id"], key, "result", "Need X", {"status": "needs-alex"})
    return store, t, key, work


def sse_events(text):
    out = []
    for block in text.split("\n\n"):
        lines = dict(ln.split(": ", 1) for ln in block.splitlines() if ln and not ln.startswith(":"))
        if "event" in lines:
            out.append((lines["event"], json.loads(lines["data"]), lines.get("id")))
    return out


def test_activity(api, env):
    _, _, tmp = env
    store, t, key, work = claude_run(tmp)
    a = api.get(f"/api/tasks/{t['id']}/activity").json()
    assert a["task"] == t["id"] and a["can_reply"] and not a["running"]
    assert a["subtasks"] == {"done": 0, "total": 1}
    assert [s["kind"] for s in a["steps"]] == ["start", "tool", "result"]
    (run,) = a["runs"]
    assert run["key"] == key and run["status"] == "handed_back" and run["steps"] == 3
    assert run["session_id"] == "s1" and run["last_step"]["kind"] == "result"
    assert [f["rel"] for f in run["files"]] == ["out.md"]
    after = a["steps"][1]["id"]
    assert [s["kind"] for s in api.get(f"/api/tasks/{t['id']}/activity?after={after}").json()["steps"]] == ["result"]
    r = api.get(f"/api/tasks/{t['id']}/file", params={"path": str(work / "out.md")})
    assert r.status_code == 200 and r.text == "# hi\n"
    assert api.get(f"/api/tasks/{t['id']}/file", params={"path": "/etc/passwd"}).status_code == 404
    runs = api.get("/api/runs").json()
    assert runs["runs"][0]["key"] == key and runs["runs"][0]["last_step"]["summary"] == "Need X"


def test_reply(api, env):
    _, _, tmp = env
    store, t, key, _ = claude_run(tmp)
    assert api.post(f"/api/tasks/{t['id']}/reply", json={"text": "  "}).status_code == 400
    r = api.post(f"/api/tasks/{t['id']}/reply", json={"text": "X is 42"})
    assert r.status_code == 202
    b = r.json()
    assert b["reply"]["status"] == "queued" and b["step"]["kind"] == "message"
    assert b["run"]["replies"][0]["text"] == "X is 42"
    assert store.changed_path.exists()                # so todo-dispatch.path starts a poll
    q = api.post(f"/api/tasks/{t['id']}/reply", json={"text": "why this?", "quote": "  X is 42  "}).json()   # F10
    assert q["reply"]["quote"] == "X is 42" and q["step"]["data"]["quote"] == "X is 42"
    plain = api.post("/api/tasks", json={"title": "No session"}).json()
    r = api.post(f"/api/tasks/{plain['id']}/reply", json={"text": "hi"})
    assert r.status_code == 409 and "no Claude session" in r.json()["error"]


def test_reply_sent_twice_after_a_lost_answer_is_one_message(api, env):
    """The outbox sends a chat message again when the first answer was lost (todo mbag): the same
    X-Todo-Op gets the first answer back, so it is one queued reply and one message step. The
    step carries the op id, so the app can drop its queued copy as soon as the step arrives."""
    _, _, tmp = env
    store, t, key, _ = claude_run(tmp)
    h = {"X-Todo-Op": "op-mbag0001"}
    a = api.post(f"/api/tasks/{t['id']}/reply", json={"text": "test"}, headers=h)
    b = api.post(f"/api/tasks/{t['id']}/reply", json={"text": "test"}, headers=h)
    assert a.status_code == b.status_code == 202 and a.json() == b.json()
    assert b.headers.get("X-Todo-Replayed") == "1"
    assert a.json()["step"]["data"]["op"] == "op-mbag0001"
    assert [x["text"] for x in store.runs()[key]["replies"]] == ["test"]
    msgs = [s for s in api.get(f"/api/tasks/{t['id']}/activity").json()["steps"] if s["kind"] == "message"]
    assert [(s["data"]["text"], s["data"]["op"]) for s in msgs] == [("test", "op-mbag0001")]


def test_follow_up_on_an_archived_job_brings_it_back(api, env):
    _, _, tmp = env
    store, t, key, _ = claude_run(tmp)
    with store.transaction("test") as txn:
        ops.archive(txn, t["id"])
    assert api.get(f"/api/tasks/{t['id']}/activity").json()["can_reply"] is True
    r = api.post(f"/api/tasks/{t['id']}/reply", json={"text": "one more thing"},
                 headers={"x-todo-source": "ha"})
    assert r.status_code == 202, r.text
    assert store.read()[t["id"]]["archived"] is None
    assert store.events()[-1]["op"] == "unarchive" and store.events()[-1]["source"] == "ha"


def test_stop(api, env, monkeypatch):
    from magictodo import dispatch
    _, _, tmp = env
    store, t, key, _ = claude_run(tmp, status="running")
    stopped = []
    monkeypatch.setattr(dispatch, "stop_unit", stopped.append)   # no systemd in tests
    r = api.post(f"/api/tasks/{t['id']}/stop")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["outcome"] == "stopped" and b["run"]["status"] == "stopped" and b["run"]["session_id"] == "s1"
    assert b["run"]["last_step"]["summary"] == "Stopped by you"
    assert stopped == ["u"]
    r = api.post(f"/api/tasks/{t['id']}/stop")
    assert r.status_code == 409 and "nothing" in r.json()["error"]
    assert api.post(f"/api/tasks/{t['id']}/reply", json={"text": "go on"}).status_code == 202


def test_events_stream(api, env):
    _, _, tmp = env
    cursor = api.get("/api/runs").json()["cursor"]
    store, t, key, _ = claude_run(tmp)
    with api.stream("GET", f"/api/events?since={cursor}&max_seconds=0.2") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = r.read().decode()
    evs = sse_events(body)
    names = [e[0] for e in evs]
    assert names[0] == "hello" and names.count("step") == 3 and "run" in names and names[-1] == "tasks"
    tasks_ev = evs[-1][1]
    assert t["id"] in tasks_ev["changed"] and tasks_ev["version"]
    run_ev = next(e[1] for e in evs if e[0] == "run")
    assert run_ev["key"] == key and run_ev["status"] == "handed_back"
    last_id = evs[-1][2]
    # resuming from the last id sends only what is new; a tool result rewrites its step
    tool = store.steps(task=t["id"])[1]
    store.update_step(tool["id"], {"ok": True, "output": "done"})
    with api.stream("GET", "/api/events?max_seconds=0.2", headers={"Last-Event-ID": last_id}) as r:
        evs = sse_events(r.read().decode())
    assert [(e[0], e[1].get("id")) for e in evs[1:]] == [("step", tool["id"])]
    assert evs[1][1]["data"]["output"] == "done"
    # the task filter
    with api.stream("GET", f"/api/events?since={cursor}&task=zzzz&max_seconds=0.2") as r:
        assert [e[0] for e in sse_events(r.read().decode())] == ["hello", "tasks"]


# --- offline writes (MTD-khk7q7): op ids, client ids, the moment of a tick ------------------------

def test_op_id_applies_a_write_once(api):
    """A queued write sent twice (its answer was lost) is applied once; the replay gets the same answer."""
    t = api.post("/api/tasks", json={"title": "ZZ test toilets", "every": "3w", "due": "2026-11-09"}).json()
    h = {"X-Todo-Op": "op-aaaaaaaa"}
    a = api.post(f"/api/tasks/{t['id']}/done", json={"at": "2026-11-09T08:30:00"}, headers=h)
    b = api.post(f"/api/tasks/{t['id']}/done", json={"at": "2026-11-09T08:30:00"}, headers=h)
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert b.headers.get("x-todo-replayed") == "1" and "x-todo-replayed" not in a.headers
    assert len(api.get(f"/api/tasks/{t['id']}/log").json()) == 1
    # a refusal is an answer too: the same op id gets it again
    bad = {"X-Todo-Op": "op-bbbbbbbb"}
    first = api.post("/api/tasks/nope/done", headers=bad)
    again = api.post("/api/tasks/nope/done", headers=bad)
    assert first.status_code == again.status_code == 404 and again.headers.get("x-todo-replayed") == "1"
    assert api.post("/api/tasks", json={"title": "x"}, headers={"X-Todo-Op": "no!"}).status_code == 400


def test_post_with_method_override_is_a_patch(api):
    """The Android outbox sends PATCH as POST + X-HTTP-Method-Override (the JVM can't send PATCH; MTD-nf2d90)."""
    t = api.post("/api/tasks", json={"title": "ZZ test override"}).json()
    h = {"X-HTTP-Method-Override": "PATCH", "X-Todo-Op": "op-override1"}
    r = api.post(f"/api/tasks/{t['id']}", json={"list": "house"}, headers=h)
    assert r.status_code == 200 and r.json()["list"] == "house"
    # only PATCH is overridden: a DELETE override stays a POST (405 on a route without POST)
    assert api.post(f"/api/tasks/{t['id']}", headers={"X-HTTP-Method-Override": "DELETE"}).status_code == 405


def test_chat_started_offline_keeps_its_id_and_starts_once(api):
    """A chat started offline (todo xs4j) is sent with the app's id and an op id: it keeps the id, and
    sending it again after a lost answer doesn't make a second chat. A taken id gets a fresh one."""
    h = {"X-Todo-Op": "op-chat0001"}
    a = api.post("/api/chats", json={"text": "ZZ test offline chat", "id": "k7q2"}, headers=h)
    b = api.post("/api/chats", json={"text": "ZZ test offline chat", "id": "k7q2"}, headers=h)
    assert a.status_code == b.status_code == 201 and a.json() == b.json() == {"id": "k7q2"}
    assert sum(t["title"] == "ZZ test offline chat" for t in api.get("/api/tasks").json()["tasks"]) == 1
    c = api.post("/api/chats", json={"text": "ZZ test another", "id": "k7q2"}).json()["id"]
    assert c != "k7q2" and api.get(f"/api/tasks/{c}").json()["chat"]["about"] is None


def test_offline_tick_counts_from_when_it_was_ticked(api, monkeypatch):
    """Toilets ticked offline on Dec 14 and sent Dec 16: next due is 3 weeks after Dec 14."""
    t = api.post("/api/tasks", json={"title": "ZZ test toilets", "every": "3w", "due": "2026-11-30"}).json()
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-12-16")
    r = api.post(f"/api/tasks/{t['id']}/done", json={"at": "2026-12-14T19:05:00", "expect_due": "2026-11-30"},
                 headers={"X-Todo-Op": "op-cccccccc"}).json()
    assert r["due"] == "2027-01-04" and r["completed"].startswith("2026-12-14T19:05:00")
    assert [x["completed_on"] for x in api.get(f"/api/tasks/{t['id']}/log").json()] == ["2026-12-14"]


def test_tick_after_it_was_done_elsewhere_is_refused(api):
    """Ticked in Keep while the phone was offline: the phone's queued tick is not a second completion."""
    t = api.post("/api/tasks", json={"title": "ZZ test toilets", "every": "3w", "due": "2026-11-09"}).json()
    api.post(f"/api/tasks/{t['id']}/done")   # Keep
    r = api.post(f"/api/tasks/{t['id']}/done", json={"at": "2026-11-09T10:00:00", "expect_due": "2026-11-09"})
    assert r.status_code == 409 and "changed since" in r.json()["error"]
    assert len(api.get(f"/api/tasks/{t['id']}/log").json()) == 1


def test_client_ids_for_tasks_made_offline(api, env):
    a = api.post("/api/tasks", json={"title": "ZZ test offline", "id": "zz01"}).json()
    assert a["id"] == "zz01"
    sub = api.post("/api/tasks", json={"title": "ZZ test sub", "parent": "zz01", "id": "zz02"}).json()
    assert sub["id"] == "zz02" and sub["parent"] == "zz01"
    clash = api.post("/api/tasks", json={"title": "ZZ test clash", "id": "zz01"}).json()
    assert clash["id"] != "zz01"   # taken: a fresh id, which the app maps
    junk = api.post("/api/tasks", json={"title": "ZZ test junk", "id": "../x"}).json()
    assert len(junk["id"]) == 4
    c = api.post("/api/capture", json={"text": "ZZ test captured offline", "id": "zz03", "time": "2026-11-09T07:00:00"}).json()
    assert c["id"] == "zz03" and c["capture"]["time"].startswith("2026-11-09T07:00:00")


def test_chats_api(api, env):
    _, _, tmp = env
    assert api.post("/api/chats", json={"text": "  "}).status_code == 400
    assert api.post("/api/chats", json={"text": "hi", "about": "zzzz"}).status_code == 404
    top = api.post("/api/tasks", json={"title": "Widgets project", "assignee_cwd": str(tmp / "proj")}).json()
    sub = api.post("/api/tasks", json={"title": "Polish", "parent": top["id"]}).json()
    r = api.post("/api/chats", json={"text": "How is this going?\nPlease be brief.", "about": sub["id"]})
    assert r.status_code == 201
    t = api.get(f"/api/tasks/{r.json()['id']}").json()
    assert t["chat"] == {"about": sub["id"]} and t["assignee"] == "claude" and t["parent"] is None
    assert t["assignee_cwd"] == str(tmp / "proj")             # from the ancestor
    assert t["title"] == "How is this going?" and t["notes"] == "How is this going?\nPlease be brief."
    assert t["due"] is None and t["list"] is None
    assert any(x["id"] == t["id"] and x["chat"] == t["chat"] for x in api.get("/api/tasks?all=1").json()["tasks"])
    r = api.post("/api/chats", json={"text": "x" * 200, "cwd": str(tmp / "elsewhere"), "about": sub["id"]})
    t2 = api.get(f"/api/tasks/{r.json()['id']}").json()
    assert t2["assignee_cwd"] == str(tmp / "elsewhere") and len(t2["title"]) == 80   # explicit cwd wins
    r = api.post("/api/chats", json={"text": "free chat"})
    t3 = api.get(f"/api/tasks/{r.json()['id']}").json()
    assert t3["chat"] == {"about": None} and t3["assignee_cwd"] is None


def test_incognito_chat_api(api, env):
    """todo smwj: POST /api/chats {incognito: true} runs in its own folder; DELETE erases it."""
    _, _, tmp = env
    top = api.post("/api/tasks", json={"title": "Widgets project", "assignee_cwd": str(tmp / "proj")}).json()
    r = api.post("/api/chats", json={"text": "ZZ test secret chat", "about": top["id"], "incognito": True})
    assert r.status_code == 201
    tid = r.json()["id"]
    t = api.get(f"/api/tasks/{tid}").json()
    assert t["chat"] == {"about": top["id"], "incognito": True, "project": str(tmp / "proj")}
    assert t["assignee_cwd"].endswith(f"/incognito/{tid}")
    assert api.delete(f"/api/chats/{top['id']}").status_code == 400   # not an incognito chat
    assert api.patch(f"/api/chats/{top['id']}", json={"keep_min": 60}).status_code == 400
    assert api.patch("/api/chats/zzzz", json={"keep_min": 60}).status_code == 404
    assert api.patch(f"/api/chats/{tid}", json={"keep_min": "soon"}).status_code == 400
    assert api.patch(f"/api/chats/{tid}", json={"keep_min": 60}).json() == {"id": tid, "keep_min": 60}
    assert api.get(f"/api/tasks/{tid}").json()["chat"]["keep_min"] == 60
    assert api.patch(f"/api/chats/{tid}", json={"keep_min": None}).json() == {"id": tid, "keep_min": None}
    assert api.delete("/api/chats/zzzz").status_code == 404
    r = api.delete(f"/api/chats/{tid}")
    assert r.status_code == 200 and r.json() == {"erased": tid}
    assert api.get(f"/api/tasks/{tid}").status_code == 404
    assert top["id"] in {x["id"] for x in api.get("/api/tasks?all=1").json()["tasks"]}


def test_tasks_carry_modified_and_cost(api, env):
    """The app's sorts (todo 7y9a): each row has its last change time and its Claude runs' cost,
    and a run's cost changing moves the list's ETag so the app refetches."""
    from magictodo.store import Store, save_run
    _, _, tmp = env
    a = api.post("/api/tasks", json={"title": "ZZ test a"}).json()
    b = api.post("/api/tasks", json={"title": "ZZ test b"}).json()
    api.patch(f"/api/tasks/{a['id']}", json={"notes": "later"})
    rows = {x["id"]: x for x in api.get("/api/tasks").json()["tasks"]}
    assert rows[a["id"]]["modified"] >= rows[b["id"]]["modified"] >= rows[b["id"]]["created"]
    assert rows[a["id"]]["cost_usd"] == 0
    r0 = api.get("/api/tasks")
    st = Store(tmp / "data")
    with st.write() as conn:
        save_run(conn, f"{a['id']}@new", {"task": a["id"], "status": "done", "starts": [], "api_equiv_usd": 1.5})
        save_run(conn, f"{a['id']}@x", {"task": a["id"], "status": "done", "starts": [], "api_equiv_usd": 0.25})
    r1 = api.get("/api/tasks")
    assert r1.headers["etag"] != r0.headers["etag"]
    assert {x["id"]: x["cost_usd"] for x in r1.json()["tasks"]}[a["id"]] == 1.75
    with st.write() as conn:   # same cost again: no new ETag
        save_run(conn, f"{a['id']}@x", {"task": a["id"], "status": "done", "starts": [], "api_equiv_usd": 0.25})
    assert api.get("/api/tasks").headers["etag"] == r1.headers["etag"]


def test_answer_again_model(api):
    t = api.post("/api/tasks", json={"title": "job", "tags": ["needs-alex", "model:opus"], "notes": "n"}).json()
    r = api.post(f"/api/tasks/{t['id']}/answer", json={"text": " yes do it "})
    assert r.status_code == 200
    a = r.json()
    assert a["assignee"] == "claude" and "needs-alex" not in a["tags"]
    assert a["notes"].startswith("n\n[") and a["notes"].endswith(" Alex] yes do it")
    assert api.post(f"/api/tasks/{t['id']}/answer", json={"text": " "}).status_code == 400
    assert api.post("/api/tasks/nope/answer", json={"text": "x"}).status_code == 404
    m = api.post(f"/api/tasks/{t['id']}/model", json={"model": "sonnet"}).json()
    assert m["tags"] == ["model:sonnet"]
    assert api.post(f"/api/tasks/{t['id']}/model", json={"model": None}).json()["tags"] == []
    api.post(f"/api/tasks/{t['id']}/done")
    assert api.get(f"/api/tasks/{t['id']}").json()["status"] == "done"
    g = api.post(f"/api/tasks/{t['id']}/again").json()
    assert g["status"] == "open" and g["assignee"] == "claude"
    open_ = api.post("/api/tasks", json={"title": "open job", "tags": ["needs-alex"]}).json()
    g = api.post(f"/api/tasks/{open_['id']}/again").json()
    assert g["assignee"] == "claude" and g["tags"] == []


def test_refs_routes(api):
    t = api.post("/api/tasks", json={"title": "Vacuum stairs"}).json()
    ref = f"task:{t['id']}"
    assert api.get("/api/refs").json() == {"rev": "0", "refs": []}
    one = api.get(f"/api/refs/{ref}").json()
    assert one["title"] == "Vacuum stairs" and one["hidden"] is False and one["route"] == f"#/i/task/{t['id']}"
    put = api.put(f"/api/refs/{ref}", json={"hidden": True})
    assert put.status_code == 200 and put.json()["hidden"] is True and put.json()["rev"] == "1"
    assert api.get("/api/refs?hidden=1").json()["refs"][0]["ref"] == ref
    assert api.get(f"/api/refs/{ref}").json()["hidden"] is True
    assert api.get("/api/tasks").json()["tasks"] == []
    assert api.get("/api/tasks?all=1").json()["tasks"][0]["hidden"] is True
    api.put(f"/api/refs/{ref}", json={"hidden": False})
    assert api.get("/api/refs?hidden=1").json()["refs"] == []
    assert len(api.get("/api/tasks").json()["tasks"]) == 1
    # a path-shaped id, a job, an unknown task, a malformed ref
    assert api.put("/api/refs/doc:mtd:docs/chat.md", json={"hidden": True}).json()["id"] == "mtd:docs/chat.md"
    assert api.put("/api/refs/job:nightly", json={"state": {"full": True}}).json()["state"] == {"full": True}
    assert api.put("/api/refs/task:zzzz", json={"hidden": True}).status_code == 404
    assert api.get("/api/refs/nokind:x").status_code == 400
    assert api.put("/api/refs/nokind:x", json={"hidden": True}).status_code == 400


def test_hide_is_in_history_and_undone_through_revert(api):
    """Panes F5: a task's hide is an event named in X-Todo-Event; History lists it and its revert shows the task."""
    t = api.post("/api/tasks", json={"title": "ZZ test hide undo"}).json()
    put = api.put(f"/api/refs/task:{t['id']}", json={"hidden": True}, headers={"X-Todo-Source": "android"})
    eid = put.headers["X-Todo-Event"]
    assert put.json()["events"] == [eid]
    row = api.get("/api/history?mine=1").json()["events"][0]
    assert (row["id"], row["verb"], row["source"], row["undoable"]) == (eid, "hide", "android", True)
    assert api.post(f"/api/events/{eid}/revert").status_code == 200
    assert api.get(f"/api/refs/task:{t['id']}").json()["hidden"] is False
    assert len(api.get("/api/tasks").json()["tasks"]) == 1
    assert api.post(f"/api/events/{eid}/revert").status_code == 409


def test_refs_event_on_the_live_stream(env):
    import asyncio

    from magictodo import refs, runs_api
    from magictodo.store import Store
    store = Store(env[2] / "data")

    async def go():
        async def gone():
            return False
        got = []
        async for chunk in runs_api.sse_stream(store, None, None, gone, max_seconds=3):
            got.append(chunk)
            if len(got) == 1:
                refs.set_state(store, "job:x", hidden=True)
            if "event: refs" in chunk:
                return got
        return got
    ev = sse_events("".join(asyncio.run(go())))
    assert ("refs", {"rev": "1"}, None) in ev
