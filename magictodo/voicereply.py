"""Reply to voice: a Claude task asked for by voice tells Alex when it is done (MTD-wckvgg), out loud in
the room he is in (MTD-ulvi2n). docs/voice.md "give_to_claude" and "Which room".

A task filed by voice (HA script `give_to_claude`, HA Assist's Claude agent, the Keep Claude list) carries
the tag `voice-reply`; one whose room is known carries `speak:<room>` too (room words joined by '-',
e.g. `speak:kitchen`, `speak:office-bathroom`). When its Claude run ends (done, or handed back to Alex),
the dispatcher's usual phone push goes out as always, then `reply()` decides whether to say it out loud:

- never in quiet hours (dispatch.json `speak_quiet`, default 21:00-09:00: coffee maker alarm and sleep);
- never when Alex is away (`person.alex` not `home`): nobody to hear it, the push is enough;
- the room: its `speak:<room>` tag (set from the satellite that heard him, or by hand), else for a
  `voice-reply` task the area with the most recent motion in the last `speak_presence_min` minutes
  (`speak_auto`, default on); no room: push only;
- the device: an Assist satellite in that area (`assist_satellite.announce`), else the room's Google
  speaker through the speak skill (`speak_rooms` maps an HA area to a speak-skill room or a media_player).
- A task handed back with a question, in a room with a satellite: `assist_satellite.ask_question` asks it
  and the spoken answer goes back to the task as `todo reply` (a detached unit, so the settle never waits).

A spoken reply that is skipped or fails is just the push. Everything it decided is returned and logged
(`voice reply: {...}` in the run unit's journal).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

TAG = "voice-reply"
SPEAK_PREFIX = "speak:"
SPEAK_BIN = os.environ.get("MAGICTODO_VOICE_SPEAK_BIN", str(Path.home() / ".claude/skills/speak/speak"))
HA_URL = os.environ.get("MAGICTODO_HA_URL", "http://192.168.1.40:8123")
HA_TOKEN = Path(os.environ.get("MAGICTODO_HA_TOKEN", "/home/you/homeassistant/ha_token.txt"))
ROOT = Path(__file__).resolve().parent.parent
QUIET = "21:00-09:00"
VOLUME = 0.3
MAX_CHARS = 300        # what is spoken: the push's title and first line, cut here
PERSON = "person.alex"
PRESENCE_MIN = 10      # motion this recent picks the room
# HA area id -> what the speak skill gets (a room name it resolves, or a media_player). An area missing
# here is tried as a speak-skill room by its name; one mapped to "" has no speaker (push only).
ROOMS = {
    "bedroom": "bedroom",                      # nestmini7175 (also the coffee maker alarm's; never at night)
    "kitchen": "kitchen",                      # nesthub113e
    "office": "media_player.nesthub1689",      # "office" alone matches several cast devices
    "gym": "gym",
    "hallway_bathroom": "hallway bathroom",
    "office_bathroom": "office bathroom",      # the stereo pair
    "bedroom_bathroom": "master bath",
    "living": "",                              # only the TV and soundbar: don't talk over a film
    "living_room": "",
}


def wants(tags) -> bool:
    """Does this task's result ever get spoken (asked for by voice, or a room given)?"""
    return bool(tags) and (TAG in tags or room(tags) is not None)


def room(tags) -> str | None:
    """The room a task's result should be spoken in: its first `speak:<room>` tag, '-' read as a space."""
    for g in tags or []:
        if g.startswith(SPEAK_PREFIX) and g[len(SPEAK_PREFIX):].strip("-"):
            return g[len(SPEAK_PREFIX):].strip("-").replace("-", " ")
    return None


def room_tag(name: str | None) -> str | None:
    """`speak:<room>` for a room name as said or typed ("Office bathroom" -> speak:office-bathroom)."""
    words = _words(name)
    return SPEAK_PREFIX + "-".join(words) if words else None


def _words(name: str | None) -> list[str]:
    return "".join(c if c.isalnum() else " " for c in (name or "").lower()).split()


def _minutes(hhmm: str) -> int:
    h, _, m = hhmm.strip().partition(":")
    return int(h) * 60 + int(m or 0)


def quiet(now: dt.datetime, spec: str | None = QUIET) -> bool:
    """Is `now` (local time) inside the quiet window "HH:MM-HH:MM" (may wrap midnight)? Empty/off: never."""
    if not spec or spec in ("off", "none"):
        return False
    start, _, end = spec.partition("-")
    a, b, t = _minutes(start), _minutes(end), now.hour * 60 + now.minute
    return a <= t < b if a <= b else (t >= a or t < b)


def spoken_text(message: str, title: str) -> str:
    """What the speaker says: the push's title then its first line ("Claude did: X. Booked for 3pm.")."""
    text = f"{title.strip().rstrip('.')}. {message.strip()}".strip()
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rsplit(" ", 1)[0] + "."


# --- Home Assistant -------------------------------------------------------------------------------

