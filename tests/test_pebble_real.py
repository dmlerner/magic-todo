"""The one Pebble test that runs the real pb (node, about a second a call) end to end: a project
(made by the stand-in, same files), read into the view, an Ask Alex answered and read back by real pb. Everything
else in test_pebble.py / test_web.py uses the stand-in (conftest.py), whose output is checked
against the real pb by life/devtools/pebble-fake/test_contract.py."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from magictodo import pebble
from magictodo.server import create_app
from magictodo.store import MAIN_ROOT


@pytest.fixture
def real_pb(monkeypatch):
    monkeypatch.delenv("MAGICTODO_PB", raising=False)
    if not Path(pebble.pb_bin()).exists():
        pytest.skip("pb is not installed")


def test_real_pb_end_to_end(real_pb, tmp_path, monkeypatch):
    life = tmp_path / "life"
    alpha = life / "area" / "alpha"
    alpha.mkdir(parents=True)
    desc = "One decision. Recommended default: (a) yes. Options: (a) yes, (b) no."
    # The project is made with the stand-in (it writes the same .pebble files, a few calls faster);
    # everything the app does with it below goes through the real pb.
    fake = lambda *a: pebble.run_pb(alpha, *a)
    monkeypatch.setenv("MAGICTODO_PB", str(MAIN_ROOT.parents[1] / "devtools/pebble-fake/pb"))
    if not Path(os.environ["MAGICTODO_PB"]).exists():
        monkeypatch.delenv("MAGICTODO_PB")   # no stand-in here: the real one makes it all
    ask = fake("create", "Ask Alex: a or b?", "--description", desc)["id"]
    going = fake("create", "Half done")["id"]
    fake("claim", going)
    fake("update", ask, "--status", "blocked")
    monkeypatch.delenv("MAGICTODO_PB", raising=False)

    monkeypatch.setenv("MAGICTODO_LIFE", str(life))
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    app.state.pebble.wait()
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    v = client.get("/api/pebble").json()
    p = next(x for x in v["projects"] if x["key"] == "alpha")
    assert {t["id"] for t in p["tickets"]} == {ask, going}
    assert p["counts"] == {"in_progress": 1, "open": 0, "blocked": 1, "asks": 1}
    assert next(t for t in p["tickets"] if t["id"] == ask)["recommended"] == "(a) yes."

    r = client.post(f"/api/pebble/alpha/{ask}/answer", json={"text": "(a)"})
    assert r.status_code == 200, r.text
    app.state.pebble.wait_writes()   # the route answers at once; pb is written in the background
    shown = pebble.run_pb(alpha, "show", ask)
    assert shown["status"] == "open"
    assert shown["comments"][-1]["text"] == "Alex (in the to-do app): (a)"
