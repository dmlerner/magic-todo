"""Offline alerts: log every spell the app was offline, judge each once a day (docs/offline-log.md).

The web app (web2/src/data/offlinelog.ts) records one "spell" each time its OfflineBar shows and
uploads it when back online (POST /api/offline-events). Here:

- `insert_events`: store a batch, idempotent on the device's `id` (a later upload of the same spell
  only fills in `ended` and the duration).
- `list_events`: newest first, with `analyze_now` (the "Analyze now" button shows until 7 days after the
  later of `created` and `touched_at`; a tap on it sets `touched_at`) and `analyzing`.
- `analyze_events` / `analyze_pending`: for each group of events close in time, gather server-side evidence
  (todo-server's journal, the requests the server saw in metrics.db, tailscale), ask a cheap `claude -p`
  (haiku, no tools) for {verdict: bug | not_bug | unclear, reason}, store it, and for a bug file one Pebble
  ticket "Offline alert: ..." in this project, or comment on an open one with the same cause.
- `start_analysis`: what POST /api/offline-events/{id}/analyze does: mark the row, run it in a thread.

By hand: `todo offline`, `todo offline analyze [ID | --pending]`. The daily timer runs `--pending`.
Everything that touches the outside (journalctl, tailscale, claude, pb) is injectable so tests never do.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

from .model import NotFound, TodoError

MODEL = "haiku"
KIND = "offline"               # the metrics row's kind
TIMEOUT = 150.0
KEEP = 200                     # events listed at most
BATCH_MAX = 50                 # events per upload
BUTTON_DAYS = 7                # "Analyze now" shows this long after created / the last tap
WINDOW_S = 120                 # evidence window: started - 2 min .. ended + 2 min
GROUP_S = 600                  # events started within 10 min of the previous one share one claude call
PENDING_OPEN_S = 3600          # an event with no end counts as over once it started this long ago
ANALYZING_STALE_S = 900        # an "analyzing" mark older than this is a dead run
JOURNAL_LINES = 40
VERDICTS = ("bug", "not_bug", "unclear")
TITLE = "Offline alert:"
ID_RE = re.compile(r"[A-Za-z0-9_-]{6,40}")
UNIT = "magic-todo.service"    # systemd/magic-todo.service: the JSON API and web app

SYSTEM = ("You judge whether one of Alex's to-do app 'offline' alerts was a bug in his own setup. "
          "Answer with one JSON object only: no preamble, no code fence.")

PROMPT = """Alex's to-do web app (on his phone or desktop) showed its Offline bar. Below are {n} such \
spell(s) the app logged (what the device saw) and what the server side saw in the same time (evidence, \
JSON). Decide for each spell: was it a bug?

Rules of thumb:
- not_bug: the phone had no network (navigator.onLine false), the app was in the background (visibility \
hidden) or the device slept, or a short blip while the server was deliberately restarted (a deploy: the \
journal shows the service stopping and starting).
- bug: the server was up and answering, the device reported itself online, other requests (this or other \
devices) got through in the same window but this device's requests failed; or the server was erroring, \
crashing or hanging (tracebacks, 5xx, no requests handled for a long stretch while running).
- bug, server too slow: no 5xx and no restart is NOT "healthy" if requests were slow. The app gives up on \
GET /tasks after 10 s and on other requests after 15 s, so look at server_requests.latency: p90_ms near or \
above 10000, any over_10s, or a longest_stall_s of 20 s or more means the server, not this device, made the \
request time out. Say so in the reason (with the numbers), title it as server slowness (e.g. "Server slow: \
requests took 30-90 s"), and give `same_as` an open ticket about server slowness rather than one about a \
device. A spell that lasts long after the server got fast again usually means the app went to the background \
(it does not poll while hidden).
- unclear: not enough evidence to say.
Keep each reason to one plain sentence for Alex that names the decisive fact.

Existing open Offline alert tickets (id and title); if a bug has the same cause as one, give its id in \
`same_as`, else null:
{tickets}

Spells and evidence (JSON):
{facts}

