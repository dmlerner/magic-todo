"""Reply to voice (MTD-wckvgg, magictodo/voicereply.py): a finished Claude task tagged speak:<room> is
also said on that room's speaker, never in quiet hours; the phone push is unchanged. No speaker is used."""

import datetime as dt

import pytest

from magictodo import actions, dispatch, voicereply
from magictodo.store import Store


def test_room_and_room_tag():
    assert voicereply.room(["voice-reply", "speak:office-bathroom"]) == "office bathroom"
    assert voicereply.room(["voice-reply"]) is None
    assert voicereply.room(["speak:", "speak:--"]) is None
    assert voicereply.room_tag("Office  Bathroom!") == "speak:office-bathroom"
    assert voicereply.room_tag("") is None and voicereply.room_tag(None) is None


@pytest.mark.parametrize("hhmm,expected", [("20:59", False), ("21:00", True), ("23:30", True),
                                           ("03:00", True), ("08:59", True), ("09:00", False), ("13:00", False)])
def test_quiet_wraps_midnight(hhmm, expected):
    h, m = map(int, hhmm.split(":"))
    assert voicereply.quiet(dt.datetime(2026, 11, 19, h, m), "21:00-09:00") is expected


def test_quiet_daytime_window_and_off():
    assert voicereply.quiet(dt.datetime(2026, 11, 19, 13, 0), "12:00-14:00")
    assert not voicereply.quiet(dt.datetime(2026, 11, 19, 15, 0), "12:00-14:00")
    assert not voicereply.quiet(dt.datetime(2026, 11, 19, 3, 0), "off")


def test_spoken_text_is_short():
    assert voicereply.spoken_text("Booked for 3pm.", "Claude did: book the vet") == \
        "Claude did: book the vet. Booked for 3pm."
    assert len(voicereply.spoken_text("word " * 200, "T")) <= voicereply.MAX_CHARS


UTC = dt.timezone.utc
DAY = dt.datetime(2026, 11, 19, 22, 0, tzinfo=UTC)     # 14:00 Pacific
NIGHT = dt.datetime(2026, 11, 20, 7, 0, tzinfo=UTC)    # 23:00 Pacific


def house(home="home", motion=(), sats=()):
    return lambda: {"home": home, "motion": list(motion), "satellites": list(sats),
                    "areas": [["kitchen", "Kitchen"], ["office", "Office"], ["bedroom", "Bedroom"],
                              ["office_bathroom", "Office bathroom"], ["living", "Living"]]}


def ago(minutes, area, on=False):
    return {"area": area, "on": on, "changed": (DAY - dt.timedelta(minutes=minutes)).isoformat(), "id": f"binary_sensor.{area}"}


