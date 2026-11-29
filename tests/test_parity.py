"""Parity guard (docs/cli-parity.md): every route the app can call has a `todo` command, or is listed
app-only here with a reason. Adding a route without a row below fails this test; so does a row whose
command no longer exists or whose route is gone."""

import pytest
from fastapi.routing import APIRoute

from magictodo import cli
from magictodo.server import create_app

# (METHOD, path) -> the `todo` command words that do the same thing. The command's --help must work.
CLI = {
    ("GET", "/api/tasks"): "list",
    ("GET", "/api/tasks/{name}"): "show",
    ("GET", "/api/tasks/{name}/log"): "log",
    ("GET", "/api/summary"): "summary",
    ("GET", "/api/agenda"): "agenda",
    ("GET", "/api/calendar"): "agenda",  # --events
    ("GET", "/api/glance"): "glance",
    ("POST", "/api/tasks"): "add",
    ("POST", "/api/capture"): "capture",
    ("POST", "/api/say"): "capture",
    ("POST", "/api/voice"): "voice",
    ("POST", "/api/chats"): "chat",
    ("DELETE", "/api/chats/{tid}"): "chat",  # --erase
    ("PATCH", "/api/chats/{tid}"): "chat",  # --set-keep ID MINUTES; at creation: --keep
    ("GET", "/api/chats/search"): "chat",  # --search [--ai | --quick]
    ("POST", "/api/chats/{tid}/start"): "chat",  # --attach (made held, files attached, then started)
    ("POST", "/api/chats/{tid}/voice"): "chat",  # --voice FILE [--to CHAT] (watch walkie-talkie)
    ("PATCH", "/api/tasks/{name}"): "edit",
    ("POST", "/api/tasks/{name}/done"): "done",
    ("POST", "/api/tasks/{name}/undo"): "undo",
    ("POST", "/api/tasks/{name}/snooze"): "snooze",
    ("POST", "/api/tasks/{name}/unsnooze"): "unsnooze",
    ("POST", "/api/tasks/{name}/archive"): "archive",
    ("POST", "/api/tasks/{name}/unarchive"): "unarchive",
    ("POST", "/api/tasks/{name}/move"): "move",
    ("POST", "/api/tasks/{name}/answer"): "reply",
    ("POST", "/api/tasks/{name}/again"): "again",
    ("POST", "/api/tasks/{name}/model"): "model",
    ("POST", "/api/unorder"): "unorder",
    ("GET", "/api/history"): "history",
    ("GET", "/api/artifacts"): "files",
    ("POST", "/api/events/{eid}/revert"): "revert",
    ("GET", "/api/settings"): "settings",
    ("PUT", "/api/settings"): "settings",
    ("GET", "/api/usage"): "usage",
    ("GET", "/api/quota"): "quota",
    ("POST", "/api/quota/answer"): "quota",  # quota approve|stop KEY
    ("GET", "/api/backlog"): "backlog status",
    ("PUT", "/api/backlog/projects"): "backlog project",
    ("GET", "/api/projects"): "projects",
    ("GET", "/api/projects/{name}"): "projects",  # NAME
    ("GET", "/api/pebble/{project}/docs"): "doc",  # PROJECT
    ("GET", "/api/pebble/{project}/doc"): "doc",  # PROJECT PATH
    ("GET", "/api/projects/{name}/state"): "state",  # NAME
    ("POST", "/api/projects/{name}/state"): "state",  # NAME --refresh (the API queues it in the background)
    ("GET", "/api/refs"): "hidden",
    ("GET", "/api/refs/{ref:path}"): "link",
    ("PUT", "/api/refs/{ref:path}"): "hide",   # and `unhide`
    ("GET", "/api/views"): "view list",
    ("GET", "/api/views/{name}"): "view show",
    ("GET", "/api/views/{name}/items"): "view show",  # NAME --items
    ("POST", "/api/views/{name}/reset"): "view reset",
    ("PUT", "/api/views/{name}"): "view save",
    ("DELETE", "/api/views/{name}"): "view rm",
    ("GET", "/api/metrics"): "metrics",
    ("GET", "/api/metrics/usage"): "metrics",  # usage
    ("POST", "/api/tasks/{name}/attachments"): "attach",
    ("DELETE", "/api/attachments/{aid}"): "artifact rm",
    ("GET", "/api/artifacts/{aid}/drive"): "artifact url",
    ("GET", "/api/runs"): "runs",
    ("GET", "/api/tasks/{name}/activity"): "activity",
    ("GET", "/api/events"): "activity",  # --follow
    ("GET", "/api/jobs/{name}/activity"): "job activity",
    ("POST", "/api/tasks/{name}/reply"): "reply",
    ("POST", "/api/tasks/{name}/seen"): "read",
    ("POST", "/api/tasks/{name}/unseen"): "read",  # --unread (`seen` is the old name, kept as an alias)
    ("POST", "/api/tasks/{name}/stop"): "stop",
    ("GET", "/api/timing"): "timing",
    ("GET", "/api/timing/stats"): "timing",
    ("GET", "/api/tasks/{name}/timing"): "timing",
    ("POST", "/api/tasks/{name}/timer"): "timer",
    ("POST", "/api/tasks/{name}/took"): "took",
    ("GET", "/api/jobs"): "job list",
    ("POST", "/api/jobs/pause-all"): "job pause",  # --all
    ("POST", "/api/jobs/resume-all"): "job resume",  # --all
    ("POST", "/api/jobs/{name}/pause"): "job pause",
    ("POST", "/api/jobs/{name}/resume"): "job resume",
    ("POST", "/api/jobs/{name}/retry"): "job retry",
    ("GET", "/api/outbox"): "outbox",
    ("GET", "/api/offline-events"): "offline",
    ("POST", "/api/offline-events/{eid}/analyze"): "offline",  # offline analyze ID | --pending
    ("GET", "/api/pebble"): "ticket list",
    ("POST", "/api/pebble/refresh"): "ticket refresh",
    ("PUT", "/api/pebble/settings"): "ticket folders",
    ("POST", "/api/pebble/report"): "ticket file",
    ("POST", "/api/pebble/{project}/{tid}/answer"): "ticket answer",
    ("POST", "/api/pebble/{project}/{tid}/unanswer"): "ticket unanswer",
}

