"""Claude plan usage for the app: how much of the week is used, and is it on track to run out?  (todo task 0e13)

Two readings, both written by the usage monitor (life/devtools/claude/claude-usage-monitor):

  ~/.cache/claude-usage-bar                  claude-usage-bar.service, every 5 min: the live % (log tokens x the
                                             hourly calibration), the projection at the reset and the run-out time.
  ~/.cache/claude-usage-monitor/anchor.json  the hourly endpoint reading itself (what pace.py uses).

The live file wins while it is under BAR_FRESH_S old; otherwise the anchor is used and the projection is
worked out here the same way the monitor does it for the 7-day window: this week's average pace so far,
carried to the reset (so one busy hour does not paint the whole week red).

status:  ok (projected under CLOSE_PCT at the reset), close (CLOSE_PCT..100), over (projected to run out before
the reset; `runs_out` says when), blocked (at 100 now), unknown (no reading).

`app` is the part of this week that the app's own `claude -p` runs used (metrics.db claude_calls, each
call's own cost: metrics.call_costs), turned into % with quota.pct_per_usd (the whole account's
measured %/$, scaled to the plan): an estimate, labelled as one in the app. Until 2026-11-18 it used the
monitor's %-per-token ratio, which weighs cache reads like output and read ~4x low. Its by_project is
the billed project (billing.py: a scratch folder's real project, todo task 81t8).

`plan` is the Claude subscription by name and list price ("Max 20x", $200/month), read live from the
account's OAuth profile (`plan()`: cached, re-checked hourly on a usage poll; todo cpbz). The login file
(~/.claude/.credentials.json) is only the fallback, flagged stale: it keeps the tier of the last login.
The used % needs no plan (the usage API's utilization is already a share of the real plan); the $ -> %
estimates scale by the plan's multiplier (quota.pct_per_usd).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

from . import pace

BAR_FRESH_S = 20 * 60     # the bar daemon rewrites every 5 min; past this it is presumed dead
STALE_H = 3.0             # an older reading is still shown, flagged stale
CLOSE_PCT = 85.0          # the monitor's amber line
MIN_ELAPSED_H = 2.0       # too early in the week to project from the average
WEEK = dt.timedelta(days=7)
UTC = dt.timezone.utc


def bar_path() -> Path:
    return Path(os.environ.get("MAGICTODO_USAGE_BAR", Path.home() / ".cache/claude-usage-bar"))


def _ts(x) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(float(x), UTC) if x else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _iso(t: dt.datetime | None) -> str | None:
    """Local wall time with no offset, the app's date format (web2/src/lib/dates.ts)."""
    return t.astimezone().replace(tzinfo=None).isoformat(timespec="minutes") if t else None


def read_bar(path: Path | None = None) -> dict | None:
    """The bar daemon's file, or None if missing or unreadable."""
    try:
        b = json.loads((path or bar_path()).read_text())
        return b if isinstance(b, dict) and b.get("ok") else None
    except (OSError, ValueError):
        return None


def read_anchor(path: Path | None = None) -> dict | None:
    try:
        a = json.loads((path or pace.anchor_path()).read_text())
        return a if isinstance(a, dict) else None
    except (OSError, ValueError):
        return None


# --- History: the week's used % over time, for the card's graph (todo vffj) ---------------------------------
# Every state() built from the real monitor files appends its reading to usage-history.jsonl in the state dir
# (at most one line per HIST_EVERY_S, and only a reading newer than the last line). The dispatcher's quota sweep
# calls state() every couple of minutes, so the curve fills even while the app is closed. A line:
#   {"t": reading time (epoch), "pct": used %, "reset": the week's reset (epoch), "src": "live"|"hourly"|"backfill"}
# tools/usage_backfill.py fills a week from the transcripts (the monitor's own %-per-token calibration).
HIST_EVERY_S = 10 * 60
HIST_BUCKET_H = 0.5        # history() keeps the last reading in each half hour: <= 336 points a week
HIST_KEEP_S = 8 * 7 * 86400
HIST_MAX_BYTES = 2_000_000


def history_path() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo")) / "usage-history.jsonl"


def _last_line(p: Path) -> dict | None:
    try:
        with p.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4096))
            tail = f.read().splitlines()
        return json.loads(tail[-1]) if tail else None
    except (OSError, ValueError, IndexError):
        return None


