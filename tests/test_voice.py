"""todo-voice: the Keep 'Claude' list -> HA matcher / claude -p, against fakes (no Keep, HA or claude)."""

import json

import pytest

from magictodo import keepsync, voice


class FakeNote:
    def __init__(self, *lines):
        self.lines = [keepsync.Item(f"i{n}", t, False, None) for n, t in enumerate(lines)]

    def items(self):
        return [keepsync.Item(i.id, i.text, i.checked, None) for i in self.lines]

    def tick(self, item):
        next(i for i in self.lines if i.id == item.id).checked = True


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    calls = {"ha": [], "claude": [], "notify": [], "speak": []}
    ha_reply = {"handled": False, "type": "error", "speech": ""}

    def conv(text):
        calls["ha"].append(text)
        return dict(ha_reply)

    monkeypatch.setattr(voice, "ha_converse", conv)
    monkeypatch.setattr(voice, "run_claude", lambda text, model=voice.MODEL: (
        calls["claude"].append(text) or {"ok": True, "text": "Handed to Claude.", "error": None}))
    monkeypatch.setattr(voice.nl, "notify", lambda msg, title="", **kw: calls["notify"].append((title, msg)))
    monkeypatch.delenv("MAGICTODO_VOICE_SPEAK", raising=False)
    monkeypatch.setattr(voice, "speak", lambda t: calls["speak"].append(t) or False)
    calls["set_ha"] = lambda **kw: ha_reply.update(kw)
    return calls


def new_state():
    return {"note_id": "n", "items": {}}


def test_ha_handles_first(fakes):
    fakes["set_ha"](handled=True, type="action_done", speech="Turned off the lights")
    note, st = FakeNote("Turn off the office lights"), new_state()
    assert voice.poll(note, st) == 1
    assert note.lines[0].checked
    assert fakes["claude"] == []
    assert fakes["notify"] == [("Claude list", "Turn off the office lights\n-> Turned off the lights")]
    rec = json.loads(voice.log_path().read_text())
    assert rec["path"] == "ha" and rec["ok"] and rec["ms"] >= 0


def test_falls_through_to_claude(fakes):
    note, st = FakeNote("polish the widgets"), new_state()
    voice.poll(note, st)
    assert fakes["claude"] == ["polish the widgets"]
    assert note.lines[0].checked
    rec = json.loads(voice.log_path().read_text())
    assert rec["path"] == "claude" and rec["result"] == "Handed to Claude."
    assert fakes["speak"] == ["Handed to Claude."]   # the speak hook is called


def test_never_processed_twice_even_if_unticked(fakes):
    note, st = FakeNote("do a thing"), new_state()
    voice.poll(note, st)
    note.lines[0].checked = False   # Keep resurrects it
    assert voice.poll(note, st) == 0
    assert len(fakes["claude"]) == 1
    # and the claim survives a restart
    st2 = json.loads((voice.state_dir() / "voice-state.json").read_text())
    assert voice.poll(note, st2) == 0


def test_claimed_before_acting(fakes, monkeypatch):
    def boom(text, model=None):
        raise RuntimeError("crash")
    monkeypatch.setattr(voice, "run_claude", boom)
    note, st = FakeNote("x y"), new_state()
    voice.poll(note, st)
    assert "i0" in st["items"] and note.lines[0].checked
    assert json.loads(voice.log_path().read_text())["ok"] is False


def test_skips_ticked_blank_and_zz(fakes):
    note = FakeNote("ZZ test (ignore)", "  ", "done one", "real")
    note.lines[2].checked = True
    assert voice.poll(note, new_state()) == 1
    assert fakes["ha"] == ["real"]


def test_claude_failure_is_reported(fakes, monkeypatch):
    monkeypatch.setattr(voice, "run_claude", lambda t, model=None: {"ok": False, "text": "", "error": "timed out"})
    voice.poll(FakeNote("x"), new_state())
    assert "Failed: timed out" in fakes["notify"][0][1]


