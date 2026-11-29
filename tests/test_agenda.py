"""magictodo/agenda.py against tests/cases/agenda.json, the case file web2/tests/agenda.test.ts runs too,
then the route and the command over a real store."""

import datetime as dt
import json
from pathlib import Path

import pytest

from magictodo import agenda, cli

CASES = json.loads((Path(__file__).parent / "cases" / "agenda.json").read_text())
TASKS = {t["id"]: {**CASES["defaults"], **t} for t in CASES["tasks"]}
TODAY = dt.date.fromisoformat(CASES["today"])
PROJ = json.loads((Path(__file__).parent / "cases" / "agenda_projected.json").read_text())   # same format: projections
PTASKS = {t["id"]: {**PROJ["defaults"], **t} for t in PROJ["tasks"]}


def day(x):
    return dt.date.fromisoformat(x) if x else None


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda c: c["name"])
def test_case(case):
    a = case["args"]
    got = agenda.build(TASKS, TODAY, day(a["from"]), day(a["to"]), q=a["q"], projected=a["projected"],
                       done=CASES["done"], show_done=a["done"])
    assert got == case["expect"]
    assert agenda.speak(got) == case["speech"]


@pytest.mark.parametrize("case", PROJ["cases"], ids=lambda c: c["name"])
def test_projected_case(case):
    a = case["args"]
    got = agenda.build(PTASKS, TODAY, day(a["from"]), day(a["to"]), q=a["q"], projected=a["projected"],
                       done=PROJ["done"], show_done=a["done"])
    assert got == case["expect"]
    assert agenda.speak(got) == case["speech"]


def test_ticking_a_chore_moves_its_projections(tmp_path, monkeypatch, capsys):
    """Clean toilets every 3 weeks. Overdue (due Nov 10), it is projected from today as if ticked today:
    Dec 8, Dec 29. Left a week longer, the same chore is projected a week later. Ticked on Nov 24, the next
    one is due Dec 15 and the projections after it follow."""
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path))
    assert cli.main(["add", "ZZ test toilets", "--due", "2026-11-10", "--every", "3w"]) == 0
    capsys.readouterr()

    def rows(today):
        monkeypatch.setenv("MAGICTODO_TODAY", today)
        assert cli.main(["agenda", "--from", today, "--to", "2027-01-31", "--projected", "--json"]) == 0
        body = json.loads(capsys.readouterr().out)
        return [(d["day"], i["kind"]) for d in body["days"] for i in d["items"]], [i["title"] for i in body["overdue"]]

    assert rows("2026-11-17") == ([("2026-12-08", "projected"), ("2026-12-29", "projected"), ("2027-01-19", "projected")],
                                  ["ZZ test toilets"])
    assert rows("2026-11-24")[0] == [("2026-12-15", "projected"), ("2027-01-05", "projected"), ("2027-01-26", "projected")]
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-24")
    assert cli.main(["done", "ZZ test toilets"]) == 0
    capsys.readouterr()
    assert rows("2026-11-24") == ([("2026-12-15", "due"), ("2027-01-05", "projected"), ("2027-01-26", "projected")], [])


def test_done_rows_drop_undone_completions():
    ev = [{"id": "e1", "op": "done", "task": "t", "completed_on": "2026-11-16", "time": "2026-11-16T09:10:00"},
          {"id": "e2", "op": "done", "task": "t", "completed_on": "2026-11-17", "time": "2026-11-17T09:10:00"},
          {"id": "e3", "op": "undo", "task": "t", "undoes": "e2", "time": "2026-11-17T09:11:00"}]
    assert agenda.done_rows(ev) == [{"task": "t", "day": "2026-11-16", "time": "09:10"}]


def test_range_limits():
    with pytest.raises(Exception):
        agenda.build(TASKS, TODAY, TODAY, TODAY - dt.timedelta(days=1))
    with pytest.raises(Exception):
        agenda.build(TASKS, TODAY, TODAY, TODAY + dt.timedelta(days=500))


def test_cli_and_store(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path))
    monkeypatch.setenv("MAGICTODO_TODAY", "2026-11-17")
    assert cli.main(["add", "ZZ test agenda", "--due", "2026-11-18"]) == 0
    capsys.readouterr()
    assert cli.main(["agenda", "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["from"] == "2026-11-17" and body["to"] == "2026-11-23" and len(body["days"]) == 7
    assert [i["title"] for i in body["days"][1]["items"]] == ["ZZ test agenda"]
    assert cli.main(["agenda", "--from", "tomorrow", "--to", "tomorrow", "-f", "zz"]) == 0
    assert "ZZ test agenda" in capsys.readouterr().out
