"""The self-running Pebble backlog (magictodo/backlog.py, docs/backlog.md): ZZ test tickets in a temp
project under a temp life/ tree (conftest: MAGICTODO_LIFE, the pb stand-in), a temp store."""

import datetime as dt
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from magictodo import actions, backlog, cli, dispatch, pebble
from magictodo.store import Store

pytestmark = pytest.mark.skipif(not Path(pebble.pb_bin()).exists(), reason="pb is not installed")

NOW = dt.datetime.now(dt.timezone.utc)


def pb(cwd, *args):
    return pebble.run_pb(Path(cwd), *args)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_CONFIG", str(tmp_path / "cfg"))
    life = Path(os.environ["MAGICTODO_LIFE"])
    proj = life / "area" / "zzproj"
    proj.mkdir(parents=True)
    ids = {}
    ids["a"] = pb(proj, "create", "ZZ test do A", "-p", "1")["id"]
    ids["b"] = pb(proj, "create", "ZZ test do B", "-p", "2")["id"]
    ids["watch"] = pb(proj, "create", "ZZ test Watch: watch on adb - deploy X")["id"]
    ids["journey"] = pb(proj, "create", "ZZ test Journey J1: phone works")["id"]
    ids["ask"] = pb(proj, "create", "ZZ test Ask Alex: a or b?", "-d", "Recommended default: a")["id"]
    pb(proj, "update", ids["ask"], "--status", "blocked")
    backlog.set_project(str(proj), "on")
    return {"store": Store(), "proj": str(proj), "ids": ids, "life": life}


def tick(e, **kw):
    return backlog.tick(e["store"], **kw)


def ticket(e, tid):
    return pb(e["proj"], "show", tid)


def claim_task(e, tid):
    c = backlog.load_state()["claims"][backlog.key(e["proj"], tid)]
    return e["store"].read()[c["task"]]


def finish(e, task_id, *, done=True, close=None, result="did the thing\nSTATUS: done"):
    """What a run's end looks like to the backlog: the task completed (or handed back)."""
    if close:
        pb(e["proj"], "close", close)
    if done:
        actions.edit(e["store"], "claude", task_id, {"assignee_result": result})
        actions.complete(e["store"], "claude", task_id)
    else:
        actions.edit(e["store"], "claude", task_id, {"assignee": None, "assignee_result": result})


def test_starts_the_top_ready_ticket_one_per_project(env):
    r = tick(env)
    a = env["ids"]["a"]
    assert r["did"][0].startswith(f"{a}: started")
    t = claim_task(env, a)
    assert t["assignee"] == "claude" and t["assignee_cwd"] == env["proj"] and "backlog" in t["tags"]
    assert t["title"] == f"{a}: ZZ test do A" and f"pb show {a}" in t["notes"]
    tk = ticket(env, a)
    assert tk["status"] == "in_progress" and t["id"] in tk["comments"][-1]["text"]
    # B waits: one ticket per project at a time; Watch, Journey and the unanswered Ask are never worked.
    r2 = tick(env)
    assert not [x for x in r2["did"] if "started" in x]
    assert ticket(env, env["ids"]["b"])["status"] == "open"
    assert backlog.load_state()["launches"][NOW.date().isoformat()] == 1


def test_closed_ticket_ends_the_claim_and_the_next_one_starts(env):
    a, b = env["ids"]["a"], env["ids"]["b"]
    tick(env)
    finish(env, claim_task(env, a)["id"], close=a)
    r = tick(env)
    assert f"{a}: closed" in r["did"][0]
    assert any(x.startswith(f"{b}: started") for x in r["did"])
    assert backlog.key(env["proj"], a) not in backlog.load_state()["claims"]


