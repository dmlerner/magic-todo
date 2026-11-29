"""Metrics: where the Claude quota goes and how Alex uses the app (todo v9wm).

One SQLite database of its own, `~/.local/share/magic-todo/metrics.db` (MAGICTODO_METRICS overrides;
otherwise under MAGICTODO_STATE), kept apart from the task store: it is append-only, written from
many processes (the server, the poller, every run's unit, todo-nl), never exported to Drive (borg
backs ~/.local/share up nightly), and a failure to write it never fails what is being measured.
Storage is cheap: rows keep the raw numbers (and each session's whole final `result` event) so
later questions can be answered without re-instrumenting.

Tables
  claude_calls  one row per `claude -p` process: kind (run, reply, status, sendback, route, bill,
                coord-review, coord-replay, nl; a job's are job-run, job-reply, job-status), the run key / task / job it served, the folder and
                project, the model asked for and the models used (subagents included), tokens
                (input, output, thinking, cache read and write), API-equivalent cost, wall and API
                time, turns, peak and final context of the main thread, compactions (with the tokens
                before each), subagents (type, model, what for, their tool calls and output tokens),
                tool-call counts, the 7-day plan usage at start and end, the outcome, the log stem.
  http          one row per request the server answered: method, route template, path, status,
                milliseconds, bytes, client, device class, source header.
  app_events    what the app reports about itself (POST /api/metrics): screen views and the like,
                with the device and a JSON payload.

`todo metrics` (cli.py) reports from it; `todo metrics backfill` loads the run logs written before
this existed (dispatch/logs/*.jsonl). README "Metrics" has the queries.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import re
import sqlite3
import sys
import threading
from collections import Counter
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS claude_calls (
    id INTEGER PRIMARY KEY,
    started TEXT, ended TEXT,
    kind TEXT, key TEXT, task TEXT, job TEXT, turn INTEGER, attempt INTEGER,
    cwd TEXT, project TEXT,
    model TEXT,            -- asked for (--model), NULL = claude's default
    main_model TEXT,       -- what the main thread actually ran on
    session_id TEXT, resumed INTEGER,
    rc INTEGER, ok INTEGER, subtype TEXT, status TEXT, error TEXT,
    duration_ms INTEGER, duration_api_ms INTEGER, num_turns INTEGER,
    cost_usd REAL,         -- this call's own API-equivalent list price; the plan bills quota, but in proportion
    session_cost_usd REAL, -- what claude reported (total_cost_usd): the whole session's running total when resumed
    input_tokens INTEGER, output_tokens INTEGER, thinking_tokens INTEGER,
    cache_read_tokens INTEGER, cache_write_tokens INTEGER,
    peak_context INTEGER, final_context INTEGER, context_window INTEGER,
    compactions INTEGER, compact_pre_tokens TEXT,
    subagents INTEGER, subagent_detail TEXT,
    tool_calls INTEGER, tools TEXT,
    assistant_messages INTEGER,
    used7d_start REAL, used7d_end REAL,
    prompt_chars INTEGER, result_chars INTEGER,
    compact_window INTEGER,
    log_stem TEXT UNIQUE,
    model_usage TEXT, result_event TEXT, extra TEXT
);
CREATE INDEX IF NOT EXISTS claude_calls_started ON claude_calls(started);
CREATE INDEX IF NOT EXISTS claude_calls_task ON claude_calls(task);
CREATE TABLE IF NOT EXISTS http (
    id INTEGER PRIMARY KEY,
    ts TEXT, method TEXT, route TEXT, path TEXT, status INTEGER, ms REAL, bytes INTEGER,
    client TEXT, device TEXT, source TEXT, user_agent TEXT, op TEXT
);
CREATE INDEX IF NOT EXISTS http_ts ON http(ts);
CREATE TABLE IF NOT EXISTS http_daily (   -- prune_http: http rows older than the retention, as daily counts
    day TEXT NOT NULL, method TEXT NOT NULL, route TEXT NOT NULL, status INTEGER NOT NULL,
    source TEXT NOT NULL, n INTEGER NOT NULL, total_ms REAL NOT NULL, total_bytes INTEGER NOT NULL,
    PRIMARY KEY (day, method, route, status, source)
);
CREATE TABLE IF NOT EXISTS app_events (
    id INTEGER PRIMARY KEY,
    ts TEXT, client_ts TEXT, device TEXT, kind TEXT, name TEXT, data TEXT
);
CREATE INDEX IF NOT EXISTS app_events_ts ON app_events(ts);
CREATE TABLE IF NOT EXISTS billed_projects (   -- billing.py: scratch/<id> -> the project it was for
    folder TEXT PRIMARY KEY, project TEXT NOT NULL, how TEXT NOT NULL, at TEXT
);
"""

UNSORTED = "one-offs (unsorted)"
# The project a claude_calls row is billed to: a scratch folder's billed_projects row (billing.py),
# else where it ran; calls with no folder are routing (route.py) and billing (billing.py) asks.
BILLED = ("COALESCE((SELECT b.project FROM billed_projects b WHERE b.folder = claude_calls.project), "
          f"CASE WHEN claude_calls.project LIKE 'scratch/%' THEN '{UNSORTED}' ELSE claude_calls.project END, "
          "CASE WHEN claude_calls.kind = 'bill' THEN '(billing)' ELSE '(routing)' END)")

