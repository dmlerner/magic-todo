"""magictodo/query.py against tests/cases/query.json, the case file web2/tests/query.test.ts runs too."""

import datetime as dt
import json
from pathlib import Path

import pytest

from magictodo import query, views

CASES = json.loads((Path(__file__).parent / "cases" / "query.json").read_text())
TASKS = {t["id"]: {**CASES["defaults"], **t} for t in CASES["tasks"]}
TODAY = dt.date.fromisoformat(CASES["today"])


def ctx(today=None):
    return query.Ctx(TASKS, dt.date.fromisoformat(today) if today else TODAY, files=set(CASES["files"]), runs=CASES["runs"])


@pytest.mark.parametrize("case", CASES["parse"], ids=lambda c: c["query"] or "empty")
def test_parse(case):
    got = [{k: t[k] for k in ("neg", "key", "values")} for t in query.parse(case["query"])]
    assert got == case["terms"]


@pytest.mark.parametrize("case", CASES["match"], ids=lambda c: f"{c['query']} @{c.get('today', 'base')}")
def test_match(case):
    got = sorted(query.select(case["query"], ctx(case.get("today"))))
    assert got == case["ids"]


def test_hidden_waiting_or_failed_still_shows():
    """F4, the second data set in query.json: a hidden task waiting on Alex or failed stays in Needs you."""
    c = CASES["hide_needs_you"]
    tasks = {t["id"]: {**CASES["defaults"], **t} for t in c["tasks"]}
    cx = query.Ctx(tasks, TODAY, runs=c["runs"])
    for case in c["match"]:
        assert sorted(query.select(case["query"], cx)) == case["ids"], case["query"]


def test_every_key_and_range_form_has_two_cases():
    seen: dict[str, int] = {}
    for c in CASES["match"]:
        for t in query.parse(c["query"]):
            if t["key"] == "text":
                continue
            for v in t["values"]:
                form = v.lower() if t["key"] in ("who", "p", "is", "has") else None
                if form is None and t["key"] in ("due", "done", "created", "every", "est"):
                    form = ("<" if v.startswith("<") else ">" if v.startswith(">") else ".." if ".." in v
                            else v if v in ("none", "any", "overdue") else "one")
                seen[f"{t['key']}:{form}"] = seen.get(f"{t['key']}:{form}", 0) + 1
            seen[t["key"]] = seen.get(t["key"], 0) + 1
    for key in query.KEYS:
        assert seen.get(key, 0) >= 2, key
    for k in [f"who:{w}" for w in query.WHO] + [f"p:{p}" for p in query.PRIORITY] + [f"is:{i}" for i in query.IS] \
            + [f"has:{h}" for h in query.HAS]:
        assert seen.get(k, 0) >= 2, k
    missing = []
    for key in ("due", "done", "created", "every", "est"):
        for form in ("<", ">", "..", "none", "any", "one"):
            missing.append((key, form)) if seen.get(f"{key}:{form}", 0) < 2 else None
    assert seen.get("due:overdue", 0) >= 2
    assert not missing, str(missing)


def test_is_due_and_ready_are_the_views_rules():
    c = ctx()
    open_ = {i for i, t in TASKS.items() if t["status"] == "open" and not t["archived"] and not t["chat"]}
    assert query.select("is:due", c) == views.select(TASKS, TODAY, due=True) - {"t15"}
    assert query.select("is:ready", c) == views.ready(TASKS, TODAY) & open_
    assert query.select("is:blocked", c) == views.waiting_on_tasks(TASKS, TODAY) & open_


def test_chats_never_match_even_with_a_status_word():
    assert "t15" not in query.select("is:any", ctx())
    assert "t15" not in query.select("who:claude is:open", ctx())


def test_overrides_base():
    assert query.overrides_base("is:done list:house")
    assert query.overrides_base("who:me")
    assert not query.overrides_base("list:house is:ready due:<2w")


def test_terms_can_be_reused_and_printed():
    terms = query.parse('list:house "water change" -#fun')
    assert query.to_string(terms) == 'list:house "water change" -#fun'
    assert query.select(terms, ctx()) == query.select('list:house "water change" -#fun', ctx())


def test_files_fall_back_to_the_artifacts_count():
    tasks = {k: dict(v) for k, v in TASKS.items()}
    tasks["t10"]["artifacts"] = 2
    assert query.select("has:files", query.Ctx(tasks, TODAY)) == {"t10"}


# --- UI 20: the derived list (own list, else the folder's project, else the Inbox) ---------------

LIFE = "/home/d/Insync/x/Google Drive/life"
PROJECTS = {f"{LIFE}/personal/magic-todo": "magic-todo", f"{LIFE}/devtools/wear": "wear",
            f"{LIFE}/devtools/wear/noisedose": "noisedose"}


def _t(id, **kw):
    return {**CASES["defaults"], "id": id, "assignee": None, "assignee_cwd": None, **kw}


def test_project_of_takes_the_deepest_project_and_any_path_to_life():
    assert query.project_of(f"{LIFE}/personal/magic-todo/", PROJECTS) == "magic-todo"
    assert query.project_of(f"{LIFE}/devtools/wear/noisedose/app", PROJECTS) == "noisedose"   # deepest wins
    assert query.project_of(f"{LIFE}/devtools/wear/battery", PROJECTS) == "wear"
    assert query.project_of("/home/d/gdrive/life/personal/magic-todo", PROJECTS) == "magic-todo"   # the symlink path
    assert query.project_of("/tmp/scratch", PROJECTS) is None
    assert query.project_of("/tmp/scratch", None) == "scratch"   # no registry: the folder's own name
    assert query.project_of(None, PROJECTS) is None


