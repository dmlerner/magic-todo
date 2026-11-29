"""The API for Claude runs: activity feeds, live events (SSE), replies, files produced.

Registered by server.create_app (one line). Routes (README "Claude tasks" has the shapes):

    GET  /api/runs                       recent task runs, newest first (job runs are left out; current=1 adds open tasks' latest)
    GET  /api/tasks/{name}/activity      a task's runs and every step, oldest first
    GET  /api/tasks/{name}/file?path=    a file one of its runs produced
    GET  /api/artifacts                  every deliverable, newest first (the Files view; artifacts.recent)
    GET  /api/artifacts/{id}/file        a recorded artifact (artifacts.py); /activity lists them; ?download=1 to save it
    GET  /api/artifacts/{id}/drive       redirect to that file's Google Drive page (drive.py)
    POST /api/tasks/{name}/reply         continue the task's Claude session with a message
    POST /api/tasks/{name}/seen          mark the task's newest finished run seen (/unseen clears it)
    POST /api/tasks/{name}/stop          stop the task's running job (or reply)
    GET  /api/events                     server-sent events: step, run, tasks, settings, views
    GET  /api/jobs/{name}/activity       a Claude job's runs and every step (jobrun.py), oldest first

The routes are thin: the work is in runs.py (shared with the CLI, docs/cli-parity.md). The runner
(dispatch.py, its own process) writes steps and run records to the database; /api/events wraps
runs.follow, which polls the database's change counters twice a second.
"""

from __future__ import annotations

import asyncio
import html
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from . import artifacts, runs
from .model import SOURCES
from .runs import parse_cursor
from .store import Store