@pytest.fixture(autouse=True)
def pacific(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    import time
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_reply_speaks_by_day_and_not_at_night():
    said = []
    say = lambda where, text, vol: said.append((where, text, vol))  # noqa: E731
    assert voicereply.reply(["urgent"], "m", "t", {}, DAY, say) is None
    rec = voicereply.reply(["speak:kitchen"], "Done.", "Claude did: x", {}, DAY, say, house_state=house())
    assert rec == {"room": "kitchen", "area": "kitchen", "via": "tag", "speaker": "kitchen", "spoke": True}
    assert said == [("kitchen", "Claude did: x. Done.", 0.3)]
    rec = voicereply.reply(["speak:kitchen"], "Done.", "Claude did: x", {}, NIGHT, say, house_state=house())
    assert rec["spoke"] is False and "quiet" in rec["why"] and len(said) == 1
    fail = voicereply.reply(["speak:kitchen"], "m", "t", {"speak_quiet": "off"}, NIGHT, lambda *a: "no such room",
                            house_state=house())
    assert fail["spoke"] is False and fail["error"] == "no such room"


def test_room_from_presence_most_recent_motion_wins():
    said = []
    say = lambda where, text, vol: said.append(where)  # noqa: E731
    h = house(motion=[ago(30, "kitchen", on=False), ago(4, "bedroom"), ago(2, "office")])
    rec = voicereply.reply(["voice-reply"], "m", "t", {}, DAY, say, house_state=h)
    assert rec["via"] == "presence" and rec["area"] == "office" and said == ["media_player.nesthub1689"]
    # motion going on right now beats a recent stop
    h = house(motion=[ago(60, "kitchen", on=True), ago(1, "office")])
    assert voicereply.reply(["voice-reply"], "m", "t", {}, DAY, say, house_state=h)["area"] == "kitchen"
    # nobody moved lately: push only
    rec = voicereply.reply(["voice-reply"], "m", "t", {}, DAY, say, house_state=house(motion=[ago(30, "kitchen")]))
    assert rec["spoke"] is False and "no motion" in rec["why"]
    # speak_auto off: a voice task without a room stays push only
    rec = voicereply.reply(["voice-reply"], "m", "t", {"speak_auto": False}, DAY, say,
                           house_state=house(motion=[ago(1, "kitchen")]))
    assert rec["spoke"] is False and "speak_auto" in rec["why"]
    # a room with no speaker (the living room: TV only)
    rec = voicereply.reply(["voice-reply"], "m", "t", {}, DAY, say, house_state=house(motion=[ago(1, "living")]))
    assert rec["spoke"] is False and "no speaker" in rec["why"] and len(said) == 2


def test_away_never_speaks_and_ha_down_keeps_explicit_rooms():
    said = []
    say = lambda where, text, vol: said.append(where)  # noqa: E731
    rec = voicereply.reply(["speak:kitchen"], "m", "t", {}, DAY, say, house_state=house(home="not_home"))
    assert rec["spoke"] is False and rec["why"].startswith("away") and said == []

    def down():
        raise OSError("HA down")
    assert voicereply.reply(["speak:kitchen"], "m", "t", {}, DAY, say, house_state=down)["spoke"] is True
    assert voicereply.reply(["voice-reply"], "m", "t", {}, DAY, say, house_state=down)["why"] == "HA unreachable"
    assert said == ["kitchen"]


def test_a_satellite_in_the_room_announces_and_asks():
    said, announced, asked = [], [], []
    sat = [{"id": "assist_satellite.kitchen_pe", "area": "kitchen", "state": "idle"},
           {"id": "assist_satellite.dead", "area": "office", "state": "unavailable"}]
    kw = dict(house_state=house(motion=[ago(1, "kitchen")], sats=sat),
              satellite_say=lambda s, text: announced.append((s, text)),
              asker=lambda tid, s, text: asked.append((tid, s, text)))
    say = lambda where, text, vol: said.append(where)  # noqa: E731
    rec = voicereply.reply(["voice-reply"], "Done.", "Claude did: x", {}, DAY, say, **kw)
    assert rec["satellite"] == "assist_satellite.kitchen_pe" and rec["spoke"] and announced == [
        ("assist_satellite.kitchen_pe", "Claude did: x. Done.")]
    rec = voicereply.reply(["voice-reply"], "Which day?", "Claude needs you: x", {}, DAY, say, ask_task="ab12", **kw)
    assert rec["asked"] is True and asked == [("ab12", "assist_satellite.kitchen_pe", "Claude needs you: x. Which day?")]
    # an unavailable satellite is passed over for the room's speaker
    rec = voicereply.reply(["speak:office"], "m", "t", {}, DAY, say, **kw)
    assert "satellite" not in rec and said == ["media_player.nesthub1689"]


def test_speak_rooms_config_overrides_the_map():
    said = []
    rec = voicereply.reply(["voice-reply"], "m", "t", {"speak_rooms": {"living": "media_player.soundbar_2"}}, DAY,
                           lambda w, t, v: said.append(w), house_state=house(motion=[ago(1, "living")]))
    assert rec["spoke"] and said == ["media_player.soundbar_2"]


def test_ask_replies_with_the_spoken_answer(monkeypatch):
    calls = []
    monkeypatch.setattr(voicereply, "ha_request", lambda path, body=None, timeout=15: calls.append((path, body)) or
                        {"changed_states": [], "service_response": {"assist_satellite.k": {"id": None, "sentence": "Tuesday"}}})
    replies = []
    rec = voicereply.ask("ab12", "assist_satellite.k", "Which day?", todo=lambda *a: replies.append(a))
    assert rec["answer"] == "Tuesday" and replies == [("reply", "ab12", "(said aloud on assist_satellite.k) Tuesday")]
    assert calls[0][0].startswith("/api/services/assist_satellite/ask_question") and calls[0][1]["question"] == "Which day?"
    monkeypatch.setattr(voicereply, "ha_request", lambda *a, **k: {"service_response": {"assist_satellite.k": {"sentence": ""}}})
    assert voicereply.ask("ab12", "assist_satellite.k", "Q", todo=lambda *a: replies.append(a))["answer"] is None
    assert len(replies) == 1
    assert voicereply.answer_of({"id": "yes", "sentence": "yes please"}) == "yes please"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_CONFIG", str(tmp_path / "cfg"))
    return Store(tmp_path / "data")


def test_settle_and_push_speak_a_voice_task(store, monkeypatch):
    pushes, spoken = [], []
    monkeypatch.setattr(dispatch, "notify", lambda m, t, **x: pushes.append((m, t, x)))
    monkeypatch.setattr(dispatch, "speak_reply", lambda tags, m, t, cfg, ask=None: spoken.append((tags, m, t)) or {"spoke": True})
    t, _ = actions.add(store, "ha", {"title": "ZZ test look up the vet hours", "assignee": "claude",
                                      "tags": ["voice-reply", "speak:kitchen"]})
    note = dispatch.settle(store, t["id"], {"completed_at_dispatch": None}, "done", "Open till 6.\nSTATUS: done")
    assert set(note[2]["speak_tags"]) == {"voice-reply", "speak:kitchen"}
    dispatch.TASKS.notify(note[0], note[1], **note[2])
    assert pushes and "speak_tags" not in pushes[0][2] and pushes[0][1] == "Claude did: ZZ test look up the vet hours"
    assert [(set(a), b, c) for a, b, c in spoken] == [({"voice-reply", "speak:kitchen"}, "Open till 6.", "Claude did: ZZ test look up the vet hours")]


def test_settle_marks_voice_tasks_and_hand_backs(store, monkeypatch):
    t, _ = actions.add(store, "cli", {"title": "ZZ test plain", "assignee": "claude"})
    note = dispatch.settle(store, t["id"], {"completed_at_dispatch": None}, "done", "Did it.\nSTATUS: done")
    assert "speak_tags" not in note[2]
    t, _ = actions.add(store, "cli", {"title": "ZZ test voice", "assignee": "claude", "tags": ["voice-reply"]})
    note = dispatch.settle(store, t["id"], {"completed_at_dispatch": None}, "done", "Did it.\nSTATUS: done")
    assert note[2]["speak_tags"] == ["voice-reply"] and "speak_ask" not in note[2]
    t, _ = actions.add(store, "cli", {"title": "ZZ test voice q", "assignee": "claude", "tags": ["voice-reply"]})
    note = dispatch.settle(store, t["id"], {"completed_at_dispatch": None}, "needs-alex", "Which day?\nSTATUS: needs-alex")
    assert note[2]["speak_ask"] == t["id"]
    spoken = []
    monkeypatch.setattr(dispatch, "notify", lambda m, t, **x: None)
    monkeypatch.setattr(dispatch, "speak_reply", lambda tags, m, t, cfg, ask=None: spoken.append(ask))
    dispatch.push(note[0], note[1], **note[2])
    assert spoken == [t["id"]]


def test_a_broken_speaker_never_breaks_the_push(store, monkeypatch):
    monkeypatch.setattr(dispatch, "notify", lambda m, t, **x: None)

    def boom(*a):
        raise RuntimeError("speaker gone")
    monkeypatch.setattr(dispatch, "speak_reply", boom)
    assert dispatch.push("m", "t", speak_tags=["speak:kitchen"]) is None


def test_the_room_it_was_heard_in_reaches_claude(monkeypatch, tmp_path):
    from magictodo import voice
    real_run = voice.run_claude
    monkeypatch.setattr(voice, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(voice, "ha_converse", lambda text: {"handled": False, "type": "x", "speech": ""})
    monkeypatch.setattr(voice, "log", lambda rec: None)
    monkeypatch.setattr(voicereply, "area_of", lambda ref: {"assist_satellite.k": "Kitchen"}.get(ref))
    rooms = []
    monkeypatch.setattr(voice, "run_claude", lambda text, room=None: rooms.append(room) or
                        {"ok": True, "text": "Handed to Claude.", "error": None})
    assert voice.assist("research the best mop", device="assist_satellite.k")["room"] == "Kitchen"
    assert "room" not in voice.assist("research the best mop", device="phone-device-id")
    assert rooms == ["Kitchen", None]
    prompts = []
    monkeypatch.setattr(voice, "claude_command", lambda prompt, model: prompts.append(prompt) or ["true"])
    real_run("research the best mop", room="Office bathroom")
    real_run("research the best mop")
    assert "--tag speak:office-bathroom" in prompts[0] and "Said in" not in prompts[1]