def read_history(path: Path | None = None) -> list[dict]:
    out = []
    try:
        for line in (path or history_path()).read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and isinstance(r.get("t"), (int, float)) and isinstance(r.get("pct"), (int, float)):
                out.append(r)
    except OSError:
        pass
    return out


def write_history(rows: list[dict], path: Path | None = None) -> None:
    """Replace the file with `rows` (sorted, older than HIST_KEEP_S dropped)."""
    p = path or history_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    cut = max((r["t"] for r in rows), default=0) - HIST_KEEP_S
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r) + "\n" for r in sorted(rows, key=lambda r: r["t"]) if r["t"] >= cut))
    tmp.replace(p)


def record(us: dict, path: Path | None = None) -> bool:
    """Append this reading to the history if it is new and the last line is HIST_EVERY_S old. Never raises."""
    try:
        if us.get("used_pct") is None or not us.get("at") or not us.get("resets"):
            return False
        t = dt.datetime.fromisoformat(us["at"]).astimezone().timestamp()
        reset = dt.datetime.fromisoformat(us["resets"]).astimezone().timestamp()
        p = path or history_path()
        last = _last_line(p)
        if last and (t <= float(last.get("t") or 0) or t - float(last.get("t") or 0) < HIST_EVERY_S):
            return False
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as f:
            f.write(json.dumps({"t": round(t), "pct": us["used_pct"], "reset": round(reset), "src": us.get("source")}) + "\n")
        if p.stat().st_size > HIST_MAX_BYTES:
            write_history(read_history(p), p)
        return True
    except Exception:  # noqa: BLE001  - the meter must still show
        return False


