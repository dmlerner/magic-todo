"""A chat hears back from the jobs it filed (todo 94rw, magictodo/chatwake.py, docs/chat.md "Hearing back")."""

from magictodo import actions, chatwake, cli, dispatch, ops
from tests.test_dispatch import add, env, make_chat, runs  # noqa: F401  (fixtures)


def job(env, title, chat_id, folder="a"):
    d = env.tmp / folder
    d.mkdir(exist_ok=True)
    t, _ = actions.add(env.store, "test", {"title": title, "assignee": "claude", "assignee_cwd": str(d),
                                           "notify_chat": chat_id})
    return t


def chat_turns(env, cid):
    return runs(env)[f"{cid}@new"].get("replies") or []


def started_chat(env):
    env.mp.setenv("FAKE_MODE", "chat")
    c = make_chat(env)
    dispatch.poll()
    env.mp.setenv("FAKE_MODE", "done")
    return c


def test_a_job_filed_in_a_chat_wakes_it_when_done(env):
    env.mp.setenv("FAKE_MODE", "chatfile")
    env.mp.setenv("FAKE_REPLY_MODE", "chatwake")
    c = make_chat(env, "make the x tab")
    dispatch.poll()                                   # the chat's turn files the job
    chat_env = (env.tmp / "fake.env").read_text()
    assert f"MAGICTODO_CHAT={c['id']}" in chat_env
    tasks = env.store.read()
    j = next(t for t in tasks.values() if t["title"] == "ZZ test job")
    assert j["notify_chat"]["chat"] == c["id"]

    dispatch.poll()                                   # the job runs and is done
    assert env.store.read()[j["id"]]["status"] == "done"
    env.notes.clear()
    dispatch.poll()                                   # the chat is woken
    rep = chat_turns(env, c["id"])
    assert len(rep) == 1 and rep[0]["wake"] == [j["id"]] and rep[0]["status"] == "done"
    prompt = (env.tmp / "fake.args.reply").read_text().split("\0")[1]
    assert "not from Alex" in prompt and j["id"] in prompt and ": done." in prompt
    assert "Wrote the date into ok.txt" in prompt
    step = next(s for s in env.store.steps(task=c["id"]) if s["kind"] == "message")
    assert step["data"]["from"] == "dispatcher" and step["summary"].startswith("Job finished: " + j["id"])
    assert env.notes == [(f"Claude: {c['title']}", "The answer is 42.")]   # pushed: he isn't watching
    assert env.store.read()[j["id"]]["notify_chat"] is None   # done for good: no more wake-ups
    # the woken turn is a normal chat turn: it filed the next round, which follows the same chat
    rc, err = (env.tmp / "fake.wakeadd").read_text().split("\n", 1)
    assert rc == "0", err
    r2 = next(t for t in env.store.read().values() if t["title"] == "ZZ round two")
    assert r2["notify_chat"]["chat"] == c["id"]
    dispatch.poll()                                   # round two runs
    dispatch.poll()                                   # and wakes the chat again
    rep = chat_turns(env, c["id"])
    assert len(rep) == 2 and rep[1]["wake"] == [r2["id"]] and rep[1]["status"] == "done"
    dispatch.poll()                                   # nothing more was filed: quiet
    assert len(chat_turns(env, c["id"])) == 2


def test_jobs_finishing_together_are_one_wake_up(env):
    c = started_chat(env)
    a, b = job(env, "Job A", c["id"], "a"), job(env, "Job B", c["id"], "b")
    dispatch.poll()                                   # both run at once
    dispatch.poll()
    rep = chat_turns(env, c["id"])
    assert len(rep) == 1 and sorted(rep[0]["wake"]) == sorted([a["id"], b["id"]])
    assert "2 jobs you filed finished" in rep[0]["text"]


def test_a_wake_up_waiting_for_the_chat_takes_later_jobs(env):
    c = started_chat(env)
    key = f"{c['id']}@new"
    with dispatch.runner.state_lock(env.store) as box:   # Alex's own turn is going
        box["state"]["runs"][key].update(status="running", unit="chat-unit")
    env.mp.setattr(dispatch, "unit_active", lambda unit=None: unit == "chat-unit")
    a = job(env, "Job A", c["id"], "a")
    dispatch.poll()
    dispatch.poll()
    b = job(env, "Job B", c["id"], "b")
    dispatch.poll()
    dispatch.poll()
    rep = chat_turns(env, c["id"])
    assert len(rep) == 1 and rep[0]["status"] == "queued" and rep[0]["wake"] == [a["id"], b["id"]]
    msgs = [s for s in env.store.steps(task=c["id"]) if s["kind"] == "message"]
    assert len(msgs) == 1 and b["id"] in msgs[0]["summary"] and "Job B" in msgs[0]["data"]["text"]
    with dispatch.runner.state_lock(env.store) as box:   # his turn ends: one turn for both
        box["state"]["runs"][key]["status"] = "done"
    dispatch.poll()
    rep = chat_turns(env, c["id"])
    assert len(rep) == 1 and rep[0]["status"] == "done"


