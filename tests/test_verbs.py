"""The web verb table (web2/src/verbs.ts) names real `todo` commands (design-ground-up-ui.md 4.5)."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TABLE = (ROOT / "web2/src/verbs.ts").read_text()


def test_every_cli_word_in_the_verb_table_is_a_todo_command():
    words = set(re.findall(r'"todo ([a-z]+)', TABLE))
    assert {"done", "snooze", "unsnooze", "archive", "unarchive", "edit", "move", "block", "unblock", "reply",
            "chat", "stop", "again", "capture", "undo", "read", "show", "add"} <= words
    for w in sorted(words):
        r = subprocess.run([str(ROOT / "bin/todo"), w, "--help"], capture_output=True, text=True)
        assert r.returncode == 0, f"todo {w} is in verbs.ts but is not a command: {r.stderr[-200:]}"


# Retired words (design-ground-up-ui.md 3.4) that must not come back in `todo` help. CLI flags such as
# --hide-until stay; `seen` stays as an alias of `read` (and is a job registry word, a different concept).
RETIRED = ("not today", "resting", "back on the list", "hidden until", "assign to claude", "new task",
           "including done, hidden")


def _help(*argv):
    r = subprocess.run([str(ROOT / "bin/todo"), *argv, "--help"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-200:]
    return r.stdout


def test_cli_help_uses_the_word_list():
    top = _help()
    cmds = re.findall(r"^    ([a-z]+)", top, re.M)
    assert {"snooze", "unsnooze", "read"} <= set(cmds) and "read (seen)" in top
    texts = [top] + [_help(c) for c in cmds]
    for w in RETIRED:
        hits = [t for t in texts if w in t.lower()]
        assert not hits, f"retired word {w!r} in todo help: {hits[0][:300]}"


def test_cli_takes_the_new_words_and_keeps_the_old(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "state"))

    def todo(*argv):
        r = subprocess.run([str(ROOT / "bin/todo"), *argv], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-300:]
        return r.stdout

    assert "someday" in todo("add", "ZZ test words", "--priority", "Someday")
    assert "important" in todo("edit", "ZZ test words", "--priority", "important")
    assert "important" not in todo("edit", "ZZ test words", "--priority", "normal")
    assert "someday" in todo("edit", "ZZ test words", "--priority", "low")
    assert "important" in todo("capture", "ZZ test cap", "--priority", "important")
    assert "snoozed until" in todo("snooze", "ZZ test words", "--until", "3d")
    for word in ("read", "seen"):   # the new word, and the old kept as an alias
        assert "usage: todo read" in _help(word) or "usage: todo seen" in _help(word)
