"""The Grafana dashboard "Magic to-do task timing", built from code and uploaded by
`bin/todo-timing-influx --dashboard`. It reads the `magictodo` Influx bucket that
timing_influx.py fills. Edit here and re-upload rather than in the Grafana UI: an upload overwrites
the dashboard (uid UID). See docs/timing.md ("Dashboard").

Grafana config: ~/.config/magic-todo/grafana.json {"url", "user", "password", "datasource_uid"},
or the file named by MAGICTODO_GRAFANA.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.request
from pathlib import Path

UID = "magictodo-timing"
TITLE = "Magic to-do task timing"
# Fixed colours per kind of work, the same in every panel (Grafana's palette names).
KIND_COLOR = {"claude": "blue", "step": "orange", "alex": "green"}
ROLL = 20   # predictions per rolling window in the backtest panels

BASE = 'from(bucket: "magictodo")\n  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'


def flt(measurement: str, field: str, kind: str | None = None) -> str:
    k = f' and r.kind == "{kind}"' if kind else ""
    return BASE + f'  |> filter(fn: (r) => r._measurement == "{measurement}" and r._field == "{field}"{k})\n'


def target(query: str, ref: str = "A", ds: str = "") -> dict:
    return {"refId": ref, "datasource": {"type": "influxdb", "uid": ds}, "query": query}


def kind_overrides(names: dict[str, str]) -> list[dict]:
    """Colour each series by the kind it shows. `names` maps series name -> kind."""
    return [{"matcher": {"id": "byName", "options": n},
             "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": KIND_COLOR[k]}}]}
            for n, k in names.items()]


def stat(title, query, unit, x, desc="", decimals=None) -> dict:
    p = {"type": "stat", "title": title, "description": desc, "gridPos": {"x": x, "y": 0, "w": 4, "h": 4},
         "targets": [target(query)],
         "fieldConfig": {"defaults": {"unit": unit, "color": {"mode": "fixed", "fixedColor": "text"}},
                         "overrides": []},
         "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                     "colorMode": "none", "graphMode": "none", "textMode": "value", "justifyMode": "center"}}
    if decimals is not None:
        p["fieldConfig"]["defaults"]["decimals"] = decimals
    return p


def timeseries(title, targets, pos, unit="s", log=True, desc="", overrides=(), custom=None, defaults=None) -> dict:
    c = {"drawStyle": "line", "lineWidth": 2, "pointSize": 5, "showPoints": "never", "spanNulls": True,
         "fillOpacity": 0, "axisSoftMin": None}
    if log:
        c["scaleDistribution"] = {"type": "log", "log": 2}
    c.update(custom or {})
    d = {"unit": unit, "custom": c}
    d.update(defaults or {})
    return {"type": "timeseries", "title": title, "description": desc, "gridPos": pos, "targets": targets,
            "fieldConfig": {"defaults": d, "overrides": list(overrides)},
            "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                        "tooltip": {"mode": "multi", "sort": "none"}}}


def points_overrides(name: str, kind: str) -> list[dict]:
    return [{"matcher": {"id": "byName", "options": name},
             "properties": [{"id": "custom.drawStyle", "value": "points"}, {"id": "custom.pointSize", "value": 8},
                            {"id": "color", "value": {"mode": "fixed", "fixedColor": KIND_COLOR[kind]}}]}]


def work_panel(kind: str, label: str, pos: dict, ds: str) -> dict:
    """Each finished item as a dot, and the daily median as a line, on one log axis."""
    q = flt("sample", "active_s", kind) + "  |> group()\n  |> keep(columns: [\"_time\", \"_value\"])\n"
    a = q + f'  |> sort(columns: ["_time"])\n  |> rename(columns: {{_value: "{label}"}})'
    b = q + ('  |> aggregateWindow(every: 1d, fn: median, createEmpty: false)\n'
         '  |> keep(columns: ["_time", "_value"])\n  |> rename(columns: {_value: "daily median"})')
    ov = points_overrides(label, kind) + [{"matcher": {"id": "byName", "options": "daily median"},
                                           "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": "text"}}]}]
    return timeseries(f"Work time per finished {label}", [target(a, "A", ds), target(b, "B", ds)], pos,
                      desc=f"Active minutes of work for each finished {label} (docs/timing.md, The measures), "
                           "and the median of each day. Log scale.", overrides=ov)


# Colour by finish time: plasma runs dark purple (oldest) to bright yellow (newest), monotone in
# lightness, so the newest dots stand out on Grafana's dark background. (Blues were too dim there.)
TIME_SCHEME = "continuous-plasma"
# XY chart re-migrates any panel without pluginVersion (or < 11.1) as the old format, which turns
# manual series into nothing ("No data"). Grafana here is 13.2.
XY_PLUGIN_VERSION = "13.2.3"


def backtest_pairs(kind: str) -> str:
    """One row per backtested item of `kind`, with predicted_s and actual_s side by side."""
    return (BASE + f'  |> filter(fn: (r) => r._measurement == "backtest" and r.kind == "{kind}" and '
            '(r._field == "predicted_s" or r._field == "actual_s"))\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n  |> group()\n')


DIAG = "y = x"


def diagonal_query(kind: str) -> str:
    """Two points, (lo, lo) and (hi, hi), spanning every predicted and actual value shown, in minutes:
    the y = x line the scatter is read against."""
    return ("d = " + BASE + f'  |> filter(fn: (r) => r._measurement == "backtest" and r.kind == "{kind}" and '
            '(r._field == "predicted_s" or r._field == "actual_s") and r._value > 0.0)\n'
            '  |> group()\n  |> map(fn: (r) => ({_time: r._time, _value: float(v: r._value) / 60.0}))\n'
            'union(tables: [d |> min(), d |> max()])\n'
            f'  |> map(fn: (r) => ({{x: r._value, "{DIAG}": r._value}}))\n  |> sort(columns: ["x"])')


def scatter(kind: str, label: str, pos: dict, ds: str) -> dict:
    q = (backtest_pairs(kind) +
         '  |> map(fn: (r) => ({predicted: r.predicted_s / 60.0, actual: r.actual_s / 60.0, '
         'finished: float(v: uint(v: r._time)) / 1000000.0}))')
    axis = {"scaleDistribution": {"type": "log", "log": 2}, "axisPlacement": "auto"}
    by = lambda n: {"matcher": {"id": "byName", "options": n}}
    return {"type": "xychart", "pluginVersion": XY_PLUGIN_VERSION,
            "title": f"Predicted vs actual, {label} (backtest)", "gridPos": pos,
            "description": "Each dot is one finished item: what the predictor would have said before it started "
                           "(x) against what it took (y), in minutes. The dashed line is y = x: on it = right; "
                           "above = took longer. Colour is when it finished: dark purple = oldest in the time "
                           "range, yellow = newest. Getting better = the yellow dots hug the line more tightly "
                           "than the purple ones. R² beside it scores the same dots.",
            "targets": [target(q, "A", ds), target(diagonal_query(kind), "B", ds)],
            "fieldConfig": {"defaults": {"unit": "m", "custom": {**axis, "show": "points", "pointSize": {"fixed": 7},
                                                                   "fillOpacity": 85},
                                         "color": {"mode": "fixed", "fixedColor": KIND_COLOR[kind]}},
                            "overrides": [{**by("finished"), "properties": [
                                {"id": "unit", "value": "dateTimeAsLocal"},
                                {"id": "color", "value": {"mode": TIME_SCHEME}}]},
                                {**by(DIAG), "properties": [
                                {"id": "custom.show", "value": "lines"},
                                {"id": "custom.lineWidth", "value": 1},
                                {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [6, 4]}},
                                {"id": "color", "value": {"mode": "fixed", "fixedColor": "text"}}]}]},
            "options": {"mapping": "manual",
                        "series": [{"frame": {"matcher": {"id": "byIndex", "options": 0}}, "x": by("predicted"), "y": by("actual"), "color": by("finished")},
                                   {"frame": {"matcher": {"id": "byIndex", "options": 1}}, "x": by("x"), "y": by(DIAG)}],
                        "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom"},
                        "tooltip": {"mode": "single"}}}


R2_DIAG, R2_FIT = "R² vs y = x", "r² of the fit"


def r2_query(kind: str) -> str:
    """Over log(predicted) and log(actual): R² about the y = x line (1 - sum of squared misses / variance
    of log actual; 1 = every dot on the line, 0 = no better than guessing the average, negative = worse),
    and the squared correlation (how well the best straight line fits, ignoring a constant bias)."""
    acc = ", ".join(f"{k}: accumulator.{k} + {v}" for k, v in (
        ("n", "1.0"), ("sa", "r.a"), ("sp", "r.p"), ("saa", "r.a * r.a"), ("spp", "r.p * r.p"),
        ("sap", "r.a * r.p"), ("res", "(r.a - r.p) * (r.a - r.p)")))
    return ('import "math"\n' + backtest_pairs(kind) +
            '  |> filter(fn: (r) => r.predicted_s > 0.0 and r.actual_s > 0.0)\n'
            '  |> map(fn: (r) => ({a: math.log(x: float(v: r.actual_s)), p: math.log(x: float(v: r.predicted_s))}))\n'
            '  |> reduce(identity: {n: 0.0, sa: 0.0, sp: 0.0, saa: 0.0, spp: 0.0, sap: 0.0, res: 0.0},\n'
            f'            fn: (r, accumulator) => ({{{acc}}}))\n'
            '  |> map(fn: (r) => {\n'
            '        vaa = r.saa - r.sa * r.sa / r.n\n'
            '        vpp = r.spp - r.sp * r.sp / r.n\n'
            '        vap = r.sap - r.sa * r.sp / r.n\n'
            f'        return {{"{R2_DIAG}": 1.0 - r.res / vaa, "{R2_FIT}": vap * vap / (vaa * vpp), items: r.n}}\n'
            '    })')


def r2_panel(kind: str, label: str, pos: dict, ds: str) -> dict:
    p = stat("R²", r2_query(kind), "none", 0,
             f"How well the predictions explain the actual times of the {label} in the scatter beside it, in log "
             f"space (both axes are log). {R2_DIAG}: 1 = every dot on the dashed line, 0 = no better than "
             "guessing the same time for everything, below 0 = worse than that. "
             f"{R2_FIT}: squared correlation of log predicted and log actual, the share explained by the best "
             "straight line; it ignores a constant bias, so a high fit with a low R² vs y = x means the "
             "predictions are consistently off by a factor that a recalibration would fix.", 2)
    p["gridPos"] = pos
    p["options"]["textMode"] = "value_and_name"
    p["transformations"] = [{"id": "organize", "options": {"indexByName": {R2_DIAG: 0, R2_FIT: 1, "items": 2}}}]
    p["fieldConfig"]["overrides"] = [{"matcher": {"id": "byName", "options": "items"},
                                      "properties": [{"id": "decimals", "value": 0}]}]
    return p


def then_vs_now(kind: str, label: str, pos: dict, ds: str) -> dict:
    """Rolling miss of the prediction as made at the time (the version live then) beside today's
    predictor on the same items (timing_versions.as_made)."""
    targets = []
    for i, (field, name) in enumerate((("err", "as made then"), ("err_now", "today's predictor"))):
        q = ('import "math"\n' + flt("as_made", field, kind) + '  |> group()\n  |> sort(columns: ["_time"])\n'
             f"  |> movingAverage(n: {ROLL})\n"
             "  |> map(fn: (r) => ({r with _value: math.pow(x: 2.0, y: r._value)}))\n"
             f'  |> keep(columns: ["_time", "_value"])\n  |> rename(columns: {{_value: "{name}"}})')
        targets.append(target(q, "AB"[i], ds))
    ov = [{"matcher": {"id": "byName", "options": "as made then"},
           "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": KIND_COLOR[kind]}}]},
          {"matcher": {"id": "byName", "options": "today's predictor"},
           "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": "text"}},
                          {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [6, 4]}},
                          {"id": "custom.lineWidth", "value": 1}]}]
    return timeseries(f"Typical miss, {label}: as predicted then vs today", targets, pos, unit="x", log=True,
                      desc=f"Rolling {ROLL} finished {label}, as a factor (2 = off by 2x). Solid: scored by the "
                           "predictor version that was live when each finished (what the app showed then). "
                           "Dashed: today's predictor replayed on the same items. Falling = getting better; "
                           "a gap = a code change helped (or hurt). Starts when the predictor was first built.",
                      overrides=ov)


def versions_table(pos: dict, ds: str) -> dict:
    q = ('from(bucket: "magictodo")\n  |> range(start: 0)\n'
         '  |> filter(fn: (r) => r._measurement == "version_score" and (r.kind == "claude" or r.kind == "step"))\n'
         '  |> pivot(rowKey: ["_time", "version", "kind"], columnKey: ["_field"], valueColumn: "_value")\n'
         '  |> group()\n  |> sort(columns: ["_time"], desc: true)\n'
         '  |> map(fn: (r) => ({version: r.version, work: if r.kind == "claude" then "jobs" else "steps", '
         'items: r.n, "typical miss": r.miss, "within 2x": r.within_2x}))')
    return table("Each predictor version, scored on all finished work", q, pos, ds,
                 "Every committed version of the predictor (timing.py) replayed over all finished work, each "
                 "item predicted only from what finished before it (timing_versions.py; todo timing --versions). "
                 "Same items for every version, so the rows compare the code alone. Lower miss and higher "
                 "within 2x are better. Not limited by the time picker.",
                 [unit_col("typical miss", "x", 2), unit_col("within 2x", "percentunit", 0),
                 ] + [{"matcher": {"id": "byName", "options": n}, "properties": [{"id": "custom.width", "value": w}]}
                      for n, w in (("version", 175), ("work", 60), ("items", 60))], "version",
                 ["version", "work", "items", "typical miss", "within 2x"])


def rolling(field: str, pos: dict, title: str, unit: str, desc: str, ds: str, factor=False, log=False,
            max_=None) -> dict:
    targets = []
    names = {}
    for i, (kind, label) in enumerate((("claude", "jobs"), ("step", "steps"))):
        q = (flt("backtest", field, kind) + '  |> group()\n  |> sort(columns: ["_time"])\n  |> toFloat()\n'
             f"  |> movingAverage(n: {ROLL})\n")
        if factor:
            q = 'import "math"\n' + q + "  |> map(fn: (r) => ({r with _value: math.pow(x: 2.0, y: r._value)}))\n"
        q += f'  |> keep(columns: ["_time", "_value"])\n  |> rename(columns: {{_value: "{label}"}})'
        targets.append(target(q, "AB"[i], ds))
        names[label] = kind
    d = {"min": 0} if not log else {}
    if max_ is not None:
        d["max"] = max_
    return timeseries(title, targets, pos, unit=unit, log=log, desc=desc, overrides=kind_overrides(names),
                      defaults=d)


def calibration_points(pos: dict, ds: str) -> dict:
    q = (flt("sample", "ratio") + '  |> map(fn: (r) => ({_time: r._time, _value: r._value, '
         'series: r.estimate_by + " " + r.kind}))\n  |> group(columns: ["series"])\n  |> sort(columns: ["_time"])')
    return timeseries("Calibration: actual / estimate, each item", [target(q, "A", ds)], pos, unit="x",
                      desc="Each estimated item that finished: how long it took divided by its estimate, by who "
                           "estimated it (claude, web, cli) and kind. 1 = spot on, 2 = took twice as long. The "
                           "predictor multiplies new estimates by each estimator's median.",
                      custom={"drawStyle": "points", "pointSize": 8, "axisSoftMax": 2,
                              "thresholdsStyle": {"mode": "line"}},
                      defaults={"displayName": "${__field.labels.series}", "decimals": 2,
                                "thresholds": {"mode": "absolute", "steps": [
                          {"color": "transparent", "value": None}, {"color": "text", "value": 1}]}})


def table(title: str, query: str, pos: dict, ds: str, desc: str, overrides: list, sort: str,
          order: list[str]) -> dict:
    return {"type": "table", "transformations": [{"id": "organize", "options": {
                "indexByName": {n: i for i, n in enumerate(order)}}}], "title": title, "description": desc, "gridPos": pos, "targets": [target(query, "A", ds)],
            "fieldConfig": {"defaults": {"custom": {"align": "auto"}}, "overrides": overrides},
            "options": {"showHeader": True, "sortBy": [{"displayName": sort, "desc": True}],
                        "cellHeight": "sm"}}


def gauge_col(name: str, unit: str, color: str) -> dict:
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": "unit", "value": unit},
                           {"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "basic"}},
                           {"id": "color", "value": {"mode": "fixed", "fixedColor": color}}]}


def unit_col(name: str, unit: str, decimals=None) -> dict:
    props = [{"id": "unit", "value": unit}]
    if decimals is not None:
        props.append({"id": "decimals", "value": decimals})
    return {"matcher": {"id": "byName", "options": name}, "properties": props}


def calibration_table(pos: dict, ds: str) -> dict:
    base = flt("sample", "ratio") + '  |> group(columns: ["estimate_by", "kind"])\n'
    full = (f"n = {base}  |> count()\nm = {base}  |> median()\n"
            'join(tables: {n: n, m: m}, on: ["estimate_by", "kind"])\n'
            '  |> map(fn: (r) => ({estimator: r.estimate_by, kind: r.kind, items: r._value_n, '
            '"median actual/estimate": r._value_m}))\n  |> group()')
    return table("Calibration per estimator", full, pos, ds,
                 "Median actual/estimate per estimator and kind, over the time range. Under 1: the estimates run "
                 "long; over 1: short.", [unit_col("median actual/estimate", "x", 2)], "items",
                 ["estimator", "kind", "items", "median actual/estimate"])


def projects_table(pos: dict, ds: str) -> dict:
    base = flt("sample", "active_s", "claude") + '  |> group(columns: ["project"])\n'
    q = (f"m = {base}  |> median()\n"
         f"n = {base}  |> count()\n"
         f"s = {base}  |> sum()\n"
         'mn = join(tables: {m: m, n: n}, on: ["project"])\n'
         'join(tables: {mn: mn, s: s}, on: ["project"])\n'
         '  |> map(fn: (r) => ({project: r.project, jobs: r._value_n, "median job": r._value_m, '
         '"total work": r._value}))\n  |> group()')
    return table("Claude jobs per project", q, pos, ds,
                 "Finished Claude jobs per project over the time range: how many, the median active time of one, "
                 "and the total.", [gauge_col("median job", "s", KIND_COLOR["claude"]), unit_col("total work", "s")],
                 "median job", ["project", "jobs", "median job", "total work"])


def dashboard(ds: str) -> dict:
    jobs, steps = flt("sample", "active_s", "claude"), flt("sample", "active_s", "step")
    bt = lambda k: flt("backtest", "within_2x", k) + "  |> group()\n  |> toFloat()\n  |> mean()"
    panels = [
        stat("Claude jobs finished", jobs + "  |> group()\n  |> count()", "none", 0),
        stat("Median job", jobs + "  |> group()\n  |> median()", "s", 4, "Active work time of one Claude job."),
        stat("Median step", steps + "  |> group()\n  |> median()", "s", 8, "Active work time of one progress-bar step."),
        stat("Claude work, total", jobs + "  |> group()\n  |> sum()", "s", 12),
        stat("Jobs predicted within 2x", bt("claude"), "percentunit", 16,
             "Backtest: share of jobs whose prediction (made before they started) was within a factor of 2.", 0),
        stat("Steps predicted within 2x", bt("step"), "percentunit", 20, "", 0),
        work_panel("claude", "Claude job", {"x": 0, "y": 4, "w": 12, "h": 9}, ds),
        work_panel("step", "step", {"x": 12, "y": 4, "w": 12, "h": 9}, ds),
        scatter("claude", "jobs", {"x": 0, "y": 13, "w": 10, "h": 9}, ds),
        r2_panel("claude", "jobs", {"x": 10, "y": 13, "w": 2, "h": 9}, ds),
        scatter("step", "steps", {"x": 12, "y": 13, "w": 10, "h": 9}, ds),
        r2_panel("step", "steps", {"x": 22, "y": 13, "w": 2, "h": 9}, ds),
        rolling("err", {"x": 0, "y": 22, "w": 12, "h": 8}, f"Typical miss, rolling {ROLL} predictions", "x",
                "Backtest error as a factor: 2 means predictions were off by 2x either way (the geometric mean "
                f"of predicted/actual misses over the last {ROLL} finished items). Lower is better.", ds,
                factor=True, log=True),
        rolling("within_2x", {"x": 12, "y": 22, "w": 12, "h": 8}, f"Within 2x, rolling {ROLL} predictions",
                "percentunit", f"Share of the last {ROLL} finished items whose prediction was within 2x. "
                               "Higher is better.", ds, max_=1),
        then_vs_now("claude", "jobs", {"x": 0, "y": 30, "w": 7, "h": 8}, ds),
        then_vs_now("step", "steps", {"x": 7, "y": 30, "w": 7, "h": 8}, ds),
        versions_table({"x": 14, "y": 30, "w": 10, "h": 8}, ds),
        calibration_points({"x": 0, "y": 38, "w": 14, "h": 9}, ds),
        calibration_table({"x": 14, "y": 38, "w": 10, "h": 9}, ds),
        projects_table({"x": 0, "y": 47, "w": 24, "h": 16}, ds),
    ]
    for i, p in enumerate(panels, 1):
        p["id"] = i
        p["datasource"] = {"type": "influxdb", "uid": ds}
        for t in p["targets"]:
            t["datasource"]["uid"] = ds
    return {"uid": UID, "title": TITLE, "tags": ["magic-todo"], "timezone": "browser", "schemaVersion": 39,
            "time": {"from": "now-7d", "to": "now"}, "refresh": "15m", "panels": panels,
            "description": "How long tasks take: magic-todo docs/timing.md. Data: todo-timing-influx, every 15 min."}


def config() -> dict:
    p = Path(os.environ.get("MAGICTODO_GRAFANA") or Path.home() / ".config/magic-todo/grafana.json")
    return json.loads(p.read_text())


def upload(cfg: dict | None = None) -> str:
    """Create or overwrite the dashboard; returns its URL path."""
    cfg = cfg or config()
    body = json.dumps({"dashboard": dashboard(cfg["datasource_uid"]), "overwrite": True,
                       "message": "todo-timing-influx --dashboard"}).encode()
    auth = base64.b64encode(f"{cfg['user']}:{cfg['password']}".encode()).decode()
    req = urllib.request.Request(f"{cfg['url'].rstrip('/')}/api/dashboards/db", data=body, method="POST",
                                 headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())["url"]
