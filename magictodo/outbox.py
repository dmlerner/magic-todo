"""The Outbox: what unattended Claude sessions did outside this machine (MTD-f8eig1).

    GET /api/outbox?limit=200    newest first; each entry has time, kind, job, title, detail, ok, source

Sources, each read when asked and never written here:
- the gmail guard log (`~/.local/state/gmail-guard/gmail-guard.jsonl`, MAGICTODO_GMAIL_LOG; moved out of the
  private data dir 2026-11-19 so a sandboxed job can append to it, MTD-ehf7n6):
  `sent` and `held` mails, and `refused` ones (kind `refused`)
- Gmail Sent, for a send that bypassed the guard: a message in the last SENT_DAYS days that is not in the
  guard log and was sent while a run (a job's, or a task given to Claude) was live, shown against that run
  (Alex's own mail, sent when nothing ran, is left out). Read through the spam project's Gmail token in
  a subprocess, cached SENT_CACHE_S; if that fails the Outbox still lists the other sources and says so
- the webdrive page log (`~/.local/share/magic-todo/webdrive-pages.jsonl`, MAGICTODO_WEBDRIVE_LOG): kind
  `page`; a page the money-site check refused is kind `refused`
- faxes (`~/.local/state/magic-todo/faxes.jsonl`, MAGICTODO_FAX_LOG, one line per submitted fax, written by
  the fax skill): kind `fax`
- tickets filed: kind `ticket`. A runner run records the tickets created during it (2c, `tickets` on the
  run, including an Ask Alex ticket the runner filed itself); for other runs, Pebble tickets created
  while a job's run was live, in the job's tickets project (its cwd when none is set), read from
  `.pebble/issues.jsonl` (pebble.log_events).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from . import jobs, pebble
from .store import Store, fetch_all

SENT_DAYS = 7
SENT_CACHE_S = 120
SENT_MAX = 100
SPAM = Path.home() / "gdrive/life/devtools/spam"
GMAIL_LOG = Path.home() / ".local/state/gmail-guard/gmail-guard.jsonl"   # the gmail skill's default
LOOKBACK_DAYS = 30
SLACK_S = 30      # a send is matched to a run that began up to this long before / ended up to this long before it

_FETCH = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from gmail_auth import get_service
svc = get_service()
known = set(json.loads(sys.argv[2]))
out = []
r = svc.users().messages().list(userId="me", q=sys.argv[3], maxResults=int(sys.argv[4])).execute()
for m in r.get("messages", []):
    if m["id"] in known:
        continue
    g = svc.users().messages().get(userId="me", id=m["id"], format="metadata",
                                   metadataHeaders=["To", "Cc", "Subject"]).execute()
    h = {x["name"].lower(): x["value"] for x in g["payload"]["headers"]}
    out.append({"id": m["id"], "ms": int(g["internalDate"]), "to": h.get("to", ""), "cc": h.get("cc", ""),
                "subject": h.get("subject", "")})
print(json.dumps(out))
"""


def data_dir() -> Path:
    return Path.home() / ".local/share/magic-todo"


def _path(env: str, default: Path) -> Path:
    return Path(os.environ.get(env) or default)


def _jsonl(p: Path) -> list[dict]:
    out = []
    try:
        for ln in p.read_text().splitlines():
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
    except OSError:
        pass
    return out


def local(s: str | None) -> dt.datetime | None:
    """An ISO time as an aware local datetime (naive ones are local already)."""
    try:
        t = dt.datetime.fromisoformat(str(s))
    except ValueError:
        return None
    return t.astimezone() if t.tzinfo else t.astimezone()


def iso(t: dt.datetime) -> str:
    return t.astimezone().isoformat(timespec="seconds")


# --- which run was live ---------------------------------------------------------------

def run_windows(store: Store) -> list[dict]:
    """[{who, job, start, end}] for every recorded run: a job's, or a task given to Claude."""
    now = dt.datetime.now().astimezone()
    out = []
    with store._reader() as conn:
        rows = fetch_all(conn, "SELECT key, task, job, started, finished, body FROM runs")
    for r in rows:
        starts = []
        try:
            starts = json.loads(r["body"]).get("starts") or []
        except ValueError:
            pass
        first = local(starts[0] if starts else r["started"])
        if not first:
            continue
        out.append({"who": r["job"] or f"task {r['task']}", "job": r["job"], "key": r["key"], "start": first,
                    "end": local(r["finished"]) or now})
    return out