Answer exactly: {{"results": [{{"id": "<spell id>", "verdict": "bug|not_bug|unclear", "reason": "...", \
"title": "<for a bug: ticket title after 'Offline alert: ', under 80 characters, else null>", \
"same_as": "<ticket id or null>"}}]}}
"""


# --- time ----------------------------------------------------------------------------------------

def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _stamp(t: dt.datetime | None = None) -> str:
    return (t or _now()).astimezone().isoformat(timespec="seconds")


def parse_time(s) -> dt.datetime | None:
    """An ISO time as the browser's toISOString (`...Z`, milliseconds) or Python writes it, aware; None if unreadable."""
    if not s or not isinstance(s, str):
        return None
    try:
        t = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()


def _clean_time(s) -> str | None:
    t = parse_time(s)
    return t.astimezone().isoformat(timespec="milliseconds") if t else None


# --- storing -------------------------------------------------------------------------------------

def _detail(raw) -> dict:
    """What the device says about the spell, trimmed: short strings only, nothing from a query string."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
            out[str(k)[:40]] = v
        elif isinstance(v, str):
            out[str(k)[:40]] = v[:300]
    return out


def insert_events(store, device: str, events) -> dict:
    """Store uploaded spells. Each: {id, started, ended?, ...detail}. Idempotent: a known id only gets its
    `ended` (and duration) filled in. Returns {"accepted": [ids]}; a malformed event is skipped, listed in
    `rejected`. TodoError if `events` is not a list."""
    if not isinstance(events, list):
        raise TodoError("send events: a list of spells")
    accepted, rejected = [], []
    now = _stamp()
    with store.write() as conn:
        for e in events[:BATCH_MAX]:
            eid = e.get("id") if isinstance(e, dict) else None
            started, ended = (_clean_time(e.get("started")), _clean_time(e.get("ended"))) if isinstance(e, dict) else (None, None)
            if not isinstance(eid, str) or not ID_RE.fullmatch(eid) or not started:
                rejected.append(eid if isinstance(eid, str) else None)
                continue
            dur = (parse_time(ended) - parse_time(started)).total_seconds() if ended else None
            if dur is not None and dur < 0:
                ended, dur = None, None
            detail = _detail({k: v for k, v in e.items() if k not in ("id", "started", "ended", "device")})
            dev = str(e.get("device") or device or "")[:40]
            row = conn.execute("SELECT ended FROM offline_events WHERE id = ?", (eid,)).fetchone()
            if row is None:
                conn.execute("INSERT INTO offline_events (id, device, started, ended, duration_s, detail, created) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (eid, dev, started, ended, dur, json.dumps(detail, ensure_ascii=False, sort_keys=True), now))
            elif ended and not row["ended"]:
                conn.execute("UPDATE offline_events SET ended = ?, duration_s = ? WHERE id = ?", (ended, dur, eid))
            accepted.append(eid)
    return {"accepted": accepted, "rejected": rejected}


def _view(r, now: dt.datetime) -> dict:
    d = dict(r)
    d["detail"] = json.loads(d.get("detail") or "{}")
    base = max((t for t in (parse_time(d["created"]), parse_time(d.get("touched_at"))) if t), default=None)
    d["analyze_now"] = bool(base and now < base + dt.timedelta(days=BUTTON_DAYS))
    at = parse_time(d.get("analyzing_at"))
    d["analyzing"] = bool(at and (now - at).total_seconds() < ANALYZING_STALE_S)
    return d


def list_events(store, limit: int = 50, now: dt.datetime | None = None) -> dict:
    """{"events": [...]} newest first (by when the spell started), each with `analyze_now` and `analyzing`."""
    now = now or _now()
    with store._reader() as conn:
        rows = conn.execute("SELECT * FROM offline_events ORDER BY started DESC LIMIT ?",
                            (max(1, min(int(limit), KEEP)),)).fetchall()
    return {"events": [_view(r, now) for r in rows]}


def get_event(store, eid: str, now: dt.datetime | None = None) -> dict:
    with store._reader() as conn:
        r = conn.execute("SELECT * FROM offline_events WHERE id = ?", (eid,)).fetchone()
    if r is None:
        raise NotFound(f"no offline event {eid!r}")
    return _view(r, now or _now())


def resolve(store, word: str) -> str:
    """An event id from its full id or a unique prefix."""
    with store._reader() as conn:
        rows = [r[0] for r in conn.execute("SELECT id FROM offline_events WHERE id LIKE ? ESCAPE '\\' LIMIT 3",
                                           (word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",))]
    if word in rows:
        return word
    if not rows:
        raise NotFound(f"no offline event {word!r}")
    if len(rows) > 1:
        raise TodoError(f"{word!r} matches several offline events: use more of the id")
    return rows[0]


# --- evidence ------------------------------------------------------------------------------------

def window(ev: dict) -> tuple[dt.datetime, dt.datetime]:
    a = parse_time(ev["started"]) or _now()
    b = parse_time(ev.get("ended")) or a + dt.timedelta(seconds=60)
    pad = dt.timedelta(seconds=WINDOW_S)
    return a - pad, b + pad


def _run(cmd: list[str], timeout: float = 20.0) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return (p.stdout or p.stderr or "").strip()


_MARKERS = re.compile(r"Started|Starting|Stopping|Stopped|Main process exited|Scheduled restart|Failed|"
                      r"Traceback|Error|ERROR|Exception|Killed|oom", re.I)


def journal_evidence(ev: dict) -> dict:
    """todo-server's journal in the window: was it running, restarted (a deploy), erroring."""
    a, b = window(ev)
    fmt = lambda t: t.astimezone().strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    out = _run(["journalctl", "--user", "-u", UNIT, "--since", fmt(a), "--until", fmt(b), "--no-pager", "-o", "short-iso"])
    lines = [x for x in out.splitlines() if x and not x.startswith("-- ")]
    marks = [x for x in lines if _MARKERS.search(x)]
    # keep the marker lines, then the rest up to the cap
    keep = marks[:JOURNAL_LINES] + [x for x in lines if x not in marks][:max(0, JOURNAL_LINES - len(marks))]
    restarted = any(re.search(r"Stopping|Stopped|Started|Scheduled restart", x) for x in marks)
    return {"unit": UNIT, "lines_in_window": len(lines), "restart_seen": restarted,
            "lines": [x[:240] for x in keep[:JOURNAL_LINES]]}


