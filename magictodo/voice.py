"""todo-voice: voice commands through Google's own "add X to my Claude list".

Google Assistant routines can't pass free text, but "Hey Google, add turn off the office lights to
my Claude list" adds an unchecked line to the Keep checklist titled 'Claude' (verified 2026-11-15).
This long-running service (systemd todo-voice.service) polls that note every POLL seconds through
its own gkeepapi session (own cache, so it never fights todo-keep's minute timer) and, for each new
unchecked line:

1. claims it (voice-state.json, before doing anything: a line is never processed twice, even if
   we crash half way; the cost of that is a lost command, not a repeated one),
2. asks HA's own matcher (POST /api/conversation/process, agent conversation.home_assistant).
   action_done / query_answer: done, path "ha", the reply is HA's speech. Questions ("is the office
   light on", see is_question) skip the matcher: it once read that as "turn on the lights" and did it
   (MTD-3pacnn), so a question can only ever reach claude, which reads state before acting,
3. otherwise runs `claude -p` (plan quota, never the API; ANTHROPIC_API_KEY is removed) with the
   `ha` and `todo` commands. It does quick things now, or files a Claude-assigned task for long ones,
   and answers in one or two sentences, path "claude",
4. ticks the line, pushes "command -> result" to Alex's phone, and logs one JSON line to
   ~/.local/share/magic-todo/voice.jsonl (plus a claude_calls row, kind 'voice').

Lines starting "ZZ" are tests and are left alone. SPEAK HOOK (for ticket MTD-kq5b0t): after the
phone push, `speak(text)` runs the speak skill (~/.claude/skills/speak/speak) when
MAGICTODO_VOICE_SPEAK=1 (+ _ROOM, _VOLUME). Off by default; the log's "spoke" field says whether it ran.

    todo-voice [--once] [--dry-run]       the loop (--once: one poll)
    ha get ENTITY | ha states [TEXT] | ha call DOMAIN SERVICE [JSON]   (helper for Claude)
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

from . import keepsync, metrics, nl, voicereply
from .voicereply import room_tag
from .model import now_stamp

TITLE = "Claude"
POLL = float(os.environ.get("MAGICTODO_VOICE_POLL", "5"))
MODEL = os.environ.get("MAGICTODO_VOICE_MODEL", "sonnet")
TIMEOUT = 120
SPEAK = os.environ.get("MAGICTODO_VOICE_SPEAK_BIN", str(Path.home() / ".claude/skills/speak/speak"))
HA_OK = ("action_done", "query_answer")
# First words that make a spoken line a question (MTD-3pacnn): these never go to HA's matcher.
QUESTION_WORDS = frozenset("""
    is are was were am isn't aren't wasn't weren't
    do does did don't doesn't didn't
    can could should would will won't shall may might must has have had hasn't haven't
    what what's whats which who who's whos whose whom when when's where where's wheres
    why why's how how's hows how'd
