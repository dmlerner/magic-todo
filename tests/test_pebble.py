"""The Pebble view (magictodo/pebble.py, /api/pebble): projects found under a temp life/ tree,
tickets read through the real pb, Ask Alex answers written to a temp .pebble only."""

import json
import os
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from magictodo import pebble
from magictodo.server import create_app

pytestmark = pytest.mark.skipif(not Path(pebble.pb_bin()).exists(), reason="pb is not installed")

ASK_DESC = ("One decision. Should the housekeeper see a list?\n\n"
            "Recommended default: (a) yes, mirror it. Options: (a) yes, (b) no.\n\nReply with a or b.")


def pb(cwd: Path, *args):
    return pebble.run_pb(cwd, *args)


def test_tests_never_reach_the_share_pb_shim(tmp_path):
    """MTD-z0tqz9: run from a parallel job's share, pb must still run in the temp folder it is given,
    not through the share's shim, which cds into the main copy and writes its real .pebble."""
    for d in os.environ.get("PATH", "").split(os.pathsep):
        f = Path(d) / "pb"
        assert not (f.is_file() and "magic-todo share shim" in f.read_text(errors="ignore")[:200]), d
    assert "magic-todo share shim" not in Path(pebble.pb_bin()).read_text(errors="ignore")[:200]
    d = make_project(tmp_path, "area/zzshimcheck")
    tid = pb(d, "create", "ZZ test shim check")["id"]
    assert (d / ".pebble").is_dir() and pb(d, "show", tid)["title"] == "ZZ test shim check"


def make_project(life: Path, rel: str) -> Path:
    d = life / rel
    d.mkdir(parents=True)
    return d


@pytest.fixture(scope="module")
def life_template(tmp_path_factory):
    """life/area/alpha (an ask, open work, in progress, a closed one, a blocked Watch),
    life/other/beta (one ask), and .pebble folders the scan must skip. Built once (pb takes about
    a second a call); each test gets its own copy."""
    life = tmp_path_factory.mktemp("tpl") / "life"
    a = make_project(life, "area/alpha")
    ask = pb(a, "create", "Ask Alex: should the housekeeper see a list?", "--description", ASK_DESC)["id"]
    work = pb(a, "create", "Build the thing", "--description", "Read **docs/plan.md** first.")["id"]
    going = pb(a, "create", "Half done")["id"]
    pb(a, "claim", going)
    gone = pb(a, "create", "Finished long ago")["id"]
    pb(a, "close", gone)
    watch = pb(a, "create", "Watch: the parts arrive")["id"]
    pb(a, "update", watch, "--status", "blocked")
    pb(a, "update", ask, "--status", "blocked")
    b = make_project(life, "other/beta")
    bask = pb(b, "create", "Ask Alex: tea or coffee?")["id"]
    pb(b, "update", bask, "--status", "blocked")
    for skipped in ("_archive/old", "area/alpha/node_modules/pkg", "venv/x"):
        (make_project(life, skipped) / ".pebble").mkdir()
    return {"root": life, "ask": ask, "work": work, "going": going, "gone": gone, "watch": watch, "bask": bask}


@pytest.fixture
def life(tmp_path, life_template):
    root = tmp_path / "life"
    shutil.copytree(life_template["root"], root)
    return {**life_template, "root": root, "alpha": root / "area/alpha", "beta": root / "other/beta"}


@pytest.fixture
def api(tmp_path, life, monkeypatch):
    monkeypatch.setenv("MAGICTODO_LIFE", str(life["root"]))
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    app.state.pebble.wait()
    return TestClient(app, headers={"Authorization": f"Bearer {token}"}), app.state.pebble


def settle(api_client, idx):
    """GET /api/pebble until no refresh is going."""
    for _ in range(200):
        idx.wait()
        v = api_client.get("/api/pebble").json()
        if not v["refreshing"] and not v["loading"]:
            return v
        time.sleep(0.05)
    raise AssertionError("pebble never settled")


def proj(view, key):
    return next(p for p in view["projects"] if p["key"] == key)


