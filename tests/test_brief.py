"""magictodo/brief.py against tests/cases/brief.json, the case file web2/tests/brief.test.ts runs too."""

import json
from pathlib import Path

import pytest

from magictodo.brief import brief, kind_of, render

CASES = json.loads((Path(__file__).parent / "cases" / "brief.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case(case):
    assert brief(case["text"]) == {"gist": case["gist"], "parts": case["parts"]}


@pytest.mark.parametrize("title,kind", [
    ("For you", "you"), ("Needs you:", "you"), ("**Your call**", "you"), ("What you can do", "you"),
    ("Next", "next"), ("What happens on its own", "next"), ("Not finished", "next"),
    ("What changed", "changed"), ("What I fixed", "changed"), ("Committed", "changed"),
    ("Decisions I made", "more"), ("How I checked", "more"), ("Tests", "more"),
])
def test_kind_of(title, kind):
    assert kind_of(title) == kind


def test_render_folds_more_parts():
    b = brief(CASES[2]["text"])
    out = render(b)
    assert "For you to listen to:\n8 clips" in out and "▸ What I checked (1 lines)" in out
    assert "the 30 loudest" not in out and "the 30 loudest" in render(b, everything=True)