def requests_evidence(ev: dict, path: Path | None = None) -> dict:
    """The API requests the server logged (metrics.db) in the window: did it see any, from whom, did they fail?
    The app's own offline-event uploads are left out."""
    from . import metrics
    a, b = window(ev)
    lo, hi = _stamp(a), _stamp(b)
    q = ("SELECT device, COUNT(*) AS n, SUM(status >= 500) AS errors_5xx, SUM(status BETWEEN 400 AND 499) AS errors_4xx, "
         "ROUND(MAX(ms)) AS max_ms FROM http WHERE ts >= ? AND ts <= ? AND path LIKE '/api/%' "
         "AND path NOT LIKE '/api/offline-events%' GROUP BY device ORDER BY n DESC")
    con = metrics.connect(path)
    rows = [dict(r) for r in con.execute(q, (lo, hi))]
    reqs = con.execute("SELECT ts, ms, method, path, device FROM http WHERE ts >= ? AND ts <= ? AND path LIKE '/api/%' "
                       "AND path NOT LIKE '/api/offline-events%' AND path != '/api/events'", (lo, hi)).fetchall()
    return {"window": [lo, hi], "by_device": rows, "total": sum(r["n"] for r in rows),
            "same_device": next((r for r in rows if r["device"] == ev.get("device")), None),
            "latency": latency(reqs)}


SLOW_MS = 10_000   # the app's GET /tasks gives up after 10 s, other requests after 15 s (web2/src/data/*.ts)