def test_discover_skips_archive_and_dependencies(life):
    found = pebble.discover(life["root"])
    assert found == [str(life["alpha"]), str(life["beta"])]
    assert pebble.discover(life["root"], depth=0) == []


def test_recommended():
    assert pebble.recommended(ASK_DESC) == "(a) yes, mirror it."
    assert pebble.recommended("Recommended: keep To-do.\nMore text") == "keep To-do."
    assert pebble.recommended("**Recommended default:** b") == "b"
    assert pebble.recommended("no default here") is None
    assert pebble.ASK_RE.match("ZZ test Ask Alex: a live check") and not pebble.ASK_RE.match("Re: Ask Alex")
    assert pebble.recommended("Recommended default: " + "x" * 400) is None


def test_view_lists_live_tickets_and_asks(api, life):
    client, idx = api
    v = settle(client, idx)
    assert [p["rel"] for p in v["projects"]] == ["area/alpha", "other/beta"]
    a = proj(v, "alpha")
    ids = {t["id"]: t for t in a["tickets"]}
    assert life["gone"] not in ids   # closed tickets are left out
    assert set(ids) == {life["ask"], life["work"], life["going"], life["watch"]}
    assert a["counts"] == {"in_progress": 1, "open": 1, "blocked": 2, "asks": 1}
    ask = ids[life["ask"]]
    assert ask["ask"] and ask["status"] == "blocked"
    assert ask["description"] == ASK_DESC   # in full: Alex answers without the code
    assert ask["recommended"] == "(a) yes, mirror it."
    assert not ids[life["watch"]]["ask"]   # blocked, but a Watch, not a question
    assert ids[life["work"]]["description"] == "Read **docs/plan.md** first."
    assert proj(v, "beta")["counts"]["asks"] == 1
    assert v["settings"] == {"extra": [], "hidden": []}


def test_etag(api):
    client, idx = api
    settle(client, idx)
    r = client.get("/api/pebble")
    r2 = client.get("/api/pebble", headers={"If-None-Match": r.headers["etag"]})
    assert r2.status_code == 304


def test_answer_comments_and_reopens(api, life):
    client, idx = api
    settle(client, idx)
    r = client.post(f"/api/pebble/alpha/{life['ask']}/answer", json={"text": "-1 on (b); go with (a)"})
    assert r.status_code == 200, r.text
    t = r.json()["ticket"]
    assert t["status"] == "open" and not t["ask"]
    assert t["comments"][-1]["text"] == "Alex (in the to-do app): -1 on (b); go with (a)"
    idx.wait_writes()
    shown = pb(life["alpha"], "show", life["ask"])   # really in the project's Pebble
    assert shown["status"] == "open"
    assert shown["comments"][-1]["text"].endswith("go with (a)")
    v = client.get("/api/pebble").json()   # the cache has it at once, without a re-read
    assert proj(v, "alpha")["counts"]["asks"] == 0
    # Answered already: not waiting on Alex any more.
    assert client.post(f"/api/pebble/alpha/{life['ask']}/answer", json={"text": "again"}).status_code == 409
    # Undo while no session has picked it up: blocked again, with a comment saying so.
    r = client.post(f"/api/pebble/alpha/{life['ask']}/unanswer")
    assert r.status_code == 200 and r.json()["ticket"]["status"] == "blocked" and r.json()["ticket"]["ask"]
    idx.wait_writes()
    shown = pb(life["alpha"], "show", life["ask"])
    assert shown["status"] == "blocked" and "withdrew" in shown["comments"][-1]["text"]


def test_answer_errors(api, life):
    client, idx = api
    settle(client, idx)
    assert client.post(f"/api/pebble/alpha/{life['ask']}/answer", json={"text": "  "}).status_code == 400
    assert client.post(f"/api/pebble/nope/{life['ask']}/answer", json={"text": "x"}).status_code == 404
    assert client.post("/api/pebble/alpha/--status/answer", json={"text": "x"}).status_code == 400
    assert client.post(f"/api/pebble/alpha/{life['bask']}/answer", json={"text": "x"}).status_code == 404
    assert client.post(f"/api/pebble/alpha/{life['work']}/answer", json={"text": "x"}).status_code == 409
    assert client.post(f"/api/pebble/alpha/{life['work']}/unanswer").status_code == 409


