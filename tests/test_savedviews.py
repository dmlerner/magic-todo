"""Saved views: store, API, CLI, --view and the live event (docs/design-calendar-filters.md 6.5)."""

import json

import pytest

from magictodo import savedviews
from magictodo.model import TodoError
from magictodo.store import Store
from tests.test_cli_tasks import add, run
from tests.test_server import api, env  # noqa: F401  (fixtures)

FIRST_RUN = ["This week", "Upkeep ahead", "Did this week"]
BUILTIN = ["Today", "Tasks", "Claude", "Chats", "Calendar", "Ready", "Blocked", "Recently added", "History", "Files", "Catch up"]


def mine(views):
    """Alex's own views: the built-ins (builtin_views.py) are seeded in the same table."""
    return [v for v in views if not v["builtin"]]


def test_first_run_views(tmp_path):
    vs = mine(Store(tmp_path / "d").views())
    assert [v["name"] for v in vs] == FIRST_RUN
    assert [(v["query"], v["layout"], v["pinned"]) for v in vs] == [
        ("who:me", "week", True), ("#upkeep", "month", True), ("done:<7d who:me", "list", True)]


def test_deleted_first_run_view_stays_gone(tmp_path):
    st = Store(tmp_path / "d")
    savedviews.remove(st, "this week")
    assert [v["name"] for v in mine(Store(tmp_path / "d").views())] == FIRST_RUN[1:]


def test_save_update_keeps_other_fields(tmp_path):
    st = Store(tmp_path / "d")
    v, created = savedviews.save(st, "Car", "#car", "week", None, True)
    assert created and v["layout"] == "week"
    v, created = savedviews.save(st, "car", "#car due:<2w")
    assert not created and v["name"] == "Car" and v["layout"] == "week" and v["pinned"] and v["query"] == "#car due:<2w"
    assert savedviews.combine(st, "car", "list:house") == "#car due:<2w list:house"
    assert savedviews.combine(st, None, "x") == "x"


def test_export_views_json(tmp_path):
    st = Store(tmp_path / "d")
    savedviews.save(st, "Car", "#car")
    out = json.loads((tmp_path / "d" / "views.json").read_text())
    assert [v["name"] for v in mine(out["views"])] == [*FIRST_RUN, "Car"]


def test_api_and_live_event(api):  # noqa: F811
    assert [v["name"] for v in mine(api.get("/api/views").json()["views"])] == FIRST_RUN
    r = api.put("/api/views/Car", json={"query": "#car", "layout": "month", "pinned": True})
    assert r.status_code == 201 and r.json()["view"]["layout"] == "month"
    assert api.put("/api/views/Car", json={"pinned": False}).status_code == 200
    assert api.put("/api/views/Car", json={"layout": "year"}).status_code == 400
    assert mine(api.get("/api/views").json()["views"])[-1]["pinned"] is False
    assert api.delete("/api/views/car").status_code == 200
    assert api.delete("/api/views/car").status_code == 404


def test_views_rev_moves(tmp_path):
    st = Store(tmp_path / "d")
    a = st.views_rev()
    savedviews.save(st, "Car", "#car")
    assert st.views_rev() != a


def test_cli_view_and_view_flag(capsys):
    add(capsys, "Vacuum", "--list", "house", "--due", "tomorrow")
    add(capsys, "Read", "--list", "fun")
    code, out = run(capsys, "view", "save", "House", "list:house", "--layout", "week", "--pin")
    assert code == 0 and out["view"]["pinned"]
    assert "House" in [v["name"] for v in run(capsys, "view", "list")[1]["views"]]
    assert [t["title"] for t in run(capsys, "list", "--view", "house")[1]["tasks"]] == ["Vacuum"]
    assert run(capsys, "agenda", "--view", "House", "--from", "today", "--to", "+3d")[0] == 0
    run(capsys, "view", "rm", "House")
    assert run(capsys, "list", "--view", "house")[0] == 1


