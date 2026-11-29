"""Artifacts (MTD-xgwht3): ARTIFACT: lines, what may be served, the API."""

import pytest
from fastapi.testclient import TestClient

from magictodo import artifacts, runner
from magictodo.server import create_app
from magictodo.store import Store


@pytest.fixture
def life(tmp_path, monkeypatch):
    root = tmp_path / "life"
    (root / "proj" / "images").mkdir(parents=True)
    (root / "proj" / "README.md").write_text("# design\n")
    (root / "proj" / "images" / "hero.jpg").write_bytes(b"\xff\xd8jpg")
    (root / "proj" / "scratch.png").write_bytes(b"png")
    (tmp_path / "outside.txt").write_text("secret")
    (root / "proj" / "link.txt").symlink_to(tmp_path / "outside.txt")
    (root / "proj" / ".hidden").write_text("x")
    monkeypatch.setenv("MAGICTODO_LIFE_ROOT", str(root))
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    return root


def test_parse_lines():
    text = ("Made it.\nARTIFACT: proj/README.md — the design doc\nartifacts are nice\n"
            "ARTIFACT: `/a b/c.pdf` - brochure\nARTIFACT: https://x.test/p - the page\nSTATUS: done")
    body, found = artifacts.parse(text)
    assert found == [("proj/README.md", "the design doc"), ("/a b/c.pdf", "brochure"), ("https://x.test/p", "the page")]
    assert body.splitlines()[:2] == ["Made it.", "artifacts are nice"] and "ARTIFACT:" not in body
    assert runner.parse_result(text) == ("done", "Made it.\nartifacts are nice")


def test_only_life_files_are_recorded(life, tmp_path):
    store = Store(tmp_path / "data")
    text = "\n".join(f"ARTIFACT: {p} — x" for p in [
        "README.md", "images/hero.jpg", "../../outside.txt", "link.txt", ".hidden", "missing.md", "/etc/passwd",
        "images", "file:///etc/passwd", "https://example.com/a"])
    got = artifacts.record(store, "t1", "t1@new", text, life / "proj")
    assert [(a["kind"], a["target"].replace(str(life.resolve()), "")) for a in got] == [
        ("file", "/proj/README.md"), ("file", "/proj/images/hero.jpg"), ("url", "https://example.com/a")]
    errors = [s for s in store.steps(task="t1") if s["kind"] == "error"]
    assert len(errors) == 7
    artifacts.record(store, "t1", "t1@new", "ARTIFACT: README.md — new label", life / "proj")   # same file: updated, not doubled
    assert [a["label"] for a in store.artifacts("t1")] == ["new label", "x", "x"]


def test_api_serves_by_id_only(life, tmp_path):
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    api = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    t = api.post("/api/tasks", json={"title": "ZZ test deliver"}).json()
    store = Store(tmp_path / "data")
    artifacts.record(store, t["id"], "k", "ARTIFACT: README.md — doc\nARTIFACT: images/hero.jpg — pic", life / "proj")
    arts = api.get(f"/api/tasks/{t['id']}/activity").json()["artifacts"]
    assert [(a["label"], a["path"], a["mime"]) for a in arts] == [
        ("doc", "proj/README.md", "text/plain; charset=utf-8"), ("pic", "proj/images/hero.jpg", "image/jpeg")]
    r = api.get(arts[1]["url"])
    assert r.status_code == 200 and r.content == b"\xff\xd8jpg" and r.headers["content-type"] == "image/jpeg"
    assert r.headers["content-disposition"].startswith("inline")
    d = api.get(arts[1]["url"] + "?download=1")   # the Download button (task snz4)
    assert d.content == b"\xff\xd8jpg" and d.headers["content-disposition"].startswith("attachment") and "hero.jpg" in d.headers["content-disposition"]
    assert api.get("/api/artifacts/999/file").status_code == 404
    assert api.get("/api/tasks/x/file?path=/etc/passwd").status_code in (404, 422)
    # a file that has since been replaced by a symlink out of life/ is refused when served
    (life / "proj" / "README.md").unlink()
    (life / "proj" / "README.md").symlink_to(tmp_path / "outside.txt")
    assert api.get(arts[0]["url"]).status_code == 404