def latency(reqs) -> dict:
    """How fast the server answered everyone in the window (todo z2u09l): with no 5xx and no restart a
    server busy for 30-90 s per request still looked "healthy", and the alerts were filed as client bugs.
    `reqs`: (ts at completion, ms, method, path, device). `longest_stall_s`: the longest stretch in which
    no request finished although one was in flight the whole time (a stall, not just a quiet spell)."""
    done = []
    for ts, ms, method, p, device in reqs:
        end = parse_time(ts)
        if end is not None and ms is not None:
            done.append((end, end - dt.timedelta(milliseconds=ms), ms, f"{method} {p}", device))
    if not done:
        return {"n": 0}
    done.sort(key=lambda x: x[0])
    ms = sorted(x[2] for x in done)
    pct = lambda q: round(ms[min(len(ms) - 1, int(q * len(ms)))])  # noqa: E731
    stall, stall_at = 0.0, None
    for (a, *_), (b, *_) in zip(done, done[1:]):
        gap = (b - a).total_seconds()
        if gap > stall and any(s < a and e >= b for e, s, *_ in done):
            stall, stall_at = gap, a
    slowest = sorted(done, key=lambda x: -x[2])[:5]
    return {"n": len(done), "p50_ms": pct(0.5), "p90_ms": pct(0.9), "max_ms": round(ms[-1]),
            "over_10s": sum(m >= SLOW_MS for m in ms),
            "longest_stall_s": round(stall), "stall_from": _stamp(stall_at) if stall_at else None,
            "slowest": [{"at": _stamp(e), "ms": round(m), "req": r, "device": d} for e, _s, m, r, d in slowest]}


def tailscale_evidence(ev: dict) -> dict:
    """tailscale's state now (cheap, not history): whether the node is up and which peers are online."""
    exe = shutil.which("tailscale") or "/snap/bin/tailscale"
    out = _run([exe, "status"], timeout=8)
    return {"now": True, "status": out.splitlines()[:15]}


COLLECTORS = {"server_journal": journal_evidence, "server_requests": requests_evidence, "tailscale": tailscale_evidence}


def evidence(ev: dict, collectors: dict | None = None) -> dict:
    """Every collector's answer, or {"error": ...} for one that failed: a missing journal is not a reason to skip."""
    out = {}
    for name, f in (collectors or COLLECTORS).items():
        try:
            out[name] = f(ev)
        except Exception as e:   # noqa: BLE001 - evidence is best effort
            out[name] = {"error": f"{type(e).__name__}: {e}"[:200]}
    return out


# --- tickets -------------------------------------------------------------------------------------

def _pb(*args):
    from . import pebble
    from .store import MAIN_ROOT
    return pebble.run_pb(MAIN_ROOT, *args)


def open_tickets() -> list[dict]:
    """The open "Offline alert:" tickets of this project (id, title)."""
    rows = _pb("list", "--status", "open", "--all") or []
    return [{"id": t["id"], "title": t["title"]} for t in rows if str(t.get("title", "")).startswith(TITLE)]


def file_ticket(title: str, description: str) -> str:
    out = _pb("create", "--type", "bug", "--priority", "3", f"--description={description}", "--", f"{TITLE} {title}")
    tid = (out or {}).get("id")
    if not tid:
        raise TodoError(f"pb create gave no id ({out!r})")
    return tid


def comment_ticket(tid: str, text: str) -> None:
    _pb("comments", "add", tid, text)


# --- the judgment --------------------------------------------------------------------------------

def _ask(prompt: str) -> dict:
    from . import route
    return route.ask(prompt, MODEL, KIND, system=SYSTEM, timeout=TIMEOUT)


def _hold() -> str | None:
    from . import quota
    return quota.managed_hold()