def test_api_view_param(api):  # noqa: F811
    api.post("/api/tasks", json={"title": "Vacuum", "list": "house"})
    api.post("/api/tasks", json={"title": "Read", "list": "fun"})
    api.put("/api/views/House", json={"query": "list:house"})
    assert [t["title"] for t in api.get("/api/tasks", params={"view": "House"}).json()["tasks"]] == ["Vacuum"]
    assert api.get("/api/agenda", params={"view": "House"}).status_code == 200
    assert api.get("/api/tasks", params={"view": "nope"}).status_code == 404


def test_builtins_are_seeded_records(tmp_path):
    st = Store(tmp_path / "d")
    vs = {v["slug"]: v for v in st.views() if v["builtin"]}
    assert [v["name"] for v in st.views() if v["builtin"]] == BUILTIN
    c = vs["claude"]
    assert (c["query"], c["key"], c["header"], c["badge"], c["pinned"]) == ("", "c", "usage", "Needs you", True)
    assert [(s["name"], s["cap"]) for s in c["sections"]][:2] == [("Needs you", 7), ("Unread", 5)]
    assert vs["tasks"]["group"] == "list" and vs["calendar"]["group"] == "day" and vs["calendar"]["layout"] == "week"
    assert Store(tmp_path / "d").views() == st.views()   # reopening seeds nothing twice


def test_builtin_edit_reset_and_no_remove(tmp_path):
    st = Store(tmp_path / "d")
    v, created = savedviews.save(st, "claude", sort="-created", sections=[{"name": "Needs you", "query": "needs:me", "cap": 2}])
    assert not created and v["builtin"] and v["name"] == "Claude" and v["sections"][0]["cap"] == 2
    with pytest.raises(TodoError):
        savedviews.remove(st, "Claude")
    v = savedviews.reset(st, "claude")
    assert v["sort"] == "" and len(v["sections"]) == 6 and v["sections"][0]["cap"] == 7
    with pytest.raises(TodoError):
        savedviews.reset(st, "This week")


def test_record_fields_are_checked(tmp_path):
    st = Store(tmp_path / "d")
    for bad in ({"group": "colour"}, {"key": "ab"}, {"slug": "Bad Slug"}, {"slug": "today"},
                {"sections": [{"query": "x"}]}, {"sections": [{"name": "a", "cap": -1}]}):
        with pytest.raises(TodoError):
            savedviews.save(st, "Car", "#car", **bad)
    v, _ = savedviews.save(st, "Car", "#car", slug="car", key="x", group="status", header="usage", badge="Soon",
                           sections=[{"name": "Soon", "query": "due:<3d", "cap": 4}])
    assert savedviews.find(st, "car")["name"] == "Car" and v["sections"] == [{"name": "Soon", "query": "due:<3d", "cap": 4}]


def test_pin_and_position(tmp_path):
    st = Store(tmp_path / "d")
    assert not savedviews.pin(st, "Ready", True)["pinned"] is False
    savedviews.pin(st, "Claude", True, 2)
    assert [v["name"] for v in st.views()][:3] == ["Today", "Claude", "Tasks"]
    assert not savedviews.pin(st, "Claude", False)["pinned"]


def test_show_reset_over_api(api):  # noqa: F811
    assert api.get("/api/views/claude").json()["view"]["sections"][0]["name"] == "Needs you"
    assert api.put("/api/views/Claude", json={"position": 1}).json()["view"]["name"] == "Claude"
    assert api.get("/api/views").json()["views"][0]["name"] == "Claude"
    assert api.post("/api/views/Claude/reset").status_code == 200
    assert api.delete("/api/views/Claude").status_code == 400