def call_costs(since: dt.datetime, path: Path | None = None, cols: str = "") -> list[dict]:
    """claude_calls rows started since `since`, each with `usd`: the call's own API-equivalent cost (cost_usd,
    which record_call stores per call, MTD-k75sc1). `cols`: extra SELECT expressions. Used by the usage
    meter's app share and quota.py."""
    lo = since.astimezone().isoformat(timespec="seconds")
    return [{**dict(r), "usd": float(r["cost_usd"] or 0)} for r in connect(path).execute(
        f"SELECT started, session_id, resumed, cost_usd{', ' + cols if cols else ''} FROM claude_calls "
        "WHERE cost_usd IS NOT NULL AND started >= ? ORDER BY started", (lo,))]


# The calls runner.stream_claude records under a run key, which it also adds into the run's api_equiv_usd
# (merge_turns, the reply turn). The coordinator's calls (coord-review, coord-replay) carry the key too but
# were never part of the run's total.
RUN_KINDS = ("run", "reply", "status", "sendback", "job-run", "job-reply", "job-status", "job-sendback")


def run_costs(path: Path | None = None) -> dict[str, float]:
    """{run key: summed own cost (cost_usd) of the runner's calls for it}: what each run's api_equiv_usd should
    be. Keys with no costed call are left out. Used by Store.repair_run_costs (MTD-ngj6kn)."""
    q = ",".join("?" * len(RUN_KINDS))
    return {r[0]: float(r[1]) for r in connect(path).execute(
        f"SELECT key, sum(cost_usd) FROM claude_calls WHERE key IS NOT NULL AND cost_usd IS NOT NULL "
        f"AND kind IN ({q}) GROUP BY key", RUN_KINDS)}


# --- a resumed session's own cost (MTD-k75sc1) ---------------------------------------
# On --resume, claude's result event reports total_cost_usd and modelUsage for the whole session so far, not
# for this process. record_call stores the reported total in session_cost_usd and the call's own share in
# cost_usd and model_usage: the increase over the session's previous row, or, with no earlier row (or a total
# that went down), an estimate from this process's own tokens (extra.cost_estimated).

_MU_KEEP = ("contextWindow", "maxOutputTokens")   # modelUsage fields that are limits, not amounts


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _mu_map(mu: dict | None, f) -> dict:
    """modelUsage with every amount replaced by f(name, field, value); models left with nothing are dropped."""
    out = {}
    for name, m in (mu or {}).items():
        if not isinstance(m, dict):
            continue
        d = {k: (f(name, k, v) if _num(v) and k not in _MU_KEEP else v) for k, v in m.items()}
        if any(_num(v) and v > 0 for k, v in d.items() if k not in _MU_KEEP):
            out[name] = d
    return out


def _amount(v: float, like) -> float | int:
    return int(round(v)) if isinstance(like, int) else round(v, 9)


def own_share(total: float | None, mu: dict | None, prev: tuple | None, est: float) -> tuple:
    """(own cost, own modelUsage, estimated) of a resumed call whose result reported the session's `total` and
    `mu`. `prev`: (total, modelUsage or None) of the session's previous call, or None; `est`: this process's
    own cost estimated from its tokens."""
    if total is None:
        return None, mu, False
    if prev is not None and prev[0] is not None and total >= prev[0] - 1e-9:
        own = max(0.0, round(total - prev[0], 9))
        if prev[1] is not None:
            pm = prev[1]
            return own, _mu_map(mu, lambda n, k, v: _amount(max(0, v - ((pm.get(n) or {}).get(k) or 0)), v)), False
    else:
        own = min(total, max(0.0, est))
    f = own / total if total else 0.0
    return own, _mu_map(mu, lambda n, k, v: _amount(v * f, v)), prev is None or prev[0] is None or total < prev[0] - 1e-9


def _session_before(c: sqlite3.Connection, sid: str, started: str) -> tuple | None:
    """(reported total, reported modelUsage or None) of the session's last call that started before `started`."""
    r = c.execute("SELECT COALESCE(session_cost_usd, cost_usd) AS total, resumed, model_usage, result_event "
                  "FROM claude_calls WHERE session_id = ? AND started < ? "
                  "AND COALESCE(session_cost_usd, cost_usd) IS NOT NULL ORDER BY started DESC LIMIT 1",
                  (sid, started)).fetchone()
    if r is None:
        return None
    try:
        mu = (json.loads(r["result_event"] or "{}") or {}).get("modelUsage")
        if mu is None and not r["resumed"]:
            mu = json.loads(r["model_usage"] or "null")   # a fresh call's own modelUsage is the session's
    except ValueError:
        mu = None
    return float(r["total"]), mu


def _row_est(r) -> float:
    """A stored row's own cost from its own tokens (the result event's usage is this process's alone)."""
    return est_cost(r["main_model"] or r["model"], {
        "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"],
        "cache_read_input_tokens": r["cache_read_tokens"], "cache_creation_input_tokens": r["cache_write_tokens"]})