""".split())

SYSTEM = """\
You handle one spoken command Alex gave his Google Nest speaker ("add <command> to my Claude
list") or Home Assistant's Assist. It came through speech-to-text, so words may be misheard. Home Assistant's own matcher
either failed on it or was skipped because it is a question. A question only asks: look it up and
answer; never change a device to answer it. You have two commands in Bash (one plain call at a time, no pipes or ;):
  ha states [TEXT]            list entity ids and states, filtered by TEXT (e.g. "office")
  ha get ENTITY_ID            one entity's state and attributes
  ha call DOMAIN SERVICE 'JSON'   call an HA service, e.g. ha call light turn_off '{"entity_id":"light.office"}'
  todo add "Title" --assign claude --tag voice-reply --notes "details"   (see `todo add --help`)
Rules:
- If the command is quick (a device, a lookup, a small fact from HA or the todo list), do it now.
- If it is long or open-ended (research, writing, code, anything over a minute), do NOT do it: create a
  task with `todo add ... --assign claude --tag voice-reply` and say you handed it to Claude and the
  answer will come to his phone.
- If it is just something to remember, add it as a plain task (`todo add "Title"`).
- Never ask a question back; pick the most likely meaning, or say you couldn't tell.
- Your last message is shown on a phone and may be spoken: one or two short plain sentences, saying
  what you did or the answer. No markdown.
"""


def state_dir() -> Path:
    d = keepsync.state_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_path() -> Path:
    return state_dir() / "voice.jsonl"


# --- HA ---------------------------------------------------------------------------

def ha_request(path: str, body: dict | None = None, timeout: float = 15):
    token = nl.HA_TOKEN.read_text().strip()
    req = urllib.request.Request(
        f"{nl.HA_URL}{path}", method="POST" if body is not None else "GET",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read() or "null")


def ha_converse(text: str) -> dict:
    """HA's own matcher. {handled, type, speech}; handled only for action_done / query_answer."""
    try:
        r = ha_request("/api/conversation/process",
                       {"text": text, "agent_id": "conversation.home_assistant", "language": "en"})
        resp = r.get("response", {})
        speech = (((resp.get("speech") or {}).get("plain") or {}).get("speech") or "").strip()
        return {"handled": resp.get("response_type") in HA_OK, "type": resp.get("response_type"),
                "speech": speech}
    except Exception as e:  # noqa: BLE001 - HA down: fall through to claude
        return {"handled": False, "type": "unreachable", "speech": "", "error": f"{type(e).__name__}: {e}"}


def ha_cli(argv: list[str]) -> int:
    if argv[:1] == ["get"] and len(argv) == 2:
        out = ha_request(f"/api/states/{argv[1]}")
    elif argv[:1] == ["states"]:
        needle = " ".join(argv[1:]).lower()
        out = [f"{s['entity_id']}: {s['state']}" for s in ha_request("/api/states")
               if needle in s["entity_id"].lower() or needle in str(s["attributes"].get("friendly_name", "")).lower()][:80]
    elif argv[:1] == ["call"] and len(argv) in (3, 4):
        if os.environ.get("MAGICTODO_IN_VOICE") and "ask_claude" in " ".join(argv[1:]):
            # script.ask_claude POSTs /api/voice, which would start claude -p again (docs/voice.md "HA agent tools")
            print("ha: script.ask_claude can't be called from inside a voice command", file=sys.stderr)
            return 2
        out = ha_request(f"/api/services/{argv[1]}/{argv[2]}", json.loads(argv[3]) if len(argv) == 4 else {})
        out = [f"{s['entity_id']}: {s['state']}" for s in out] if isinstance(out, list) else out
    else:
        print(__doc__.split("\n\n")[-1], file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1) if not isinstance(out, list) or out and not isinstance(out[0], str)
          else "\n".join(out))
    return 0


# --- claude -----------------------------------------------------------------------

def claude_command(prompt: str, model: str) -> list[str]:
    return ["claude", "-p", prompt, "--model", model, "--output-format", "json",
            "--system-prompt", SYSTEM, "--tools", "Bash",
            "--allowedTools", "Bash(ha *)", "Bash(todo *)",
            "--permission-mode", "dontAsk", "--setting-sources", "",
            "--strict-mcp-config", "--disable-slash-commands", "--max-turns", "10"]


def claude_env() -> dict:
    env = nl.claude_env(Path(os.environ.get("MAGICTODO_DATA") or nl.default_data_dir()), state_dir() / "voice-trace.jsonl")
    env["PATH"] = f"{nl.PROJECT_ROOT / 'bin'}:{env['PATH']}"
    env["MAGICTODO_SOURCE"] = "ha"   # model.SOURCES has no "voice"; ha = spoken
    env["MAGICTODO_IN_VOICE"] = "1"  # its own `todo voice` would start claude again: assist() refuses
    return env


