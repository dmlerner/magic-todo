"""Attachments: photos, voice recordings and any other files Alex adds to a task (todo task fmpa).

The app sends a file (POST /api/tasks/NAME/attachments, the raw bytes as the body, ?name=), or a
script runs `todo attach TASK FILE...`. The file is copied to

    data/attachments/<task id>/<name>          (" (2)", " (3)" ... when the name is taken)

which is in Google Drive, so Insync backs it up and the Drive app can open it, and it gets a row in
the artifacts table with attached = 1. From there it is served, linked to Drive and counted exactly
like a deliverable (artifacts.py); the app lists it under "Attachments" on the task page instead.

A Claude session working on the task is told the paths (dispatch.py, `attachment_lines`).

Removing one (DELETE /api/attachments/ID, `todo artifact rm ID`) drops the row and moves the file
to data/attachments/_removed/<task id>/: it is Alex's, so it is never deleted outright.
"""

from __future__ import annotations

import mimetypes
import os
import re
import shutil
from pathlib import Path
from typing import AsyncIterator

from . import artifacts
from .model import TodoError, descendants
from .store import Store

MAX_BYTES = 1 << 30          # 1 GiB: a long phone video still fits
NAME_MAX = 120
REMOVED = "_removed"
BAD_CHARS = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def root(store: Store) -> Path:
    """The store's attachments folder. One outside life/ (a test or temp server) is registered
    with artifacts.ALSO_SERVED so its files can be served."""
    r = (store.dir / "attachments").resolve()
    if r != artifacts.life_root() and artifacts.life_root() not in r.parents:
        artifacts.ALSO_SERVED.add(r)
    return r


def safe_name(name: str, mime: str | None = None) -> str:
    """A plain file name from whatever the client sent: no folders, no control or reserved
    characters, not hidden; an extension from the content type when it has none."""
    name = BAD_CHARS.sub("_", (name or "").replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    stem, ext = os.path.splitext(name)
    if not ext and mime:
        ext = mimetypes.guess_extension(mime.split(";")[0].strip().lower()) or ""
    return (stem or "file")[:NAME_MAX] + ext[:16]


def _free(folder: Path, name: str) -> Path:
    stem, ext = os.path.splitext(name)
    p, n = folder / name, 1
    while p.exists():
        n += 1
        p = folder / f"{stem} ({n}){ext}"
    return p


def _record(store: Store, task: str, path: Path, label: str) -> dict:
    return store.add_artifact(task, "", "file", str(path), label or path.name, attached=True)


async def receive(store: Store, task: str, name: str, mime: str | None, chunks: AsyncIterator[bytes],
                  label: str = "") -> dict:
    """Stream an upload into the task's folder (a hidden .part file until complete, so a broken
    upload never shows up) and record it. Raises TodoError when empty or too big."""
    folder = root(store) / task
    folder.mkdir(parents=True, exist_ok=True)
    final = _free(folder, safe_name(name, mime))
    part = folder / f".{final.name}.part"
    size = 0
    try:
        with open(part, "wb") as fh:
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_BYTES:
                    raise TodoError(f"too big: attachments are at most {MAX_BYTES >> 20} MB")
                fh.write(chunk)
        if not size:
            raise TodoError("the file is empty")
        final = _free(folder, final.name)   # taken meanwhile by another upload
        os.replace(part, final)
    finally:
        part.unlink(missing_ok=True)
    return _record(store, task, final, label)


def add_file(store: Store, task: str, src: str | Path, label: str = "", move: bool = False) -> dict:
    """Copy (or move) a local file into the task's folder and record it (`todo attach`)."""
    src = Path(src).expanduser()
    if not src.is_file():
        raise TodoError(f"not a file: {src}")
    if src.stat().st_size > MAX_BYTES:
        raise TodoError(f"too big: attachments are at most {MAX_BYTES >> 20} MB")
    folder = root(store) / task
    folder.mkdir(parents=True, exist_ok=True)
    dest = _free(folder, safe_name(src.name))
    (shutil.move if move else shutil.copy2)(str(src), str(dest))
    return _record(store, task, dest, label)


def remove(store: Store, a: dict) -> Path | None:
    """Drop an attachment's row and move its file to _removed/ (returns where it went)."""
    store.remove_artifact(a["id"])
    src = Path(a["target"])
    r = root(store)
    if not src.is_file() or r not in src.parents:
        return None
    dest_dir = r / REMOVED / src.parent.name
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _free(dest_dir, src.name)
    os.replace(src, dest)
    return dest


def for_task(store: Store, tasks: dict, tid: str) -> list[dict]:
    """Attachment rows of the task and its (not archived) subtasks, oldest first."""
    ids = {tid} | {c["id"] for c in descendants(tasks, tid) if not c["archived"]}
    return [a for a in store.artifacts() if a.get("attached") and a["task"] in ids]


def prompt_lines(store: Store, tasks: dict, tid: str) -> str:
    """The job prompt's paragraph listing the task's attachments, or ''."""
    rows = for_task(store, tasks, tid)
    if not rows:
        return ""
    lines = []
    for a in rows:
        where = f" (on subtask {tasks[a['task']]['title']!r})" if a["task"] != tid and a["task"] in tasks else ""
        label = f" — {a['label']}" if a["label"] and a["label"] != Path(a["target"]).name else ""
        lines.append(f"- {a['target']}{label}{where}")
    return ("## Attachments\n\nAlex attached these files to the task (photos, voice recordings, documents). "
            "Look at them: read images with the Read tool; transcribe recordings with the transcribe-audio "
            "skill.\n" + "\n".join(lines) + "\n\n")