def test_settings_hide_and_add(api, life, tmp_path):
    client, idx = api
    settle(client, idx)
    outside = tmp_path / "elsewhere" / "gamma"
    outside.mkdir(parents=True)
    gid = pb(outside, "create", "Gamma work")["id"]
    r = client.put("/api/pebble/settings", json={"hidden": ["area/alpha"], "extra": [str(outside)]})
    assert r.status_code == 200, r.text
    v = settle(client, idx)
    assert v["settings"]["hidden"] == [str(life["alpha"])]
    a = proj(v, "alpha")
    assert a["hidden"] and a["tickets"] == [] and a["counts"]["asks"] == 0
    g = proj(v, "gamma")
    assert g["extra"] and not g["found"] and g["rel"] == str(outside)
    assert [t["id"] for t in g["tickets"]] == [gid]
    assert client.put("/api/pebble/settings", json={"extra": [str(tmp_path)]}).status_code == 400
    assert json.loads((tmp_path / "cfg" / "pebble.json").read_text())["extra"] == [str(outside)]


def test_reads_only_what_changed_and_keeps_a_disk_cache(tmp_path, life, monkeypatch):
    calls = []
    real = pebble.run_pb

    def counting(cwd, *args, **kw):
        calls.append((Path(cwd).name, args[0]))
        return real(cwd, *args, **kw)

    monkeypatch.setattr(pebble, "run_pb", counting)
    idx = pebble.Pebble(tmp_path / "cfg", tmp_path / "state", root=life["root"])
    idx.refresh()
    assert {c[0] for c in calls} == {"alpha", "beta"}
    calls.clear()
    idx.refresh()
    assert calls == []   # nothing changed: no pb at all
    real(life["beta"], "create", "New beta work")
    idx.refresh()
    assert {c[0] for c in calls} == {"beta"}
    # A restart serves the last read at once, from the disk cache.
    calls.clear()
    again = pebble.Pebble(tmp_path / "cfg", tmp_path / "state", root=life["root"])
    v = again.view(kick=False)
    assert not v["loading"] and len(proj(v, "beta")["tickets"]) == 2 and calls == []


def test_a_broken_project_does_not_hide_the_others(tmp_path, life):
    (life["beta"] / ".pebble" / "issues.jsonl").write_text("not json\n")
    idx = pebble.Pebble(tmp_path / "cfg", tmp_path / "state", root=life["root"])
    idx.refresh()
    v = idx.view(kick=False)
    assert proj(v, "alpha")["counts"]["asks"] == 1
    b = proj(v, "beta")
    assert b["error"] or b["tickets"] == []   # pb may skip the bad line or fail; never raises


def test_duplicate_folder_names_get_distinct_keys(tmp_path):
    life = tmp_path / "life"
    for rel in ("a/notes", "b/notes"):
        pb(make_project(life, rel), "create", "x")
    idx = pebble.Pebble(tmp_path / "cfg", tmp_path / "state", root=life)
    idx.refresh()
    assert sorted(p["key"] for p in idx.view(kick=False)["projects"]) == ["a-notes", "b-notes"]
    assert os.environ["MAGICTODO_LIFE"] != str(pebble.MAIN_ROOT.parents[1])


def test_discover_ignores_tracker_at_root(life):
    (life["root"] / ".pebble").mkdir(exist_ok=True)
    assert str(life["root"]) not in pebble.discover(life["root"])


