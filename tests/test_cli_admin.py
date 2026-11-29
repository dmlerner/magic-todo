"""`todo settings|usage|outbox`, `todo job list` (overview) and `todo artifact url` (magictodo/cli_admin.py):
each prints what its route returns. Temp data only."""

import json

from magictodo import cli, dispatch, jobs, jobs_api
from magictodo.server import create_app
from magictodo.store import Store
from fastapi.testclient import TestClient


def client(tmp_path):
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state")
    return TestClient(app, headers={"Authorization": "Bearer " + (tmp_path / "cfg" / "token").read_text().strip()})


def run(capsys, *argv, code=0):
    c = cli.main(["--json", *argv])
    out = capsys.readouterr()
    assert c == code, out.err
    return json.loads(out.out)


def test_settings_show_and_set_match_route(capsys, tmp_path):
    body = run(capsys, "settings", "max_parallel=3", "model=none")
    assert body["settings"]["max_parallel"] == 3 and body["settings"]["model"] is None
    api = client(tmp_path).get("/api/settings").json()
    assert api["settings"] == body["settings"] and api["limits"] == body["limits"]
    run(capsys, "settings")
    assert dispatch.config()["max_parallel"] == 3


def test_settings_coord_followup(capsys):
    """MTD-t7svgo: `todo settings coord_followup=off` turns the follow-through off, =On back on."""
    assert run(capsys, "settings", "coord_followup=off")["settings"]["coord_followup"] == "off"
    assert not dispatch.followup_on(dispatch.config())
    assert run(capsys, "settings", "coord_followup=On")["settings"]["coord_followup"] == "on"
    assert dispatch.followup_on(dispatch.config())
    assert cli.main(["settings", "coord_followup=maybe"]) == 1
    capsys.readouterr()


def test_settings_show_chores(capsys, tmp_path):
    """todo k030: chores are hidden by default; `todo settings show_chores=on` shows them, in the app's GET too."""
    assert run(capsys, "settings")["settings"]["show_chores"] == "off"
    assert run(capsys, "settings", "show_chores=On")["settings"]["show_chores"] == "on"
    api = client(tmp_path).get("/api/settings").json()
    assert api["settings"]["show_chores"] == "on" and api["limits"]["show_chores"] == ["on", "off"]
    assert cli.main(["settings", "show_chores=maybe"]) == 1
    capsys.readouterr()


def test_settings_show_subtasks(capsys, tmp_path):
    """todo 49fc: subtasks show by default; `todo settings show_subtasks=off` hides them in every app list."""
    assert run(capsys, "settings")["settings"]["show_subtasks"] == "on"
    assert run(capsys, "settings", "show_subtasks=off")["settings"]["show_subtasks"] == "off"
    api = client(tmp_path).get("/api/settings").json()
    assert api["settings"]["show_subtasks"] == "off" and api["limits"]["show_subtasks"] == ["on", "off"]
    assert cli.main(["settings", "show_subtasks=maybe"]) == 1
    capsys.readouterr()


def test_settings_bad_values(capsys):
    for bad in ("max_parallel=99", "max_parallel=x", "bogus=1", "max_parallel", "model=nope"):
        c = cli.main(["settings", bad])
        assert c == 1
        assert "todo:" in capsys.readouterr().err
    assert dispatch.config()["max_parallel"] != 99


def test_settings_text(capsys):
    assert cli.main(["settings"]) == 0
    out = capsys.readouterr().out
    assert "max_parallel" in out and "launches today" in out


def test_usage(capsys, tmp_path):
    body = run(capsys, "usage")
    assert body.keys() == client(tmp_path).get("/api/usage").json().keys()
    assert cli.main(["usage"]) == 0


def test_outbox(capsys):
    body = run(capsys, "outbox", "-n", "5")
    assert set(body) == {"entries", "errors"}
    assert cli.main(["outbox"]) == 0
    assert "nothing went out" in capsys.readouterr().out or capsys.readouterr().out == ""