def test_subtask_deliverables_roll_up_with_drive_links(life, tmp_path, monkeypatch):
    """Task sgax: a parent lists its subtasks' deliverables, task rows count their own, and a file
    has a Drive link (looked up once, then direct); a Google-native stub opens its own page."""
    from magictodo import drive
    (life / "proj" / "plan.gdsheet").write_text('{"url": "https://docs.google.com/spreadsheets/d/S1/edit", "file_id": "S1"}')
    looked = []
    monkeypatch.setattr(drive, "enabled", lambda: True)
    monkeypatch.setattr(drive, "find_id", lambda p, root: looked.append(p.name) or "F1")
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    api = TestClient(app, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False)
    parent = api.post("/api/tasks", json={"title": "ZZ test parent"}).json()
    sub = api.post("/api/tasks", json={"title": "ZZ test sub", "parent": parent["id"]}).json()
    store = Store(tmp_path / "data")
    artifacts.record(store, sub["id"], "k", "ARTIFACT: README.md — doc\nARTIFACT: plan.gdsheet — sheet", life / "proj")

    arts = api.get(f"/api/tasks/{parent['id']}").json()["artifacts"]
    assert [(a["label"], a["task"], a["task_title"]) for a in arts] == [("doc", sub["id"], "ZZ test sub"), ("sheet", sub["id"], "ZZ test sub")]
    assert arts[1]["kind"] == "url" and arts[1]["url"] == arts[1]["drive"] == "https://docs.google.com/spreadsheets/d/S1/edit"
    assert arts[0]["drive"] in (f"/api/artifacts/{arts[0]['id']}/drive", drive.file_url("F1"))
    rows = {t["id"]: t for t in api.get("/api/tasks", params={"all": "true"}).json()["tasks"]}
    assert rows[sub["id"]]["artifacts"] == 2 and rows[parent["id"]]["artifacts"] == 0

    r = api.get(f"/api/artifacts/{arts[0]['id']}/drive")
    assert r.status_code == 302 and r.headers["location"] == "https://drive.google.com/file/d/F1/view"
    assert store.artifact(arts[0]["id"])["drive_id"] == "F1"
    assert api.get(f"/api/tasks/{parent['id']}/activity").json()["artifacts"][0]["drive"] == drive.file_url("F1")

    monkeypatch.setattr(drive, "find_id", lambda p, root: None)   # not uploaded yet: says so, links the file
    other = store.add_artifact(sub["id"], "", "file", str((life / "proj" / "images" / "hero.jpg").resolve()), "pic")
    r = api.get(f"/api/artifacts/{other['id']}/drive")
    assert r.status_code == 404 and f"/api/artifacts/{other['id']}/file" in r.text


def test_files_view_lists_every_deliverable_newest_first(life, tmp_path, capsys):
    """UI 17b: GET /api/artifacts and `todo files`: every ARTIFACT across tasks and jobs, newest first, with the
    task's title or the job's name; Alex's attachments are not deliverables."""
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    api = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    t = api.post("/api/tasks", json={"title": "ZZ test deliver"}).json()
    store = Store(tmp_path / "data")
    artifacts.record(store, t["id"], "k", "ARTIFACT: README.md — doc", life / "proj")
    artifacts.record(store, "job:weekly", "j", "ARTIFACT: https://x.test/r — the report", life / "proj")
    store.add_artifact(t["id"], "", "file", str(life / "proj" / "images" / "hero.jpg"), "my photo", attached=True)
    with store.write() as conn:   # the doc was made first
        conn.execute("UPDATE artifacts SET time = '2026-01-01T00:00:00' WHERE label = 'doc'")
    r = api.get("/api/artifacts").json()
    assert [(f["label"], f.get("task_title"), f.get("job")) for f in r["files"]] == [
        ("the report", None, "weekly"), ("doc", "ZZ test deliver", None)]
    assert r["more"] is False and api.get("/api/artifacts?limit=1").json()["more"] is True
    from magictodo import cli
    import json
    cli.main(["--json", "files", "-n", "5"])
    assert [f["label"] for f in json.loads(capsys.readouterr().out)["files"]] == ["the report", "doc"]
    cli.main(["files"])
    out = capsys.readouterr().out.splitlines()
    assert "the report" in out[0] and "job weekly" in out[0] and "ZZ test deliver" in out[1]