def run_claude(text: str, model: str = MODEL, room: str | None = None) -> dict:
    cwd = state_dir() / "voice-cwd"   # empty: no CLAUDE.md to read
    cwd.mkdir(parents=True, exist_ok=True)
    prompt = f"Command: {text}"
    if room_tag(room):   # the satellite that heard him is in a known room (MTD-ulvi2n)
        prompt += (f"\nSaid in the {room}. A task you hand to Claude also gets --tag {room_tag(room)} "
                   f"(its answer is then spoken there too).")
    started, used = metrics.now(), metrics.used7d()
    try:
        p = subprocess.run(claude_command(prompt, model), cwd=cwd, env=claude_env(),
                           capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        metrics.record_call("voice", metrics.Usage(), started=started, ok=False, model=model,
                            error=f"timed out after {TIMEOUT}s", prompt=prompt, used_start=used)
        return {"ok": False, "text": "", "error": f"timed out after {TIMEOUT}s"}
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {}
    reply = str(out.get("result") or "").strip()
    ok = p.returncode == 0 and not out.get("is_error") and bool(reply)
    err = None if ok else (out.get("subtype") or p.stderr.strip()[-300:] or f"exit {p.returncode}")
    metrics.record_call("voice", metrics.from_result(out), started=started, rc=p.returncode, ok=ok,
                        model=model, error=err, prompt=prompt, used_start=used)
    return {"ok": ok, "text": reply, "error": err, "cost": out.get("total_cost_usd"), "turns": out.get("num_turns")}


# --- one command --------------------------------------------------------------------

def speak(text: str) -> bool:
    """Speaker reply through the speak skill. Off unless MAGICTODO_VOICE_SPEAK=1 (set it in the unit
    with MAGICTODO_VOICE_SPEAK_ROOM=<room>, optional MAGICTODO_VOICE_SPEAK_VOLUME)."""
    if os.environ.get("MAGICTODO_VOICE_SPEAK") != "1":
        return False
    cmd = [SPEAK, "--volume", os.environ.get("MAGICTODO_VOICE_SPEAK_VOLUME", "0.3")]
    if os.environ.get("MAGICTODO_VOICE_SPEAK_ROOM"):
        cmd += ["--room", os.environ["MAGICTODO_VOICE_SPEAK_ROOM"]]
    try:
        subprocess.run(cmd + [text], timeout=60, check=True, capture_output=True)
        return True
    except Exception:  # noqa: BLE001
        return False


def is_question(text: str) -> bool:
    """A spoken question, not a command: ends in '?' or starts with a question word ("is the office
    light on", "what's the temperature"). Speech-to-text rarely adds the '?', so the first word decides."""
    t = text.strip().lower()
    words = re.findall(r"[a-z']+", t.replace("\u2019", "'"))
    return t.endswith("?") or bool(words) and words[0] in QUESTION_WORDS


def handle(text: str, *, send: bool = True, room: str | None = None) -> dict:
    """Run one command end to end. Returns the record that is logged. `room`: where it was said, when known."""
    t0 = time.monotonic()
    rec: dict = {"time": now_stamp(), "command": text, **({"room": room} if room else {})}
    if is_question(text):   # HA's matcher turned "is the office light on" into "turn on the lights"
        ha = {"handled": False, "type": "skipped_question", "speech": ""}
    else:
        ha = ha_converse(text)
    rec["ha"] = {k: v for k, v in ha.items() if k != "handled"}
    rec["ha_ms"] = round((time.monotonic() - t0) * 1000)
    if ha["handled"]:
        rec.update(path="ha", ok=True, result=ha["speech"] or "Done.")
    else:
        c = run_claude(text, room=room) if room else run_claude(text)
        rec.update(path="claude", ok=c["ok"], result=c["text"] or f"Failed: {c['error']}",
                   cost=c.get("cost"), turns=c.get("turns"), error=c["error"])
    rec["ms"] = round((time.monotonic() - t0) * 1000)
    rec["notify_error"] = nl.notify(f"{text}\n-> {rec['result']}", "Claude list", tag="voice") if send else "skipped"
    rec["spoke"] = speak(rec["result"]) if send else False
    return rec


def heard_in(device: str | None) -> str | None:
    """The room (HA area name) of the satellite or device that heard him; None if it has no area
    (the phone, the watch) or HA can't say."""
    try:
        return voicereply.area_of(device)
    except Exception:  # noqa: BLE001 - no room is the old behaviour, never a failed command
        return None


def assist(text: str, room: str | None = None, device: str | None = None) -> dict:
    """One sentence from HA Assist (POST /api/voice, `todo voice`; HA's custom conversation agent
    magictodo_conversation, MTD-vgtr9i): the same handling as a Keep line, but Assist shows and speaks
    the answer itself, so nothing is pushed to the phone. Logged with via "assist". `device`: the
    satellite (entity or device id) that heard it; its area is the room a handed-off task is spoken in
    (MTD-ulvi2n). `room` names it directly."""
    if os.environ.get("MAGICTODO_IN_VOICE"):
        raise RuntimeError("todo voice can't be run from inside a voice command")
    room = room or heard_in(device)
    rec = {**handle(text, send=False, room=room), "via": "assist", **({"device": device} if device else {})}
    log(rec)
    return rec


def log(rec: dict) -> None:
    with open(log_path(), "a") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


# --- the note -----------------------------------------------------------------------

def load_state() -> dict:
    p = state_dir() / "voice-state.json"
    return json.loads(p.read_text()) if p.exists() else {"note_id": None, "items": {}}


def poll(note, state: dict, *, send: bool = True) -> int:
    """Handle each new unchecked line of `note` (anything with .items having id/text/checked).
    Returns how many were handled. `note.tick(item)` ticks it."""
    n = 0
    for it in list(note.items()):
        if it.checked or it.id in state["items"]:
            continue
        text = (it.text or "").strip()
        if not text or text.upper().startswith("ZZ"):
            continue
        state["items"][it.id] = {"text": text, "claimed": time.strftime("%Y-%m-%dT%H:%M:%S")}
        keepsync.save_json(state_dir() / "voice-state.json", state)   # claim before acting
        try:
            rec = handle(text, send=send)
        except Exception as e:  # noqa: BLE001
            rec = {"command": text, "path": "error", "ok": False, "result": f"{type(e).__name__}: {e}"}
            traceback.print_exc()
        note.tick(it)
        state["items"][it.id]["done"] = rec.get("ok", False)
        keepsync.save_json(state_dir() / "voice-state.json", state)
        log(rec)
        print(json.dumps(rec, ensure_ascii=False), flush=True)
        n += 1
    return n


class VoiceNote:
    def __init__(self, glist):
        self.n = glist

    def items(self):
        return [keepsync.Item(i.id, i.text, i.checked, None) for i in self.n.items]

    def tick(self, item):
        for i in self.n.items:
            if i.id == item.id:
                i.checked = True


def find_note(k, state: dict):
    import gkeepapi
    n = k.get(state["note_id"]) if state.get("note_id") else None
    if n is None or n.trashed or not isinstance(n, gkeepapi.node.List):
        cands = [x for x in k.all() if x.title == TITLE and not x.trashed and isinstance(x, gkeepapi.node.List)]
        n = cands[0] if cands else None
    if n is not None:
        state["note_id"] = n.id
    return n


def loop(once: bool = False, send: bool = True) -> int:
    sd = state_dir()
    sd.mkdir(parents=True, exist_ok=True)
    with open(sd / "voice.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another todo-voice is running", file=sys.stderr)
            return 0
        cache = sd / "keep-voice-cache.json"
        state, k, delay, last_save = load_state(), None, POLL, 0.0
        while True:
            try:
                if k is None:
                    k = keepsync.connect(cache)
                    print("connected to Keep", flush=True)
                else:
                    k.sync()
                note = find_note(k, state)
                if note is None:
                    print("no 'Claude' checklist found", file=sys.stderr)
                elif poll(VoiceNote(note), state, send=send):
                    k.sync()
                delay = POLL
                if time.time() - last_save > 600:
                    keepsync.save_json(cache, k.dump(), indent=None)
                    last_save = time.time()
            except Exception as e:  # noqa: BLE001 - network, auth, rate limit: back off, reconnect
                print(f"poll failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                k = None
                delay = min(max(delay * 2, 10), 120)
            if once:
                return 0
            time.sleep(delay)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["ha"]:
        return ha_cli(argv[1:])
    p = argparse.ArgumentParser(prog="todo-voice", description=__doc__.split("\n\n")[0])
    p.add_argument("--once", action="store_true")
    p.add_argument("--no-notify", action="store_true", help="do not push to the phone")
    a = p.parse_args(argv)
    return loop(once=a.once, send=not a.no_notify)


if __name__ == "__main__":
    sys.exit(main())