def test_done_but_left_in_progress_retries_then_gives_up(env):
    a = env["ids"]["a"]
    tick(env)
    finish(env, claim_task(env, a)["id"])
    r = tick(env)
    assert any("back to open (try 1)" in x for x in r["did"])
    # (B started this tick: the project was free again.) A starts again once B is settled.
    b_task = claim_task(env, env["ids"]["b"])["id"]
    finish(env, b_task, close=env["ids"]["b"])
    tick(env)
    finish(env, claim_task(env, a)["id"])
    r = tick(env)
    assert any("back to open (try 2)" in x for x in r["did"]), r
    # The next tick offers it with its two failures; the fallback rule (no judge here) drops it.
    r = tick(env)
    assert any("gave up" in x and "fallback rule" in x for x in r["did"]), r
    tk = ticket(env, a)
    assert tk["status"] == "blocked" and "gave up after 2 runs" in tk["comments"][-1]["text"]
    assert backlog.load_state()["judge"]["source"] == "fallback"
    # It makes the call itself: no Ask Alex ticket.
    assert not [t for t in pb(env["proj"], "list", "--flat", "--all") if t["title"].startswith("Ask Alex: ")
                and a in t["title"]]


def test_handed_back_run_blocks_the_ticket_for_the_review(env):
    a = env["ids"]["a"]
    tick(env)
    finish(env, claim_task(env, a)["id"], done=False, result="need a login\nSTATUS: needs-alex")
    r = tick(env)
    assert any("handed back" in x for x in r["did"])
    tk = ticket(env, a)
    assert tk["status"] == "blocked" and "need a login" in tk["comments"][-1]["text"]


def test_session_that_settled_the_ticket_is_left_alone(env):
    a = env["ids"]["a"]
    tick(env)
    pb(env["proj"], "update", a, "--status", "blocked")
    finish(env, claim_task(env, a)["id"])
    r = tick(env)
    assert any("left it blocked" in x for x in r["did"])
    assert ticket(env, a)["status"] == "blocked"


def test_stopped_or_removed_task_releases_and_skips_a_week(env):
    a = env["ids"]["a"]
    tick(env)
    actions.archive(env["store"], "web", claim_task(env, a)["id"])
    r = tick(env)
    assert any("archived or deleted" in x for x in r["did"])
    assert ticket(env, a)["status"] == "open"
    st = backlog.load_state()
    assert backlog.key(env["proj"], a) in st["skip"]
    # The skipped ticket is passed over: B starts instead.
    assert any(x.startswith(env["ids"]["b"]) for x in r["did"])


def test_closed_elsewhere_before_its_run_archives_the_task(env):
    a = env["ids"]["a"]
    tick(env)
    task = claim_task(env, a)["id"]
    pb(env["proj"], "close", a)
    r = tick(env)
    assert any("closed elsewhere" in x for x in r["did"])
    assert env["store"].read()[task]["archived"]


def test_kill_switch_and_review_mode(env):
    dispatch.save_settings({"backlog": "off"})
    r = tick(env)
    assert r["skipped"].startswith("backlog=off") and not env["store"].read()
    dispatch.save_settings({"backlog": "review"})
    r = tick(env)
    assert not [x for x in r["did"] if "started" in x]
    # The blocked Ask Alex gets a review task (cheap model), and only one at a time.
    reviews = [t for t in env["store"].read().values() if t["title"].startswith("Re-check blocked tickets")]
    assert len(reviews) == 1 and {"model:sonnet", "noreview"} <= set(reviews[0]["tags"])
    assert env["ids"]["ask"] in reviews[0]["notes"] and "Journey" in reviews[0]["notes"]
    tick(env)
    assert len([t for t in env["store"].read().values() if t["title"].startswith("Re-check")]) == 1


def test_review_waits_its_interval(env):
    dispatch.save_settings({"backlog": "review"})
    tick(env)
    rv = next(t for t in env["store"].read().values() if t["title"].startswith("Re-check"))
    finish(env, rv["id"])
    tick(env)
    assert len([t for t in env["store"].read().values() if t["title"].startswith("Re-check")]) == 1
    tick(env, now=NOW + dt.timedelta(days=3))
    assert len([t for t in env["store"].read().values() if t["title"].startswith("Re-check")]) == 2