def repair_costs(c: sqlite3.Connection) -> int:
    """Rows written before session_cost_usd existed: keep the reported figure there and turn a resumed call's
    cost_usd and model_usage into its own share (own_share). Oldest first, so each row's previous call is
    already done. Idempotent (only rows with session_cost_usd unset). Returns the resumed rows changed."""
    fixed = 0
    rows = c.execute("SELECT * FROM claude_calls WHERE session_cost_usd IS NULL AND cost_usd IS NOT NULL "
                     "ORDER BY started, id").fetchall()
    reported: dict[str, tuple] = {}   # session -> its last row's reported (total, modelUsage), before rewriting
    for r in rows:
        total = float(r["cost_usd"])
        try:
            mu = json.loads(r["model_usage"] or "null")
            extra = json.loads(r["extra"] or "null") or {}
        except ValueError:
            mu, extra = None, {}
        sid = r["session_id"]
        prev = reported.get(sid) if sid else None
        if sid:
            reported[sid] = (total, mu)
        if not (r["resumed"] and sid):
            c.execute("UPDATE claude_calls SET session_cost_usd = cost_usd WHERE id = ?", (r["id"],))
            continue
        prev = prev or _session_before(c, sid, r["started"])
        own, own_mu, estimated = own_share(total, mu, prev, _row_est(r))
        if estimated:
            extra["cost_estimated"] = True
        c.execute("UPDATE claude_calls SET session_cost_usd = ?, cost_usd = ?, model_usage = ?, extra = ? WHERE id = ?",
                  (total, own, json.dumps(own_mu) if own_mu else None, json.dumps(extra) if extra else None, r["id"]))
        fixed += 1
    return fixed


def _migrate(c: sqlite3.Connection) -> None:
    """Add claude_calls.session_cost_usd to an older database and repair its rows (once, in one transaction,
    so two processes opening it at once can't both do it)."""
    if "session_cost_usd" in {r[1] for r in c.execute("PRAGMA table_info(claude_calls)")}:
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        if "session_cost_usd" not in {r[1] for r in c.execute("PRAGMA table_info(claude_calls)")}:
            c.execute("ALTER TABLE claude_calls ADD COLUMN session_cost_usd REAL")
            n = repair_costs(c)
            print(f"metrics: claude_calls.session_cost_usd added; {n} resumed calls now count their own cost",
                  file=sys.stderr, flush=True)
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


AGENT_TOOLS = ("Task", "Agent")
_lock = threading.Lock()
_lock_init = threading.Lock()
_conns: dict[tuple[str, int, int], sqlite3.Connection] = {}


def db_path() -> Path:
    if os.environ.get("MAGICTODO_METRICS"):
        return Path(os.environ["MAGICTODO_METRICS"])
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo")) / "metrics.db"


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="milliseconds")


_ready: set[tuple[str, int]] = set()


