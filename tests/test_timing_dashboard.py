"""The Grafana timing dashboard JSON (magictodo/timing_dashboard.py): structure only, no Grafana."""

from magictodo import timing_dashboard as td


def panels():
    return td.dashboard("ds")["panels"]


def test_panels_do_not_overlap():
    cells = {}
    for p in panels():
        g = p["gridPos"]
        for x in range(g["x"], g["x"] + g["w"]):
            for y in range(g["y"], g["y"] + g["h"]):
                assert (x, y) not in cells, f"{p['title']} overlaps {cells[(x, y)]}"
                cells[(x, y)] = p["title"]
        assert g["x"] + g["w"] <= 24


def test_scatters_draw_y_equals_x_and_have_r2_beside_them():
    ps = panels()
    scatters = [p for p in ps if p["type"] == "xychart"]
    assert len(scatters) == 2
    for s in scatters:
        series = s["options"]["series"]
        assert [x["y"]["matcher"]["options"] for x in series] == ["actual", td.DIAG]
        assert len(s["targets"]) == 2 and "union(" in s["targets"][1]["query"]
        diag = [o for o in s["fieldConfig"]["overrides"] if o["matcher"]["options"] == td.DIAG][0]
        assert {"id": "custom.show", "value": "lines"} in diag["properties"]
        g = s["gridPos"]
        beside = [p for p in ps if p["title"] == "R²" and p["gridPos"]["x"] == g["x"] + g["w"]
                  and p["gridPos"]["y"] == g["y"]]
        assert len(beside) == 1
        q = beside[0]["targets"][0]["query"]
        assert td.R2_DIAG in q and td.R2_FIT in q and "math.log" in q