def test_ready_rules():
    t = {"id": "X-1", "status": "open", "blocked_by": [], "title": "Watch: a reply from Y"}
    assert backlog.is_ready(t, set(), False)   # reopened by a review: act on it
    assert not backlog.is_ready({**t, "title": "Watch: watch on adb - deploy"}, set(), False)
    assert not backlog.is_ready({**t, "title": "Journey J3: the phone"}, set(), False)
    assert not backlog.is_ready({**t, "title": "Ask Alex: a?"}, set(), False)
    assert backlog.is_ready({**t, "title": "Ask Alex: a?"}, {"X-1"}, False)
    assert not backlog.is_ready({**t, "title": "ZZ test thing"}, set(), False)
    assert backlog.is_ready({**t, "title": "ZZ test thing"}, set(), True)
    assert not backlog.is_ready({**t, "type": "epic"}, set(), False)
    assert not backlog.is_ready({**t, "blocked_by": ["X-0"]}, set(), False)


def test_review_list_skips_chains_behind_open_work():
    p = {"tickets": [
        {"id": "X-1", "status": "open", "blocked_by": [], "title": "work"},
        {"id": "X-2", "status": "open", "blocked_by": ["X-1"], "title": "after work"},
        {"id": "X-3", "status": "blocked", "blocked_by": [], "title": "Ask Alex: q"},
        {"id": "X-4", "status": "open", "blocked_by": ["X-3"], "title": "after the ask"},
        {"id": "X-5", "status": "blocked", "blocked_by": [], "title": "epic", "type": "epic"},
    ]}
    t = backlog.Tick.__new__(backlog.Tick)
    assert [x["id"] for x in t.review_list(p)] == ["X-3", "X-4"]


def test_daily_cap_is_backlog_per_day_whatever_the_pace(env):
    """todo 9f01: pace is display-only; the fallback's cap is never scaled by it."""
    cfg = backlog.config()
    assert backlog.daily_cap(cfg)[0] == 10
    dispatch.save_settings({"backlog_per_day": 0})
    r = tick(env)   # no judge: the fallback keeps the old cap
    assert r["decided_by"] == "fallback" and not [x for x in r["did"] if "started" in x]


def test_stale_in_progress_is_released(env):
    b = env["ids"]["b"]
    pb(env["proj"], "update", b, "--status", "in_progress")   # someone else's claim, then silence
    dispatch.save_settings({"backlog_parallel": 1})
    r = tick(env, now=NOW + dt.timedelta(hours=100))
    assert any(x.startswith(f"{b}: in_progress untouched") for x in r["did"])
    assert ticket(env, b)["status"] in ("open", "in_progress")   # open, unless it was started again this tick


def test_dry_run_writes_nothing(env):
    r = tick(env, dry_run=True)
    assert any("started" in x for x in r["did"])
    assert not env["store"].read() and ticket(env, env["ids"]["a"])["status"] == "open"
    assert not backlog.state_path().exists()


def test_project_defaults(env, monkeypatch):
    now = NOW
    base = {"path": "/x/proj", "hidden": False}
    monkeypatch.setattr(backlog, "last_activity", lambda path: now - dt.timedelta(days=3))
    assert backlog.project_mode(base, {}, {}, now) == (True, "active: a ticket made or closed in the last 14 days")
    assert backlog.project_mode(base, {}, {"/x/proj": "jobx"}, now)[0] is False
    assert backlog.project_mode(base, {"/x/proj": "off"}, {}, now)[0] is False
    assert backlog.project_mode({**base, "hidden": True}, {}, {}, now)[0] is False
    monkeypatch.setattr(backlog, "last_activity", lambda path: now - dt.timedelta(days=40))
    assert backlog.project_mode(base, {}, {}, now)[0] is False
    assert backlog.project_mode(base, {"/x/proj": "on"}, {}, now)[0] is True
    # ZZ test tickets are worked only where the project was set on by hand.
    backlog.set_project(env["proj"], "default")
    monkeypatch.setattr(backlog, "last_activity", lambda path: now)
    r = tick(env)
    assert not [x for x in r["did"] if "started" in x]


