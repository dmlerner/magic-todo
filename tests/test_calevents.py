"""Google Calendar events behind the week (magictodo/calevents.py, MTD-28uk08)."""

import datetime as dt
import logging
import time

import httpx
import pytest

from magictodo import agenda, calevents

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
X-WR-CALNAME:Main
X-WR-TIMEZONE:America/Los_Angeles
BEGIN:VEVENT
UID:pt@x
DTSTART;TZID=America/Los_Angeles:20261118T150000
DTEND;TZID=America/Los_Angeles:20261118T161500
RRULE:FREQ=WEEKLY
SUMMARY:Pat
END:VEVENT
BEGIN:VEVENT
UID:trip@x
DTSTART;VALUE=DATE:20261127
DTEND;VALUE=DATE:20261130
SUMMARY:Trip
END:VEVENT
BEGIN:VEVENT
UID:gone@x
DTSTART:20261124T170000Z
DTEND:20261124T180000Z
STATUS:CANCELLED
SUMMARY:Cancelled thing
END:VEVENT
END:VCALENDAR
"""

URL = "https://calendar.google.com/calendar/ical/x/private-abc/basic.ics"
TODAY = dt.date(2026, 11, 19)


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    cfg, state = tmp_path / "cfg", tmp_path / "state"
    cfg.mkdir()
    (cfg / calevents.URLS_FILE).write_text(URL + "\n")
    monkeypatch.setenv("MAGICTODO_CONFIG", str(cfg))
    monkeypatch.setenv("MAGICTODO_STATE", str(state))
    import os
    old = os.environ.get("TZ")
    os.environ["TZ"] = "America/Los_Angeles"
    time.tzset()
    yield cfg, state
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def ok(url):
    return 200, ICS


def test_week_rows(dirs):
    assert calevents.refresh(fetch=ok, today=TODAY) == {calevents._key(URL): "ok"}
    r = calevents.events(dt.date(2026, 11, 23), dt.date(2026, 11, 29))
    got = [(e["day"], calevents.label(e)) for e in r["events"]]
    assert got == [("2026-11-25", "15:00 Pat"),
                   ("2026-11-27", "all day Trip"), ("2026-11-28", "all day Trip"), ("2026-11-29", "all day Trip")]
    assert r["live"] == 1 and r["events"][0]["end"] == "16:15"
    files = list((dirs[1] / "calendar").glob("*.json"))
    assert URL.encode() not in b"".join(f.read_bytes() for f in files)   # the secret stays in cfg
    assert all(f.stat().st_mode & 0o077 == 0 for f in files if f.name != "status.json")


def test_agenda_events(dirs):
    calevents.refresh(fetch=ok, today=TODAY)
    body = agenda.calendar_events(TODAY, frm="2026-11-25", to="2026-11-25")
    assert [e["title"] for e in body["events"]] == ["Pat"]


def test_dead_feed_shows_nothing_and_logs_once(dirs, caplog):
    calevents.refresh(fetch=ok, today=TODAY)
    caplog.set_level(logging.WARNING, logger="magictodo.calevents")
    for _ in range(3):
        assert calevents.refresh(fetch=lambda u: (404, b"Not Found"), today=TODAY) == {calevents._key(URL): "dead"}
    assert calevents.events(TODAY, TODAY + dt.timedelta(days=14))["events"] == []
    warns = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warns) == 1 and URL not in warns[0].getMessage()
    calevents.refresh(fetch=ok, today=TODAY)                    # back: logs again only after another failure
    assert calevents.events(TODAY, TODAY + dt.timedelta(days=14))["events"]


def test_unreachable_keeps_cache_until_stale(dirs, caplog):
    t0 = 1_800_000_000
    calevents.refresh(fetch=ok, today=TODAY, now=t0)

    def down(url):
        raise httpx.ConnectError(f"cannot reach {url}")
    calevents.refresh(fetch=down, today=TODAY, now=t0 + 3600)
    assert calevents.events(TODAY, TODAY + dt.timedelta(days=7))["events"]
    assert URL not in str(calevents._read_status(dirs[1]))
    calevents.refresh(fetch=down, today=TODAY, now=t0 + calevents.STALE_AFTER + 60)
    assert calevents.events(TODAY, TODAY + dt.timedelta(days=7))["events"] == []


def test_no_config_no_events(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_CONFIG", str(tmp_path / "none"))
    monkeypatch.setenv("MAGICTODO_STATE", str(tmp_path / "s"))
    assert calevents.refresh(fetch=ok) == {}
    assert calevents.events(TODAY, TODAY)["events"] == []


def test_server_route(dirs, tmp_path):
    from fastapi.testclient import TestClient
    from magictodo.server import create_app
    cfg, state = dirs
    calevents.refresh(fetch=ok, today=TODAY)
    web = tmp_path / "web"
    web.mkdir()
    app = create_app(tmp_path / "data", cfg=cfg, state=state, web=web)
    token = (cfg / "token").read_text().strip()
    r = TestClient(app).get("/api/calendar?from=2026-11-25&to=2026-11-25", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and [e["title"] for e in r.json()["events"]] == ["Pat"]