def parse_answer(text: str, ids: list[str]) -> dict[str, dict]:
    """The model's text -> {event id: {verdict, reason, title, same_as}} for the ids asked about. ValueError if unreadable."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError(f"no JSON in the answer: {(text or '')[:200]!r}")
    results = json.loads(m.group(0)).get("results")
    if not isinstance(results, list):
        raise ValueError("no results list")
    out = {}
    for r in results:
        if not isinstance(r, dict) or r.get("id") not in ids:
            continue
        v = str(r.get("verdict") or "").strip().lower().replace("-", "_").replace(" ", "_")
        if v not in VERDICTS:
            continue
        out[r["id"]] = {"verdict": v, "reason": str(r.get("reason") or "").strip()[:400],
                        "title": (str(r.get("title")).strip()[:100] if r.get("title") else None),
                        "same_as": (str(r.get("same_as")).strip() if r.get("same_as") else None)}
    missing = [i for i in ids if i not in out]
    if missing:
        raise ValueError(f"no usable verdict for {missing}")
    return out


def _ticket_text(events: list[dict], judged: dict, ev_by_id: dict) -> str:
    lines = ["Filed by the daily offline-alert analysis (docs/offline-log.md). The app showed its Offline bar and "
             "the server-side evidence points at a bug.", ""]
    for e in events:
        j = judged[e["id"]]
        d = e["detail"]
        lines.append(f"- {e['id']} on {e['device']}: {e['started']} for "
                     f"{'%.0f s' % e['duration_s'] if e.get('duration_s') is not None else 'an unknown time'}, "
                     f"{d.get('failure', '?')} on {d.get('method', '?')} {d.get('path', '?')} "
                     f"(online={d.get('online')}, {d.get('visibility')}, build {d.get('build')}). {j['reason']}")
    lines += ["", "Evidence: " + json.dumps(ev_by_id, ensure_ascii=False)[:3000]]
    return "\n".join(lines)


def analyze_group(store, ids: list[str], *, ask=None, hold=None, collectors: dict | None = None,
                  tickets=None, file=None, comment=None) -> dict:
    """Judge these events in one claude call and store the verdicts; file or comment a ticket for bugs.
    Returns {"status": "done" | "held" | "error", ...}. A held or failed run leaves the events unanalyzed."""
    events = [get_event(store, i) for i in ids]
    try:
        why = (hold or _hold)()
        if why:
            raise _Held(why)
        ev_by_id = {e["id"]: evidence(e, collectors) for e in events}
        existing = (tickets or open_tickets)()
        facts = [{"id": e["id"], "device": e["device"], "started": e["started"], "ended": e["ended"],
                  "duration_s": e["duration_s"], "device_says": e["detail"], "server_evidence": ev_by_id[e["id"]]}
                 for e in events]
        prompt = PROMPT.format(n=len(events), facts=json.dumps(facts, ensure_ascii=False, indent=1),
                               tickets="\n".join(f"{t['id']}  {t['title']}" for t in existing) or "(none)")
        judged = parse_answer((ask or _ask)(prompt)["text"], ids)
    except _Held as h:
        _finish(store, ids, None, f"held: {h}")
        return {"status": "held", "why": str(h)}
    except Exception as e:   # noqa: BLE001 - a failed analysis keeps the events for the next run
        _finish(store, ids, None, f"analysis failed: {e}"[:300])
        return {"status": "error", "why": str(e)}
    ticket = None
    bugs = [e for e in events if judged[e["id"]]["verdict"] == "bug"]
    if bugs:
        try:
            ticket = _ticket_for(bugs, judged, ev_by_id, existing, file or file_ticket, comment or comment_ticket)
        except Exception as e:   # noqa: BLE001 - verdicts are kept; the ticket is retried by re-analysing
            for b in bugs:
                judged[b["id"]]["reason"] += f" (ticket not filed: {e})"[:200]
    for e in events:
        j = judged[e["id"]]
        _finish(store, [e["id"]], j["verdict"], j["reason"], ticket if j["verdict"] == "bug" else None)
    return {"status": "done", "verdicts": {i: j["verdict"] for i, j in judged.items()}, "ticket": ticket}


class _Held(Exception):
    pass


def _ticket_for(bugs, judged, ev_by_id, existing, file, comment) -> str:
    first = judged[bugs[0]["id"]]
    known = {t["id"] for t in existing}
    same = next((judged[b["id"]]["same_as"] for b in bugs if judged[b["id"]]["same_as"] in known), None)
    text = _ticket_text(bugs, judged, ev_by_id)
    if same:
        comment(same, text)
        return same
    return file(first["title"] or first["reason"][:80] or "offline spell", text)


def _finish(store, ids, verdict, reason, ticket=None) -> None:
    now = _stamp()
    with store.write() as conn:
        for i in ids:
            if verdict:
                conn.execute("UPDATE offline_events SET verdict = ?, reason = ?, analyzed_at = ?, analyzing_at = NULL, "
                             "ticket = ? WHERE id = ?", (verdict, reason, now, ticket, i))
            else:   # not judged: keep any earlier verdict, say why in `reason` only when there is none
                conn.execute("UPDATE offline_events SET analyzing_at = NULL, reason = CASE WHEN verdict IS NULL THEN ? "
                             "ELSE reason END WHERE id = ?", (reason, i))


# --- what to analyze -----------------------------------------------------------------------------

def pending_ids(store, now: dt.datetime | None = None) -> list[str]:
    """Un-analyzed events that have ended, or started over an hour ago, oldest first; not those being analyzed now."""
    now = now or _now()
    with store._reader() as conn:
        rows = conn.execute("SELECT * FROM offline_events WHERE verdict IS NULL ORDER BY started").fetchall()
    out = []
    for r in rows:
        v = _view(r, now)
        if v["analyzing"]:
            continue
        s = parse_time(v["started"])
        if v["ended"] or (s and (now - s).total_seconds() > PENDING_OPEN_S):
            out.append(v["id"])
    return out


def groups(store, ids: list[str]) -> list[list[str]]:
    """Ids in time order, a new group whenever the next starts more than GROUP_S after the previous one started."""
    ev = sorted((get_event(store, i) for i in ids), key=lambda e: e["started"])
    out: list[list[str]] = []
    last = None
    for e in ev:
        t = parse_time(e["started"])
        if out and last and t and (t - last).total_seconds() <= GROUP_S:
            out[-1].append(e["id"])
        else:
            out.append([e["id"]])
        last = t
    return out


def _mark(store, ids: list[str]) -> None:
    with store.write() as conn:
        for i in ids:
            conn.execute("UPDATE offline_events SET analyzing_at = ? WHERE id = ?", (_stamp(), i))


def analyze_events(store, ids: list[str], **kw) -> list[dict]:
    """Analyze these events now, in groups (one claude call each). One result per group."""
    return [_with(store, g, kw) for g in groups(store, ids)]


def _with(store, g, kw):
    _mark(store, g)
    return {"ids": g, **analyze_group(store, g, **kw)}


def analyze_pending(store, **kw) -> list[dict]:
    return analyze_events(store, pending_ids(store), **kw)


def start_analysis(store, eid: str, spawn=None, **kw) -> dict:
    """The Analyze now tap: re-arm the button for 7 days, mark the row "analyzing" and run the analysis in a
    background thread. Returns the row at once. A row already being analyzed is not started twice."""
    cur = get_event(store, eid)
    with store.write() as conn:
        conn.execute("UPDATE offline_events SET touched_at = ? WHERE id = ?", (_stamp(), eid))
    if not cur["analyzing"]:
        _mark(store, [eid])
        run = lambda: analyze_group(store, [eid], **kw)  # noqa: E731
        if spawn:
            spawn(run)
        else:
            threading.Thread(target=_guard(run), name=f"offline-{eid}", daemon=True).start()
    return get_event(store, eid)


def _guard(f):
    def go():
        with contextlib.suppress(Exception):
            f()
    return go


# --- text for the CLI ----------------------------------------------------------------------------

def line(e: dict) -> str:
    when = (e["started"] or "")[:16].replace("T", " ")
    dur = "open" if e["duration_s"] is None else (f"{e['duration_s']:.0f}s" if e["duration_s"] < 120 else f"{e['duration_s'] / 60:.0f}m")
    state = "analyzing" if e["analyzing"] else (e["verdict"] or "not analyzed")
    return (f"{e['id']}  {when}  {dur:>5}  {e['device'] or '?':<12} {e['detail'].get('failure', '?'):<10} {state}"
            + (f"  {e['reason']}" if e["reason"] else "") + (f"  [{e['ticket']}]" if e["ticket"] else ""))
