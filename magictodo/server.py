"""bin/todo-server: the JSON API and the web app, on port 8377. See README.md.

Every route is a thin wrapper: it turns the body into arguments and calls the same function the
CLI calls (task writes: actions.py; docs/cli-parity.md); nothing here edits tasks directly.
Errors are typed (model.TodoError 400, NotFound 404, Conflict 409) and mapped in one place,
error_response. Writes are logged with source "web" unless the request sends an X-Todo-Source
header (e.g. "ha").

Offline writes (MTD-khk7q7): the app queues writes while it can't reach the server and sends
them when it can, each with an X-Todo-Op id. A write whose op id was already answered gets the
same answer again (X-Todo-Replayed: 1) and is not applied twice, so a retry after a lost answer
is safe. POST /api/tasks and /api/capture take the id the app gave the task (`id`); POST
/done takes the moment of the tick (`at`, a timestamp) and `expect_due` (refused with 409 when
a repeating task's due date has changed since, e.g. it was ticked in Keep meanwhile).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import gzip
import hashlib
import json
import re
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from . import (actions, agenda, artifacts, attachments, backlog, chat, chatsearch, engine, history, jobs_api, metrics, offline, ops, outbox, pebble, projdocs, projects, refs, runs_api, savedviews,
               timing_api, views, voicechat)
from .dates import DateError
from .tailnet import Owner
from .model import SOURCES, Conflict, NotFound, TodoError, resolve
from .store import PROJECT_ROOT, Store
from .views import today

PORT = 8377
COOKIE = "magictodo"
COOKIE_AGE = 10 * 365 * 24 * 3600
LOOPBACK = {"127.0.0.1", "::1"}
# Set by proxies (tailscale serve). A proxied request comes from loopback but
# isn't local, so it must still show the token.
PROXY_HEADERS = ("x-forwarded-for", "tailscale-user-login", "forwarded")
OP_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")   # X-Todo-Op: the app's id for one queued write
WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}
SETTINGS_TTL = 2.0   # seconds a computed GET /api/settings is reused (todo 6dwr)
ROWS_TTL = 5.0       # seconds a computed GET /api/tasks body is reused for the same version (todo ns24)


def config_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_CONFIG", Path.home() / ".config/magic-todo"))


def state_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo"))


def load_token(cfg: Path) -> str:
    """The shared secret; generated (chmod 600) the first time."""
    path = cfg / "token"
    if path.exists():
        return path.read_text().strip()
    cfg.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg, 0o700)
    tok = secrets.token_urlsafe(24)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(tok + "\n")
    return tok


def version(store: Store) -> str:
    """Changes whenever a task transaction commits. Cheap: one indexed read."""
    return store.version()


class ApiError(Exception):
    """An HTTP error with its own status. Only for errors with no model.py class yet (pebble.py,
    runs_api.py, until docs/cli-parity.md's refactors reach them); new code raises TodoError,
    NotFound or Conflict and lets error_response map it."""

    def __init__(self, status: int, message: str, candidates: list[dict] | None = None):
        self.status, self.message, self.candidates = status, message, candidates or []


# The one mapping from error classes to HTTP status (model.py; docs/cli-parity.md). First match wins.
ERROR_STATUS: tuple[tuple[type, int], ...] = ((NotFound, 404), (Conflict, 409), (TodoError, 400), (DateError, 400))


def error_response(request: Request, e: Exception) -> JSONResponse:
    """{"error", "candidates"} with the status for the error's class (ApiError carries its own).
    `candidates`: the tasks an ambiguous name matched (a Conflict), as {id, title}."""
    if isinstance(e, ApiError):
        status, message = e.status, e.message
    else:
        status, message = next(s for cls, s in ERROR_STATUS if isinstance(e, cls)), str(e)
    cands = [{"id": c["id"], "title": c["title"]} for c in getattr(e, "candidates", [])]
    return JSONResponse({"error": message, "candidates": cands}, status_code=status)


def body_dict(body: Any) -> dict:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise TodoError("the body must be a JSON object")
    return body


def create_app(data_dir: str | Path | None = None, cfg: Path | None = None,
               state: Path | None = None, web: Path | None = None, tailnet: Owner | None = None,
               defer_export: bool = False) -> FastAPI:
    store = Store(data_dir)
    if defer_export:   # the live server: a write answers before data/ is rewritten (MTD-pw99pi)
        store.defer_exports()
    token = load_token(cfg or config_dir())
    state = state or state_dir()
    # The v2 app, built by web2/run build into web2/dist (committed, so no node at runtime).
    web = web or PROJECT_ROOT / "web2" / "dist"
    app = FastAPI(title="magic to-do", docs_url="/api/docs", openapi_url="/api/openapi.json")
    op_locks: dict[str, asyncio.Lock] = {}   # one per op id in flight: a retry waits for the first
    tailnet = tailnet or Owner()

    async def authorised(request: Request) -> bool:
        host = request.client.host if request.client else ""
        if host in LOOPBACK and not any(h in request.headers for h in PROXY_HEADERS):
            return True
        given = request.cookies.get(COOKIE, "")
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            given = auth[7:].strip()
        if given and secrets.compare_digest(given, token):
            return True
        # One of Alex's own tailnet devices (tailnet.py): no cookie needed (todo dak1).
        return await run_in_threadpool(tailnet.owns, host)

    @app.middleware("http")
    async def auth_and_errors(request: Request, call_next):
        # Java's HttpURLConnection can't send PATCH (the Android outbox's JVM tests): a POST saying
        # X-HTTP-Method-Override: PATCH is routed as the PATCH it stands for (MTD-nf2d90). PATCH only.
        if request.method == "POST" and request.headers.get("x-http-method-override", "").upper() == "PATCH":
            request.scope["method"] = "PATCH"
        # The web app's files hold no data, so only /api needs the token.
        if request.url.path.startswith("/api") and not await authorised(request):
            return JSONResponse({"error": "unauthorised: send the token (see README)"}, status_code=401)
        op = request.headers.get("x-todo-op", "")
        if op and request.method in WRITE_METHODS and request.url.path.startswith("/api"):
            if not OP_RE.fullmatch(op):
                return JSONResponse({"error": "bad X-Todo-Op", "candidates": []}, status_code=400)
            return await once(op, request, call_next)
        resp = await call_next(request)
        if not request.url.path.startswith("/api"):
            # Revalidate the app's files every load so a phone never runs stale JS.
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    bg_tasks: set = set()

    @app.middleware("http")
    async def measure(request: Request, call_next):
        """Every request into metrics.db's http table (metrics.py): how Alex uses the app. Added
        after auth_and_errors, so it wraps it and sees refusals too."""
        t0 = time.perf_counter()
        status, resp = 500, None
        try:
            resp = await call_next(request)
            status = resp.status_code
            return resp
        finally:
            route = request.scope.get("route")
            ua = request.headers.get("user-agent", "")
            fwd = request.headers.get("x-forwarded-for", "")
            row = dict(method=request.method, route=getattr(route, "path", None) or ("/api?" if request.url.path.startswith("/api") else "static"),
                       path=request.url.path[:300], status=status, ms=round((time.perf_counter() - t0) * 1000, 2),
                       bytes=int(resp.headers.get("content-length") or 0) if resp is not None else None,
                       client=(fwd.split(",")[0].strip() or (request.client.host if request.client else None)),
                       device=metrics.device_of(ua), source=request.headers.get("x-todo-source"),
                       user_agent=ua[:300], op=request.headers.get("x-todo-op"))
            # Wait briefly, never long: a busy metrics.db must not hold up the answer (MTD-x87st2).
            t = asyncio.create_task(run_in_threadpool(metrics.record_http, **row))
            bg_tasks.add(t)
            t.add_done_callback(bg_tasks.discard)
            await asyncio.wait({t}, timeout=0.3)

    async def once(op: str, request: Request, call_next):
        """Apply a write at most once per op id: an id already answered gets the stored answer."""
        lock = op_locks.setdefault(op, asyncio.Lock())
        try:
            async with lock:
                done = await run_in_threadpool(store.client_op, op)
                if done:
                    return Response(done[1], status_code=done[0], media_type="application/json",
                                    headers={"X-Todo-Replayed": "1", "ETag": f'"{version(store)}"'})
                resp = await call_next(request)
                body = b"".join([c async for c in resp.body_iterator])
                if resp.status_code < 500:   # a 4xx is an answer too; a 5xx may succeed later
                    await run_in_threadpool(store.save_client_op, op, resp.status_code, body)
                headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
                return Response(body, status_code=resp.status_code, headers=headers)
        finally:
            if not lock.locked():
                op_locks.pop(op, None)

    for cls in (ApiError, TodoError, DateError):   # TodoError covers NotFound and Conflict
        app.add_exception_handler(cls, error_response)

    def source(request: Request) -> str:
        s = request.headers.get("x-todo-source", "web").strip().lower()
        if s not in SOURCES:
            raise TodoError(f"unknown source {s!r}; one of {', '.join(SOURCES)}")
        return s

    def with_version(data: Any, status: int = 200, event: dict | list[dict] | None = None) -> JSONResponse:
        """`event`: the event(s) the write made; the ids go out as X-Todo-Event (comma separated,
        oldest first), so the app can undo through POST /api/events/{id}/revert and know which
        History rows are this device's."""
        v = version(store)
        evs = [event] if isinstance(event, dict) else (event or [])
        headers = {"ETag": f'"{v}"', **({"X-Todo-Event": ",".join(e["id"] for e in evs)} if evs else {})}
        return JSONResponse(data, status_code=status, headers=headers)

    # --- login --------------------------------------------------------------

    @app.get("/login", include_in_schema=False)
    def login(request: Request):
        given = request.query_params.get("token", "")
        if not given or not secrets.compare_digest(given, token):
            return HTMLResponse("<h1>Wrong or missing token</h1>", status_code=401)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(COOKIE, token, max_age=COOKIE_AGE, httponly=True, samesite="lax")
        return resp

    # --- reads --------------------------------------------------------------

    # The last GET /api/tasks body, by version and filters. Its costs and modified times don't move
    # the version, so it is reused for ROWS_TTL at most.
    rows_memo: dict = {}
    rows_lock = threading.Lock()

    @app.get("/api/tasks")
    def list_tasks(request: Request, due: bool = False, all: bool = False, list: str | None = None,
                   tag: str | None = None, assigned: str | None = None, not_tag: str | None = None,
                   q: str | None = None, view: str | None = None):
        q = savedviews.combine(store, view, q)
        v = version(store)
        if not view and request.headers.get("if-none-match", "").strip('"') == v:
            return Response(status_code=304, headers={"ETag": f'"{v}"'})
        td = today()
        key = (v, td, due, all, list, tag, assigned, not_tag, q)
        gz = "gzip" in request.headers.get("accept-encoding", "")
        # Devices and tabs fetching the same version share one build, encoded once: the whole list
        # is ~0.4 s of CPU and ~5 MB of JSON, ~0.5 MB gzipped (todo ns24).
        with rows_lock:
            hit = rows_memo.get(key)
            if hit is None or time.monotonic() - hit["at"] > ROWS_TTL:
                body = views.list_rows(store, td, due=due, all=all, list=list, tag=tag,
                                       assigned=assigned, not_tag=not_tag, q=q)
                hit = {"at": time.monotonic(), "raw": JSONResponse(body).body}
                rows_memo.clear()
                rows_memo[key] = hit
            if gz and "gz" not in hit:
                hit["gz"] = gzip.compress(hit["raw"], compresslevel=5)
        headers = {"ETag": f'"{v}"', "Vary": "Accept-Encoding"}
        if gz:
            headers["Content-Encoding"] = "gzip"
        return Response(hit["gz"] if gz else hit["raw"], media_type="application/json", headers=headers)

    @app.get("/api/tasks/{name}")
    def show_task(name: str):
        return with_version(views.task_detail(store, name))

    @app.get("/api/tasks/{name}/log")
    def task_log(name: str):
        t = resolve(store.read(), name)
        return ops.completions(store.events(t["id"]), t["id"])

    @app.get("/api/summary")
    def summary():
        return with_version(views.summary(store, today()))

    @app.get("/api/agenda")
    def get_agenda(request: Request, q: str | None = None, projected: bool = False, done: bool = False,
                   view: str | None = None):
        """What sits on each day (agenda.py, docs/design-calendar-filters.md 3 and 7). `from` and `to`
        (day words or ISO) are read from the query by hand because `from` is a Python keyword."""
        qp = request.query_params
        q = savedviews.combine(store, view, q)
        body = agenda.agenda(store, today(), frm=qp.get("from"), to=qp.get("to"), q=q,
                             projected=projected, done=done)
        return with_version(body)

    @app.get("/api/calendar")
    def get_calendar_events(request: Request):
        """His Google Calendar's events on `from`..`to` (day words or ISO; default the agenda's week),
        read-only, one row per event per day (agenda.calendar_events, calevents.py). A dead or
        missing feed returns no rows, never an error."""
        qp = request.query_params
        return agenda.calendar_events(today(), frm=qp.get("from"), to=qp.get("to"), cfg=cfg or config_dir(), state=state)

    @app.get("/api/glance")
    def get_glance(request: Request, view: str | None = None):
        """One small payload for the phone widgets and the watch (views.glance_payload); `view`: a
        saved view's rows instead of the due list. The ETag is a hash of the body, so it moves with
        runs and Ask Alex tickets as well as task writes."""
        body = json.dumps(views.glance_payload(store, today(), views.ask_count(getattr(app.state, "pebble", None)),
                                               chatsearch.for_watch(store), view=view), separators=(",", ":"))
        v = hashlib.sha1(body.encode()).hexdigest()[:16]
        if request.headers.get("if-none-match", "").strip('"') == v:
            return Response(status_code=304, headers={"ETag": f'"{v}"'})
        return Response(body, media_type="application/json", headers={"ETag": f'"{v}"'})

    # --- writes -------------------------------------------------------------

    @app.post("/api/tasks", status_code=201)
    def add_task(request: Request, body: Any = Body(None)):
        """Body: actions.ADD_FIELDS (actions.add). 201, the task."""
        t, evs = actions.add(store, source(request), body_dict(body))
        return with_version(t, 201, event=evs)

    @app.post("/api/chats", status_code=201)
    def add_chat(request: Request, body: Any = Body(None)):
        """Body {"text", "about"?: task id or name, "cwd"?: folder, "incognito"?: true, "keep_min"?: minutes, "hold"?: true,
        "id"?: the app's id for a chat started offline, "ticket"?: {project, id, title?}: a Pebble ticket it is about, "quote"?: with about, the passage of it the chat is about}: start a chat with Claude (chat.py, docs/chat.md). With hold it waits for POST /api/chats/<id>/start (after its
        files are uploaded). 201 {id}; 400 empty text; 404 unknown about."""
        data, _ = chat.start(store, source(request), body_dict(body), today())
        return JSONResponse(data, status_code=201)

    @app.post("/api/chats/{tid}/start")
    def start_chat(tid: str, body: Any = Body(None)):
        """Body {"files"?: [attachment ids]}: a chat made with "hold": true (its files were still
        uploading) may start; `files` go with its first message (chat.release, docs/chat.md "Files").
        200 {id}; 404 not a chat; 400 a file that isn't attached to it."""
        return chat.release(store, tid, body_dict(body).get("files"))[0]

    @app.post("/api/chats/{tid}/voice", status_code=201)
    async def voice_chat(tid: str, request: Request, filename: str = "", about: str = ""):
        """The body is a recording (Opus/AAC/WAV; ?filename= its name). The walkie-talkie (voicechat.py,
        docs/watch-chat.md 3): transcribed by the warm Whisper worker and sent as Alex's message, a reply
        when <tid> is a chat, else a new chat with that id ("new": the server picks; ?about= a task).
        201 {id, text, new, run?, seconds, via}; 400 nothing heard, not a chat, or a bad id."""
        return await voicechat.receive(store, source(request), tid, filename or request.headers.get("x-filename", ""),
                                       request.stream(), about or None, today())

    @app.get("/api/chats/search")
    def search_chats(q: str = "", ai: str = ""):
        """Search every chat (chatsearch.py, docs/chat.md "Search"): words in the whole conversation; with
        ai=quick a fast claude picks matches from one line per chat (about 1 s; empty q only warms it up);
        with ai=1 a cheap claude reads the chats and picks the matches. 200 {query, results}; 400 empty q
        or the AI search failed."""
        if ai == "quick":
            return chatsearch.quick(store, q)
        return chatsearch.ask(store, q) if ai.lower() in ("1", "true", "yes", "on") else chatsearch.search(store, q)

    @app.patch("/api/chats/{tid}")
    def keep_chat(tid: str, body: Any = Body(None)):
        """Body {"keep_min": minutes | null}: how long an incognito chat is kept idle before it is erased
        (null: erased when he leaves it). 200 {id, keep_min}; 404 unknown; 400 not incognito or a bad value."""
        return chat.set_keep(store, tid, body_dict(body).get("keep_min"))[0]

    @app.delete("/api/chats/{tid}")
    def erase_chat(tid: str):
        """End an incognito chat and erase it (chat.purge; a running turn is stopped first).
        200 {erased: id}; 404 unknown; 400 not an incognito chat."""
        return chat.erase(store, tid)[0]

    @app.patch("/api/tasks/{name}")
    def edit_task(name: str, request: Request, body: Any = Body(None)):
        """Fields: title notes add_note list due hide_until every from tags add_tags
        remove_tags assignee assignee_cwd assignee_result parent priority (high, low or null)
        blocked_by add_blocked_by remove_blocked_by (task ids; docs/dependencies.md). null clears.
        actions.edit says what each does."""
        t, evs = actions.edit(store, source(request), name, body_dict(body))
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/done")
    def done_task(name: str, request: Request, body: Any = Body(None)):
        """Optional body: {"at": a day or a timestamp (when it was done; the app sends the moment
        of a tick it queued offline), "expect_due": the due date the app saw, "took": how long it
        took, minutes or "20m" (docs/timing.md)}. 409 when the task
        repeats and its due date is no longer expect_due (done or changed elsewhere since)."""
        b = body_dict(body)
        t, evs = actions.complete(store, source(request), name, at=b.get("at"), took=b.get("took"),
                                  expect_due=b["expect_due"] if "expect_due" in b else actions.UNSET)
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/undo")
    def undo_task(name: str, request: Request):
        t, evs = actions.undo(store, source(request), name)
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/snooze")
    def snooze_task(name: str, request: Request, body: Any = Body(None)):
        """Snooze. Optional body {"until": "sat"} (default tomorrow); due is left alone."""
        t, evs = actions.snooze(store, source(request), name, body_dict(body).get("until"))
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/unsnooze")
    def unsnooze_task(name: str, request: Request):
        t, evs = actions.unsnooze(store, source(request), name)
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/archive")
    def archive_task(name: str, request: Request):
        t, evs = actions.archive(store, source(request), name)
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/unarchive")
    def unarchive_task(name: str, request: Request):
        t, evs = actions.unarchive(store, source(request), name)
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/move")
    def move_task(name: str, request: Request, body: Any = Body(None)):
        """{"parent": id | null}: re-parent. {"before": id} / {"after": id}: put it next to that
        task, in hand order (ops.place). {"last": true, "parent"?, "list"?}: the end of a group.
        actions.move."""
        t, evs = actions.move(store, source(request), name, body_dict(body))
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/answer")
    def answer_task(name: str, request: Request, body: Any = Body(None)):
        """{"text": "..."}: Alex's answer to a handed-back job. Adds a "[day Alex] text" note,
        assigns the task to Claude, drops the needs-alex tag. actions.answer."""
        t, evs = actions.answer(store, source(request), name, body_dict(body).get("text"))
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/again")
    def run_task_again(name: str, request: Request):
        """Run a finished job again: undo its completion, give it back to Claude. actions.run_again."""
        t, evs = actions.run_again(store, source(request), name)
        return with_version(t, event=evs)

    @app.post("/api/tasks/{name}/model")
    def set_task_model(name: str, request: Request, body: Any = Body(None)):
        """{"model": "opus" | null}: swap the task's model:X tag (null: the default). actions.set_model."""
        t, evs = actions.set_model(store, source(request), name, body_dict(body).get("model"))
        return with_version(t, event=evs)

    @app.post("/api/unorder")
    def unorder(request: Request, body: Any = Body(None)):
        """Drop the hand order of a group: {"parent": id} (its subtasks) or {"list": L | null}
        (that list's top level). Back to due-date order. Returns {"tasks": the group}."""
        b = body_dict(body)
        data, evs = actions.unorder(store, source(request), parent=b.get("parent"), list=b.get("list"))
        return with_version(data, event=evs)

    @app.get("/api/history")
    def get_history(limit: int = 100, before: str | None = None, mine: bool = False, by: str | None = None, q: str | None = None):
        """The event log for the app's History screen (history.py): newest first, `{events: [{id,
        time, source, op, task, title, text, verb, by, detail, undoable, undone}], more}` (detail: the long text it carries, history.detail). `before`: an event id, to
        page back; `by`: me (what a person did: web, android, watch, keep, ha, cli) or claude (the rest);
        `mine`: the same as by=me; `q`: the find line's words, /regex/, created:<days> run over the whole
        log (MTD-2plvgl), answering `matched` too (how many in all)."""
        return history.rows(store, store.read(), limit=limit, before=before,
                            by="me" if mine else by, q=q)

    @app.post("/api/events/{eid}/revert")
    def revert_event(eid: str, request: Request):
        """Undo one event (a move, a "Sort by due"): each field it changed goes back, unless it
        has changed again since (then it is listed in `skipped`). One "revert" event.
        200 {reverts, skipped, task}. 404 no such event, 409 already undone."""
        data, _ = actions.revert(store, source(request), eid)
        return with_version(data)   # no X-Todo-Event: a revert can't itself be reverted

    # --- refs: one address and per-ref state for everything (refs.py, docs/design-panes.md 4.3) ----------

    @app.get("/api/refs")
    def get_refs(hidden: bool | None = None):
        return refs.rows(store, hidden=True if hidden else None)

    @app.get("/api/refs/{ref:path}")
    def get_ref(ref: str):
        return refs.resolve(store, ref)

    @app.put("/api/refs/{ref:path}")
    def put_ref(ref: str, request: Request, body: Any = Body(None)):
        """Body {hidden?, scope?, state?}: sets what is given; returns the resolved ref, `rev` and `events`.
        Hiding or unhiding a task writes a hide / unhide event (refs.set_state), named in X-Todo-Event so
        the app's u / Ctrl+Z can take it back."""
        b = body_dict(body)
        data = refs.set_state(store, ref, hidden=b.get("hidden"), scope=b.get("scope") or "", state=b.get("state"),
                              source=source(request))
        return with_version(data, event=[{"id": e} for e in data["events"]])

    # --- saved views (savedviews.py, docs/design-calendar-filters.md 6.5) ----------------

    @app.get("/api/views")
    def get_views():
        return savedviews.list_views(store)

    @app.put("/api/views/{name}")
    def put_view(name: str, body: Any = Body(None)):
        """Body {query?, layout?, sort?, pinned?, position?, slug?, key?, icon?, sections?, group?, header?, badge?}: makes the view (201) or changes the fields given (200)."""
        b = body_dict(body)
        v, created = savedviews.save(store, name, b.get("query"), b.get("layout"), b.get("sort"), b.get("pinned"),
                                     **{k: b.get(k) for k in savedviews.EXTRA})
        if b.get("position") is not None:
            v = savedviews.pin(store, v["name"], v["pinned"], int(b["position"]))
        return JSONResponse({"view": v, **savedviews.list_views(store)}, status_code=201 if created else 200)

    @app.get("/api/views/{name}")
    def get_view(name: str):
        return {"view": savedviews.find(store, name), **savedviews.list_views(store)}

    @app.get("/api/views/{name}/items")
    def get_view_items(name: str, q: str | None = None, group: str | None = None, section: str | None = None):
        """What the view lists now, by the list engine (engine.py, the app's lib/engine.ts): {view, slug, count,
        total, group, focused, sections: [{name, slug, query, cap, count, rows: [{id, depth, context, title, ...}]}]}.
        `q`: typed terms narrowing every section; `group`, `section`: as in the app's address. 404 no such view."""
        return engine.items(store, savedviews.find(store, name), today(), typed=q, group=group, section=section)

    @app.post("/api/views/{name}/reset")
    def reset_view(name: str):
        return {"view": savedviews.reset(store, name), **savedviews.list_views(store)}

    @app.delete("/api/views/{name}")
    def delete_view(name: str):
        v = savedviews.remove(store, name)
        return {"removed": v, **savedviews.list_views(store)}

    # --- settings (how Claude-assigned tasks run; stored in dispatch.json) ----

    # settings_view reads every task and run (~0.4 s of CPU then; ~0.1 s since MTD-tclcet), and each app refetches it on every run
    # event, so with several jobs streaming the server queued dozens of them, requests timed out and
    # the app flickered Offline (todo 6dwr). Concurrent GETs share one computation, reused for
    # SETTINGS_TTL; a PUT drops it. Running/waiting a second or two old is fine.
    settings_memo: dict = {"at": 0.0, "view": None}
    settings_lock = threading.Lock()

    # Still queued (todo ns24): on a loaded machine one computation took 2-5 s, so every waiter
    # behind the lock found it run out again and computed it once more, back to back, for 10-23 s.
    # Now a GET that finds the memo old while another request is refreshing it gets the old one.
    @app.get("/api/settings")
    def get_settings():
        from . import dispatch
        view = settings_memo["view"]
        fresh = view is not None and time.monotonic() - settings_memo["at"] <= SETTINGS_TTL
        if fresh or (view is not None and not settings_lock.acquire(blocking=False)):
            return view
        if view is None:
            settings_lock.acquire()
        try:
            if settings_memo["view"] is None or time.monotonic() - settings_memo["at"] > SETTINGS_TTL:
                settings_memo["view"] = dispatch.settings_view(store)
                settings_memo["at"] = time.monotonic()
            return settings_memo["view"]
        finally:
            settings_lock.release()

    @app.get("/api/usage")
    def get_usage():
        """The Claude plan's weekly usage and whether it is on track to run out (usage.py)."""
        from . import usage
        us = usage.state()
        return {**us, "history": usage.history(us)}

    @app.get("/api/quota")
    def get_quota():
        """The quota owner (quota.py): the plan, the week's reserve, the runaway rule, its pauses and the
        biggest spenders."""
        from . import quota
        return quota.status(store)

    @app.post("/api/quota/answer")
    def answer_quota(body: Any = Body(None)):
        """Body {"key": "task:<id>" | "job:<name>", "verdict": "approve" | "stop"}: Alex's answer to a
        runaway pause. Returns the trip, then the status."""
        from . import quota
        b = body_dict(body)
        if b.get("verdict") not in ("approve", "stop") or not isinstance(b.get("key"), str):
            raise TodoError('say {"key": ..., "verdict": "approve" | "stop"}')
        return {"trip": quota.answer(b["key"], b["verdict"], store), **quota.status(store)}

    @app.put("/api/settings")
    def put_settings(body: Any = Body(None)):
        from . import dispatch
        dispatch.save_settings(body_dict(body))
        with settings_lock:
            settings_memo["view"], settings_memo["at"] = dispatch.settings_view(store), time.monotonic()
            return settings_memo["view"]

    # --- metrics: what the app reports about its own use, and the reports (metrics.py) ----

    @app.post("/api/metrics")
    def post_metrics(request: Request, body: Any = Body(None)):
        """{"events": [{"kind": "view", "name": "today", "data"?: {...}, "ts"?: client time}, ...]}
        (or one such event). Screen views and the like; up to 200 per call."""
        b = body_dict(body)
        evs = b.get("events") if isinstance(b.get("events"), list) else [b]
        device = metrics.device_of(request.headers.get("user-agent", ""))
        n = 0
        for e in evs[:200]:
            if isinstance(e, dict) and e.get("kind") and e.get("name"):
                data = e.get("data") if isinstance(e.get("data"), dict) else None
                n += metrics.record_app_event(str(e.get("device") or device)[:40], str(e["kind"])[:40],
                                              str(e["name"])[:200], data, str(e.get("ts") or "")[:40] or None)
        return {"recorded": n}

    # --- offline alerts: spells the app was offline (offline.py, docs/offline-log.md) ----------

    @app.post("/api/offline-events")
    def post_offline_events(request: Request, body: Any = Body(None)):
        """{"events": [{id, started, ended?, method?, path?, failure?, online?, visibility?, via?, build?, ua?,
        label?}]} (up to 50): idempotent on `id`. 200 {accepted: [ids], rejected}."""
        b = body_dict(body)
        return offline.insert_events(store, metrics.device_of(request.headers.get("user-agent", "")), b.get("events"))

    @app.get("/api/offline-events")
    def get_offline_events(limit: int = 50):
        """Newest first, each with `analyze_now` (show the button) and `analyzing`."""
        return offline.list_events(store, limit)

    @app.post("/api/offline-events/{eid}/analyze")
    def analyze_offline_event(eid: str):
        """The Analyze now button: starts the analysis in the background and answers at once with the row
        (`analyzing`: true). Counted in metrics.db's http table like any request."""
        return offline.start_analysis(store, offline.resolve(store, eid))

    @app.get("/api/metrics/usage")
    def get_metrics_usage(days: float = 7):
        """The Settings screen's Usage card (MTD-1cgsir): metrics.usage_report, task titles filled in."""
        tasks = store.read()
        return metrics.usage_report(days, titles=lambda t: (tasks.get(t) or {}).get("title"))

    @app.get("/api/metrics")
    def get_metrics(days: float = 7, by: str = "kind"):
        if by not in metrics.GROUPS:
            raise TodoError(f"by must be one of {', '.join(metrics.GROUPS)}")
        return {"days": days, "claude": metrics.claude_report(days, by), "models": metrics.model_report(days),
                "top": metrics.top_calls(days), "http": metrics.http_report(days), "app": metrics.app_report(days), "taps": metrics.app_taps(days)}

    # --- attachments: photos, recordings, files Alex adds to a task (attachments.py) ----
    attachments.root(store)   # registered now, so a temp store's files can be served after a restart

    @app.post("/api/tasks/{name}/attachments", status_code=201)
    async def attach(name: str, request: Request, filename: str = "", label: str = ""):
        """The body is the file's bytes; ?filename= its name (else X-Filename), Content-Type its type."""
        t = resolve(await run_in_threadpool(store.read), name)
        if chat.is_incognito(t):   # its files would reach data/ in Drive: an incognito chat leaves no trace
            raise TodoError("an incognito chat takes no attachments")
        a = await attachments.receive(store, t["id"], filename or request.headers.get("x-filename", ""),
                                      request.headers.get("content-type"), request.stream(), label)
        return with_version(artifacts.view(a), 201)

    @app.delete("/api/attachments/{aid}")
    def detach(aid: int):
        """Take an attachment off its task; the file moves to data/attachments/_removed/."""
        a = store.artifact(aid)
        if not a or not a.get("attached"):
            raise NotFound("no such attachment")
        return with_version(artifacts.remove(store, aid))

    runs_api.register(app, store)   # Claude runs: activity, replies, /api/events (runs_api.py)
    timing_api.register(app, store, source, with_version)   # how long tasks take (timing_api.py)
    jobs_api.register(app, store)   # jobs overview for the Claude tab and Today strip (jobs_api.py)
    outbox.register(app, store)   # what jobs did outside this machine (outbox.py)
    pebble.register(app, cfg or config_dir(), state, attachments.root(store) / "reports", store)   # project tickets, Ask Alex answers (pebble.py)
    projdocs.register(app)   # a project's Markdown docs, read-only (projdocs.py)
    backlog.register(app, store)   # the self-running Pebble backlog, read-only status (backlog.py)
    projects.register(app, store)   # every project with Claude work, each with an ETA (projects.py)

    # --- capture: saved at once, exactly as typed (capture.py) ----

    def do_capture(request: Request, b: dict, key: str) -> tuple[dict, list[dict]]:
        text = b.get(key)
        if not isinstance(text, str) or not text.strip():
            raise TodoError(f"send {key}")
        return actions.capture(store, source(request), {**b, "text": text})

    @app.post("/api/capture", status_code=201)
    def capture_text(request: Request, body: Any = Body(None)):
        """Body {"text": "...", "parent"?: id, "list"?: name, "due"?: date, "assignee"?: "claude", "assignee_cwd"?: folder, "priority"?: "high"|"low", "id"?: the
        app's task id, "time"?: when it was typed, "tags"?: [..], "every"?: "3w", "typed"?: the line as typed when the
        app's Add box took its terms out of text (UI 16)}. Saves it as a task (201, the task)."""
        t, evs = do_capture(request, body_dict(body), "text")
        return with_version(t, 201, event=evs)

    @app.post("/api/say", status_code=202)
    def say(request: Request, body: Any = Body(None)):
        """Older name for capture (HA's rest_command.magictodo_say uses it): body {"phrase"}.
        202 {id (capture id), time, source, phrase, task (task id)}."""
        t, _ = do_capture(request, body_dict(body), "phrase")
        cap = t["capture"]
        return {"id": cap["id"], "time": cap["time"], "source": cap["source"], "phrase": cap["text"],
                "task": t["id"]}

    @app.post("/api/voice")
    def voice_command(body: Any = Body(None)):
        """One spoken sentence from HA Assist's conversation agent (custom component magictodo_conversation,
        MTD-vgtr9i; docs/voice.md): body {"text", "satellite_id"?, "device_id"?, "room"?}. HA's own matcher
        first, else claude -p, exactly as a line on the Keep Claude list (voice.assist); the satellite's area
        (or `room`) is where a task it hands to Claude is answered aloud (MTD-ulvi2n).
        200 {speech, path ("ha" | "claude"), ok, ms}."""
        from . import voice
        b = body_dict(body)
        text = b.get("text")
        if not isinstance(text, str) or not text.strip():
            raise TodoError("send text")
        opt = lambda k: b.get(k) if isinstance(b.get(k), str) and b.get(k).strip() else None  # noqa: E731
        rec = voice.assist(text.strip(), room=opt("room"), device=opt("satellite_id") or opt("device_id"))
        return {"speech": rec["result"], "path": rec["path"], "ok": rec["ok"], "ms": rec["ms"]}

    if web.is_dir():
        app.mount("/", AppFiles(directory=web, html=True), name="web")
    return app


class AppFiles(StaticFiles):
    """The app's files. A page opened at a path that is no file (/buy%20milk, from d/todo/buy milk)
    gets the app, which adds the path as a task (web2/src/lib/pathadd.ts, todo ntes). Only for a
    browser opening a page: a missing script, icon or /api route is still a 404."""

    async def get_response(self, path: str, scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as e:
            if e.status_code != 404 or not _page_request(scope):
                raise
        return await super().get_response("index.html", scope)


def _page_request(scope) -> bool:
    if scope.get("method") not in ("GET", "HEAD"):
        return False
    path = scope.get("path", "")
    if path.startswith(("/api", "/login", "/assets/", "/icons/")):
        return False
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    mode = headers.get("sec-fetch-mode")
    return mode == "navigate" if mode else "text/html" in headers.get("accept", "")


def main(argv=None) -> None:
    import uvicorn

    p = argparse.ArgumentParser(prog="todo-server", description="magic to-do API and web app")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=PORT)
    a = p.parse_args(argv)
    # Every SQLite call, file stat and socket write lets go of the GIL and then waits for the busy
    # thread to hand it back, up to the switch interval (5 ms by default): a request of a few dozen
    # such calls waited ~0.2 s behind any other request doing Python work (MTD-pw99pi). 1 ms cuts
    # that wait fivefold; the busy thread loses next to nothing.
    sys.setswitchinterval(0.001)
    uvicorn.run(create_app(defer_export=True), host=a.host, port=a.port, log_level="info")


if __name__ == "__main__":
    # Run the imported module's main, not this __main__ copy: pebble.py and runs_api.py import ApiError
    # from magictodo.server, and the exception handler must be registered for that same class (else
    # every ApiError they raise is a 500).
    from magictodo.server import main as _main
    _main()
