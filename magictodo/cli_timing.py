"""bin/todo timing / timer / took: how long tasks take (docs/timing.md). Thin wrappers over timing.py,
which the API (timing_api.py) calls too."""

from __future__ import annotations

import argparse
import json

from . import timing
from .model import path_title, resolve
from .store import Store

fmt = timing.fmt


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")


def add_parser(sub) -> None:
    p = sub.add_parser("timing", help="how long tasks take: one task's history and prediction, or the stats")
    p.add_argument("task", nargs="?", help="a task (id or title fragment); none: the stats by kind and project")
    p.add_argument("--backtest", action="store_true",
                   help="replay history: predict each finished task from the ones before it, and score")
    p.add_argument("--versions", action="store_true",
                   help="replay every version of the predictor on the same work: is predicting getting better?")
    p.add_argument("--samples", action="store_true", help="every measured completion (with --json: all fields)")
    p.add_argument("--kind", choices=("claude", "step", "alex"), help="--samples: only this kind")
    p.add_argument("-n", type=int, default=30, help="--samples: the newest N (default 30; 0 = all)")
    _common(p)

    p = sub.add_parser("timer", help="start or drop the timer on a task you are about to do "
                                     "(ticking it then records how long it took)")
    p.add_argument("action", choices=("start", "stop"))
    p.add_argument("task")
    _common(p)

    p = sub.add_parser("took", help="say how long a task's last completion took: todo took X 20m")
    p.add_argument("task")
    p.add_argument("duration", help="20m, 1h30m, 1.5h, or minutes")
    _common(p)


def _out(args, data, text: str) -> None:
    print(json.dumps(data, indent=1, ensure_ascii=False, default=str) if getattr(args, "json", False) else text)


def _pred_line(p: dict | None) -> str:
    if not p:
        return "prediction: none yet (no finished task like it has a measured time)"
    return (f"prediction: ~{fmt(p['active_s'])} of work (range {fmt(p['low_s'])}–{fmt(p['high_s'])}; "
            f"{p['basis']})")


def _sample_line(s: dict) -> str:
    act = fmt(s["active_s"]) if s["active_s"] is not None else "—"
    wall = fmt(s["wall_s"]) if s["wall_s"] is not None else "?"
    extra = f"  waited {fmt(s['wait_s'])}" if s.get("wait_s") else ""
    est = f"  est {fmt(s['estimate_min'] * 60)}" if s.get("estimate_min") else ""
    return f"{s['done'][:16]}  {act:>7} work  {wall:>7} start-to-done{extra}{est}  [{s['how']}]"


def run(args, store: Store) -> int:
    if args.cmd == "timer":
        t, _ = timing.timer(store, args.source, args.task, args.action == "start")
        _out(args, t, ("timer started: " if args.action == "start" else "timer dropped: ") + t["title"])
        return 0
    if args.cmd == "took":
        t, ev = timing.report_took(store, args.source, args.task, args.duration)
        _out(args, {"task": t, "took_s": ev[-1]["took_s"]}, f"took {fmt(ev[-1]['took_s'])}: {t['title']}")
        return 0

    data = timing.Data.load(store)
    if args.backtest:
        bt = timing.backtest(data)
        lines = [f"Backtest: {bt['covered']} measured completions predicted from the ones before them.",
                 "err = typical miss as log2 (1.0 = off by 2x); in range = inside the predicted 25–75% range.", ""]
        for key in ("kind", "how"):
            for k, v in sorted(bt[key].items()):
                lines.append(f"  {key} {k:8s} n={v['n']:4d}  median err {v['median_err']:.2f}  "
                             f"within 2x {v['within_2x']:.0%}  in range {v['in_range']:.0%}")
        _out(args, bt, "\n".join(lines))
        return 0
    if args.versions:
        from . import timing_versions
        sm = timing_versions.summary(data)
        _out(args, sm, timing_versions.report(sm))
        return 0
    if args.samples:
        ss = [s for s in data.samples() if not args.kind or s["kind"] == args.kind]
        ss = ss[-args.n:] if args.n else ss
        _out(args, ss, "\n".join(f"{s['task']}  {s['kind']:6s} {_sample_line(s)}  {s['title'][:60]}" for s in ss)
             or "(no samples)")
        return 0
    if args.task:
        t = resolve(data.tasks, args.task)
        tt = timing.task_timing(data, t["id"])
        path = path_title(data.tasks, t["id"])
        lines = [f"{t['id']}  {t['title']}" + (f"  (in {path})" if path else "")]
        if t.get("estimate") is not None:
            lines.append(f"estimate: {fmt(t['estimate'] * 60)}")
        if t.get("started"):
            lines.append(f"timer running since {t['started'][11:16]}")
        lines.append(_pred_line(tt["prediction"]))
        pr = tt["progress"]
        if pr:
            left = f", about {fmt(pr['left_s'])} left by its {pr['steps_open']} open steps" if pr["left_s"] else ""
            lines.append(f"Claude so far: {fmt(pr['active_s'])} of session time{left}")
        if tt["history"]:
            lines.append("measured:")
            lines += ["  " + _sample_line(s) for s in tt["history"]]
        _out(args, tt, "\n".join(lines))
        return 0

    st = timing.stats(data)
    lines = ["Typical time per finished piece of work (median):"]
    for k, v in st["kinds"].items():
        lines.append(f"  {timing.KIND_NAMES[k]:11s} n={v['n']:4d}  measured {v['measured']:4d}  "
                     f"work {fmt(v['active_median_s'])}  start-to-done {fmt(v['wall_median_s'])}")
    lines.append("By project (5 or more; --json for all):")
    for r in [r for r in st["projects"] if r["n"] >= 5]:
        lines.append(f"  {timing.KIND_NAMES[r['kind']]:11s} {(r['project'] or '?')[:40]:40s} n={r['n']:4d}  "
                     f"work {fmt(r['active_median_s'])}  start-to-done {fmt(r['wall_median_s'])}")
    if st["calibration"]:
        lines.append("Estimates vs actual (median actual/estimate, by who estimated and what kind of work):")
        for by, v in st["calibration"].items():
            lines.append(f"  {by:22s} n={v['n']:4d}  ×{v['median_ratio']}")
    _out(args, st, "\n".join(lines))
    return 0