def test_cli_show_pin_reset(capsys):
    from magictodo import cli
    def text(*argv):
        assert cli.main(list(argv)) == 0
        return capsys.readouterr().out
    out = text("view", "show", "claude")
    assert "Needs you" in out and "cap 7" in out and "built-in" in out
    assert "pinned view Ready" in text("view", "pin", "ready", "--position", "1")
    assert "unpinned" in text("view", "pin", "ready", "--unpin")
    assert "reset view Claude" in text("view", "reset", "claude")
    out = text("view", "list")
    assert "Today" in out and "#/today" in out and "built-in" in out
    assert run(capsys, "view", "rm", "claude")[0] == 1


def test_web_builtins_match():
    """web2/src/data/builtins.ts carries the shipped built-ins for the app's first paint: the same as BUILTINS."""
    from pathlib import Path
    from magictodo.builtin_views import BUILTINS
    src = (Path(__file__).resolve().parents[1] / "web2/src/data/builtins.ts").read_text()
    body = src.split("/*json*/", 1)[1].split("/*end*/", 1)[0]
    assert json.loads(body) == list(BUILTINS)


def test_recent_query_moves_to_has_capture(tmp_path):
    """Migration 16: the shipped Recently added query becomes the screen's rule; one Alex changed is kept."""
    import sqlite3
    st = Store(tmp_path / "d")
    assert savedviews.find(st, "recent")["query"] == "is:any is:top has:capture created:<14d"
    con = sqlite3.connect(st.db_path)
    con.execute("UPDATE saved_views SET query = 'created:<14d' WHERE slug = 'recent'")
    con.execute("PRAGMA user_version = 15")
    con.commit()
    con.close()
    assert savedviews.find(Store(tmp_path / "d"), "recent")["query"] == "is:any is:top has:capture created:<14d"


def test_today_sections_move_to_the_screens_rules(tmp_path):
    """Migration 17: the shipped Today sections become the screen's own rules; a Today Alex changed is kept."""
    import sqlite3
    from magictodo.builtin_views import BUILTINS
    from magictodo.store import _TODAY_SECTIONS_15
    today = next(b for b in BUILTINS if b["slug"] == "today")["sections"]
    st = Store(tmp_path / "d")
    assert savedviews.find(st, "today")["sections"] == today
    con = sqlite3.connect(st.db_path)
    con.execute("UPDATE saved_views SET sections = ? WHERE slug = 'today'", (json.dumps(_TODAY_SECTIONS_15),))
    con.execute("PRAGMA user_version = 16")
    con.commit()
    con.close()
    assert savedviews.find(Store(tmp_path / "d"), "today")["sections"] == today
    mine = [{"name": "Mine", "query": "who:me", "cap": 0}]
    con = sqlite3.connect(st.db_path)
    con.execute("UPDATE saved_views SET sections = ? WHERE slug = 'today'", (json.dumps(mine),))
    con.execute("PRAGMA user_version = 16")
    con.commit()
    con.close()
    assert savedviews.find(Store(tmp_path / "d"), "today")["sections"] == mine


    import sqlite3
    """Migration 18 (UI 10): the shipped Claude record drops who:claude (a handed-back job is not Claude's) and lists
    top-level finished jobs only; a record Alex changed stays."""
    import sqlite3
    st = Store(tmp_path / "d")
    old = [{"name": "Needs you", "query": "needs:me", "cap": 7}, {"name": "Finished", "query": "is:finished", "cap": 5}]
    con = sqlite3.connect(st.db_path)
    con.execute("UPDATE saved_views SET query = 'who:claude', sections = ? WHERE slug = 'claude'", (json.dumps(old),))
    con.execute("PRAGMA user_version = 17")
    con.commit()
    con.close()
    v = savedviews.find(Store(tmp_path / "d"), "claude")
    assert v["query"] == "" and [s["query"] for s in v["sections"]] == ["needs:me", "is:finished is:top"]
    con = sqlite3.connect(st.db_path)
    con.execute("UPDATE saved_views SET query = 'who:claude is:top' WHERE slug = 'claude'")
    con.execute("PRAGMA user_version = 17")
    con.commit()
    con.close()
    assert savedviews.find(Store(tmp_path / "d"), "claude")["query"] == "who:claude is:top"


