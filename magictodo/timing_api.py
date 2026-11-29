"""The timing routes (docs/timing.md): how long tasks take. Thin wrappers over timing.py, which the
`todo timing / timer / took` commands (cli_timing.py) call too.

  GET  /api/timing                 {"estimates": {task id: {active_s, low_s, high_s, how, kind, n, basis}}}
                                   for every open task with a prediction (row chips, the Today total)
  GET  /api/timing/stats           typical times by kind and project, and how estimates usually miss
  GET  /api/tasks/{name}/timing    {estimate, started, history, prediction, progress} for one task
  POST /api/tasks/{name}/timer     {"on": true|false}: start or drop the timer; returns the task
  POST /api/tasks/{name}/took      {"took": "20m" | minutes}: how long its last completion took
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from fastapi import Body, FastAPI, Request
from fastapi.responses import JSONResponse, Response

from . import timing
from .model import TodoError, resolve
from .store import Store


def _body(body: Any) -> dict:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise TodoError("the body must be a JSON object")
    return body


def register(app: FastAPI, store: Store, source: Callable[[Request], str], with_version: Callable) -> None:
    """`source` and `with_version` are server.py's (who is writing; the ETag / X-Todo-Event reply)."""

    @app.get("/api/timing")
    def open_estimates(request: Request):
        body = json.dumps({"estimates": timing.open_estimates(timing.cached(store))}, separators=(",", ":"))
        v = hashlib.sha1(body.encode()).hexdigest()[:16]
        if request.headers.get("if-none-match", "").strip('"') == v:
            return Response(status_code=304, headers={"ETag": f'"{v}"'})
        return Response(body, media_type="application/json", headers={"ETag": f'"{v}"'})

    @app.get("/api/timing/stats")
    def stats():
        return JSONResponse(timing.stats(timing.cached(store)))

    @app.get("/api/tasks/{name}/timing")
    def task_timing(name: str):
        data = timing.cached(store)
        return JSONResponse(timing.task_timing(data, resolve(data.tasks, name)["id"]))

    @app.post("/api/tasks/{name}/timer")
    def set_timer(name: str, request: Request, body: Any = Body(None)):
        b = _body(body)
        if not isinstance(b.get("on"), bool):
            raise TodoError('send {"on": true} to start the timer or {"on": false} to drop it')
        t, events = timing.timer(store, source(request), name, b["on"])
        return with_version(t, event=events)

    @app.post("/api/tasks/{name}/took")
    def took(name: str, request: Request, body: Any = Body(None)):
        b = _body(body)
        t, events = timing.report_took(store, source(request), name, b.get("took"))
        return with_version({**t, "took_s": events[-1]["took_s"]}, event=events)
