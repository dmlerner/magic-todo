"""`todo list --filter` and GET /api/tasks?q=: views.select takes a query (docs/design-calendar-filters.md 7)."""

import datetime as dt

import pytest

from magictodo import model, query, views
from tests.test_cli_tasks import add, run
from tests.test_query import CASES, TASKS
from tests.test_server import api, env  # noqa: F401  (fixtures)


@pytest.mark.parametrize("case", [c for c in CASES["match"] if "today" not in c],
                         ids=lambda c: c["query"] or "empty")
def test_select_with_query_matches_case_file(case):
    td = dt.date.fromisoformat(CASES["today"])
    if not case["query"]:
        return   # an empty filter is no filter
    # projects={}: no project registry, so a Claude folder's list is its own name, as the case file
    # (and test_query's Ctx) assume; without it views.select reads this machine's live registry.
    got = views.select(TASKS, td, q=case["query"], files=set(CASES["files"]), runs=CASES["runs"], projects={})
    base = None if query.overrides_base(case["query"]) else {i for i in TASKS if model.is_active(TASKS, i, td)}   # (a Hide-hidden task is the filter's call)
    want = set(case["ids"]) if base is None else set(case["ids"]) & base
    assert got == want


def test_old_flags_are_sugar_that_combine_with_q():
    td = dt.date.fromisoformat(CASES["today"])
    assert views.select(TASKS, td, list="house", q="due:<2w", projects={}) <= views.select(TASKS, td, q="list:house due:<2w", projects={})


def test_cli_filter(capsys):
    add(capsys, "Vacuum", "--list", "house", "--due", "tomorrow")
    add(capsys, "Read", "--list", "fun")
    assert [t["title"] for t in run(capsys, "list", "-f", "list:house due:<2w")[1]["tasks"]] == ["Vacuum"]
    assert [t["title"] for t in run(capsys, "list", "--filter=-list:house")[1]["tasks"]] == ["Read"]


def test_route_matches_cli(api, capsys):  # noqa: F811
    for title, lst in (("Vacuum", "house"), ("Read", "fun")):
        api.post("/api/tasks", json={"title": title, "list": lst, "due": "tomorrow" if lst == "house" else None})
    r = api.get("/api/tasks", params={"q": "list:house due:<2w"})
    assert [t["title"] for t in r.json()["tasks"]] == ["Vacuum"]
    r = api.get("/api/tasks", params={"q": "is:done"})
    assert r.json()["tasks"] == []


def test_list_q_run_state_words_use_the_stores_runs(api, capsys):  # noqa: F811
    """The real path (CLI and /api/tasks) feeds the run records into the query, not just the case file."""
    api.post("/api/tasks", json={"title": "ZZ plain"})
    api.post("/api/tasks", json={"title": "ZZ job", "assignee": "claude"})
    r = api.get("/api/tasks", params={"q": "is:queued"})
    assert [t["title"] for t in r.json()["tasks"]] == ["ZZ job"]
    r = api.get("/api/tasks", params={"q": "is:running"})
    assert r.json()["tasks"] == []