def test_job_list_is_overview(capsys, tmp_path):
    s = Store()
    jobs.add(s, "zz-job", cwd=str(tmp_path), purpose="p", kind="managed")
    body = run(capsys, "job", "list")
    api = jobs_api.build(Store())
    assert set(body) - {"left_out"} == set(api) and [j["name"] for j in body["jobs"]] == ["zz-job"]
    assert cli.main(["job", "list"]) == 0
    out = capsys.readouterr().out
    assert "zz-job" in out and "problems:" in out   # the poller has not run in a temp dir


def test_job_list_leaves_out_hidden_jobs(capsys, tmp_path):
    """Panes F3 (MTD-l459m3): a job hidden with `todo hide job:NAME` leaves `todo job list`; --hidden marks it."""
    from magictodo import refs
    s = Store()
    jobs.add(s, "zz-shown", cwd=str(tmp_path), purpose="p", kind="managed")
    jobs.add(s, "zz-hid", cwd=str(tmp_path), purpose="p", kind="managed")
    refs.set_state(s, "job:zz-hid", hidden=True)
    body = run(capsys, "job", "list")
    assert [j["name"] for j in body["jobs"]] == ["zz-shown"] and body["left_out"] == 1
    assert cli.main(["job", "list"]) == 0
    out = capsys.readouterr().out
    assert "zz-hid " not in out and "1 hidden job left out" in out
    body = run(capsys, "job", "list", "--hidden")
    assert {j["name"]: bool(j.get("hidden")) for j in body["jobs"]} == {"zz-shown": False, "zz-hid": True}


def test_artifact_url(capsys, tmp_path, monkeypatch):
    s = Store()
    t = s.read()
    tid = run(capsys, "add", "ZZ test art")["id"]
    s.add_artifact(tid, "", "url", "https://example.com/x", "x")
    aid = s.artifacts(tid)[0]["id"]
    c = cli.main(["--json", "artifact", "url", str(aid)])
    assert c == 1   # not a file artifact
    assert "no such artifact" in json.loads(capsys.readouterr().out)["error"]
    assert cli.main(["artifact", "url", "999"]) == 1


def test_hide_hidden_unhide_link(capsys, tmp_path):
    """docs/design-panes.md 4.4: todo hide / unhide / hidden / link."""
    from magictodo import ops
    store = Store()
    with store.transaction("test") as txn:
        t = ops.add(txn, "ZZ test vacuum stairs")
    ref = f"task:{t['id']}"
    assert cli.main(["hidden"]) == 0 and capsys.readouterr().out.strip() == "Nothing is hidden."
    assert cli.main(["hide", t["id"]]) == 0
    assert capsys.readouterr().out.strip() == f"Hidden: ZZ test vacuum stairs ({ref})"
    assert cli.main(["list"]) == 0 and "vacuum" not in capsys.readouterr().out
    assert cli.main(["hide", "job:nightly-review"]) == 0
    capsys.readouterr()
    lines = run_text(capsys, "hidden")
    assert {ln.split("  ")[0] for ln in lines} == {ref, "job:nightly-review"}
    body = run(capsys, "hidden")
    assert {r["ref"] for r in body["refs"]} == {ref, "job:nightly-review"}
    assert body["refs"] == client(tmp_path).get("/api/refs?hidden=1").json()["refs"]   # the route's body
    assert cli.main(["show", t["id"]]) == 0 and "vacuum" in capsys.readouterr().out
    assert cli.main(["unhide", "vacuum stairs"]) == 0
    assert capsys.readouterr().out.strip() == f"Shown again: ZZ test vacuum stairs ({ref})"
    assert cli.main(["list"]) == 0 and "vacuum" in capsys.readouterr().out
    assert cli.main(["link", t["id"]]) == 0
    out = capsys.readouterr().out.strip()
    assert out.endswith(f"#/i/task/{t['id']}") and out.startswith("https://")
    r = run(capsys, "link", t["id"])
    assert r["ref"] == ref and r["url"] == out and r["title"] == "ZZ test vacuum stairs"
    assert cli.main(["hide", "zzzz-nothing"]) == 1
    capsys.readouterr()


def run_text(capsys, *argv):
    assert cli.main(list(argv)) == 0
    return capsys.readouterr().out.strip().splitlines()