def test_backlog_done_run_does_not_push(env):
    t, _ = actions.add(env["store"], "cli", {"title": "ZZ test backlog run", "assignee": "claude", "tags": ["backlog"]})
    r = {"completed_at_dispatch": None}
    assert dispatch.finish_done(env["store"], t["id"], r, "did it\nSTATUS: done") is None
    t2, _ = actions.add(env["store"], "cli", {"title": "ZZ test plain run", "assignee": "claude"})
    assert dispatch.finish_done(env["store"], t2["id"], {"completed_at_dispatch": None}, "did it\nSTATUS: done")


def test_cli_and_api(env, tmp_path, capsys):
    assert cli.main(["backlog", "tick", "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["backlog", "--json"]) == 0
    v = json.loads(capsys.readouterr().out)
    p = next(x for x in v["projects"] if x["path"] == env["proj"])
    assert p["on"] and p["chosen"] == "on" and v["settings"]["backlog"] == "on"
    assert cli.main(["backlog", "project", env["proj"], "off"]) == 0
    assert backlog.overrides()[env["proj"]] == "off"
    assert cli.main(["settings", "backlog=review"]) == 0
    assert dispatch.config()["backlog"] == "review"
    assert cli.main(["settings", "backlog=maybe"]) == 1

    from magictodo.server import create_app
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=Path(os.environ["MAGICTODO_STATE"]), web=web)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    c = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert c.get("/api/backlog").json()["settings"]["backlog"] == "review"
    assert c.put("/api/backlog/projects", json={"path": env["proj"], "mode": "default"}).json()["mode"] == "default"
    assert c.put("/api/backlog/projects", json={"path": env["proj"], "mode": "sideways"}).status_code == 400


# --- the judge (backlog_judge.py, todo cpbz) ---------------------------------------------------

class Judge:
    """A stubbed judge: records the facts it was shown, answers with `answer(facts)`."""
    def __init__(self, answer):
        self.answer, self.seen = answer, []

    def __call__(self, facts):
        self.seen.append(facts)
        return self.answer(facts)


def refs(f):
    return {t["ticket"].rpartition("#")[2]: t["ticket"] for p in f["projects"] for t in p["ready"]}


def test_the_judge_decides_with_reasons_and_the_numbers_are_hints(env):
    a, b = env["ids"]["a"], env["ids"]["b"]
    dispatch.save_settings({"backlog_parallel": 1, "backlog_per_day": 1})   # hints: the judge may go past them
    j = Judge(lambda f: {"start": [{"ticket": refs(f)[a], "why": "top priority, quota to spare"},
                                   {"ticket": refs(f)[b], "why": "independent of A"},
                                   {"ticket": "elsewhere#X-1", "why": "not offered: ignored"}],
                         "hold": ""})
    r = tick(env, judge=j, usage_state={"used_pct": 20.0})
    f = j.seen[0]
    assert f["hints"]["max_parallel_sessions"] and f["hints"]["tickets_per_day"] == 1
    assert {"usage", "quota", "running", "free_slots", "projects", "stale", "review_due", "recent_outcomes",
            "spend_this_week", "alex_lately"} <= set(f)
    assert not [k for k in f if k.startswith("_")]        # the private keys stay out of the prompt
    assert r["decided_by"] == "judge"
    assert any(x.startswith(f"{a}: started") and "top priority, quota to spare" in x for x in r["did"])
    assert any(x.startswith(f"{b}: started") and "independent of A" in x for x in r["did"])
    assert "quota to spare" in ticket(env, a)["comments"][-1]["text"]
    st = backlog.status(env["store"])
    assert st["judge"]["source"] == "judge" and any("independent of A" in e["text"] for e in st["log"])


def test_unchanged_facts_reuse_the_decision_for_an_hour(env):
    j = Judge(lambda f: {"start": [], "hold": "nothing worth it now"})
    now = dt.datetime.now(dt.timezone.utc)   # not the module's NOW: in a long suite run it is minutes old
    r = tick(env, judge=j, usage_state={"used_pct": 20.0}, now=now)
    assert r["hold"] == "nothing worth it now" and any("judge: nothing worth it now" in x for x in r["did"])
    r = tick(env, judge=j, usage_state={"used_pct": 20.0}, now=now)
    assert len(j.seen) == 1 and r["decided_by"] == "unchanged"
    tick(env, judge=j, usage_state={"used_pct": 20.0}, now=now + dt.timedelta(minutes=61))
    assert len(j.seen) == 2


def test_the_judge_never_sees_pace(env):
    """todo 9f01: pace (status, projected %, elapsed %, runs out) is display-only, not an input."""
    j = Judge(lambda f: {"start": [], "hold": ""})
    tick(env, judge=j, usage_state={"used_pct": 70.0, "status": "over", "projected_pct": 160.0,
                                    "elapsed_pct": 40.0, "runs_out": "2026-11-20T10:00"})
    f = j.seen[0]
    assert f["usage"]["used_pct"] == 70.0
    assert not {"status", "projected_pct", "elapsed_pct", "runs_out"} & set(f["usage"])
    assert "never a reason" in backlog.backlog_judge.SYSTEM and "projected to run out" not in backlog.backlog_judge.SYSTEM


def test_a_failing_judge_falls_back_to_the_old_rules(env):
    def boom(f):
        raise RuntimeError("claude -p timed out")
    r = tick(env, judge=boom, usage_state={"used_pct": 20.0})
    assert r["decided_by"].startswith("fallback")
    a = env["ids"]["a"]
    assert any(x.startswith(f"{a}: started") and "[fallback]" in x for x in r["did"])
    assert "timed out" in backlog.load_state()["judge"]["error"]


def test_the_judge_retries_with_a_new_approach_splits_and_drops(env):
    a, b = env["ids"]["a"], env["ids"]["b"]
    tick(env, judge=Judge(lambda f: {"start": [{"ticket": refs(f)[a], "why": "go"}]}), usage_state={})
    finish(env, claim_task(env, a)["id"], result="the API rejected the token\nSTATUS: done")
    tick(env, judge=Judge(lambda f: {}), usage_state={})                   # reconcile: A back to open, 1 failure
    j = Judge(lambda f: {"start": [{"ticket": refs(f)[a], "why": "retry once", "approach": "refresh the token first"}],
                         "split": [{"ticket": refs(f)[b], "why": "too big for one session"}]})
    r = tick(env, judge=j, usage_state={}, now=NOW + dt.timedelta(minutes=1))
    fa = next(t for p in j.seen[0]["projects"] for t in p["ready"] if t["ticket"] == refs(j.seen[0])[a])
    assert fa["failures"][0]["said"].startswith("the API rejected the token")
    assert any(x.startswith(f"{a}: retried") for x in r["did"]) and any(x.startswith(f"{b}: split") for x in r["did"])
    assert "refresh the token first" in claim_task(env, a)["notes"]
    assert "smaller" in claim_task(env, b)["notes"]
    # it fails again: the judge drops it, with a comment; no Ask Alex
    finish(env, claim_task(env, a)["id"], result="still rejected\nSTATUS: done")
    tick(env, judge=Judge(lambda f: {}), usage_state={}, now=NOW + dt.timedelta(minutes=2))
    r = tick(env, judge=Judge(lambda f: {"drop": [{"ticket": refs(f)[a], "why": "needs a new token from Alex's login"}]}),
             usage_state={}, now=NOW + dt.timedelta(minutes=3))
    assert any("gave up" in x and "new token" in x for x in r["did"])
    tk = ticket(env, a)
    assert tk["status"] == "blocked" and "new token" in tk["comments"][-1]["text"]


def test_the_quota_hold_stops_starts_but_not_reconcile(env):
    j = Judge(lambda f: {"start": [{"ticket": t, "why": "x"} for t in refs(f).values()]})
    r = tick(env, judge=j, quota_hold="92% of the week's plan used: test")
    assert not j.seen and not [x for x in r["did"] if "started" in x]
    assert r["hold"].startswith("92%") and any(x.startswith("quota: 92%") for x in r["did"])
    r = tick(env, judge=j, quota_hold="92% of the week's plan used: test")
    assert not r["did"]                                       # noted once


def test_fallback_fills_a_parallel_project_up_to_its_max():
    """A project with .todo-parallel.json (max_at_once > 1) gets several tickets; others one."""
    from magictodo import backlog_judge
    t = lambda k, pr=2: {"ticket": k, "priority": pr, "age_days": 1, "failures": []}
    f = {"projects": [{"project": "par", "in_flight": 1, "ready": [t("par#1"), t("par#2"), t("par#3")]},
                      {"project": "one", "in_flight": 0, "ready": [t("one#1"), t("one#2")]}],
         "_busy": ["par"], "_max": {"par": 3, "one": 1}, "stale": [], "review_due": []}
    out = backlog_judge.fallback(f, cap_left=10, parallel=10, max_tries=3)
    started = [s["ticket"] for s in out["start"]]
    assert sorted(started) == ["one#1", "par#1", "par#2"]


# --- answered Ask Alex tickets (MTD-ry4jdh) -----------------------------------------------------

def answer(e, tid, text):
    """What the app's Answer does: Alex's comment, and the ticket set open."""
    backlog.comment(e["proj"], tid, pebble.ANSWER_PREFIX + text)
    backlog.set_status(e["proj"], tid, "open")


def test_the_judge_sees_alexs_answer_and_is_told_it_is_claude_work(env):
    answer(env, env["ids"]["ask"], "go with a")
    j = Judge(lambda f: {"hold": "nothing"})
    tick(env, judge=j, usage_state={"used_pct": 20.0})
    tickets = {t["ticket"].rpartition("#")[2]: t for p in j.seen[0]["projects"] for t in p["ready"]}
    asked = tickets[env["ids"]["ask"]]
    assert asked["answered"].startswith("by Alex ") and asked["answered"].endswith(": go with a")
    assert "answered" not in tickets[env["ids"]["a"]]
    system = backlog.backlog_judge.SYSTEM
    assert "`answered` field" in system and "Never hold a ready ticket" in system


def test_the_fallback_starts_an_answered_ask_first(env):
    answer(env, env["ids"]["ask"], "go with a")
    r = tick(env)   # no judge: the fallback, one per project: the answer beats the P1 ticket
    assert backlog.key(env["proj"], env["ids"]["ask"]) in backlog.load_state()["claims"]
    assert backlog.key(env["proj"], env["ids"]["a"]) not in backlog.load_state()["claims"], r


def test_no_managed_job_owns_answers_in_a_project_the_backlog_works(env):
    from magictodo import jobs, jobtrig
    jobs.add(env["store"], "zz-scan", cwd=env["proj"], purpose="ZZ test weekly scan", triggers={"every": "1w"})
    a = {"id": "X", "title": "ZZ test Ask Alex: a or b?", "description": ""}
    root = Path(env["proj"])
    assert backlog.takes_answers(root)            # set on by hand in the fixture
    assert backlog.takes_answers(backlog.PROJECT_ROOT)
    assert jobtrig.answer_owner(env["store"], root, a, {}) is None
    backlog.set_project(env["proj"], "default")
    assert not backlog.takes_answers(root)
    assert jobtrig.answer_owner(env["store"], root, a, {}) == "zz-scan"
    backlog.set_project(env["proj"], "on")
    dispatch.save_settings({"backlog": "off"})   # the kill switch: jobs keep their answers
    assert jobtrig.answer_owner(env["store"], root, a, {}) == "zz-scan"


def test_parked_tickets_are_not_ready_and_the_judge_sees_latest_comments(env):
    """MTD-gd1uby: four voice tickets parked with Alex's agreement were started because the judge never
    saw comments. A latest (non-worker) comment starting "Parked" keeps a ticket out; any other latest
    comment is shown to the judge as `last_comment`."""
    a, b = env["ids"]["a"], env["ids"]["b"]
    backlog.comment(env["proj"], a, "Parked 2026-11-16 (Alex agreed): build nothing more until he uses voice again.")
    backlog.comment(env["proj"], b, "Half done: the parser works, the UI is left.")
    j = Judge(lambda f: {"hold": "nothing"})
    tick(env, judge=j, usage_state={"used_pct": 20.0})
    tickets = {t["ticket"].rpartition("#")[2]: t for p in j.seen[0]["projects"] for t in p["ready"]}
    assert a not in tickets
    assert tickets[b]["last_comment"].endswith(": Half done: the parser works, the UI is left.")
    assert "`last_comment`" in backlog.backlog_judge.SYSTEM and "parks or defers" in backlog.backlog_judge.SYSTEM
    # the worker's own comments don't hide a parking, and a later comment un-parks it
    t = {"id": "X-1", "status": "open", "blocked_by": [], "title": "do it",
         "comments": [{"text": "parked: until the watch ships"}, {"text": f"{backlog.WHO}: started to-do task q"}]}
    assert not backlog.is_ready(t, set(), False)
    t["comments"].append({"text": "Unparked: the watch shipped"})
    assert backlog.is_ready(t, set(), False)


def models_of(t):
    return [g for g in t["tags"] if g.startswith("model:")]


def test_ticket_sessions_run_on_sonnet_and_escalate_to_opus(env):
    """todo zcm5: backlog_model (sonnet) tags the task; the judge may put a hard ticket on Opus; a retry
    after a failed run goes to Opus by itself."""
    a, b = env["ids"]["a"], env["ids"]["b"]
    j = Judge(lambda f: {"start": [{"ticket": refs(f)[a], "why": "go"},
                                   {"ticket": refs(f)[b], "why": "hard: a race in the store", "model": "opus"}]})
    r = tick(env, judge=j, usage_state={})
    assert j.seen[0]["hints"]["session_model"] == "sonnet" and "session_model" in backlog.backlog_judge.SYSTEM
    ta, tb = claim_task(env, a), claim_task(env, b)
    assert models_of(ta) == ["model:sonnet"] and "runs on sonnet" in ta["notes"]
    assert models_of(tb) == ["model:opus"] and "runs on sonnet" not in tb["notes"]
    assert any(x.startswith(f"{a}: started on sonnet") for x in r["did"])
    assert "on opus" in ticket(env, b)["comments"][-1]["text"]
    assert dispatch.model_for(ta, dispatch.config()) == "sonnet"
    # A's Sonnet run ends without settling the ticket: the failure records its model; the retry is on Opus.
    finish(env, ta["id"], result="too hard for me\nSTATUS: done")
    tick(env, judge=Judge(lambda f: {}), usage_state={}, now=NOW + dt.timedelta(minutes=1))
    k = backlog.key(env["proj"], a)
    assert backlog.load_state()["failures"][k][-1]["model"] == "sonnet"
    r = tick(env, judge=Judge(lambda f: {"start": [{"ticket": refs(f)[a], "why": "retry"}]}), usage_state={},
             now=NOW + dt.timedelta(minutes=2))
    assert any(x.startswith(f"{a}: retried on opus") for x in r["did"]), r
    assert models_of(claim_task(env, a)) == ["model:opus"]


def test_backlog_model_setting_flips_back_to_the_default(env, capsys):
    dispatch.save_settings({"backlog_model": "default"})
    a = env["ids"]["a"]
    tick(env, judge=Judge(lambda f: {"start": [{"ticket": refs(f)[a], "why": "go", "model": "opus"}]}), usage_state={})
    t = claim_task(env, a)
    assert models_of(t) == [] and dispatch.model_for(t, dispatch.config()) is None   # claude's default (Opus)
    with pytest.raises(Exception):
        dispatch.save_settings({"backlog_model": "gpt"})
    cli.main(["settings", "backlog_model=sonnet"])
    assert dispatch.config()["backlog_model"] == "sonnet"


def test_session_model_rules():
    s = {"backlog_model": "sonnet"}
    assert backlog.session_model(s) == "sonnet"
    assert backlog.session_model(s, "opus") == "opus"
    assert backlog.session_model(s, "haiku") == "sonnet"                          # never lowered
    assert backlog.session_model(s, None, [{"model": "sonnet"}]) == "opus"
    assert backlog.session_model(s, None, [{"model": "opus"}]) == "opus"
    assert backlog.session_model(s, None, [{"said": "old failure, no model: it ran on the default"}]) == "opus"
    assert backlog.session_model({"backlog_model": "default"}, None, [{"model": "sonnet"}]) == "default"
    assert backlog.session_model({"backlog_model": "opus"}) == "opus"
    f = {"projects": [{"ready": [{"ticket": "p#A"}, {"ticket": "p#B"}]}], "stale": [], "review_due": []}
    d = backlog.backlog_judge.parse(json.dumps({"start": [{"ticket": "p#A", "why": "x", "model": "Opus"},
                                                          {"ticket": "p#B", "why": "y", "model": "haiku"}]}), f)
    assert d["start"][0]["model"] == "opus" and "model" not in d["start"][1]


def test_compare_counts_runs_closes_retries_and_cost_by_model(tmp_path):
    """todo zcm5: `todo backlog compare` (backlog_stats.py), with a stub pb listing and a temp metrics.db."""
    from magictodo import backlog_stats, metrics
    tasks = {}
    def run(title, created, ended, tags=("backlog",)):
        tid = f"t{len(tasks)}"
        tasks[tid] = {"id": tid, "title": title, "tags": list(tags), "assignee_cwd": "/tmp/zzproj",
                      "created": created, "completed": ended, "archived": None}
        return tid
    a1 = run("ZZ-a: ZZ test A", "2026-11-25T10:00:00-08:00", "2026-11-25T11:00:00-08:00")
    b1 = run("ZZ-b: ZZ test B", "2026-11-26T10:00:00-08:00", "2026-11-26T11:00:00-08:00")
    b2 = run("ZZ-b: ZZ test B", "2026-11-28T10:00:00-08:00", "2026-11-28T11:00:00-08:00", ("backlog", "model:opus"))
    c1 = run("ZZ-c: ZZ test C", "2026-11-29T10:00:00-08:00", "2026-11-29T11:00:00-08:00", ("backlog", "model:sonnet"))
    run("Re-check blocked tickets: area/zzproj", "2026-11-29T12:00:00-08:00", None, ("backlog", "model:sonnet"))
    run("ZZ-d: not a backlog task", "2026-11-29T12:00:00-08:00", None, ())
    store = type("S", (), {"read": lambda self: tasks})()
    db = tmp_path / "m.db"
    for task, cost in ((a1, 2.0), (b1, 3.0), (b2, 4.0), (c1, 0.5), (c1, 0.25)):
        metrics.insert("claude_calls", {"started": "2026-11-28T00:00", "kind": "run", "task": task, "cost_usd": cost}, db)
    tickets = [{"id": "ZZ-a", "status": "closed", "statusChangedAt": "2026-11-25T18:50:00Z"},
               {"id": "ZZ-b", "status": "closed", "statusChangedAt": "2026-11-28T18:55:00Z"},   # by b2, not b1
               {"id": "ZZ-c", "status": "closed", "statusChangedAt": "2026-11-29T19:20:00Z"}]   # 20 min after: slack
    c = backlog_stats.compare(store, db=db, listing=lambda cwd: tickets, today=dt.date(2026, 11, 30))
    b, a = c["before"], c["after"]
    assert c["split"] == "2026-11-28"
    assert (b["runs"], b["closed"], b["retries"], b["cost"], b["cost_per_closed"]) == (2, 1, 0, 5.0, 5.0)
    assert (a["runs"], a["closed"], a["retries"], a["cost"]) == (2, 2, 1, 4.75)   # the review is left out
    assert a["by_model"]["sonnet"]["cost_per_run"] == 0.75 and a["by_model"]["opus"]["retries"] == 1
    assert a["to"] == "2026-11-30" and any("sonnet" in x for x in backlog_stats.lines(c))
