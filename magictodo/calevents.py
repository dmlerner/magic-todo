"""Google Calendar events behind the week, read-only (docs/design-calendar-filters.md 8, MTD-28uk08).

The calendars' secret iCal addresses are in `~/.config/magic-todo/calendar-ics-urls` (one per
line, chmod 600; read once from Calendar's settings, which changes nothing in his account).
`refresh()` fetches and expands them into the state dir (`calendar/<key>.json`) every 15 minutes
(todo-calendar.timer runs `python -m magictodo.calevents`); `events()` reads those rows: one dim line
per event and day. Nothing here writes to a calendar.

A dead feed shows nothing and logs once: a 4xx (address reset, calendar gone) drops that feed's
cache at once; a network failure keeps the last copy for STALE_AFTER, then drops it. The first
failure in a row logs a warning; the rest stay quiet until a fetch works again.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import sys
import time
from pathlib import Path

log = logging.getLogger("magictodo.calevents")

URLS_FILE = "calendar-ics-urls"
STALE_AFTER = 24 * 3600      # seconds a cached copy is still shown while its feed can't be reached
WINDOW = (42, 120)           # days before and after today that a refresh expands


def config_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_CONFIG", Path.home() / ".config/magic-todo"))


def state_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo"))


def urls(cfg: Path | None = None) -> list[str]:
    f = (cfg or config_dir()) / URLS_FILE
    if not f.exists():
        return []
    return [ln.strip() for ln in f.read_text().splitlines() if ln.strip() and not ln.startswith("#")]


def _key(url: str) -> str:
    """A file name for a feed that doesn't put the secret address on disk twice."""
    return hashlib.sha256(url.encode()).hexdigest()[:12]


def _cache(state: Path) -> Path:
    return state / "calendar"


def _status_path(state: Path) -> Path:
    return _cache(state) / "status.json"


def _read_status(state: Path) -> dict:
    try:
        return json.loads(_status_path(state).read_text())
    except (OSError, ValueError):
        return {}


def _write_status(state: Path, st: dict) -> None:
    p = _status_path(state)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(p)


def _fetch(url: str, timeout: float = 30.0) -> tuple[int, bytes]:
    import httpx
    r = httpx.get(url, timeout=timeout, follow_redirects=True)
    return r.status_code, r.content


def _write_private(f: Path, data: bytes) -> None:
    tmp = f.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.write_bytes(data)
    tmp.replace(f)


def refresh(cfg: Path | None = None, state: Path | None = None, fetch=_fetch, now: float | None = None,
            today: dt.date | None = None) -> dict:
    """Fetch every feed and expand it into `calendar/<key>.json` (rows for WINDOW around today;
    parsing a 1.4 MB feed takes ~2 s, so reads must not do it). Returns {key: "ok" | "dead" | "unreachable"}."""
    state = state or state_dir()
    now = time.time() if now is None else now
    today = today or dt.date.today()
    lo, hi = today - dt.timedelta(days=WINDOW[0]), today + dt.timedelta(days=WINDOW[1])
    cache = _cache(state)
    cache.mkdir(parents=True, exist_ok=True)
    st = _read_status(state)
    out = {}
    live = set()
    for url in urls(cfg):
        k = _key(url)
        live.add(k)
        f = cache / f"{k}.json"
        prev = st.get(k, {})
        try:
            code, body = fetch(url)
            if code >= 400 or b"BEGIN:VCALENDAR" not in body[:200]:
                result, why = "dead", f"HTTP {code}" if code >= 400 else "not an iCal file"
            else:
                try:
                    rows = _expand(body, lo, hi, _local_tz())
                except Exception as e:
                    result, why = "dead", f"unreadable: {type(e).__name__}"
                else:
                    _write_private(f, json.dumps({"from": lo.isoformat(), "to": hi.isoformat(),
                                                  "rows": rows}).encode())
                    result, why = "ok", ""
        except Exception as e:   # network, DNS, timeout
            result, why = "unreachable", f"{type(e).__name__}: {e}".replace(url, k)
        if result == "ok":
            st[k] = {"ok_at": now, "failing": False}
        else:
            if not prev.get("failing"):
                log.warning("calendar feed %s %s (%s); its events are hidden until it answers again", k, result, why)
            st[k] = {**prev, "failing": True, "why": why}
            if result == "dead" or now - prev.get("ok_at", 0) > STALE_AFTER:
                f.unlink(missing_ok=True)
        out[k] = result
    for k in list(st):                       # feeds removed from the config file
        if k not in live:
            st.pop(k)
            (cache / f"{k}.json").unlink(missing_ok=True)
    _write_status(state, st)
    return out


