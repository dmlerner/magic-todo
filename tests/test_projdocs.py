"""A project's Markdown docs, read-only (projdocs.py, MTD-aztc61): the list, the path checks, the
routes and `todo doc`."""

import os
from pathlib import Path

import pytest

from magictodo import projdocs
from magictodo.model import NotFound, TodoError


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "life" / "personal" / "proj"
    (root / "docs" / "sub").mkdir(parents=True)
    (root / ".pebble").mkdir()
    (root / "README.md").write_text("# Proj\n\nSee [plan](docs/plan.md).\n")
    (root / "CLAUDE.md").write_text("rules\n")
    (root / "docs" / "plan.md").write_text("# The plan\n\n## One\n\ntext\n")
    (root / "docs" / "sub" / "deep.markdown").write_text("deep\n")
    (root / "docs" / "notes.txt").write_text("not markdown\n")
    (root / "docs" / ".hidden").mkdir()
    (root / "docs" / ".hidden" / "x.md").write_text("hidden\n")
    (root / "docs" / "_archive").mkdir()
    (root / "docs" / "_archive" / "old.md").write_text("old\n")
    (root / ".pebble" / "x.md").write_text("pebble\n")
    (tmp_path / "secret.md").write_text("outside\n")
    return root


class Idx:
    def __init__(self, root: Path):
        self.root = root

    def view(self, kick=False):
        return {"projects": [{"key": "proj", "rel": "personal/proj", "path": str(self.root)}]}


def test_list_shows_top_level_readme_first_then_docs(proj):
    paths = [d["path"] for d in projdocs.list_docs(proj)]
    assert paths == ["README.md", "CLAUDE.md", "docs/plan.md", "docs/sub/deep.markdown"]
    assert projdocs.list_docs(proj)[2]["title"] == "The plan"


@pytest.mark.parametrize("rel", ["../secret.md", "/etc/passwd.md", "docs/../../secret.md", ".pebble/x.md",
                                 "docs/notes.txt", "", "~/x.md"])
def test_path_checks_refuse(proj, rel):
    with pytest.raises(TodoError):
        projdocs.check(proj, rel)


def test_symlink_out_of_the_folder_is_refused(proj):
    (proj / "docs" / "link.md").symlink_to(proj.parent.parent.parent / "secret.md")
    with pytest.raises(TodoError, match="leaves"):
        projdocs.check(proj, "docs/link.md")


def test_missing_and_too_big(proj, monkeypatch):
    with pytest.raises(NotFound):
        projdocs.check(proj, "docs/nope.md")
    monkeypatch.setattr(projdocs, "MAX_BYTES", 5)
    with pytest.raises(TodoError, match="over"):
        projdocs.check(proj, "docs/plan.md")


def test_read_any_md_under_the_folder(proj):
    d = projdocs.doc(Idx(proj), "proj", "docs/sub/deep.markdown")
    assert d["text"] == "deep\n" and d["path"] == "docs/sub/deep.markdown" and d["project"] == "proj"
    assert projdocs.doc(Idx(proj), "personal/proj", "CLAUDE.md")["text"] == "rules\n"
    with pytest.raises(NotFound):
        projdocs.docs(Idx(proj), "nope")


def test_routes(proj, tmp_path):
    from fastapi.testclient import TestClient
    from magictodo.server import create_app
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=Path(os.environ["MAGICTODO_STATE"]), web=web)
    app.state.pebble = Idx(proj)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    c = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert [d["path"] for d in c.get("/api/pebble/proj/docs").json()["docs"]][:2] == ["README.md", "CLAUDE.md"]
    r = c.get("/api/pebble/proj/doc", params={"path": "docs/plan.md"})
    assert r.status_code == 200 and r.json()["text"].startswith("# The plan")
    assert c.get("/api/pebble/proj/doc", params={"path": "../secret.md"}).status_code == 400
    assert c.get("/api/pebble/proj/doc", params={"path": "docs/nope.md"}).status_code == 404
    assert c.get("/api/pebble/nope/docs").status_code == 404


def test_cli(proj, monkeypatch, capsys):
    from magictodo import cli, cli_ticket
    monkeypatch.setattr(cli_ticket, "index", lambda cached=False: Idx(proj))
    assert cli.main(["doc", "proj"]) == 0
    assert "docs/plan.md" in capsys.readouterr().out
    assert cli.main(["doc", "proj", "docs/plan.md"]) == 0
    assert capsys.readouterr().out.startswith("# The plan")
    assert cli.main(["doc", "proj", "../secret.md"]) == 1