def test_list_of_own_list_wins_then_folder_then_inbox():
    tasks = {"a": _t("a", list="house", assignee="claude", assignee_cwd=f"{LIFE}/personal/magic-todo"),
             "b": _t("b", assignee="claude", assignee_cwd=f"{LIFE}/personal/magic-todo"),
             "c": _t("c", parent="b"),
             "d": _t("d", assignee="claude", assignee_cwd="/tmp/x"),
             "e": _t("e", status="done", assignee="claude", assignee_cwd=f"{LIFE}/devtools/wear/noisedose")}
    c = query.Ctx(tasks, TODAY, projects=PROJECTS)
    assert [query.list_of(c, i) for i in "abcde"] == ["house", "magic-todo", "magic-todo", None, "noisedose"]
    assert query.select("list:magic-todo", c) == {"b", "c"}
    assert query.select("project:magic-todo", c) == {"b", "c"}   # the alias
    assert query.select("list:inbox", c) == {"d"}
    assert query.select("list:noisedose is:done", c) == {"e"}     # finished Claude work is filed too
    assert query.select("project:personal/magic-todo", c) == {"a", "b", "c"}   # a path still finds the folder
    sel = views.select(tasks, TODAY, all=True, list="magic-todo", projects=PROJECTS)
    assert sel == {"b", "c"}


def test_list_folder_value_covers_the_subtree():
    """todo 84aj, the app's folder tree (web2/src/data/foldertree.ts; web2/tests/foldertree.test.ts is the same):
    `list:<folder>` matches tasks whose folder is in it and tasks whose list is a project in it."""
    keys = {LIFE: "life", f"{LIFE}/finance/ledger/beancount": "beancount",
            f"{LIFE}/finance/ledger/beancount/house_model_fire": "house_model_fire"}
    tasks = {"l1": _t("l1", assignee="claude", assignee_cwd=f"{LIFE}/house/lawn"),
             "l2": _t("l2", assignee="claude", assignee_cwd=f"{LIFE}/house/lawn/photos"),
             "c1": _t("c1", list="house"),
             "b1": _t("b1", assignee="claude", assignee_cwd=f"{LIFE}/finance/ledger/beancount"),
             "r1": _t("r1", assignee="claude", assignee_cwd=f"{LIFE}/finance/ledger/beancount/house_model_fire/model"),
             "own": _t("own", list="house_model_fire")}
    c = query.Ctx(tasks, TODAY, projects=keys)
    assert query.select("list:life/house", c) == {"l1", "l2"}
    assert query.select("list:house,life/house", c) == {"c1", "l1", "l2"}
    assert query.select("list:house/lawn", c) == {"l1", "l2"}
    assert query.select("list:lawn/photos", c) == {"l2"}
    assert query.select("list:life/finance/ledger/beancount", c) == {"b1", "r1", "own"}
    assert query.select("list:life/finance", c) == {"b1", "r1", "own"}
    assert query.select("list:beancount", c) == {"b1"}   # a key is still that list alone


def test_hidden_task_waiting_on_alex_or_failed_still_matches():
    """docs/design-panes.md F4: Hide never swallows a question for Alex. A hidden task whose run is waiting or
    failed matches ordinary queries; once it is running or done again it is out of sight."""
    tasks = {**TASKS, "t36": {**TASKS["t36"], "assignee": "claude"}}
    for state, shown in (("waiting", True), ("failed", True), ("running", False), ("queued", False), ("done", False)):
        runs = [{"task": "t36", "status": state, "run": {"seen": None, "finished": None}}]
        c = query.Ctx(tasks, TODAY, runs=runs)
        assert (query.matches("", c, "t36")) is shown, state
        assert (query.matches("needs:me", c, "t36")) is (state == "waiting"), state
        assert query.matches("is:hidden", c, "t36"), state
    tagged = {**TASKS, "t36": {**TASKS["t36"], "tags": ["needs-alex"], "assignee": None}}
    assert query.matches("needs:me", query.Ctx(tagged, TODAY), "t36")   # no run record: derived from the tag


def test_project_of_life_root_is_the_shallowest_project():
    # todo bj8h: life/ has a .pebble too; its root path has no "/life/" in it, so it used to beat every project.
    p = {**PROJECTS, LIFE: "life"}
    assert query.project_of(f"{LIFE}/personal/magic-todo", p) == "magic-todo"           # exact match on a sub-project
    assert query.project_of(f"{LIFE}/devtools/wear/battery/app", p) == "wear"            # under a sub-project
    assert query.project_of(f"{LIFE}/house/lawn", p) == "life"                          # an area with no project of its own
    assert query.project_of(LIFE, p) == "life"
    assert query.project_of(LIFE + "/", p) == "life"
    assert query.project_of("/home/d/gdrive/life/house/lawn", p) == "life"               # the symlink path
    assert query.project_of("/home/d/gdrive/life/personal/magic-todo", p) == "magic-todo"
    assert query.project_of("/home/d/gdrive/life", p) == "life"
    assert query.project_of("/home/d/.local/share/magic-todo/work/ab12", p) is None     # scratch: not under life/
    assert query.project_of(f"{LIFE}-old/x", p) is None                                  # a sibling named life-old