def connect(path: Path | None = None) -> sqlite3.Connection:
    """One connection per thread, process and database file. A shared connection let a report's open
    cursor and an http insert interleave ("another row available") and made /api requests wait out the
    10 s busy timeout on one another (MTD-x87st2); WAL lets separate connections read while one writes."""
    p = Path(path or db_path())
    k = (str(p), os.getpid(), threading.get_ident())
    c = _conns.get(k)
    if c is None:
        pk = (str(p), os.getpid())
        p.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(p, timeout=10, check_same_thread=False, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=10000")
        with _lock_init:
            if pk not in _ready:
                c.executescript(SCHEMA)
                _migrate(c)
                _ready.add(pk)
        _conns[k] = c
    return c


def insert(table: str, row: dict, path: Path | None = None, *, replace: bool = False) -> bool:
    """Write one row. Never raises: a metrics failure is printed and forgotten."""
    try:
        row = {k: (json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (dict, list)) else v)
               for k, v in row.items()}
        cols = ", ".join(row)
        qs = ", ".join("?" for _ in row)
        verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
        with _lock:
            connect(path).execute(f"{verb} INTO {table} ({cols}) VALUES ({qs})", list(row.values()))
        return True
    except Exception as e:   # noqa: BLE001
        print(f"metrics: {table} row not written: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return False


# --- Claude sessions -------------------------------------------------------------

def context_of(usage: dict) -> int:
    """Tokens the request carried: what the model had in context for that message."""
    return int((usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
               + (usage.get("cache_creation_input_tokens") or 0))


# $ per million input tokens by model family (output 5x, cache write 1.25x, cache read 0.1x): the list prices
# shape, close enough for a running estimate (quota.py's runaway check while a session runs). The finished
# call's real figure is the result event's total_cost_usd.
PRICE_IN = {"opus": 5.0, "sonnet": 3.0, "haiku": 1.0, "fable": 15.0}


def est_cost(model: str | None, usage: dict) -> float:
    m = str(model or "").lower()
    rate = next((v for k, v in PRICE_IN.items() if k in m), 5.0)
    w = (int(usage.get("input_tokens") or 0) + 5 * int(usage.get("output_tokens") or 0)
         + 1.25 * int(usage.get("cache_creation_input_tokens") or 0) + 0.1 * int(usage.get("cache_read_input_tokens") or 0))
    return rate * w / 1e6


class Usage:
    """Reads one claude process's stream-json events (in order) into the numbers of a claude_calls row."""

    def __init__(self):
        self.session_id: str | None = None
        self.main_model: str | None = None
        self.result: dict = {}
        self.peak = self.last = 0
        self.compactions: list[dict] = []
        self.tools: Counter = Counter()
        self.assistant = 0
        self.subs: dict[str, dict] = {}   # Agent/Task tool_use id -> detail
        self.bg: Counter = Counter()      # background tasks by type (local_bash, local_agent, ...)
        self.rate_limit: dict = {}
        self._seen_msgs: set = set()
        self.est_usd = 0.0                # live API-equivalent $ so far (est_cost; the result event has the real one)
        self.own_usd: float | None = None # this process's own cost, set by record_call (MTD-k75sc1)

    def feed(self, ev: dict) -> None:
        t = ev.get("type")
        if ev.get("session_id") and not self.session_id:
            self.session_id = ev["session_id"]
        if t == "system":
            st = ev.get("subtype")
            if st == "init":
                self.main_model = ev.get("model") or self.main_model
            elif st == "compact_boundary":
                m = ev.get("compact_metadata") or {}
                self.compactions.append({"trigger": m.get("trigger"), "pre": m.get("pre_tokens"),
                                         "post": m.get("post_tokens"), "at_message": self.assistant})
            elif st == "task_started":
                self.bg[ev.get("task_type") or "?"] += 1
        elif t == "result":
            self.result = ev
        elif t == "rate_limit_event":
            self.rate_limit = ev.get("rate_limit_info") or {}
        elif t == "assistant":
            msg = ev.get("message") or {}
            sub = ev.get("parent_tool_use_id")
            usage = msg.get("usage") or {}
            # one API message arrives as several events (one per content block), same id and usage
            first = msg.get("id") not in self._seen_msgs
            if msg.get("id"):
                self._seen_msgs.add(msg["id"])
            if first:
                self.est_usd += est_cost(msg.get("model"), usage)
            if sub:
                d = self.subs.setdefault(sub, {"type": None, "model": None, "description": None,
                                               "tool_calls": 0, "messages": 0, "output_tokens": 0, "peak": 0})
                if first:
                    d["messages"] += 1
                    d["output_tokens"] += int(usage.get("output_tokens") or 0)
                    d["peak"] = max(d["peak"], context_of(usage))
                    d["model"] = d["model"] or msg.get("model")
            elif first:
                self.assistant += 1
                ctx = context_of(usage)
                if ctx:
                    self.peak, self.last = max(self.peak, ctx), ctx
                if msg.get("model") and msg["model"] != "<synthetic>":
                    self.main_model = msg["model"]
            for block in msg.get("content") or []:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                name = block.get("name") or "?"
                self.tools[name] += 1
                if sub and sub in self.subs:
                    self.subs[sub]["tool_calls"] += 1
                if name in AGENT_TOOLS and block.get("id"):
                    inp = block.get("input") or {}
                    d = self.subs.setdefault(block["id"], {"tool_calls": 0, "messages": 0, "output_tokens": 0,
                                                           "peak": 0, "model": None})
                    d.update(type=inp.get("subagent_type") or "general-purpose", description=inp.get("description"),
                             model_asked=inp.get("model"), background=bool(inp.get("run_in_background")),
                             parent=sub)

    def live_used7d(self) -> float | None:
        """The 7-day plan usage (%) Claude Code reported during the session (rate_limit_event), or None."""
        w = ((self.rate_limit or {}).get("unifiedWindows") or {}).get("seven_day") or {}
        u = w.get("utilization")
        return None if u is None else round(float(u) * 100, 2)

    def row(self) -> dict:
        r = self.result
        u = r.get("usage") or {}
        mu = r.get("modelUsage") or {}
        window = max([int(m.get("contextWindow") or 0) for m in mu.values()] or [0]) or None
        if self.main_model and self.main_model in mu:
            window = int(mu[self.main_model].get("contextWindow") or 0) or window
        thinking = (u.get("output_tokens_details") or {}).get("thinking_tokens")
        if thinking is None and mu:
            thinking = sum(int(m.get("thinkingTokens") or 0) for m in mu.values())
        res_ev = dict(r)
        return {
            "session_id": self.session_id or r.get("session_id"),
            "main_model": self.main_model,
            "subtype": r.get("subtype"), "duration_ms": r.get("duration_ms"),
            "duration_api_ms": r.get("duration_api_ms"), "num_turns": r.get("num_turns"),
            "cost_usd": r.get("total_cost_usd"),
            "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
            "thinking_tokens": thinking,
            "cache_read_tokens": u.get("cache_read_input_tokens"),
            "cache_write_tokens": u.get("cache_creation_input_tokens"),
            "peak_context": self.peak or None, "final_context": self.last or None, "context_window": window,
            "compactions": len(self.compactions), "compact_pre_tokens": self.compactions or None,
            "subagents": sum(1 for d in self.subs.values() if d.get("type")),
            "subagent_detail": list(self.subs.values()) or None,
            "tool_calls": sum(self.tools.values()), "tools": dict(self.tools) or None,
            "assistant_messages": self.assistant,
            "result_chars": len(str(r.get("result") or "")) if r else None,
            "model_usage": mu or None, "result_event": res_ev or None,
            "extra": {k: v for k, v in (("background_tasks", dict(self.bg)), ("rate_limit", self.rate_limit),
                                        ("subagent_stats", r.get("subagent_stats"))) if v} or None,
        }


def from_result(out: dict) -> Usage:
    """A Usage for a `--output-format json` call: only its final result event is known."""
    u = Usage()
    u.result = out or {}
    u.session_id = (out or {}).get("session_id")
    mu = (out or {}).get("modelUsage") or {}
    if len(mu) == 1:
        u.main_model = next(iter(mu))
    return u


def project_of(cwd: str | Path | None) -> str | None:
    """The folder relative to life/ (life/personal/magic-todo -> personal/magic-todo), else the path."""
    if not cwd:
        return None
    from .store import MAIN_ROOT
    life = MAIN_ROOT.parents[1]
    scratch = Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo")) / "work"
    p = Path(cwd)
    for root, prefix in ((life, ""), (scratch, "scratch/")):
        try:
            return prefix + str(p.relative_to(root))
        except ValueError:
            pass
    return str(p)


def used7d() -> float | None:
    try:
        from . import pace
        got = pace.read_used()
        return got[0] if got else None
    except Exception:   # noqa: BLE001
        return None


def record_call(kind: str, usage: Usage, *, started: str, rc: int | None = None, ok: bool | None = None,
                key: str | None = None, task: str | None = None, job: str | None = None,
                turn: int | None = None, attempt: int | None = None, cwd: str | Path | None = None,
                model: str | None = None, resumed: bool = False, status: str | None = None,
                error: str | None = None, prompt: str | None = None, stem: str | None = None,
                used_start: float | None = None, compact_window: int | None = None,
                extra: dict | None = None, path: Path | None = None) -> bool:
    row = usage.row()
    if extra:
        row["extra"] = {**(row.get("extra") or {}), **extra}
    row["session_cost_usd"] = row["cost_usd"]
    if resumed and row.get("session_id") and row["cost_usd"] is not None:
        try:
            prev = _session_before(connect(path), row["session_id"], started)
        except Exception as e:   # noqa: BLE001
            print(f"metrics: previous call not read: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            prev = None
        est = usage.est_usd or est_cost(usage.main_model or model, usage.result.get("usage") or {})
        own, mu, estimated = own_share(float(row["cost_usd"]), row["model_usage"], prev, est)
        row.update(cost_usd=own, model_usage=mu or None)
        if estimated:
            row["extra"] = {**(row.get("extra") or {}), "cost_estimated": True}
    usage.own_usd = row["cost_usd"]
    row.update(started=started, ended=now(), kind=kind, key=key, task=task, job=job, turn=turn,
               attempt=attempt, cwd=str(cwd) if cwd else None, project=project_of(cwd), model=model,
               resumed=int(bool(resumed)), rc=rc, ok=None if ok is None else int(bool(ok)), status=status,
               error=(error or None) and str(error)[:2000], prompt_chars=len(prompt) if prompt is not None else None,
               log_stem=stem, used7d_start=used_start, compact_window=compact_window,
               used7d_end=usage.live_used7d() if usage.live_used7d() is not None else used7d())
    return insert("claude_calls", row, path, replace=True)


# --- the app ---------------------------------------------------------------------

def device_of(ua: str) -> str:
    """phone / tablet / watch / desktop / script, from a User-Agent."""
    u = (ua or "").lower()
    if not u:
        return "?"
    if "magictodo-android" in u or "; wv)" in u:
        kind = "android-app"
    elif "wear" in u:
        return "watch"
    elif any(s in u for s in ("curl", "python", "httpx", "home assistant", "homeassistant", "aiohttp", "go-http")):
        return "script"
    else:
        kind = "browser"
    if "android" in u:
        form = "phone" if "mobile" in u else "tablet"
    elif "iphone" in u:
        form = "phone"
    elif "ipad" in u:
        form = "tablet"
    else:
        form = "desktop"
    return f"{form}/{kind}" if kind == "android-app" else form


def record_http(**row) -> bool:
    return insert("http", {"ts": now(), **row})


def record_app_event(device: str, kind: str, name: str, data: dict | None = None,
                     client_ts: str | None = None) -> bool:
    return insert("app_events", {"ts": now(), "client_ts": client_ts, "device": device, "kind": kind,
                                 "name": name, "data": data})


# --- backfill from the run logs ----------------------------------------------------

def stem_key(key: str) -> str:
    """A run key as runner.py writes it into log file names."""
    return key.replace(":", "").replace("@", "_")


def parse_stem(stem: str) -> dict:
    """What a log file's stem says: `<key>-<attempt>[-status]`, `<key>-reply<n>[-status]` (key with
    `@` as `_`, `:` dropped). Jobs: `job<name>_<stamp>-<attempt>`. `base`: the key part as written.
    Either with `-review<m>` on the end is the worker's turn after the coordinator sent it back: kind
    `sendback`. A `~<n>` after the attempt (a rerun that used no attempt, runner.py) is ignored."""
    stem = re.sub(r"~\d+", "", stem)
    m = re.match(r"^(?P<rest>.+-(?:reply)?\d+)-review(?P<m>\d+)$", stem)
    if m:
        out = parse_stem(m["rest"])
        out["kind"] = "job-sendback" if out["job"] else "sendback"
        return out
    out: dict = {"kind": "run", "attempt": None, "task": None, "job": None, "key": None, "base": stem}
    m = re.match(r"^(?P<base>.+?)-reply(?P<n>\d+)(?P<st>-status)?$", stem)
    if m:
        base, out["kind"] = m["base"], "reply-status" if m["st"] else "reply"
        out["turn"] = int(m["n"])
    else:
        m = re.match(r"^(?P<base>.+?)-(?P<n>\d+)(?P<st>-status)?$", stem)
        if not m:
            return out
        base, out["attempt"] = m["base"], int(m["n"])
        out["kind"] = "status" if m["st"] else "run"
    out["base"] = base
    if re.match(r"job.+_\d{4}-\d\d-\d\dT", base):
        out["job"] = base[3:].rsplit("_", 1)[0]
        out["key"] = "job:" + base[3:].replace("_", "@", 1)
        out["kind"] = "job-" + out["kind"]
    else:
        out["task"] = base.split("_", 1)[0]
        out["key"] = base.replace("_", "@", 1)
    out["kind"] = out["kind"].replace("reply-status", "status")
    return out


def backfill(logs: Path, runs: dict | None = None, path: Path | None = None) -> int:
    """Load every `<stem>.jsonl` under `logs` not yet in claude_calls. `runs`: the runs table (for cwd,
    model, outcome). Returns how many rows were added."""
    c = connect(path)
    have = {r[0] for r in c.execute("SELECT log_stem FROM claude_calls WHERE log_stem IS NOT NULL")}
    added = 0
    runs = runs or {}
    by_stem = {stem_key(k): k for k in runs}   # the stem drops a key's ':' and turns '@' into '_'
    for f in sorted([*logs.glob("*.jsonl"), *logs.glob("*.jsonl.gz")]):   # rotate.py gzips old streams
        stem = f.name.removesuffix(".gz").removesuffix(".jsonl")
        if stem in have:
            continue
        u = Usage()
        try:
            with (gzip.open(f, "rt") if f.suffix == ".gz" else open(f)) as fh:
                for line in fh:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(ev, dict):
                        u.feed(ev)
        except OSError:
            continue
        info = parse_stem(stem)
        info["key"] = by_stem.get(info.pop("base"), info["key"])
        r = runs.get(info["key"]) or {}
        st = f.stat()
        started = dt.datetime.fromtimestamp(st.st_mtime - (u.result.get("duration_ms") or 0) / 1000).astimezone()
        prompt = f.with_name(f"{stem}.prompt.md")
        stderr = f.with_name(f"{stem}.stderr.log")
        try:
            err_text = stderr.read_text()[-300:].strip() if stderr.exists() else ""
        except OSError:
            err_text = ""
        ok = bool(u.result) and not u.result.get("is_error", True)
        row = u.row()
        row.update(started=started.isoformat(timespec="seconds"),
                   ended=dt.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
                   kind=info["kind"], key=info["key"], task=info["task"] or r.get("task"), job=info["job"],
                   turn=info.get("turn"), attempt=info["attempt"], cwd=r.get("cwd"), project=project_of(r.get("cwd")),
                   model=r.get("model"), resumed=int(info["kind"] in ("reply", "status", "sendback", "job-reply", "job-status")),
                   ok=int(ok), status=None, error=None if ok else (u.result.get("subtype") or err_text or None),
                   prompt_chars=len(prompt.read_text()) if prompt.exists() else None, log_stem=stem,
                   used7d_end=u.live_used7d(),
                   extra={**(row.get("extra") or {}), "backfilled": True})
        if not row["cwd"]:
            init_cwd = _init_cwd(f)
            row.update(cwd=init_cwd, project=project_of(init_cwd))
        if insert("claude_calls", row, path):
            added += 1
    if added:
        with _lock:
            repair_costs(c)   # the new rows hold claude's reported totals: resumed ones get their own share
    return added


def _init_cwd(f: Path) -> str | None:
    with (gzip.open(f, "rt") if f.suffix == ".gz" else open(f)) as fh:
        for i, line in enumerate(fh):
            if i > 20:
                return None
            if '"subtype":"init"' in line:
                try:
                    return json.loads(line).get("cwd")
                except ValueError:
                    return None
    return None


# --- reports ---------------------------------------------------------------------

GROUPS = {
    "kind": "kind", "project": BILLED, "folder": "COALESCE(project, '?')", "model": "COALESCE(main_model, model, '?')",
    "day": "substr(started, 1, 10)", "task": "COALESCE(task, job, '?')", "hour": "substr(started, 12, 2)",
    # who chose the model (todo 6fn9, taskmodel.py: intake | chat | escalated | backlog | tag | default), with kind
    # and model: "run claude-sonnet-5-5 intake"
    "pick": "kind || ' ' || COALESCE(main_model, model, '?') || ' ' || COALESCE(json_extract(extra, '$.model_by'), '-')",
}


def claude_report(days: float = 7, by: str = "kind", path: Path | None = None, limit: int = 30) -> list[dict]:
    g = GROUPS[by]
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    q = f"""SELECT {g} AS grp, COUNT(*) AS calls, ROUND(SUM(COALESCE(cost_usd, 0)), 2) AS usd,
                   SUM(COALESCE(output_tokens, 0)) AS out_tok, SUM(COALESCE(cache_read_tokens, 0)) AS cache_read,
                   SUM(COALESCE(num_turns, 0)) AS turns, MAX(COALESCE(peak_context, 0)) AS max_ctx,
                   ROUND(AVG(peak_context)) AS avg_peak, SUM(COALESCE(compactions, 0)) AS compactions,
                   SUM(COALESCE(subagents, 0)) AS subagents, ROUND(SUM(COALESCE(duration_ms, 0)) / 60000.0, 1) AS minutes
            FROM claude_calls WHERE started >= ? GROUP BY grp ORDER BY usd DESC LIMIT ?"""
    return [dict(r) for r in connect(path).execute(q, (since, limit))]


def model_report(days: float = 7, path: Path | None = None) -> list[dict]:
    """API-equivalent cost per model actually used, subagents included (from modelUsage)."""
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    tot: dict[str, Counter] = {}
    for (mu,) in connect(path).execute("SELECT model_usage FROM claude_calls WHERE started >= ? AND model_usage IS NOT NULL", (since,)):
        for name, m in (json.loads(mu) or {}).items():
            c = tot.setdefault(name, Counter())
            c["usd"] += float(m.get("costUSD") or 0)
            c["out_tok"] += int(m.get("outputTokens") or 0)
            c["cache_read"] += int(m.get("cacheReadInputTokens") or 0)
            c["calls"] += 1
    return sorted(({"grp": k, **{x: round(y, 2) if x == "usd" else y for x, y in v.items()}} for k, v in tot.items()),
                  key=lambda r: -r["usd"])


def top_calls(days: float = 7, n: int = 10, path: Path | None = None) -> list[dict]:
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    q = f"""SELECT substr(started, 1, 16) AS started, kind, COALESCE(task, job) AS what, {BILLED} AS project,
                  ROUND(cost_usd, 2) AS usd, num_turns AS turns, peak_context AS peak_ctx, compactions,
                  subagents, ROUND(duration_ms / 60000.0, 1) AS minutes
           FROM claude_calls WHERE started >= ? ORDER BY cost_usd DESC LIMIT ?"""
    return [dict(r) for r in connect(path).execute(q, (since, n))]


def prune_http(days: int = 90, dry_run: bool = False, path: Path | None = None) -> dict:
    """Roll http rows older than `days` into http_daily (per day, method, route, status, source), then
    delete them. Returns {"rows": how many raw rows, "days": how many distinct days, "cutoff"}."""
    cutoff = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="milliseconds")
    c = connect(path)
    with _lock:
        rows, ndays = c.execute("SELECT COUNT(*), COUNT(DISTINCT substr(ts, 1, 10)) FROM http WHERE ts < ?",
                                (cutoff,)).fetchone()
        if rows and not dry_run:
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute("""INSERT INTO http_daily (day, method, route, status, source, n, total_ms, total_bytes)
                    SELECT substr(ts, 1, 10), COALESCE(method, ''), COALESCE(route, path, ''), COALESCE(status, 0),
                           COALESCE(source, ''), COUNT(*), COALESCE(SUM(ms), 0), COALESCE(SUM(bytes), 0)
                    FROM http WHERE ts < ? GROUP BY 1, 2, 3, 4, 5
                    ON CONFLICT (day, method, route, status, source) DO UPDATE SET n = n + excluded.n,
                        total_ms = total_ms + excluded.total_ms, total_bytes = total_bytes + excluded.total_bytes""",
                          (cutoff,))
                c.execute("DELETE FROM http WHERE ts < ?", (cutoff,))
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
    return {"rows": rows, "days": ndays, "cutoff": cutoff}


def http_report(days: float = 7, by: str = "route", path: Path | None = None, limit: int = 30) -> list[dict]:
    g = {"route": "method || ' ' || route", "device": "device", "day": "substr(ts, 1, 10)",
         "hour": "substr(ts, 12, 2)", "source": "COALESCE(source, '-')"}[by]
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    q = f"""SELECT {g} AS grp, COUNT(*) AS requests, ROUND(AVG(ms), 1) AS avg_ms, ROUND(MAX(ms)) AS max_ms,
                   SUM(status >= 400) AS errors FROM http WHERE ts >= ? GROUP BY grp ORDER BY requests DESC LIMIT ?"""
    return [dict(r) for r in connect(path).execute(q, (since, limit))]


def app_report(days: float = 7, path: Path | None = None, limit: int = 30) -> list[dict]:
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    q = """SELECT kind || ' ' || name AS grp, COUNT(*) AS events, COUNT(DISTINCT device) AS devices,
                  MAX(ts) AS last FROM app_events WHERE ts >= ? GROUP BY grp ORDER BY events DESC LIMIT ?"""
    return [dict(r) for r in connect(path).execute(q, (since, limit))]


def app_taps(days: float = 7, path: Path | None = None, limit: int = 30) -> list[dict]:
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    q = """SELECT name AS tap, COALESCE(json_extract(data, '$.screen'), '-') AS screen, COUNT(*) AS taps,
                  COUNT(DISTINCT device) AS devices FROM app_events WHERE kind = 'tap' AND ts >= ?
           GROUP BY name, screen ORDER BY taps DESC, name LIMIT ?"""
    return [dict(r) for r in connect(path).execute(q, (since, limit))]


BIG_CONTEXT = 200_000   # a session past this peak is flagged on the Usage card (the compact_window default)


def usage_report(days: float = 7, titles=None, path: Path | None = None, n: int = 10) -> dict:
    """The app's Usage card (Settings; MTD-1cgsir) in one call: Claude cost by kind and by billed project,
    the costliest tasks or jobs (every run and reply of one summed, the title from `titles(id)`), peak
    context and compactions, and the app's own use: screens (views, minutes on them from `dwell`) and
    devices (API requests, scripts left out; app events). GET /api/metrics/usage, `todo metrics usage`."""
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    c = connect(path)
    tot = dict(c.execute(
        """SELECT COUNT(*) AS calls, ROUND(SUM(COALESCE(cost_usd, 0)), 2) AS usd, MAX(COALESCE(peak_context, 0)) AS max_ctx,
                  ROUND(AVG(peak_context)) AS avg_peak, SUM(COALESCE(compactions, 0)) AS compactions,
                  SUM(peak_context > ?) AS big_ctx, ROUND(SUM(COALESCE(duration_ms, 0)) / 60000.0, 1) AS minutes
           FROM claude_calls WHERE started >= ?""", (BIG_CONTEXT, since)).fetchone())
    sessions = []
    for r in c.execute(
            f"""SELECT task, job, COUNT(*) AS calls, ROUND(SUM(COALESCE(cost_usd, 0)), 2) AS usd,
                       MAX(COALESCE(peak_context, 0)) AS max_ctx, SUM(COALESCE(compactions, 0)) AS compactions,
                       {BILLED} AS project, MAX(started) AS last
                FROM claude_calls WHERE started >= ? AND COALESCE(task, job) IS NOT NULL
                GROUP BY COALESCE(task, job) ORDER BY usd DESC LIMIT ?""", (since, n)):
        r = dict(r)
        r["title"] = (titles(r["task"]) if titles and r["task"] else None) or None
        sessions.append(r)
    screens = [dict(r) for r in c.execute(
        """SELECT name, SUM(kind = 'view') AS views, COUNT(DISTINCT device) AS devices,
                  ROUND(SUM(CASE WHEN kind = 'dwell' THEN COALESCE(json_extract(data, '$.s'), 0) ELSE 0 END) / 60.0, 1) AS minutes
           FROM app_events WHERE kind IN ('view', 'dwell') AND ts >= ? GROUP BY name ORDER BY views DESC, minutes DESC LIMIT ?""",
        (since, n))]
    devices = {r["device"]: dict(r) for r in c.execute(
        """SELECT device, COUNT(*) AS requests, SUM(status >= 400) AS errors, MAX(ts) AS last FROM http
           WHERE ts >= ? AND COALESCE(device, 'script') != 'script' GROUP BY device""", (since,))}
    for r in c.execute("""SELECT device, SUM(kind = 'view') AS views, SUM(kind = 'app' AND name = 'open') AS opens, MAX(ts) AS last
                          FROM app_events WHERE ts >= ? GROUP BY device""", (since,)):
        d = devices.setdefault(r["device"], {"device": r["device"], "requests": 0, "errors": 0, "last": r["last"]})
        d.update(views=r["views"], opens=r["opens"], last=max(filter(None, [d.get("last"), r["last"]]), default=None))
    return {"days": days, "since": since, "total": tot,
            "kinds": claude_report(days, "kind", path, limit=n), "projects": claude_report(days, "project", path, limit=n),
            "sessions": sessions, "screens": screens,
            "devices": sorted(({"views": 0, "opens": 0, **d} for d in devices.values()), key=lambda d: -(d["requests"] or 0))}


def table(rows: list[dict]) -> str:
    if not rows:
        return "(nothing yet)"
    cols = list(rows[0])

    def fmt(v):
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        if isinstance(v, int) and abs(v) >= 10_000:
            return f"{v / 1000:,.0f}k"
        return "" if v is None else str(v)

    cells = [[fmt(r[c]) for c in cols] for r in rows]
    w = [max(len(c), *(len(x[i]) for x in cells)) for i, c in enumerate(cols)]
    line = lambda xs: "  ".join(x.ljust(w[i]) if i == 0 else x.rjust(w[i]) for i, x in enumerate(xs))  # noqa: E731
    return "\n".join([line(cols), *(line(x) for x in cells)])
