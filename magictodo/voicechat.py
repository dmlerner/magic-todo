"""Walkie-talkie chat (docs/watch-chat.md section 3, MTD-nrvijn): a spoken message into a chat.

The watch records while Alex holds the talk button, the phone uploads the recording to
POST /api/chats/<id>/voice (`todo chat --voice FILE [--to CHAT]`), and this module:

1. transcribes it with the warm faster-whisper worker (bin/todo-whisper on a Unix socket; when it isn't
   running, a one-shot cold run of the same script, ~30 s slower),
2. sends the text as Alex's message: a reply when <id> is a chat, else a new chat with that id (the
   watch picks it, as the app does for a chat started offline, so it can open the thread at once),
3. keeps the recording as the message's file, labelled VOICE_LABEL, so the bubble shows it and the
   prompt (chat.file_lines) says it was spoken: a Whisper transcript that may mishear a word, and an
   answer that will be heard, so a few short spoken sentences. The watch speaks the answer itself.

Nothing is sent when Whisper hears no words (400 "heard nothing"); the recording is dropped then.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import actions, attachments, chat, dispatch, runs
from .model import TodoError, valid_id

VOICE_LABEL = chat.VOICE_LABEL
MAX_BYTES = 20 << 20          # a few minutes of Opus is well under 1 MB
WORKER_TIMEOUT_S = 60
COLD_TIMEOUT_S = 300
LANGUAGE = "en"               # short clips mis-detect their language; Alex talks to it in English
PROMPT = "Claude, magic to-do, Pebble ticket, subtask, the watch, the app."   # spellings Whisper should prefer
WHISPER = Path(__file__).resolve().parent.parent / "bin" / "todo-whisper"


def log(msg: str) -> None:
    """To stderr (the server's journal; `todo chat --voice --json` keeps stdout clean)."""
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", file=sys.stderr, flush=True)


def sock_path() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo")) / "whisper.sock"


def _worker(path: Path) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(WORKER_TIMEOUT_S)
        s.connect(str(sock_path()))
        s.sendall((json.dumps({"path": str(path), "prompt": PROMPT, "language": LANGUAGE}) + "\n").encode())
        f = s.makefile("rb")
        out = json.loads(f.readline() or b"{}")
    return {**out, "via": "worker"}


def _cold(path: Path) -> dict:
    p = subprocess.run([str(WHISPER), "--once", str(path), "--prompt", PROMPT, "--language", LANGUAGE],
                       capture_output=True, text=True, timeout=COLD_TIMEOUT_S)
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
    if p.returncode or not lines:
        raise TodoError(f"transcription failed: {(p.stderr or p.stdout).strip()[-300:]}")
    return {**json.loads(lines[-1]), "via": "cold"}


def transcribe(path: str | Path) -> dict:
    """{text, seconds, via, ...} for an audio file: the warm worker, else a cold one-shot run."""
    path = Path(path)
    try:
        out = _worker(path)
    except (OSError, ValueError) as e:
        log(f"voice: whisper worker unavailable ({e}); cold run")
        out = _cold(path)
    if out.get("error"):
        raise TodoError(f"transcription failed: {out['error']}")
    return out


def post(store, source: str, tid: str, audio: str | Path, about: str | None = None, today=None) -> dict:
    """Send the recording `audio` (a file this call may move) as Alex's message in chat `tid`: a reply
    when it is a chat, else a new chat with id `tid` ("new": the server picks it). Returns {id, text,
    new, run?, seconds: {transcribe, total}, via}. TodoError when nothing was heard or `tid` is a task
    that isn't a chat; Conflict (from runs.reply) when the chat can't take a message yet."""
    t0 = time.monotonic()
    audio = Path(audio)
    t = store.read().get(tid)
    if t is not None and not chat.is_chat(t):
        raise TodoError(f"{tid} is a task, not a chat")
    if t is None and tid != "new" and not valid_id(tid):
        raise TodoError(f"{tid!r} is not a chat id")
    if t is not None and chat.is_incognito(t):
        raise TodoError("an incognito chat takes no recordings")
    heard = transcribe(audio)
    text = (heard.get("text") or "").strip()
    if not text:
        raise TodoError("heard nothing: hold the button and speak")
    out = {"text": text, "via": heard.get("via")}
    named = audio.with_name(f"voice-{time.strftime('%Y%m%d-%H%M%S')}{audio.suffix or '.ogg'}")
    audio = audio.rename(named) if named != audio else audio
    if t is not None:
        a = attachments.add_file(store, tid, audio, VOICE_LABEL, move=True)
        data, _ = runs.reply(store, source, tid, text, [a["id"]])
        out.update(id=tid, new=False, run=data["run"] and data["run"]["key"])
    else:
        fields = {"text": text, "hold": True, "voice": True, **({"id": tid} if tid != "new" else {}),
                  **({"about": about} if about else {})}
        made, _ = chat.start(store, source, fields, today)
        ids: list[int] = []
        try:
            model = str(dispatch.config().get("voice_model") or "")
            if model:   # quicker turns for a question he stands waiting on; `todo model <id> default` undoes it
                actions.set_model(store, source, made["id"], model, today=today)
            ids.append(attachments.add_file(store, made["id"], audio, VOICE_LABEL, move=True)["id"])
        finally:
            chat.release(store, made["id"], ids)
        out.update(id=made["id"], new=True)
    out["seconds"] = {"transcribe": heard.get("seconds"), "total": round(time.monotonic() - t0, 2)}
    log(f"voice: chat {out['id']} {'new' if out['new'] else 'reply'}, {heard.get('duration', '?')} s of audio "
        f"heard in {heard.get('seconds')} s ({out['via']}), {out['seconds']['total']} s in all")
    return out


async def receive(store, source: str, tid: str, name: str, chunks, about: str | None = None, today=None) -> dict:
    """POST /api/chats/<id>/voice: stream the upload to a temp file, then post() it off the event loop."""
    from starlette.concurrency import run_in_threadpool
    folder = Path(tempfile.mkdtemp(prefix="voice-"))
    try:
        f = folder / attachments.safe_name(name or "voice.ogg", "audio/ogg")
        size = 0
        with open(f, "wb") as fh:
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_BYTES:
                    raise TodoError(f"too big: a voice message is at most {MAX_BYTES >> 20} MB")
                fh.write(chunk)
        if not size:
            raise TodoError("the recording is empty")
        return await run_in_threadpool(post, store, source, tid, f, about, today)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
