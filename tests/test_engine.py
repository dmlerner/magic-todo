"""magictodo/engine.py against tests/cases/engine.json, the case file web2/tests/engine.test.ts runs too, so the
CLI's `todo view show NAME --items` lists what the app's view screen draws."""

import datetime as dt
import json
from pathlib import Path

import pytest

from magictodo import engine, query
from magictodo.builtin_views import BUILTINS
from tests.test_cli_tasks import add, run
from tests.test_server import api, env  # noqa: F401  (fixtures)

HERE = Path(__file__).parent / "cases"
Q = json.loads((HERE / "query.json").read_text())
CASES = json.loads((HERE / "engine.json").read_text())["cases"]
TASKS = {t["id"]: {**Q["defaults"], **t} for t in Q["tasks"]}
ORDER = {t["id"]: i for i, t in enumerate(Q["tasks"])}


def record(case: dict) -> dict:
    if "builtin" in case:
        return next(b for b in BUILTINS if b["slug"] == case["builtin"])
    return {"slug": "zz", "name": "ZZ", "query": "", "group": "", "sections": [], **case["view"]}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_engine(case):
    ctx = query.Ctx(TASKS, dt.date.fromisoformat(Q["today"]), files=set(Q["files"]), runs=Q["runs"])
    view = record(case)
    r = engine.evaluate(view, ctx, typed=case.get("typed"), group=case.get("group"), section=case.get("section"),
                        lists=case.get("lists"), order=ORDER)
    got = {"group": r["group"], "focused": r["focused"], "total": r["total"], "count": engine.count_line(view, r),
           "sections": [{"name": s["name"], "slug": s["slug"], "shown": len(s["shown"]),
                         "rows": [[x["id"], x["depth"], x["context"]] for x in s["rows"]]} for s in r["sections"]]}
    assert got == case["expect"]


def test_ids_are_the_shown_rows_in_order():
    ctx = query.Ctx(TASKS, dt.date.fromisoformat(Q["today"]), files=set(Q["files"]), runs=Q["runs"])
    view = {"slug": "zz", "name": "ZZ", "query": "", "group": "",
            "sections": [{"name": "Inbox things", "query": "list:inbox", "cap": 2}, {"name": "Rest", "query": "", "cap": 0}]}
    r = engine.evaluate(view, ctx, order=ORDER)
    assert r["ids"] == [x["id"] for s in r["sections"] for x in s["shown"]]
    assert len(r["sections"][0]["shown"]) == 2 and len(set(r["ids"])) == len(r["ids"])


def test_derive_lists_known_first_then_a_to_z():   # noisedose: t08's folder (UI 20)
    assert engine.derive_lists(TASKS) == ["inbox", "house", "coffee", "housekeeper", "noisedose", "pets"]


# --- the live store: `todo view show NAME --items` and GET /api/views/{name}/items -----------------

def test_cli_view_show_items(capsys):
    add(capsys, "Vacuum", "--list", "house", "--due", "today")
    add(capsys, "Read", "--list", "fun")
    code, body = run(capsys, "view", "save", "Mine", "", "--sections",
                     json.dumps([{"name": "House", "query": "list:house", "cap": 0}, {"name": "Rest", "query": "", "cap": 1}]))
    assert code == 0
    code, body = run(capsys, "view", "show", "Mine", "--items")
    assert code == 0 and body["count"] == "1 house, 1 rest"
    assert [(s["name"], [r["title"] for r in s["rows"]]) for s in body["sections"]] == [("House", ["Vacuum"]), ("Rest", ["Read"])]
    assert body["sections"][0]["rows"][0]["due"] and body["sections"][0]["rows"][0]["depth"] == 0
    code, body = run(capsys, "view", "show", "Mine", "--items", "-q", "read")
    assert [s["name"] for s in body["sections"]] == ["Rest"]


def test_api_view_items(api):  # noqa: F811
    p = api.post("/api/tasks", json={"title": "Clean toilets", "list": "house"}).json()
    api.post("/api/tasks", json={"title": "Scrub bowl", "parent": p["id"]})
    api.post("/api/tasks", json={"title": "Read", "list": "fun"})
    body = api.get("/api/views/tasks/items").json()
    assert body["group"] == "list" and body["slug"] == "tasks"
    house = next(s for s in body["sections"] if s["name"] == "House")
    assert [(r["title"], r["depth"]) for r in house["rows"]] == [("Clean toilets", 0), ("Scrub bowl", 1)]
    one = api.get("/api/views/tasks/items", params={"group": "priority", "q": "list:fun"}).json()
    assert one["group"] == "priority" and [r["title"] for s in one["sections"] for r in s["rows"]] == ["Read"]
    assert api.get("/api/views/nope/items").status_code == 404
