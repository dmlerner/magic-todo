"""The app's Claude usage meter (magictodo/usage.py, todo task 0e13): used %, projected % at the reset, run-out."""
import datetime as dt

from magictodo import metrics, usage

UTC = dt.timezone.utc
RESET = dt.datetime(2026, 11, 18, 9, 0, tzinfo=UTC)   # Wed 01:00 PST
START = RESET - dt.timedelta(days=7)


def anchor(util, at, ratio=1e-6):
    return {"anchor_time": at.timestamp(), "windows": {"seven_day": {"util": util, "reset": RESET.timestamp(), "ratio": ratio}}}


def bar(util, at, **w):
    return {"ts": at.timestamp(), "ok": True, "anchor_age": 600,
            "windows": [{"key": "seven_day", "util": util, "reset": RESET.timestamp(), "calibrated": True, **w}]}


def st(now, b=None, a=None, tmp_path=None):
    return usage.state(now, bar=b, anchor=a, cfg={}, metrics_path=tmp_path / "m.db" if tmp_path else None)


def test_on_pace_projects_the_weeks_average_to_the_reset(tmp_path):
    now = START + dt.timedelta(days=3.5)            # half the week gone
    s = st(now, a=anchor(20, now - dt.timedelta(minutes=10)), tmp_path=tmp_path)
    assert s["status"] == "ok" and s["used_pct"] == 20 and s["projected_pct"] == 40 and s["runs_out"] is None
    assert s["elapsed_pct"] == 50 and s["source"] == "hourly" and s["age_min"] == 10 and not s["stale"]
    assert dt.datetime.fromisoformat(s["resets"]).astimezone(UTC) == RESET


def test_close_and_over_and_blocked(tmp_path):
    now = START + dt.timedelta(days=3.5)
    assert st(now, a=anchor(45, now), tmp_path=tmp_path)["status"] == "close"       # -> 90%
    s = st(now, a=anchor(60, now), tmp_path=tmp_path)                                # -> 120%
    assert s["status"] == "over" and s["projected_pct"] == 120
    # 60% in 3.5 days: 100% after 3.5 x 100/60 days.
    assert abs(dt.datetime.fromisoformat(s["runs_out"]).astimezone(UTC) - (START + dt.timedelta(days=3.5 * 100 / 60))) < dt.timedelta(minutes=1)
    assert st(now, a=anchor(100, now), tmp_path=tmp_path)["status"] == "blocked"


def test_the_live_bar_file_wins_while_fresh(tmp_path):
    now = START + dt.timedelta(days=3.5)
    s = st(now, b=bar(22, now - dt.timedelta(minutes=3)), a=anchor(20, now - dt.timedelta(minutes=50)), tmp_path=tmp_path)
    assert s["used_pct"] == 22 and s["source"] == "live" and s["age_min"] == 3
    old = st(now, b=bar(22, now - dt.timedelta(hours=1)), a=anchor(20, now - dt.timedelta(minutes=50)), tmp_path=tmp_path)
    assert old["used_pct"] == 20 and old["source"] == "hourly"


def test_no_reading_is_unknown_and_an_old_one_is_stale(tmp_path):
    now = START + dt.timedelta(days=2)
    s = st(now, tmp_path=tmp_path)
    assert s["status"] == "unknown" and s["used_pct"] is None and s["resets"]
    assert st(now, a=anchor(10, now - dt.timedelta(hours=5)), tmp_path=tmp_path)["stale"]


def test_too_early_in_the_week_to_project(tmp_path):
    now = START + dt.timedelta(hours=1)
    s = st(now, a=anchor(5, now), tmp_path=tmp_path)
    assert s["status"] == "ok" and s["runs_out"] is None


def test_app_share_counts_this_weeks_calls_only(tmp_path):
    db = tmp_path / "m.db"
    row = dict(kind="run", input_tokens=1000, output_tokens=0, cache_read_tokens=0, cache_write_tokens=0)
    metrics.insert("claude_calls", {**row, "started": (START + dt.timedelta(days=1)).astimezone().isoformat(), "project": "a", "cost_usd": 2.0}, db)
    metrics.insert("claude_calls", {**row, "started": (START - dt.timedelta(days=1)).astimezone().isoformat(), "project": "a", "cost_usd": 5.0}, db)
    now = START + dt.timedelta(days=3.5)
    # a resumed call's row holds its own cost (metrics.record_call, MTD-k75sc1)
    metrics.insert("claude_calls", {**row, "started": (START + dt.timedelta(days=1, hours=1)).astimezone().isoformat(),
                                    "project": "a", "cost_usd": 3.0, "session_id": "s", "resumed": 0}, db)
    metrics.insert("claude_calls", {**row, "started": (START + dt.timedelta(days=1, hours=2)).astimezone().isoformat(),
                                    "project": "a", "cost_usd": 2.0, "session_id": "s", "resumed": 1}, db)
    s = st(now, a=anchor(20, now, ratio=0.001), tmp_path=tmp_path)
    assert s["app"]["calls"] == 3 and s["app"]["usd"] == 7.0
    assert s["app"]["pct"] == round(7.0 * 0.055, 1)            # whole-account %/$ on Max 20x (quota.pct_per_usd)
    assert s["app"]["by_project"] == [{"project": "a", "calls": 3, "usd": 7.0, "pct": 0.4}]