def test_answer_returns_before_pb_and_failure_shows(api, life, monkeypatch):
    client, idx = api
    settle(client, idx)
    real = pebble.run_pb
    def slow(cwd, *a, **k):
        time.sleep(0.5)
        return real(cwd, *a, **k)
    monkeypatch.setattr(pebble, "run_pb", slow)
    t0 = time.monotonic()
    r = client.post(f"/api/pebble/alpha/{life['ask']}/answer", json={"text": "a"})
    assert r.status_code == 200 and time.monotonic() - t0 < 0.4
    assert r.json()["ticket"]["status"] == "open"
    idx.wait_writes()
    assert pb(life["alpha"], "show", life["ask"])["status"] == "open"
    assert proj(client.get("/api/pebble").json(), "alpha")["write_error"] is None
    # A failing pb: the ticket goes back to waiting on Alex, and the project says why.
    def broken(cwd, *a, **k):
        raise pebble.PebbleError("disk full")
    monkeypatch.setattr(pebble, "run_pb", broken)
    r = client.post(f"/api/pebble/alpha/{life['ask']}/unanswer")
    assert r.status_code == 200 and r.json()["ticket"]["status"] == "blocked"
    idx.wait_writes()
    a = proj(client.get("/api/pebble").json(), "alpha")
    assert "disk full" in a["write_error"]["text"]
    assert next(x for x in a["tickets"] if x["id"] == life["ask"])["status"] == "open"


def test_report_files_a_ticket_in_the_right_project(api, life, monkeypatch, tmp_path):
    """todo yhtg: the app's Report button. The key given wins; else the project a folder is in (a
    parallel job's share counts as its main copy); else magic-todo itself."""
    client, idx = api
    home = make_project(life["root"], "personal/magic-todo")
    pb(home, "create", "ZZ test seed")
    idx.refresh(rescan=True)
    long = "The Today list jumps when I tick a row " + "and then some more words " * 6
    r = client.post("/api/pebble/report", json={
        "text": long + "\nsecond line", "context": {"page": "Today", "url": "https://x/#/today", "task": "ab12 Tidy"}})
    assert r.status_code == 200, r.text
    t = r.json()["ticket"]
    assert t["project"] == "magic-todo" and t["type"] == "bug" and t["priority"] == 1
    assert t["title"].endswith("…") and len(t["title"]) <= 91 and "\n" not in t["title"]
    shown = pb(home, "show", t["id"])
    assert shown["type"] == "bug" and shown["priority"] == 1 and shown["title"] == t["title"]
    assert "second line" in shown["description"] and "- Page: Today" in shown["description"]
    assert "- Task: ab12 Tidy" in shown["description"]
    # A folder inside alpha files in alpha; an idea is a task; the key given wins over the folder.
    sub = life["alpha"] / "src"
    sub.mkdir()
    r = client.post("/api/pebble/report", json={"text": "-dash title", "folder": str(sub), "kind": "task"})
    assert r.status_code == 200, r.text
    t = r.json()["ticket"]
    assert t["project"] == "alpha" and pb(life["alpha"], "show", t["id"])["title"] == "-dash title"
    assert pb(life["alpha"], "show", t["id"])["type"] == "task"
    r = client.post("/api/pebble/report", json={"text": "x", "project": "beta", "folder": str(sub), "priority": 3})
    assert r.json()["ticket"]["project"] == "beta"
    # A share of alpha (shares/area-alpha/<task>/...) counts as alpha.
    monkeypatch.setattr("magictodo.share.shares_root", lambda: tmp_path / "shares")
    assert idx.project_for(tmp_path / "shares/area-alpha/ab12/src") == str(life["alpha"])
    assert idx.project_for(tmp_path / "elsewhere") is None
    # The new tickets show in the Pebble view after the re-read the report kicked.
    v = settle(client, idx)
    assert any(x["title"] == "-dash title" for x in proj(v, "alpha")["tickets"])


