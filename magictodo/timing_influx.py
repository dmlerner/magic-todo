"""bin/todo-timing-influx: push the timing samples and the backtest to InfluxDB for Grafana.

Run by todo-timing-influx.timer. Each run writes every point (Influx overwrites a point with the
same series and time) and deletes only the points the last run wrote that are gone now (their
tags, time or field set changed), each with a one-second, all-tags delete. The keys the last run
wrote are kept in ~/.local/share/magic-todo/timing-influx-keys.json. A delete over the whole
history took more than 30 s on this Influx (MTD-xis73u), so it is only done by `--full`.
The Grafana dashboard "Magic to-do task timing" reads it. See docs/timing.md ("Dashboard").

Measurements, timestamped when the work finished:
  sample,kind=,project=,how=,estimate_by=,task=   active_s wall_s wait_s estimate_min ratio cost_usd title
  backtest,kind=,how=,project=,task=              predicted_s actual_s low_s high_s err within_2x inside
  as_made,kind=,version=,task=                    err err_now within_2x within_2x_now
  version_score,kind=,version=                    n miss within_2x   (timestamped at the version's commit)
`ratio` is actual/estimate (only when an estimate was set). `err` is |log2(predicted/actual)|.
`as_made` scores each item with the predictor version live when it finished (`err`) and today's
(`err_now`); `version_score` is each version's score on all finished work (timing_versions.py).

Config: ~/.config/magic-todo/influx.json {"url", "org", "bucket", "token"} (chmod 600), or the
file named by MAGICTODO_INFLUX.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from . import timing, timing_versions
from .store import Store

MEASUREMENTS = ("sample", "backtest", "as_made", "version_score")


def config_path() -> Path:
    return Path(os.environ.get("MAGICTODO_INFLUX") or Path.home() / ".config/magic-todo/influx.json")


def _tag(v) -> str:
    return str(v).replace("\\", "\\\\").replace(",", r"\,").replace("=", r"\=").replace(" ", r"\ ")


def _field(v) -> str:
    if isinstance(v, bool):
        return "1i" if v else "0i"
    if isinstance(v, int):
        return f"{v}i"
    if isinstance(v, float):
        return repr(v)
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def line(measurement: str, tags: dict, fields: dict, when: str) -> str | None:
    """One line-protocol point; None when it has no fields. `when` is an ISO time (seconds)."""
    p = _point(measurement, tags, fields, when)
    return p and p[1]


def _point(measurement: str, tags: dict, fields: dict, when: str) -> tuple[tuple, str] | None:
    """(key, line) for one point; None when it has no fields. The key is (measurement, sorted
    tags, time, field names): what identifies the point to Influx, plus its field set, since a
    rewrite merges fields and so would keep a field the new point no longer has."""
    fields = {k: v for k, v in fields.items() if v is not None}
    if not fields:
        return None
    tags = tuple(sorted((k, str(v)) for k, v in tags.items() if v not in (None, "")))
    t = ",".join(f"{k}={_tag(v)}" for k, v in tags)
    f = ",".join(f"{k}={_field(v)}" for k, v in fields.items())
    ts = int(timing.parse(when).timestamp())
    return (measurement, tags, ts, tuple(sorted(fields))), f"{measurement}{',' + t if t else ''} {f} {ts}"


def points(data: timing.Data, mx=()) -> list[str]:
    """Line protocol for the samples, the backtest and, given `mx` (timing_versions.matrix), the
    predictor versions."""
    return [p[1] for p in keyed_points(data, mx)]


def keyed_points(data: timing.Data, mx=()) -> list[tuple[tuple, str]]:
    """points() with each point's key (see _point)."""
    out = []
    for s in data.samples():
        est = s["estimate_min"]
        ratio = s["active_s"] / (est * 60) if est and s["active_s"] else None
        out.append(_point("sample",
                        {"kind": s["kind"], "project": s["project"] or "none", "how": s["how"],
                         "estimate_by": s["estimate_by"], "task": s["task"]},
                        {"active_s": _num(s["active_s"]), "wall_s": _num(s["wall_s"]), "wait_s": _num(s["wait_s"]),
                         "estimate_min": _num(est), "ratio": _num(ratio), "cost_usd": _num(s["cost_usd"]),
                         "title": s["title"][:200]},
                        s["done"]))
    live = timing_versions.live_rows(mx)   # the matrix's newest version is the live one, already replayed
    for r in live if live is not None else timing.backtest_rows(data):
        out.append(_point("backtest",
                        {"kind": r["kind"], "how": r["how"], "project": r["project"] or "none", "task": r["task"]},
                        {"predicted_s": _num(r["predicted_s"]), "actual_s": _num(r["active_s"]),
                         "low_s": _num(r["low_s"]), "high_s": _num(r["high_s"]), "err": _num(r["err"]),
                         "within_2x": r["err"] <= 1, "inside": bool(r["inside"])},
                        r["done"]))
    for r in timing_versions.as_made(mx):
        out.append(_point("as_made", {"kind": r["kind"], "version": r["version"], "task": r["task"]},
                        {"err": _num(r["err"]), "err_now": _num(r["err_now"]),
                         "within_2x": r["err"] <= 1, "within_2x_now": r["err_now"] <= 1}, r["done"]))
    for v, rows in mx:
        for kind, _ in timing_versions.KINDS:
            sc = timing_versions.score([r for r in rows if r["kind"] == kind])
            if sc["n"]:
                out.append(_point("version_score", {"kind": kind, "version": v["label"]},
                                {"n": sc["n"], "miss": _num(sc["miss"]), "within_2x": _num(sc["within_2x"])},
                                v["date"]))
    return [p for p in out if p]


