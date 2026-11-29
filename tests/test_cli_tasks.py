"""`todo capture/summary/glance/history` and several tasks per done/snooze/archive (magictodo/cli_tasks.py)."""

import json

from magictodo import cli
from magictodo.store import Store


def run(capsys, *argv):
    code = cli.main(["--json", *argv])
    out = capsys.readouterr()
    return code, json.loads(out.out) if out.out.strip() else None


def add(capsys, title, *flags):
    return run(capsys, "add", title, *flags)[1]


def test_capture_saves_text_as_typed(capsys):
    code, t = run(capsys, "capture", "buy", "milk,", "ok", "--due", "tomorrow", "--priority", "high")
    assert code == 0
    assert t["capture"]["text"] == "buy milk, ok"
    assert t["priority"] == "high" and t["due"]
    assert t["id"] in Store().read()


def test_capture_claude_and_empty(capsys):
    code, t = run(capsys, "capture", "polish widgets", "--claude", "--cwd", "/tmp")
    assert code == 0 and t["assignee"] == "claude" and t["assignee_cwd"] == "/tmp"
    code, out = run(capsys, "capture", "  ")
    assert code == 1 and "nothing to capture" in out["error"]


def test_summary_and_glance_match_views(capsys):
    add(capsys, "ZZ due thing", "--due", "today")
    code, s = run(capsys, "summary")
    assert code == 0 and s["due"] == 1 and s["titles"] == ["ZZ due thing"]
    code, g = run(capsys, "glance")
    assert code == 0 and [d["title"] for d in g["due"]] == ["ZZ due thing"] and g["questions"] == 0


def test_history_pages(capsys):
    for i in range(3):
        add(capsys, f"ZZ h{i}")
    code, h = run(capsys, "history", "-n", "2")
    assert code == 0 and len(h["events"]) == 2 and h["more"]
    code, h2 = run(capsys, "history", "-n", "5", "--before", h["events"][-1]["id"])
    assert h2["events"] and h2["events"][0]["id"] != h["events"][0]["id"]
    code, mine = run(capsys, "history", "--mine")
    assert code == 0 and mine["events"]


def test_several_done_snooze_archive(capsys):
    a, b, c = (add(capsys, f"ZZ item {x}") for x in "abc")
    code, out = run(capsys, "done", a["id"], b["id"])
    assert code == 0 and [t["status"] for t in out] == ["done", "done"]
    code, out = run(capsys, "done", c["id"])
    assert code == 0 and out["id"] == c["id"]          # one task: one body, as before
    d, e = (add(capsys, f"ZZ more {x}") for x in "de")
    code, out = run(capsys, "snooze", d["id"], e["id"], "--until", "+3d")
    assert code == 0 and len(out) == 2 and out[0]["hide_until"] == out[1]["hide_until"]
    f = add(capsys, "ZZ legacy")
    code, out = run(capsys, "snooze", f["id"], "+5d")      # older form: the day follows the task
    assert code == 0 and out["hide_until"]
    code, out = run(capsys, "snooze", d["id"], e["id"], "+9d")    # last word is a day with several tasks
    assert code == 0 and len(out) == 2
    code, out = run(capsys, "archive", d["id"], e["id"])
    assert code == 0 and all(t["archived"] for t in out)
    code, out = run(capsys, "unarchive", d["id"], e["id"])
    assert code == 0 and not any(t["archived"] for t in out)


def test_error_stops_but_reports_earlier(capsys):
    a = add(capsys, "ZZ ok one")
    code, out = run(capsys, "archive", a["id"], "nosuchtaskzz")
    assert code == 1
    assert Store().read()[a["id"]]["archived"]


def test_history_filter_over_the_whole_log(capsys):
    add(capsys, "ZZ needle task")
    for i in range(4):
        add(capsys, f"ZZ hay {i}")
    code, h = run(capsys, "history", "-n", "2", "--filter", "needle")
    assert code == 0 and h["matched"] == 1 and h["events"][0]["title"] == "ZZ needle task"
    code, h = run(capsys, "history", "-n", "2", "-f", "/hay [0-3]/")
    assert h["matched"] == 4 and len(h["events"]) == 2 and h["more"]


def test_add_and_show_print_the_permalink(capsys):
    """Panes F9 (docs/design-panes.md 5): `todo add` and `todo show` print the task's #/i/ link on a second line;
    the first line still starts "added <id>" for anything that reads it."""
    assert cli.main(["add", "ZZ linked thing"]) == 0
    first, link = capsys.readouterr().out.splitlines()
    tid = first.split()[1]
    assert first.startswith("added ") and link == f"  link: https://desktop.example.ts.net:8445/#/i/task/{tid}"
    assert cli.main(["show", tid]) == 0
    assert capsys.readouterr().out.splitlines()[1] == link