def history(us: dict, path: Path | None = None) -> dict | None:
    """This week's curve for the card: {"start": week start, "points": [[hours since start, used %], ...]}.
    Readings from this week's window only (a reset within an hour of this one), the last one in each
    HIST_BUCKET_H, plus the current reading at its own time."""
    try:
        reset = dt.datetime.fromisoformat(us["resets"]).astimezone()
    except (KeyError, TypeError, ValueError):
        return None
    start = reset - WEEK
    s0, r0 = start.timestamp(), reset.timestamp()
    buckets: dict[int, tuple[float, float]] = {}
    for r in read_history(path):
        if abs(float(r.get("reset") or 0) - r0) > 3600 or not s0 <= r["t"] <= r0:
            continue
        h = (r["t"] - s0) / 3600
        b = int(h // HIST_BUCKET_H)
        if b not in buckets or buckets[b][0] <= h:
            buckets[b] = (h, float(r["pct"]))
    pts = [[round(h, 2), round(v, 1)] for h, v in sorted(buckets.values())]
    if us.get("used_pct") is not None and us.get("at"):
        h = (dt.datetime.fromisoformat(us["at"]).astimezone().timestamp() - s0) / 3600
        if 0 <= h <= 168 and (not pts or h > pts[-1][0]):
            pts.append([round(h, 2), us["used_pct"]])
    return {"start": _iso(start), "points": pts}


PLAN_USD = {"pro": 20, "max5x": 100, "max20x": 200}   # US list price a month (claude.com/pricing)
PROFILE_URL = "https://api.anthropic.com/api/oauth/profile"
PLAN_TTL_S = 3600          # a live plan reading is re-checked at most hourly (on a usage poll), so daily at least
PLAN_RETRY_S = 15 * 60     # after a failed live check, wait this long before trying again
PLAN_STALE_H = 26.0        # a live reading older than this (or one from the login file) is flagged stale


def credentials_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / ".credentials.json"


def plan_cache_path() -> Path:
    from .nl import state_dir
    return state_dir() / "plan.json"


def _plan_from(sub: str, tier: str) -> dict | None:
    """{"name": "Max 20x", "usd_month": 200, "tier": tier} from a subscription type and a rate-limit tier."""
    sub = (sub or "").strip().lower().removeprefix("claude_")
    if not sub:
        return None
    m = re.search(r"(\d+)x", (tier or "").lower())
    mult = f"{m.group(1)}x" if sub == "max" and m else ""
    return {"name": sub.title() + (f" {mult}" if mult else ""), "usd_month": PLAN_USD.get(sub + mult), "tier": tier or None}


def plan_from_credentials(path: Path | None = None) -> dict | None:
    """The plan as of the last login (Claude Code's ~/.claude/.credentials.json: subscriptionType and
    rateLimitTier; nothing else in it is used). A cache: a plan change shows here only after a new login."""
    try:
        o = json.loads(Path(path or credentials_path()).read_text()).get("claudeAiOauth") or {}
    except (OSError, ValueError, AttributeError):
        return None
    return _plan_from(str(o.get("subscriptionType") or ""), str(o.get("rateLimitTier") or ""))


def fetch_plan(timeout: float = 4.0) -> dict:
    """The plan now, from the account's OAuth profile (GET /api/oauth/profile with Claude Code's own access
    token, the endpoint Claude Code itself reads; organization_type + rate_limit_tier). Raises on failure.
    The token is never refreshed here (Claude Code and the usage monitor do that); an expired one fails."""
    import time
    import urllib.request
    o = json.loads(credentials_path().read_text()).get("claudeAiOauth") or {}
    if not o.get("accessToken") or float(o.get("expiresAt") or 0) / 1000 <= time.time():
        raise RuntimeError("the login's access token has expired")
    req = urllib.request.Request(PROFILE_URL, headers={"Authorization": f"Bearer {o['accessToken']}",
                                                       "anthropic-beta": "oauth-2025-04-20"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        org = (json.load(r) or {}).get("organization") or {}
    got = _plan_from(str(org.get("organization_type") or ""), str(org.get("rate_limit_tier") or ""))
    if not got:
        raise RuntimeError("the profile names no plan")
    if org.get("plan_display_label"):
        got["label"] = str(org["plan_display_label"])
    return got


def plan(now: float | None = None, *, fetch=None) -> dict | None:
    """The Claude plan: {"name", "usd_month", "tier", "source": live|login, "checked", "stale", "label"?}.
    Live from the OAuth profile, cached in the state dir and re-checked when the cache is over PLAN_TTL_S old
    (any usage poll: the app's meter, `todo usage`, the quota checks), so the app shows a downgrade within the
    hour of it taking effect. If the live check fails, the last live reading is used (stale after PLAN_STALE_H),
    else the login file (always flagged stale: it is the tier of the last login). Never raises."""
    import time
    now = time.time() if now is None else now
    fetch = fetch or (fetch_plan if os.environ.get("MAGICTODO_PLAN_LIVE", "1") != "0" else None)
    try:
        cache = json.loads(plan_cache_path().read_text())
    except (OSError, ValueError):
        cache = {}
    live = cache.get("plan") if isinstance(cache.get("plan"), dict) else None
    due = now - float(cache.get("checked") or 0) >= PLAN_TTL_S and now - float(cache.get("failed") or 0) >= PLAN_RETRY_S
    if fetch and due:
        try:
            live = fetch()
            cache = {"plan": live, "checked": now}
        except Exception as e:  # noqa: BLE001 - offline, expired token, API change: fall back
            cache = {**cache, "failed": now, "error": f"{type(e).__name__}: {e}"[:200]}
        try:
            p = plan_cache_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(cache))
        except OSError:
            pass
    if live:
        age_h = (now - float(cache.get("checked") or 0)) / 3600
        return {**live, "source": "live", "checked": _iso(_ts(cache.get("checked"))), "stale": age_h > PLAN_STALE_H,
                **({"error": cache["error"]} if cache.get("failed") and float(cache["failed"]) > float(cache.get("checked") or 0) else {})}
    got = plan_from_credentials()
    if got:
        return {**got, "source": "login", "checked": None, "stale": True,
                **({"error": cache["error"]} if cache.get("error") else {})}
    return None


def _status(used: float | None, proj: float | None) -> str:
    if used is None:
        return "unknown"
    if used >= 100:
        return "blocked"
    if proj is None:
        return "ok"
    return "over" if proj >= 100 else "close" if proj >= CLOSE_PCT else "ok"


def _project(used: float, now: dt.datetime, reset: dt.datetime, span: dt.timedelta) -> tuple[float | None, dt.datetime | None]:
    """(% at the reset, when 100% is hit or None) at the average pace since the window began."""
    start = reset - span
    gone = (now - start).total_seconds()
    if gone < MIN_ELAPSED_H * 3600 or used <= 0:
        return (used if used > 0 else 0.0), None
    proj = used * span.total_seconds() / gone
    out = start + dt.timedelta(seconds=gone * 100 / used) if proj >= 100 and used < 100 else None
    return proj, out


def app_share(since: dt.datetime, pct_per_usd: float | None, metrics_path: Path | None = None, top: int = 5) -> dict | None:
    """This week's `claude -p` runs from the app: API-equivalent $ (each call's own cost, metrics.call_costs)
    and ~% of the plan (quota.pct_per_usd: the whole account's measured %/$, scaled to the plan), by project."""
    from . import metrics
    try:
        rows = metrics.call_costs(since, metrics_path, f"{metrics.BILLED} AS project")
        n = {r["project"]: r["n"] for r in metrics.connect(metrics_path).execute(
            f"SELECT {metrics.BILLED} AS project, COUNT(*) AS n FROM claude_calls WHERE started >= ? GROUP BY 1",
            (since.astimezone().isoformat(timespec="seconds"),))}
    except Exception:  # noqa: BLE001  - metrics are best-effort; the meter must still show
        return None
    by: dict[str, float] = {}
    for r in rows:
        by[r["project"]] = by.get(r["project"], 0.0) + r["usd"]
    pct = (lambda u: round(u * pct_per_usd, 1)) if pct_per_usd else (lambda u: None)
    total = sum(by.values())
    return {
        "pct": pct(total),
        "usd": round(total, 2),
        "calls": sum(n.values()),
        "by_project": [{"project": p, "calls": n.get(p, 0), "usd": round(u, 2), "pct": pct(u)}
                       for p, u in sorted(by.items(), key=lambda x: -x[1])[:top]],
    }


def state(now: dt.datetime | None = None, *, bar: dict | None | str = "read", anchor: dict | None | str = "read",
          cfg: dict | None = None, metrics_path: Path | None = None) -> dict:
    """What the app's usage meter shows. Never raises."""
    real = now is None and bar == "read" and anchor == "read"   # only real readings go into the history
    now = (now or dt.datetime.now(UTC)).astimezone(UTC)
    bar = read_bar() if bar == "read" else bar
    anchor = read_anchor() if anchor == "read" else anchor
    c = pace._cfg(cfg)
    out: dict = {"status": "unknown", "used_pct": None, "projected_pct": None, "runs_out": None, "at": None,
                 "age_min": None, "stale": False, "source": None, "five_hour": None, "app": None,
                 "plan": plan()}

    b7 = b5 = None
    if bar and (_ts(bar.get("ts")) or now - dt.timedelta(days=1)) > now - dt.timedelta(seconds=BAR_FRESH_S):
        ws = {w.get("key"): w for w in bar.get("windows") or [] if isinstance(w, dict)}
        b7, b5 = ws.get("seven_day"), ws.get("five_hour")
    a7 = ((anchor or {}).get("windows") or {}).get("seven_day")

    reset = _ts((b7 or a7 or {}).get("reset"))
    if not reset or reset <= now:
        reset = pace.next_reset(now, c).astimezone(UTC)
    out["resets"] = _iso(reset)
    out["elapsed_pct"] = round(100 * (1 - (reset - now) / WEEK), 1)

    if b7 and b7.get("util") is not None:
        used = float(b7["util"])
        at = _ts(bar.get("ts")) - dt.timedelta(seconds=float(bar.get("anchor_age") or 0)) if not b7.get("calibrated") else _ts(bar.get("ts"))
        out.update(source="live", at=_iso(at))
    elif a7 and a7.get("util") is not None:
        used = float(a7["util"])
        at = _ts(anchor.get("anchor_time"))
        out.update(source="hourly", at=_iso(at))
    else:
        return out
    out["used_pct"] = round(used, 1)
    if at:
        out["age_min"] = max(0, round((now - at).total_seconds() / 60))
        out["stale"] = now - at > dt.timedelta(hours=STALE_H)
    proj, runs_out = _project(used, now, reset, WEEK)
    out["projected_pct"] = None if proj is None else round(proj, 1)
    out["runs_out"] = _iso(runs_out)
    out["status"] = _status(used, proj)

    if b5 and b5.get("util") is not None:
        r5 = _ts(b5.get("reset"))
        p5 = b5.get("proj")
        out["five_hour"] = {"used_pct": round(float(b5["util"]), 1), "resets": _iso(r5),
                            "projected_pct": None if p5 is None else round(float(p5), 1),
                            "runs_out": _iso(_ts(b5.get("eta"))) if p5 is not None and float(p5) >= 100 else None,
                            "status": _status(float(b5["util"]), None if p5 is None else float(p5))}

    from . import quota
    out["app"] = app_share(reset - WEEK, quota.pct_per_usd(out), metrics_path)
    if real:
        record(out)
    return out