# --- the plan: live from the OAuth profile, the login file only as a stale fallback (todo cpbz) -------

T0 = 1.9e9

def creds(tmp_path, monkeypatch, sub="max", tier="default_claude_max_20x"):
    import json
    (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"subscriptionType": sub, "rateLimitTier": tier}}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))


def test_plan_is_read_live_and_cached(tmp_path, monkeypatch):
    creds(tmp_path, monkeypatch)    # the login file still says 20x: a stale cache of the last login
    calls = []

    def live():
        calls.append(1)
        return usage._plan_from("claude_max", "default_claude_max_5x")
    p = usage.plan(T0, fetch=live)
    assert (p["name"], p["usd_month"], p["source"], p["stale"]) == ("Max 5x", 100, "live", False)
    assert usage.plan(T0 + 60, fetch=live)["name"] == "Max 5x" and len(calls) == 1      # cached
    usage.plan(T0 + usage.PLAN_TTL_S + 1, fetch=live)
    assert len(calls) == 2                                                                 # re-checked hourly


def test_plan_falls_back_to_the_last_live_reading_then_the_login_file(tmp_path, monkeypatch):
    creds(tmp_path, monkeypatch)

    def down():
        raise OSError("offline")
    p = usage.plan(T0, fetch=down)
    assert (p["name"], p["source"], p["stale"]) == ("Max 20x", "login", True) and "offline" in p["error"]
    usage.plan(T0 + 5000, fetch=lambda: usage._plan_from("claude_max", "default_claude_max_5x"))
    later = T0 + 5000 + usage.PLAN_STALE_H * 3600 + 10
    p = usage.plan(later, fetch=down)
    assert (p["name"], p["source"], p["stale"]) == ("Max 5x", "live", True)


def test_plan_names():
    assert usage._plan_from("pro", "")["name"] == "Pro" and usage._plan_from("pro", "")["usd_month"] == 20
    assert usage._plan_from("claude_max", "default_claude_max_20x")["usd_month"] == 200
    assert usage._plan_from("", "x") is None


# --- history for the pace card's graph (todo vffj) ---------------------------------------------------------

def _reading(pct, at):
    return {"used_pct": pct, "at": usage._iso(at), "resets": usage._iso(RESET), "source": "live"}


def test_record_appends_new_readings_at_most_every_ten_minutes(tmp_path):
    p = tmp_path / "h.jsonl"
    t0 = START + dt.timedelta(days=2)
    assert usage.record(_reading(10, t0), p)
    assert not usage.record(_reading(10, t0), p)                              # same reading
    assert not usage.record(_reading(11, t0 + dt.timedelta(minutes=5)), p)    # too soon
    assert usage.record(_reading(12, t0 + dt.timedelta(minutes=10)), p)
    assert not usage.record({"used_pct": None, "at": None, "resets": None}, p)
    assert [r["pct"] for r in usage.read_history(p)] == [10, 12]


def test_history_keeps_this_week_one_point_per_half_hour_and_ends_at_now(tmp_path):
    p = tmp_path / "h.jsonl"
    old_reset = (RESET - dt.timedelta(days=7)).timestamp()
    rows = [{"t": (START - dt.timedelta(hours=5)).timestamp(), "pct": 99, "reset": old_reset}]       # last week
    rows += [{"t": (START + dt.timedelta(hours=10, minutes=m)).timestamp(), "pct": m / 10, "reset": RESET.timestamp()}
             for m in (0, 10, 20, 40)]
    usage.write_history(rows, p)
    now = START + dt.timedelta(hours=12)
    h = usage.history(_reading(7, now), p)
    assert h["start"] == usage._iso(START)
    assert h["points"] == [[10.33, 2.0], [10.67, 4.0], [12.0, 7]]


def test_only_real_readings_are_recorded(tmp_path):
    now = START + dt.timedelta(days=3)
    st(now, a=anchor(20, now), tmp_path=tmp_path)            # injected readings: a test, not the monitor
    assert usage.read_history() == []