def live_at(windows: list[dict], t: dt.datetime) -> list[dict]:
    lo = dt.timedelta(seconds=SLACK_S)
    return [w for w in windows if w["start"] - lo <= t <= w["end"] + lo]


# --- sources --------------------------------------------------------------------------

def guard_entries(since: dt.datetime) -> tuple[list[dict], set[str]]:
    out, ids = [], set()
    for e in _jsonl(_path("MAGICTODO_GMAIL_LOG", GMAIL_LOG)):
        t = local(e.get("time"))
        if not t:
            continue
        if e.get("id"):
            ids.add(e["id"])
        if t < since:
            continue
        action, to = e.get("action"), ", ".join(e.get("to") or [])
        kind = "refused" if action == "refused" else "mail"
        verb = {"sent": "Sent", "held": "Held (draft, not sent)", "refused": "Refused"}.get(action, str(action))
        out.append({"time": iso(t), "kind": kind, "job": e.get("job"), "ok": action == "sent",
                    "title": f"{verb} mail to {to}", "detail": e.get("subject") or "", "reason": e.get("reason") or "",
                    "source": "gmail guard log"})
    return out, ids


def page_entries(since: dt.datetime) -> list[dict]:
    out = []
    for e in _jsonl(_path("MAGICTODO_WEBDRIVE_LOG", data_dir() / "webdrive-pages.jsonl")):
        t = local(e.get("time"))
        if not t or t < since:
            continue
        ok = e.get("allowed", True)
        out.append({"time": iso(t), "kind": "page" if ok else "refused", "job": e.get("job"), "ok": ok,
                    "title": f"{'Opened' if ok else 'Refused'} {e.get('url') or e.get('host')}"
                             + (" (money site)" if e.get("money") else ""),
                    "detail": e.get("cmd") or "", "reason": e.get("reason") or "", "source": "webdrive page log"})
    return out


# Outside the private data dir: a sandboxed fax job appends to it (sandbox.FAX_LOG, MTD-oqe1wc).
FAX_LOG = Path.home() / ".local/state/magic-todo/faxes.jsonl"


def fax_entries(since: dt.datetime) -> list[dict]:
    out = []
    for e in _jsonl(_path("MAGICTODO_FAX_LOG", FAX_LOG)):
        t = local(e.get("time"))
        if t and t >= since:
            out.append({"time": iso(t), "kind": "fax", "job": e.get("job"), "ok": True,
                        "title": f"Faxed {e.get('to') or '?'}", "detail": e.get("file") or e.get("subject") or "",
                        "reason": "", "source": "fax log"})
    return out


def ticket_entries(store: Store, windows: list[dict], since: dt.datetime) -> list[dict]:
    """Tickets filed by jobs. A run of the runner (2c) records the tickets created during it
    (`tickets` on the run): those are used as they are. Other runs (external jobs' reports, runs
    from before 2c) fall back to the time match: created in the job's tickets project (its cwd
    when unset) while one of its runs was live."""
    out = []
    recorded: set[tuple[str, str]] = set()
    with store._reader() as conn:
        rows = conn.execute("SELECT job, finished, body FROM runs WHERE job IS NOT NULL AND body LIKE '%\"tickets\"%'").fetchall()
    for row in rows:
        try:
            r = json.loads(row["body"])
        except ValueError:
            continue
        for tk in r.get("tickets") or []:
            recorded.add((row["job"], tk.get("id")))
            t = local(r.get("finished")) or local((r.get("starts") or [r.get("at")])[0])
            if t and t >= since:
                out.append({"time": iso(t), "kind": "ticket", "job": row["job"], "ok": True,
                            "title": f"Filed {tk.get('id')}", "detail": tk.get("title") or "",
                            "reason": "filed by the runner (no ticket from the session)" if tk.get("by_runner") else "",
                            "source": "the run"})
    for j in jobs.listing(store, include_retired=True):
        mine = [w for w in windows if w["job"] == j["name"]]
        if not mine:
            continue
        for e in pebble.log_events(j.get("tickets") or j["cwd"]):
            if e["type"] != "create" or (j["name"], e["id"]) in recorded:
                continue
            t = e["time"]
            if t >= since and live_at(mine, t):
                out.append({"time": iso(t), "kind": "ticket", "job": j["name"], "ok": True,
                            "title": f"Filed {e['id']}", "detail": e["data"].get("title") or "", "reason": "",
                            "source": "Pebble"})
    return out


