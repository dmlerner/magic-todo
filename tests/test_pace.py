"""Weekly quota pace (magictodo/pace.py, MTD-t4swlh): display only since todo 9f01. Ahead of pace is
flagged `ahead`; behind, within the margin or near the reset is not."""
import datetime as dt
import json
import time

from magictodo import jobs, pace

UTC = dt.timezone.utc
# Reset Wed 2026-11-11 02:00 PST = 10:00 UTC. The week started Wed 2026-11-04 10:00 UTC.
RESET = dt.datetime(2026, 11, 11, 10, 0, tzinfo=UTC)
START = RESET - dt.timedelta(days=7)


def st(used, now, age_s=60, reset=RESET, **cfg):
    at = now - dt.timedelta(seconds=age_s)
    return pace.state(cfg, now, (used, at, reset))


def test_next_reset_is_wednesday_2am_pacific():
    assert pace.next_reset(START + dt.timedelta(days=3), pace._cfg({})).astimezone(UTC) == RESET
    assert pace.next_reset(RESET + dt.timedelta(minutes=1), pace._cfg({})).astimezone(UTC) == RESET + dt.timedelta(days=7)


def test_ahead_of_pace_is_flagged():
    s = st(70, START + dt.timedelta(days=3))   # 43% of the week gone, 70% used
    assert s["ahead"] and s["reason"].startswith("ahead of pace") and s["clears"]
    assert "waiting" not in s["reason"]   # display only: nothing waits on pace
    assert abs(s["elapsed_pct"] - 42.9) < 0.1


def test_behind_pace_or_within_margin_is_not_ahead():
    now = START + dt.timedelta(days=3)
    assert not st(30, now)["ahead"]
    assert not st(47, now)["ahead"]   # 4 points ahead: inside the 5 point margin
    assert st(49, now)["ahead"]


def test_near_reset_is_not_ahead_even_when_far_ahead():
    s = st(95, RESET - dt.timedelta(hours=6))
    assert not s["ahead"] and "reset within" in s["reason"]
    assert st(99, RESET - dt.timedelta(hours=13))["ahead"]


def test_clears_before_the_free_window():
    s = st(95, START + dt.timedelta(days=2))
    assert dt.datetime.fromisoformat(s["clears"]) <= RESET - dt.timedelta(hours=12)


def test_not_ahead_without_a_fresh_reading_or_when_disabled():
    now = START + dt.timedelta(days=3)
    assert not pace.state({}, now, None)["ahead"]
    assert not st(99, now, age_s=5 * 3600)["ahead"]
    assert not st(99, now, reset=RESET + dt.timedelta(days=7))["ahead"]   # a reading for another week
    assert not st(99, now, pace_enabled=False)["ahead"]


def test_reads_the_usage_monitors_file(tmp_path, monkeypatch):
    f = tmp_path / "anchor.json"
    f.write_text(json.dumps({"anchor_time": time.time(), "windows": {"seven_day": {"util": 61.0, "reset": RESET.timestamp()}}}))
    monkeypatch.setenv("MAGICTODO_USAGE_ANCHOR", str(f))
    pct, at, reset = pace.read_used()
    assert pct == 61.0 and reset == RESET
    f.write_text("nope")
    assert pace.read_used() is None


def test_settings_are_overridable():
    now = START + dt.timedelta(days=3)
    assert not st(70, now, pace_margin_pts=40)["ahead"]
    # Monday 02:00 reset: the week is a different 7 days
    assert pace.next_reset(now, pace._cfg({"pace_reset_day": "mon"})).astimezone(pace.ZoneInfo("America/Los_Angeles")).weekday() == 0




def test_nothing_decides_on_pace():
    """todo 9f01: pace is for Alex's eyes only. No hold() to call, and the backlog's cap ignores it."""
    from magictodo import backlog
    assert not hasattr(pace, "hold")
    assert backlog.daily_cap({"backlog_per_day": 10}) == (10, "backlog_per_day")
