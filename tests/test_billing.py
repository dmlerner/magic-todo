"""Billing projects for scratch runs (magictodo/billing.py, todo task 81t8). No real claude."""
import datetime as dt
import json

import pytest

from magictodo import billing, metrics, ops, usage
from magictodo.store import Store


@pytest.fixture
def life(tmp_path):
    root = tmp_path / "life"
    (root / "finance/ledger/beancount/.pebble").mkdir(parents=True)
    (root / "health/docs").mkdir(parents=True)
    (root / "house/errands").mkdir(parents=True)
    (root / "personal/magic-todo").mkdir(parents=True)
    (root / "personal/magic-todo/CLAUDE.md").write_text("# Magic to-do\n")
    return root


def test_folder_project_is_the_nearest_repo_else_area_subfolder_else_area(life):
    fp = lambda rel: billing.folder_project(life / rel, life)   # noqa: E731
    assert fp("finance/ledger/beancount/lib/x.py") == "finance/ledger/beancount"
    assert fp("finance/ynab/analysis/x.md") == "finance/ynab"        # no repo: area/subfolder
    assert fp("health/docs/report.md") == "health"                   # docs/ is not a project
    assert fp("health/x.md") == "health"
    assert fp("personal/magic-todo/web2/src/a.tsx") == "personal/magic-todo"
    assert fp("_archive/old/x") is None and fp("x.md") is None
    assert billing.folder_project("/tmp/elsewhere/x", life) is None


def mkstore(tmp_path):
    return Store()   # conftest: a temp data dir


def add(store, title, **kw):
    with store.transaction("test") as txn:
        t = ops.add(txn, title, **kw)
    return t["id"] if isinstance(t, dict) else t


def test_files_the_run_wrote_decide_the_project(tmp_path, life):
    store = mkstore(tmp_path)
    tid = add(store, "What have I spent on travel?")
    for f in ("finance/ledger/beancount/a.py", "finance/ledger/beancount/b.py", "finance/ynab/r.md"):
        store.add_step(tid, f"{tid}@new", "tool", "Edit", {"file": str(life / f)})
    row = billing.attribute(store, tid, life=life, path=tmp_path / "m.db", use_claude=False)
    assert (row["project"], row["how"]) == ("finance/ledger/beancount", "files")


def test_test_tasks_go_to_this_project_and_claude_names_the_rest(tmp_path, life, monkeypatch):
    store = mkstore(tmp_path)
    t1 = add(store, "ZZ test say OK")
    t2 = add(store, "Lowe's return: wrong pipe diameter")
    db = tmp_path / "m.db"
    assert billing.attribute(store, t1, life=life, path=db)["project"] == "personal/magic-todo"
    # MAGICTODO_BILLING_CLAUDE=0 (conftest): nothing asked, stays unsorted
    assert billing.attribute(store, t2, life=life, path=db) is None
    asked = []

    def ask(prompt, model, kind):  # noqa: E306
        asked.append((prompt, kind))
        return {"text": '{"category": "Errands"}'}
    from magictodo import route
    monkeypatch.setenv("MAGICTODO_BILLING_CLAUDE", "1")
    monkeypatch.setattr(route, "candidates", lambda: {"projects": [], "areas": [("house", ["errands"])],
                                                      "allowed": {"house": "x", "house/errands": "y"}})
    row = billing.attribute(store, t2, life=life, path=db, ask=ask)
    assert (row["project"], row["how"]) == ("errands", "claude-category")
    assert "Lowe's return" in asked[0][0] and asked[0][1] == "bill"
    # a later run of the same folder keeps the answer without asking again
    billing.attribute(store, t2, life=life, path=db, ask=ask)
    assert len(asked) == 1


def test_parse_takes_offered_folders_or_a_short_category():
    allowed = {"house": "/l/house", "house/errands": "/l/house/errands"}
    assert billing.parse('{"project": "life/house/errands"}', allowed) == ("house/errands", "claude-folder")
    assert billing.parse('x {"category": "Shopping"} y', allowed) == ("shopping", "claude-category")
    for bad in ('{"project": "nope"}', '{"category": ""}', '{"category": "' + "a" * 40 + '"}', "no json"):
        with pytest.raises(ValueError):
            billing.parse(bad, allowed)


def test_reports_and_the_meter_show_the_billed_project_not_scratch(tmp_path):
    db = tmp_path / "m.db"
    started = dt.datetime.now().astimezone().isoformat()
    row = dict(kind="run", started=started, input_tokens=10, output_tokens=0, cache_read_tokens=0, cache_write_tokens=0)
    metrics.insert("claude_calls", {**row, "project": "scratch/aaaa", "cost_usd": 1.0}, db)
    metrics.insert("claude_calls", {**row, "project": "scratch/bbbb", "cost_usd": 2.0}, db)
    metrics.insert("claude_calls", {**row, "project": "health", "cost_usd": 4.0}, db)
    metrics.insert("claude_calls", {**row, "kind": "route", "cost_usd": 0.5}, db)
    billing.save("scratch/aaaa", "health", "files", db)
    got = {r["grp"]: r["usd"] for r in metrics.claude_report(by="project", path=db)}
    assert got == {"health": 5.0, metrics.UNSORTED: 2.0, "(routing)": 0.5}
    share = usage.app_share(dt.datetime.now().astimezone() - dt.timedelta(days=1), None, db)
    assert {p["project"] for p in share["by_project"]} == {"health", metrics.UNSORTED, "(routing)"}
    assert {r["grp"] for r in metrics.claude_report(by="folder", path=db)} == {"scratch/aaaa", "scratch/bbbb", "health", "?"}


@pytest.mark.parametrize("sub,tier,want", [
    ("max", "default_claude_max_20x", {"name": "Max 20x", "usd_month": 200}),
    ("max", "default_claude_max_5x", {"name": "Max 5x", "usd_month": 100}),
    ("pro", "default_claude_pro", {"name": "Pro", "usd_month": 20}),
    ("team", "", {"name": "Team", "usd_month": None}),
])
def test_plan_by_name_and_price(tmp_path, sub, tier, want):
    f = tmp_path / ".credentials.json"
    f.write_text(json.dumps({"claudeAiOauth": {"accessToken": "secret", "subscriptionType": sub, "rateLimitTier": tier}}))
    p = usage.plan_from_credentials(f)
    assert {k: p[k] for k in want} == want
    assert usage.plan_from_credentials(tmp_path / "missing.json") is None


def test_scratch_projects_maps_each_scratch_id_to_its_billed_project(tmp_path):
    db = tmp_path / "m.db"
    billing.save("scratch/ab12", "personal/magic-todo", "files", db)
    billing.save("scratch/cd34", "shopping research", "claude-category", db)
    assert billing.scratch_projects(db) == {"ab12": "personal/magic-todo", "cd34": "shopping research"}
    assert billing.scratch_projects(tmp_path / "nope" / "m.db") == {}