def _local_tz():
    return dt.datetime.now().astimezone().tzinfo


def _expand(ics: bytes, start: dt.date, end: dt.date, tz) -> list[dict]:
    """Events touching start..end (inclusive), one row per event per day it covers."""
    import icalendar
    import recurring_ical_events
    cal = icalendar.Calendar.from_ical(ics)
    name = str(cal.get("X-WR-CALNAME") or "")
    rows = []
    for ev in recurring_ical_events.of(cal).between(start, end + dt.timedelta(days=1)):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        s = ev["DTSTART"].dt
        e = ev["DTEND"].dt if ev.get("DTEND") else None
        title = str(ev.get("SUMMARY") or "(busy)").strip()
        loc = str(ev.get("LOCATION") or "").strip()
        all_day = not isinstance(s, dt.datetime)
        if all_day:
            last = (e - dt.timedelta(days=1)) if e else s
            t0 = t1 = ""
        else:
            ls = s.astimezone(tz) if s.tzinfo else s
            le = (e.astimezone(tz) if e.tzinfo else e) if isinstance(e, dt.datetime) else ls
            s, t0, t1 = ls.date(), ls.strftime("%H:%M"), le.strftime("%H:%M")
            # an event ending at midnight belongs to its first day only
            last = (le - dt.timedelta(microseconds=1)).date() if le > ls else ls.date()
        d = max(s, start)
        while d <= min(last, end):
            rows.append({"day": d.isoformat(), "time": t0 if d == s else "", "end": t1 if d == last else "",
                         "title": title, "location": loc, "all_day": all_day, "calendar": name,
                         "uid": str(ev.get("UID") or "")})
            d += dt.timedelta(days=1)
    return rows


def events(start: dt.date, end: dt.date, cfg: Path | None = None, state: Path | None = None) -> dict:
    """GET /api/calendar and `todo agenda --events`: {from, to, events: [...], feeds: n, live: n}.
    Sorted by day, all-day first, then time. A feed with no usable cache adds nothing; days outside
    the refreshed WINDOW have no events."""
    state = state or state_dir()
    if end < start:
        start, end = end, start
    a, b = start.isoformat(), end.isoformat()
    feeds = urls(cfg)
    rows, live = [], 0
    for url in feeds:
        f = _cache(state) / f"{_key(url)}.json"
        try:
            got = json.loads(f.read_bytes())["rows"]
        except (OSError, ValueError, KeyError):
            continue
        live += 1
        rows += [r for r in got if a <= r["day"] <= b]
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r["day"], not r["all_day"], r["time"], r["title"])):
        k = (r["day"], r["uid"], r["time"], r["title"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return {"from": a, "to": b, "events": out, "feeds": len(feeds), "live": live}


def by_day(start: dt.date, end: dt.date, **kw) -> dict[str, list[dict]]:
    days: dict[str, list[dict]] = {}
    for r in events(start, end, **kw)["events"]:
        days.setdefault(r["day"], []).append(r)
    return days


def label(r: dict) -> str:
    """One dim line: '09:00 Alex / Armando' or 'all day  payday'."""
    when = r["time"] or ("all day" if r["all_day"] else "…")
    return f"{when} {r['title']}"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)   # its INFO line prints the secret address
    res = refresh()
    print(" ".join(f"{k}={v}" for k, v in res.items()) or "no calendar feeds configured")
    return 0


if __name__ == "__main__":
    sys.exit(main())