def ha_request(path: str, body: dict | None = None, timeout: float = 15):
    req = urllib.request.Request(
        f"{HA_URL}{path}", method="POST" if body is not None else "GET",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {HA_TOKEN.read_text().strip()}", "Content-Type": "application/json"})
    raw = urllib.request.urlopen(req, timeout=timeout).read()
    return json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode()


# One template call: who is home, every motion/occupancy sensor with an area, every Assist satellite, areas.
HOUSE_TEMPLATE = """{% set ns = namespace(m=[], s=[], a=[]) -%}
{%- for e in states.binary_sensor if e.attributes.device_class in ['motion', 'occupancy', 'presence']
      and e.state in ['on', 'off'] and area_id(e.entity_id) -%}
  {%- set ns.m = ns.m + [{'area': area_id(e.entity_id), 'on': e.state == 'on',
                          'changed': e.last_changed.isoformat(), 'id': e.entity_id}] -%}
{%- endfor -%}
{%- for e in states.assist_satellite -%}
  {%- set ns.s = ns.s + [{'id': e.entity_id, 'area': area_id(e.entity_id), 'state': e.state}] -%}
{%- endfor -%}
{%- for a in areas() %}{% set ns.a = ns.a + [[a, area_name(a)]] %}{% endfor -%}
{{ {'home': states('PERSON'), 'motion': ns.m, 'satellites': ns.s, 'areas': ns.a} | tojson }}"""


def house() -> dict:
    """{home, motion: [{area, on, changed, id}], satellites: [{id, area, state}], areas: [[id, name]]}."""
    out = ha_request("/api/template", {"template": HOUSE_TEMPLATE.replace("PERSON", PERSON)})
    return json.loads(out) if isinstance(out, str) else out


def area_of(ref: str | None) -> str | None:
    """The HA area name of a device id or entity id (the satellite that heard him), or None."""
    if not ref:
        return None
    out = ha_request("/api/template", {"template": "{{ area_name(area_id(%s)) or '' }}" % json.dumps(ref)})
    return str(out).strip() or None


# --- deciding where -------------------------------------------------------------------------------

def area_for(name: str, h: dict) -> str | None:
    """The HA area id a spoken/tagged room names ("office bathroom" -> office_bathroom), or None."""
    want = _words(name)
    for aid, aname in h.get("areas") or []:
        if _words(aname) == want or _words(aid.replace("_", " ")) == want:
            return aid
    return None


def present_area(h: dict, now: dt.datetime, minutes: float) -> str | None:
    """The area with motion now, or the most recent motion within `minutes`; None if no one is moving."""
    best = None
    for m in h.get("motion") or []:
        try:
            when = now if m["on"] else dt.datetime.fromisoformat(m["changed"])
        except (KeyError, ValueError):
            continue
        when = when if when.tzinfo else when.astimezone()
        if (now.astimezone() - when).total_seconds() <= minutes * 60 and (best is None or when > best[0]):
            best = (when, m["area"])
    return best[1] if best else None


def route(tags, cfg: dict, now: dt.datetime, h: dict | None) -> dict:
    """Where (and whether) to speak a task's result. {room, area, via, satellite | speaker} or {why}."""
    tagged = room(tags)
    if h is None:   # HA unreachable: an explicit room still gets the speak skill, as before
        return {"room": tagged, "via": "tag", "speaker": tagged} if tagged else {"why": "HA unreachable"}
    if h.get("home") not in (None, "home"):
        return {"room": tagged, "why": f"away ({PERSON} {h.get('home')})"}
    if tagged:
        area, via = area_for(tagged, h), "tag"
    elif cfg.get("speak_auto", True):
        area, via = present_area(h, now, float(cfg.get("speak_presence_min", PRESENCE_MIN))), "presence"
        if not area:
            return {"why": f"no motion in the last {cfg.get('speak_presence_min', PRESENCE_MIN)} min"}
    else:
        return {"why": "no room (speak_auto off)"}
    name = tagged or dict(h.get("areas") or []).get(area, area)
    out = {"room": name, "area": area, "via": via}
    sats = [s["id"] for s in h.get("satellites") or [] if area and s.get("area") == area
            and s.get("state") not in ("unavailable", "unknown")]
    if sats:
        return {**out, "satellite": sats[0]}
    rooms = {**ROOMS, **(cfg.get("speak_rooms") or {})}
    speaker = rooms.get(area, name) if area else name
    return {**out, "speaker": speaker} if speaker else {**out, "why": f"no speaker in {name}"}


# --- saying it ------------------------------------------------------------------------------------

def speak(where: str, text: str, volume: float = VOLUME) -> str | None:
    """Say `text` on a Google speaker through the speak skill (`where`: a room, or a media_player id).
    None if it spoke, else the error."""
    target = ["--entity", where] if where.startswith("media_player.") else ["--room", where]
    try:
        p = subprocess.run([SPEAK_BIN, *target, "--volume", str(volume), text],
                           timeout=90, capture_output=True, text=True)
    except Exception as e:  # noqa: BLE001 - a speaker problem must never break a run's settle
        return f"{type(e).__name__}: {e}"
    return None if p.returncode == 0 else (p.stderr.strip() or p.stdout.strip() or f"exit {p.returncode}")[-300:]


def announce(satellite: str, text: str) -> str | None:
    """Say `text` on an Assist satellite (assist_satellite.announce). None if it spoke, else the error."""
    try:
        ha_request("/api/services/assist_satellite/announce", {"entity_id": satellite, "message": text}, timeout=60)
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"[-300:]
    return None


def start_ask(task: str, satellite: str, text: str) -> str | None:
    """Ask on the satellite and reply to the task with the answer, in a transient user unit of its own
    (the run's unit may end first). None if started, else the error."""
    env = [f"--setenv={k}={v}" for k, v in os.environ.items() if k.startswith("MAGICTODO_")]
    cmd = ["systemd-run", "--user", "--collect", "--quiet", f"--unit=magictodo-voice-ask-{task}-{os.getpid()}",
           f"--working-directory={ROOT}", *env, sys.executable, "-m", "magictodo.voicereply", "ask", task, satellite, text]
    try:
        p = subprocess.run(cmd, timeout=30, capture_output=True, text=True)
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"
    return None if p.returncode == 0 else (p.stderr.strip() or f"exit {p.returncode}")[-300:]


def answer_of(resp) -> str:
    """The words Alex said back, from an ask_question response (keyed by entity or flat)."""
    if isinstance(resp, dict) and "service_response" in resp:
        resp = resp["service_response"]
    if isinstance(resp, dict) and not ("sentence" in resp or "id" in resp):
        resp = next(iter(resp.values()), {}) if resp else {}
    return str((resp or {}).get("sentence") or "").strip() if isinstance(resp, dict) else ""


def ask(task: str, satellite: str, text: str, todo=None) -> dict:
    """Run in the detached unit: ask, then `todo reply <task> <answer>`. Returns what happened."""
    try:
        resp = ha_request("/api/services/assist_satellite/ask_question?return_response",
                          {"entity_id": satellite, "question": text, "preannounce": True}, timeout=120)
    except Exception as e:  # noqa: BLE001
        return {"task": task, "asked": False, "error": f"{type(e).__name__}: {e}"[-300:]}
    said = answer_of(resp)
    if not said:
        return {"task": task, "asked": True, "answer": None}
    run = todo or (lambda *a: subprocess.run([str(ROOT / "bin/todo"), *a], capture_output=True, text=True, timeout=60))
    p = run("reply", task, f"(said aloud on {satellite}) {said}")
    return {"task": task, "asked": True, "answer": said, "replied": getattr(p, "returncode", 0) == 0}


def reply(tags, message: str, title: str, cfg: dict, now: dt.datetime | None = None, say=None, *,
          house_state=None, ask_task: str | None = None, satellite_say=None, asker=None) -> dict | None:
    """After a finished run's push: speak it in the right room, or say why not. Returns what happened
    (logged), or None for a task that never speaks. `ask_task`: the run was handed back with a question;
    on a satellite it is asked and the answer replied to that task. The keyword seams are for tests."""
    if not wants(tags):
        return None
    now = now or dt.datetime.now().astimezone()
    if quiet(now.astimezone() if now.tzinfo else now, cfg.get("speak_quiet", QUIET)):   # local wall clock
        return {"room": room(tags), "spoke": False, "why": f"quiet hours {cfg.get('speak_quiet', QUIET)}"}
    try:
        h = (house_state or house)()
    except Exception:  # noqa: BLE001 - HA down: explicit rooms still try the speak skill
        h = None
    r = route(tags, cfg, now, h)
    if "why" in r:
        return {**{k: v for k, v in r.items() if k != "why"}, "spoke": False, "why": r["why"]}
    text = spoken_text(message, title)
    if r.get("satellite") and ask_task:
        err = (asker or start_ask)(ask_task, r["satellite"], text)
        return {**r, "spoke": err is None, "asked": err is None, **({"error": err} if err else {})}
    if r.get("satellite"):
        err = (satellite_say or announce)(r["satellite"], text)
    else:
        err = (say or speak)(r["speaker"], text, float(cfg.get("speak_volume", VOLUME)))
    return {**r, "spoke": err is None, **({"error": err} if err else {})}


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[0] == "ask":
        print(json.dumps(ask(*argv[1:])))
        return 0
    if argv[:1] == ["where"]:   # what reply() would do now for a voice-reply task (no speech)
        tags = [TAG, *argv[1:]]
        try:
            h = house()
        except Exception as e:  # noqa: BLE001
            print(f"HA: {e}", file=sys.stderr)
            h = None
        print(json.dumps(route(tags, {}, dt.datetime.now().astimezone(), h)))
        return 0
    print("usage: python -m magictodo.voicereply where [speak:<room>] | ask TASK SATELLITE TEXT", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