def test_ha_converse_parses(monkeypatch):
    def reply(t):
        return {"response": {"response_type": t, "speech": {"plain": {"speech": " hi "}}}}
    monkeypatch.setattr(voice, "ha_request", lambda *a, **k: reply("action_done"))
    assert voice.ha_converse("x") == {"handled": True, "type": "action_done", "speech": "hi"}
    monkeypatch.setattr(voice, "ha_request", lambda *a, **k: reply("error"))
    assert not voice.ha_converse("x")["handled"]
    monkeypatch.setattr(voice, "ha_request", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    assert voice.ha_converse("x")["type"] == "unreachable"


def test_claude_command_is_plan_quota_and_restricted(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    cmd = voice.claude_command("Command: x", "sonnet")
    assert "Bash(ha *)" in cmd and "Bash(todo *)" in cmd and "dontAsk" in cmd
    assert "ANTHROPIC_API_KEY" not in voice.claude_env()


def test_speak_hook_off_by_default_and_calls_skill(monkeypatch):
    seen = []
    monkeypatch.setattr(voice.subprocess, "run", lambda cmd, **kw: seen.append(cmd))
    monkeypatch.delenv("MAGICTODO_VOICE_SPEAK", raising=False)
    assert voice.speak("hi") is False and seen == []
    monkeypatch.setenv("MAGICTODO_VOICE_SPEAK", "1")
    monkeypatch.setenv("MAGICTODO_VOICE_SPEAK_ROOM", "office")
    assert voice.speak("hi") is True
    assert seen[0][-3:] == ["--room", "office", "hi"]


@pytest.mark.parametrize("text", [
    "is the office light on", "Is the office light on?", "are the lights on", "what's the temperature",
    "What’s on my list", "how warm is it", "when is the dryer done", "who left the door open",
    "does the dryer have time left", "turn on the lights?",
])
def test_is_question(text):
    assert voice.is_question(text)


@pytest.mark.parametrize("text", [
    "turn off the office lights", "Turn on the lights", "polish the widgets", "start the dryer",
    "island lights off", "", "  ",
])
def test_is_not_question(text):
    assert not voice.is_question(text)


def test_question_skips_ha_matcher(fakes):
    """MTD-3pacnn: HA's matcher read 'is the office light on' as 'turn on the lights' and did it."""
    fakes["set_ha"](handled=True, type="action_done", speech="Turned on the lights")
    note, st = FakeNote("is the office light on"), new_state()
    voice.poll(note, st)
    assert fakes["ha"] == []
    assert fakes["claude"] == ["is the office light on"]
    rec = json.loads(voice.log_path().read_text())
    assert rec["path"] == "claude" and rec["ha"]["type"] == "skipped_question"


# --- HA Assist conversation agent (POST /api/voice, MTD-vgtr9i) ---------------------------------

def test_assist_answers_without_pushing_to_the_phone(fakes):
    fakes["set_ha"](handled=True, type="action_done", speech="Turned off the light")
    rec = voice.assist("turn off the office light")
    assert rec["result"] == "Turned off the light" and rec["path"] == "ha"
    assert fakes["notify"] == [] and fakes["speak"] == []   # Assist speaks it itself
    logged = json.loads(voice.log_path().read_text())
    assert logged["via"] == "assist" and logged["command"] == "turn off the office light"


def test_assist_question_goes_to_claude(fakes):
    rec = voice.assist("is the office light on")
    assert fakes["ha"] == [] and fakes["claude"] == ["is the office light on"]
    assert rec["path"] == "claude" and rec["result"] == "Handed to Claude."


def test_api_voice_route(fakes, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from magictodo.server import create_app
    monkeypatch.setenv("MAGICTODO_DATA", str(tmp_path / "data"))
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path / "noweb")
    api = TestClient(app, headers={"Authorization": f"Bearer {(tmp_path / 'cfg' / 'token').read_text().strip()}"})
    r = api.post("/api/voice", json={"text": " polish the widgets "})
    assert r.status_code == 200
    assert r.json()["speech"] == "Handed to Claude." and r.json()["path"] == "claude" and r.json()["ok"]
    assert fakes["claude"] == ["polish the widgets"]
    assert api.post("/api/voice", json={"text": "  "}).status_code == 400
    assert TestClient(app).post("/api/voice", json={"text": "x"}).status_code == 401


def test_assist_refuses_inside_a_voice_session(fakes, monkeypatch):
    monkeypatch.setenv("MAGICTODO_IN_VOICE", "1")
    with pytest.raises(RuntimeError):
        voice.assist("polish the widgets")
    assert fakes["claude"] == []


def test_ha_call_refuses_ask_claude_inside_a_voice_session(monkeypatch):
    """script.ask_claude POSTs /api/voice: from a voice-started claude it would loop (docs/voice.md "HA agent tools")."""
    calls = []
    monkeypatch.setattr(voice, "ha_request", lambda path, body=None, timeout=15: calls.append(path) or {})
    monkeypatch.setenv("MAGICTODO_IN_VOICE", "1")
    assert voice.ha_cli(["call", "script", "ask_claude", '{"question": "x"}']) == 2
    assert voice.ha_cli(["call", "script", "turn_on", '{"entity_id": "script.ask_claude"}']) == 2
    assert calls == []
    assert voice.ha_cli(["call", "script", "todo_list_due"]) == 0
    monkeypatch.delenv("MAGICTODO_IN_VOICE")
    assert voice.ha_cli(["call", "script", "ask_claude", '{"question": "x"}']) == 0
    assert calls == ["/api/services/script/todo_list_due", "/api/services/script/ask_claude"]