def test_a_handed_back_job_tells_the_chat_and_keeps_following(env):
    c = started_chat(env)
    env.mp.setenv("FAKE_MODE", "needs")
    j = job(env, "Router", c["id"])
    dispatch.poll()
    dispatch.poll()
    rep = chat_turns(env, c["id"])
    assert len(rep) == 1 and "needs Alex" in rep[0]["text"] and "router password" in rep[0]["text"]
    assert env.store.read()[j["id"]]["notify_chat"]["chat"] == c["id"]   # still followed
    dispatch.queue_reply(env.store, j["id"], "it's hunter2")             # he answers; the job finishes
    dispatch.poll()
    dispatch.poll()
    rep = chat_turns(env, c["id"])
    assert len(rep) == 2 and ": done." in rep[1]["text"]


def test_an_archived_chat_is_not_woken(env):
    c = started_chat(env)
    j = job(env, "Job A", c["id"])
    with env.store.transaction("test") as txn:
        ops.archive(txn, c["id"])
    dispatch.poll()
    dispatch.poll()
    assert chat_turns(env, c["id"]) == []
    assert env.store.read()[j["id"]]["notify_chat"] is None
    assert runs(env)[f"{j['id']}@new"]["told"]


def test_runs_from_before_the_subscription_are_not_told(env):
    c = started_chat(env)
    d = env.tmp / "a"
    d.mkdir()
    t = add(env.store, "Old job", assignee="claude", assignee_cwd=str(d))
    env.mp.setenv("FAKE_MODE", "needs")
    dispatch.poll()                                   # handed back before anyone followed it
    actions.edit(env.store, "test", t["id"], {"notify_chat": c["id"]})
    dispatch.poll()
    assert chat_turns(env, c["id"]) == []


def test_cli_subscribes_from_a_chat_and_opts_out(env, capsys):
    c = started_chat(env)
    env.mp.setenv(chatwake.ENV_CHAT, c["id"])
    assert cli.main(["add", "A", "--assign", "claude"]) == 0
    assert cli.main(["add", "B", "--assign", "claude", "--no-notify-chat"]) == 0
    assert cli.main(["add", "C"]) == 0                # not Claude's: nothing to hear back about
    tasks = {t["title"]: t for t in env.store.read().values()}
    assert tasks["A"]["notify_chat"]["chat"] == c["id"]
    assert not tasks["B"].get("notify_chat") and not tasks["C"].get("notify_chat")
    assert cli.main(["edit", tasks["C"]["id"], "--assign", "claude"]) == 0
    assert env.store.read()[tasks["C"]["id"]]["notify_chat"]["chat"] == c["id"]
    assert cli.main(["edit", tasks["C"]["id"], "--no-notify-chat"]) == 0
    assert env.store.read()[tasks["C"]["id"]]["notify_chat"] is None
    env.mp.delenv(chatwake.ENV_CHAT)
    assert cli.main(["add", "D", "--notify-chat", c["id"]]) == 0   # by hand, from anywhere
    assert next(t for t in env.store.read().values() if t["title"] == "D")["notify_chat"]["chat"] == c["id"]
    assert cli.main(["add", "E", "--notify-chat", tasks["A"]["id"]]) != 0   # not a chat
    assert "is not a chat" in capsys.readouterr().err


def test_from_env(monkeypatch):
    monkeypatch.delenv(chatwake.ENV_CHAT, raising=False)
    assert chatwake.from_env(None, False, True) is None   # not in a chat
    monkeypatch.setenv(chatwake.ENV_CHAT, "abcd")
    assert chatwake.from_env(None, False, True) == "abcd"
    assert chatwake.from_env(None, False, False) is None  # a plain to-do: nothing to hear back about
    assert chatwake.from_env(None, True, True) is None
    assert chatwake.from_env("efgh", False, False) == "efgh"


def test_a_job_reports_to_one_chat(env):
    a, b = started_chat(env), started_chat(env)
    j = job(env, "Job A", a["id"])
    env.mp.setenv(chatwake.ENV_CHAT, b["id"])             # another chat replies to it
    chatwake.follow(env.store, "test", j["id"])
    assert env.store.read()[j["id"]]["notify_chat"]["chat"] == a["id"]   # still the one that filed it
    with env.store.transaction("test") as txn:            # its chat is gone: the replying chat takes it
        ops.archive(txn, a["id"])
    chatwake.follow(env.store, "test", j["id"])
    assert env.store.read()[j["id"]]["notify_chat"]["chat"] == b["id"]
    actions.edit(env.store, "test", j["id"], {"notify_chat": a["id"]})   # by hand still moves it
    assert env.store.read()[j["id"]]["notify_chat"]["chat"] == a["id"]


def test_chat_prompt_says_it_will_hear_back(env):
    from magictodo import chat
    assert "You will hear back here" in chat.CHAT_PROMPT and "--no-notify-chat" in chat.CHAT_PROMPT