def test_all_builtins_are_pinned_and_migration_19_pins_the_old_five(tmp_path):
    """UI 12: navigation is the pinned views; the nine built-ins ship pinned, in today's order. An older store (the
    five unpinned) gets them pinned once, at migration 19."""
    import sqlite3
    st = Store(tmp_path / "d")
    pins = [v["name"] for v in savedviews.list_views(st)["views"] if v["pinned"] and v["builtin"]]
    assert pins == ["Today", "Tasks", "Claude", "Chats", "Calendar", "Ready", "Blocked", "Recently added", "History", "Files", "Catch up"]
    con = sqlite3.connect(st.db_path)
    con.execute("UPDATE saved_views SET pinned = 0 WHERE slug IN ('calendar', 'ready', 'blocked', 'recent', 'history')")
    con.execute("PRAGMA user_version = 18")
    con.commit(); con.close()
    st2 = Store(tmp_path / "d")
    assert [v["name"] for v in savedviews.list_views(st2)["views"] if v["pinned"] and v["builtin"]] == pins


def test_every_view_has_a_slug(tmp_path):
    """F6 (docs/design-panes.md 10): a new view gets a slug from its name and keeps it; a reserved word or a taken
    slug gets a number; an empty slug given on update keeps the old one."""
    st = Store(tmp_path / "d")
    assert savedviews.find(st, "This week")["slug"] == "this-week"   # the seeded view, slugged by migration 27
    v, created = savedviews.save(st, "Car stuff!", "#car")
    assert created and v["slug"] == "car-stuff"
    assert savedviews.save(st, "Car stuff!", "#car2", slug="")[0]["slug"] == "car-stuff"
    assert savedviews.save(st, "Car-stuff", "x")[0]["slug"] == "car-stuff-2"
    assert savedviews.save(st, "Settings", "x")[0]["slug"] == "settings-2"
    assert savedviews.save(st, "Today", "x")[0]["slug"] == "today"            # the built-in itself, unchanged
    assert savedviews.save(st, "🚗", "x")[0]["slug"] == "view"
    assert savedviews.save(st, "x" * 40, "x")[0]["slug"] == "x" * 30
    assert savedviews.save(st, "x" * 41, "x")[0]["slug"] == "x" * 28 + "-2"
    assert savedviews.find(st, "car-stuff")["name"] == "Car stuff!"
    with pytest.raises(TodoError):
        savedviews.save(st, "Car", "#car", slug="hidden")


def test_old_views_get_slugs_and_their_hides_follow(tmp_path):
    """Migration 27: a view saved before F6 gets a slug; `view:Name` and `section:Name/x` hides move to it."""
    import sqlite3
    st = Store(tmp_path / "d")
    savedviews.save(st, "Car stuff", "#car")
    savedviews.save(st, "A/B", "#ab")
    con = sqlite3.connect(st.db_path)
    con.execute("UPDATE saved_views SET slug = '' WHERE builtin = 0")
    for ref in ("view:Car stuff", "section:Car stuff/soon", "section:A/B/home", "view:today"):
        con.execute("INSERT INTO ref_state (ref, scope, hidden, updated) VALUES (?, '', 1, 'x')", (ref,))
    con.execute("PRAGMA user_version = 26")
    con.commit()
    con.close()
    st = Store(tmp_path / "d")
    assert savedviews.find(st, "Car stuff")["slug"] == "car-stuff" and savedviews.find(st, "A/B")["slug"] == "a-b"
    con = sqlite3.connect(st.db_path)
    refs = {r[0] for r in con.execute("SELECT ref FROM ref_state")}
    con.close()
    assert refs == {"view:car-stuff", "section:car-stuff/soon", "section:a-b/home", "view:today"}