class SentCache:
    """Gmail Sent metadata, fetched by a subprocess at most every SENT_CACHE_S and never in a request."""

    def __init__(self) -> None:
        self.msgs: dict[str, dict] = {}
        self.at = 0.0
        self.error: str | None = None
        self.busy = False
        self.lock = threading.Lock()

    def refresh(self) -> None:
        try:
            r = subprocess.run([str(SPAM / "venv/bin/python"), "-I", "-c", _FETCH, str(SPAM),
                                json.dumps(list(self.msgs)), f"in:sent newer_than:{SENT_DAYS}d", str(SENT_MAX)],
                               capture_output=True, text=True, timeout=120)
            if r.returncode:
                raise RuntimeError((r.stderr.strip().splitlines() or ["gmail failed"])[-1])
            with self.lock:
                for m in json.loads(r.stdout):
                    self.msgs[m["id"]] = m
                self.error = None
        except Exception as e:  # noqa: BLE001  the Outbox must still show the other sources
            self.error = f"Gmail Sent unavailable: {e}"
        finally:
            self.at = time.time()
            self.busy = False

    def get(self) -> list[dict]:
        if not self.busy and time.time() - self.at > SENT_CACHE_S:
            self.busy = True
            if self.at == 0.0:
                self.refresh()          # the first call waits, so the first look is complete
            else:
                threading.Thread(target=self.refresh, daemon=True).start()
        with self.lock:
            return list(self.msgs.values())


def sent_entries(cache: SentCache, windows: list[dict], logged: set[str], since: dt.datetime) -> list[dict]:
    out = []
    for m in cache.get():
        t = dt.datetime.fromtimestamp(m["ms"] / 1000).astimezone()
        if m["id"] in logged or t < since:
            continue
        live = live_at(windows, t)
        if not live:
            continue    # Alex's own mail
        who = sorted({w["who"] for w in live})
        out.append({"time": iso(t), "kind": "mail", "job": who[0] if len(who) == 1 else None, "ok": True,
                    "title": f"Sent mail to {m['to']}" + (f" (cc {m['cc']})" if m["cc"] else ""),
                    "detail": m["subject"], "reason": "not in the guard log: it did not go through the gmail command"
                    + (f"; live then: {', '.join(who)}" if len(who) > 1 else ""),
                    "source": "Gmail Sent"})
    return out


def build(store: Store, cache: SentCache | None, limit: int = 200) -> dict[str, Any]:
    since = dt.datetime.now().astimezone() - dt.timedelta(days=LOOKBACK_DAYS)
    windows = run_windows(store)
    entries, logged = guard_entries(since)
    entries += page_entries(since) + fax_entries(since) + ticket_entries(store, windows, since)
    errors = []
    if cache is not None:
        entries += sent_entries(cache, windows, logged, since)
        if cache.error:
            errors.append(cache.error)
    entries.sort(key=lambda e: e["time"], reverse=True)
    return {"entries": entries[:max(1, min(limit, 1000))], "errors": errors}


def register(app: FastAPI, store: Store) -> None:
    cache = SentCache() if not os.environ.get("MAGICTODO_OUTBOX_NO_GMAIL") else None
    if cache:
        cache.busy = True
        threading.Thread(target=cache.refresh, daemon=True).start()   # warm, so the first look is not slow

    @app.get("/api/outbox")
    def outbox(limit: int = 200):
        """What unattended sessions did outside this machine, newest first."""
        return build(store, cache, limit)