def _num(v) -> float | None:
    return None if v is None else float(v)


def keys_path() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo")) / "timing-influx-keys.json"


def _req(cfg: dict, path: str, query: dict, body: bytes, ctype: str, timeout: float = 120):
    url = f"{cfg['url'].rstrip('/')}{path}?{urllib.parse.urlencode(query)}"
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Authorization": f"Token {cfg['token']}", "Content-Type": ctype})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


def _utc(ts: int) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _quote(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def delete_body(key: tuple) -> dict:
    """The delete for exactly one old point: its measurement and every tag, in its own second.
    Run before the writes: the predicate also matches a new point with these tags plus more."""
    m, tags, ts, _ = key
    pred = " AND ".join([f"_measurement={_quote(m)}"] + [f"{k}={_quote(v)}" for k, v in tags])
    return {"start": _utc(ts), "stop": _utc(ts + 1), "predicate": pred}


def _load_keys() -> set | None:
    try:
        return {(m, tuple(map(tuple, tags)), ts, tuple(f)) for m, tags, ts, f in json.loads(keys_path().read_text())}
    except (OSError, ValueError, TypeError):
        return None


def _save_keys(keys) -> None:
    f = keys_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(keys)))
    tmp.replace(f)


def push(cfg: dict, keyed: list[tuple[tuple, str]], full: bool = False) -> dict:
    """Make the bucket's measurements hold `keyed` (keyed_points): delete the points the last push
    wrote that are gone now, then write everything. With no record of the last push nothing is
    deleted (a stale point from before stays until `--full`). `full` first deletes the
    measurements over all time (slow: over 30 s on this Influx). Returns counts for the log line."""
    q = {"org": cfg["org"], "bucket": cfg["bucket"]}
    keys = {k for k, _ in keyed}
    prev = None if full else _load_keys()
    if full:
        stop = _utc(int(dt.datetime.now(dt.timezone.utc).timestamp()) + 86400)
        for m in MEASUREMENTS:
            body = {"start": "1970-01-01T00:00:00Z", "stop": stop, "predicate": f"_measurement={_quote(m)}"}
            _req(cfg, "/api/v2/delete", q, json.dumps(body).encode(), "application/json", timeout=900)
    stale = sorted(prev - keys) if prev else []
    for k in stale:
        _req(cfg, "/api/v2/delete", q, json.dumps(delete_body(k)).encode(), "application/json")
    lines = [ln for _, ln in keyed]
    for i in range(0, len(lines), 5000):
        _req(cfg, "/api/v2/write", {**q, "precision": "s"}, "\n".join(lines[i:i + 5000]).encode(),
             "text/plain; charset=utf-8")
    _save_keys(keys)
    return {"written": len(lines), "stale_deleted": len(stale), "full": full}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="todo-timing-influx", description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the line protocol instead of pushing")
    ap.add_argument("--dashboard", action="store_true",
                    help="(re)upload the Grafana dashboard from timing_dashboard.py, then push")
    ap.add_argument("--full", action="store_true",
                    help="delete the measurements over all time before writing (slow; normally only "
                         "the points that went away are deleted)")
    args = ap.parse_args(argv)
    if args.dashboard:
        from . import timing_dashboard
        print("dashboard:", timing_dashboard.upload(), file=sys.stderr)
    store = Store()
    data = timing.Data.load(store)
    try:
        mx = timing_versions.matrix(data)
    except Exception as e:   # no sl, or no history: the rest of the dashboard still updates
        print(f"todo-timing-influx: predictor versions skipped: {e!r}", file=sys.stderr)
        mx = []
    keyed = keyed_points(data, mx)
    if args.dry_run:
        print("\n".join(ln for _, ln in keyed))
        return 0
    cfg = json.loads(config_path().read_text())
    n = push(cfg, keyed, full=args.full)
    print(f"pushed {n['written']} points to {cfg['bucket']}, deleted {n['stale_deleted']} stale"
          f"{' (full rewrite)' if n['full'] else ''}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