def test_report_attaches_a_screenshot(api, life, tmp_path, monkeypatch):
    """MTD-dpj2xj: the page's screenshot is saved beside task attachments and its path is in the ticket."""
    import base64
    client, idx = api
    settle(client, idx)
    png = b"\x89PNG\r\n\x1a\nfake"
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    r = client.post("/api/pebble/report", json={"text": "looks wrong", "project": "alpha", "screenshot": url})
    assert r.status_code == 200, r.text
    t = r.json()["ticket"]
    shot = Path(t["screenshot"])
    assert shot.parent == (tmp_path / "data" / "attachments" / "reports").resolve()
    assert shot.name.startswith("alpha-") and shot.suffix == ".png" and shot.read_bytes() == png
    assert f"- Screenshot: {shot}" in pb(life["alpha"], "show", t["id"])["description"]
    # Bad images are refused before anything is filed; a failed pb leaves no stray file.
    for bad in ("data:text/plain;base64,aGk=", "data:image/png;base64,***", 5):
        assert client.post("/api/pebble/report", json={"text": "x", "project": "alpha", "screenshot": bad}).status_code == 400
    def broken(cwd, *a, **k):
        raise pebble.PebbleError("disk full")
    monkeypatch.setattr(pebble, "run_pb", broken)
    assert client.post("/api/pebble/report", json={"text": "x", "project": "alpha", "screenshot": url}).status_code == 502
    assert list(shot.parent.iterdir()) == [shot]


def test_report_errors(api, life):
    client, idx = api
    settle(client, idx)
    assert client.post("/api/pebble/report", json={"text": "  "}).status_code == 400
    assert client.post("/api/pebble/report", json={"text": "x", "project": "nope"}).status_code == 404
    assert client.post("/api/pebble/report", json={"text": "x", "project": "alpha", "kind": "epic"}).status_code == 400
    assert client.post("/api/pebble/report", json={"text": "x", "project": "alpha", "priority": 9}).status_code == 400
    assert client.post("/api/pebble/report", json={"text": "x", "context": "no"}).status_code == 400
    # No folder given and no magic-todo project in this life/ tree: say so.
    assert client.post("/api/pebble/report", json={"text": "x"}).status_code == 404


def test_hidden_projects_live_in_ref_state(api, life, tmp_path):
    """Panes F3 (MTD-l459m3): a hidden project is a `project:<key>` row in ref_state. The settings route still
    takes and gives the folder list (old clients); `todo hide project:<key>` hides it too; an unhidden project
    is read at once."""
    from magictodo import refs
    client, idx = api
    settle(client, idx)
    assert client.put("/api/pebble/settings", json={"hidden": ["area/alpha"]}).status_code == 200
    assert refs.hidden_ids(idx.store, "project") == {"alpha"}
    cfg = tmp_path / "cfg" / "pebble.json"
    assert not cfg.exists() or "hidden" not in json.loads(cfg.read_text())   # not in the file any more
    assert client.get("/api/refs/project:alpha").json()["hidden"]
    refs.set_state(idx.store, "project:beta", hidden=True)   # what `todo hide project:beta` does
    v = settle(client, idx)
    assert proj(v, "beta")["hidden"] and proj(v, "beta")["tickets"] == []
    assert v["settings"]["hidden"] == [str(life["alpha"]), str(life["beta"])]
    refs.set_state(idx.store, "project:alpha", hidden=False)
    v = settle(client, idx)   # read without waiting out CHECK_S
    assert not proj(v, "alpha")["hidden"] and proj(v, "alpha")["counts"]["asks"] == 1
    # the whole list, as an old client sends it: beta out of it is unhidden
    assert client.put("/api/pebble/settings", json={"hidden": []}).json()["settings"]["hidden"] == []
    assert refs.hidden_ids(idx.store, "project") == set()


def test_old_hidden_list_is_migrated(tmp_path, life):
    """A pebble.json written before F3 has `hidden` folders: the first look moves them to ref_state and drops
    the key, keeping `extra`."""
    from magictodo import refs
    from magictodo.store import Store
    cfg = tmp_path / "cfg2"
    cfg.mkdir()
    (cfg / "pebble.json").write_text(json.dumps({"extra": [], "hidden": [str(life["beta"])]}))
    store = Store(tmp_path / "data2")
    idx = pebble.Pebble(cfg, tmp_path / "state2", life["root"], store=store)
    idx.found = pebble.discover(life["root"])
    assert dict(idx.paths()) == {str(life["alpha"]): False, str(life["beta"]): True}
    assert json.loads((cfg / "pebble.json").read_text()) == {"extra": []}
    assert refs.hidden_ids(store, "project") == {"beta"}
    assert idx.migrate_hidden() == []   # once only
