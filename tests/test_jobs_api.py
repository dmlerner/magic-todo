import json

from fastapi.testclient import TestClient

from magictodo import jobhealth, jobs, server
from magictodo.store import Store


def client(tmp_path):
    app = server.create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def test_jobs_overview_and_today_strip(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_JOBS_DIR", str(tmp_path / "jobs"))
    store = Store(tmp_path / "data")
    proj = tmp_path / "proj"
    proj.mkdir()
    jobs.add(store, "zz-good", cwd=str(proj), purpose="fine job", uses="gmail")
    jobs.add(store, "zz-bad", cwd=str(proj), purpose="failing job", kind="external", expect_every="1d")
    for _ in range(3):
        jobs.report(store, "zz-bad", "failed", summary="it broke")
    jobs.report(store, "zz-good", "done", summary="all fine")
    c = client(tmp_path)

    # No poller yet: coarse states, and the poller itself is a problem.
    d = c.get("/api/jobs").json()
    assert d["poller_stale"] and [p["kind"] for p in d["problems"]] == ["poller"]
    assert d["orphans"] == [] and d["unregistered"] == []

    # With a health file: state comes from the poller, the Today strip lights for the failing job.
    health = jobhealth.poll(store, push=False, persist=True, checks={n: (lambda: (True, "ok")) for n in ("chrome9333", "claude", "gmail")},
                            units=set(), procs=[])
    d = c.get("/api/jobs").json()
    by = {j["name"]: j for j in d["jobs"]}
    assert not d["poller_stale"]
    assert by["zz-good"]["state"] == "ok" and by["zz-good"]["last_outcome"] == "done" and by["zz-good"]["last_summary"] == "all fine"
    assert by["zz-bad"]["state"] == "failing" and by["zz-bad"]["last_summary"] == "it broke"
    assert "uses gmail" in by["zz-good"]["may"] and len(by["zz-bad"]["recent"]) == 3
    assert [(p["kind"], p["name"], p["state"]) for p in d["problems"]] == [("job", "zz-bad", "failing")]

    # A dependency down lights it too; orphans/unregistered files are read when present.
    health["deps"]["gmail"]["ok"] = False
    health["deps"]["gmail"]["detail"] = "token expired"
    (tmp_path / "jobs" / "health.json").write_text(json.dumps(health))
    (tmp_path / "jobs" / "orphans.json").write_text(json.dumps([{"name": "x", "detail": "2 watches"}]))
    d = c.get("/api/jobs").json()
    assert ("dependency", "gmail") in [(p["kind"], p["name"]) for p in d["problems"]]
    assert d["orphans"] == [{"name": "x", "detail": "2 watches"}]

    # Job runs are not task runs.
    assert c.get("/api/runs").json()["runs"] == []