def _stamp(path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


async def sse_stream(store: Store, start, task: str | None, disconnected, max_seconds: float | None = None):
    """The /api/events body: runs.follow as server-sent text, stopping when the client goes."""
    from . import dispatch
    it = runs.follow(store, start, task, max_seconds, sleep=lambda s: None)
    stamp = _stamp(dispatch.config_path())
    views_rev = store.views_rev()
    refs_rev = store.refs_rev()
    while True:
        item = await asyncio.to_thread(next, it, StopIteration)
        if item is StopIteration:
            return
        if item is not None:
            yield runs.sse(*item)
            continue
        if await disconnected():
            return
        rev = store.views_rev()
        if rev != views_rev:   # a saved view was made, changed or removed: open apps refetch /api/views
            views_rev = rev
            yield runs.sse("views", {"rev": rev})
        rev = store.refs_rev()
        if rev != refs_rev:   # something was hidden or shown (refs.py): open apps refetch /api/refs
            refs_rev = rev
            yield runs.sse("refs", {"rev": rev})
        now = _stamp(dispatch.config_path())
        if now != stamp:   # dispatch.json changed (app, CLI, by hand): open apps refetch /api/settings
            stamp = now
            yield runs.sse("settings", {"changed": True})
        await asyncio.sleep(runs.POLL_S)


# --- routes --------------------------------------------------------------------

def register(app: FastAPI, store: Store) -> None:
    from .server import ApiError   # here, not at the top: server imports this module

    @app.get("/api/runs")
    def list_runs(limit: int = 50, task: str | None = None, current: bool = False):
        """Recent Claude task runs, newest first, each with its last step; `current` adds the latest
        run of every open task the window left out (runs.list_runs)."""
        return runs.list_runs(store, limit, task, current)[0]

    @app.get("/api/tasks/{name}/activity")
    def activity(name: str, after: int = 0):
        """A task's Claude runs (oldest first, with files) and its steps (id > after)."""
        return runs.activity(store, name, after)[0]

    @app.get("/api/jobs/{name}/activity")
    def job_activity(name: str, after: int = 0):
        """A job's runs and its runner runs' steps (id > after), filed under task `job:NAME`."""
        return runs.job_activity(store, name, after)[0]

    @app.get("/api/tasks/{name}/file")
    def run_file(name: str, path: str):
        """A file one of the task's runs produced (only those /activity lists)."""
        path = runs.file_of(store, name, path)
        return FileResponse(path, filename=Path(path).name, content_disposition_type="inline")

    @app.get("/api/artifacts")
    def list_artifacts(limit: int = 200):
        """The Files view: every deliverable (ARTIFACT line) across tasks and jobs, newest first,
        `{files: [artifact + task_title | job], more}` (artifacts.recent); `todo files`."""
        return artifacts.recent(store, store.read(), limit)

    @app.get("/api/artifacts/{aid}/file")
    def artifact_file(aid: int, download: int = 0):
        """A recorded artifact, by id only: a file under life/ (re-checked now), shown inline, or with
        `?download=1` as a download (the app's Download button; task snz4)."""
        a = store.artifact(aid)
        if not a or a["kind"] != "file":
            raise ApiError(404, "no such artifact")
        try:
            p = artifacts.check_file(a["target"])
        except ValueError as e:
            raise ApiError(404, f"artifact not available: {e}") from None
        return FileResponse(p, media_type=artifacts.mime(str(p)), filename=p.name,
                            content_disposition_type="attachment" if download else "inline")

    @app.get("/api/artifacts/{aid}/drive")
    def artifact_drive(aid: int):
        """Redirects to a file artifact's Google Drive page (looked up now if not yet known), where
        Alex's phone opens the Drive app. Not on Drive yet: a short page saying so."""
        a = store.artifact(aid)
        url = artifacts.drive_url(store, a)
        if url:
            return RedirectResponse(url, status_code=302)
        return HTMLResponse(f"<meta name=viewport content='width=device-width'><body style='font:16px sans-serif;padding:24px'>"
                            f"<p><b>{html.escape(artifacts.view(a)['label'])}</b> isn't on Google Drive yet (Insync may still be uploading it).</p>"
                            f"<p><a href='/api/artifacts/{aid}/file'>Open the file from this computer instead</a></p>", status_code=404)

    @app.post("/api/tasks/{name}/reply", status_code=202)
    def reply(name: str, request: Request, body: Any = Body(None)):
        """Body {"text": "...", "files"?: [attachment ids], "quote"?: "the passage it is about"}: continues the task's latest Claude
        session (queued until a slot is free and the run isn't going); `files` were uploaded to
        the task first (POST /attachments) and go with the message. 202 {run, reply, step}. A
        follow-up on an archived job brings the task back (unarchived), so it shows in the app again."""
        b = body if isinstance(body, dict) else {}
        src = request.headers.get("x-todo-source", "web").strip().lower()
        data, _ = runs.reply(store, src if src in SOURCES else "web", name, b.get("text"), b.get("files"),
                             op=request.headers.get("x-todo-op") or None, quote=b.get("quote"))
        return JSONResponse(data, status_code=202)

    @app.post("/api/tasks/{name}/seen")
    def seen(name: str):
        """Alex has seen the task's newest finished Claude run (the app's Finished list, the
        notification's Read button). 200 {run}; 409 when it has none. Sends a `run` event."""
        return runs.mark_seen(store, name, True)[0]

    @app.post("/api/tasks/{name}/unseen")
    def unseen(name: str):
        """Back to unread. 200 {run}."""
        return runs.mark_seen(store, name, False)[0]

    @app.post("/api/tasks/{name}/stop")
    def stop(name: str):
        """Stop the task's running Claude job (or the reply being answered): 200 {run, outcome}
        with outcome "stopped", or "finished" if it ended on its own first. 409 nothing running."""
        return runs.stop(store, name)[0]

    @app.get("/api/events")
    async def events(request: Request, since: str | None = None, task: str | None = None,
                     max_seconds: float | None = None):
        """Server-sent events. `since` (or the Last-Event-ID header) resumes from a cursor;
        without it the stream starts now. `task` limits step/run events to one task id.
        `max_seconds` closes the stream after that long (tests, debugging)."""
        start = parse_cursor(request.headers.get("last-event-id")) or parse_cursor(since) or store.cursor()
        return StreamingResponse(
            sse_stream(store, start, task, request.is_disconnected, max_seconds),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
                     "Connection": "keep-alive"})