# Routes with no command, and why (docs/cli-parity.md "Rules"). Only add one if the doc says so.
APP_ONLY = {
    ("GET", "/login"): "browser sign-in page; the CLI runs in-process and needs no token",
    ("POST", "/api/metrics"): "the app's own screen-view telemetry",
    ("POST", "/api/offline-events"): "the app uploads the offline spells it logged on the device (todo offline lists them)",
    ("GET", "/api/tasks/{name}/file"): "serves bytes; `todo activity` lists the paths",
    ("GET", "/api/artifacts/{aid}/file"): "serves bytes; `todo artifact list` shows the path",
}

# Known gaps: none. A new gap goes here only with a Pebble ticket id in the reason.
GAPS: dict = {}


def test_no_route_is_registered_twice(tmp_path):
    # a second @app.get on a taken path is silently shadowed (MTD-28uk08 nearly hid the SSE /api/events)
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    seen = [(m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods if m not in ("HEAD", "OPTIONS")]
    assert len(seen) == len(set(seen)), sorted({x for x in seen if seen.count(x) > 1})


@pytest.fixture
def routes(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=web)
    return {(m, r.path) for r in app.routes if isinstance(r, APIRoute) and not r.path.startswith("/api/docs")
            for m in r.methods if m not in ("HEAD", "OPTIONS")}


def test_every_route_has_a_command_or_is_app_only(routes):
    known = set(CLI) | set(APP_ONLY) | set(GAPS)
    new = sorted(routes - known)
    assert not new, f"routes with no CLI command and no APP_ONLY/GAPS entry (docs/cli-parity.md): {new}"
    stale = sorted(known - routes)
    assert not stale, f"table rows for routes that no longer exist: {stale}"
    assert not (set(CLI) & set(APP_ONLY)) and not (set(CLI) & set(GAPS))


@pytest.mark.parametrize("words", sorted(set(CLI.values())))
def test_listed_command_exists(words, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(words.split() + ["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    first, *rest = words.split()
    assert "usage: todo " + first in out
    # `artifact rm` is a positional choice, not a subparser: the usage line lists it
    if first == "artifact":
        assert rest[0] in out
