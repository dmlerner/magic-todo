"""Web app (web2, served from web2/dist) tests in a real (headless) Chromium, against a server on
a temp data dir.

Skipped unless Playwright is installed in the venv (requirements-dev.txt). Uses Playwright's own
browser if `playwright install chromium` was run, else the newest headless shell already in
~/.cache/ms-playwright. test_dist_is_built_from_sources needs no browser.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
from urllib.parse import quote
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB2 = ROOT / "web2"
TODAY = "2026-11-09"
THROTTLE = float(os.environ.get("MAGICTODO_TEST_CPU_THROTTLE") or 0)   # slow every page this many times


def design_shot(name: str) -> str:
    """Where a test saves a screenshot that docs/design-v2/ shows: there only with
    MAGICTODO_REGEN_SHOTS=1, otherwise a temp folder, so a plain test run never dirties docs/
    (todo f4nq: a full run rewrote three committed PNGs)."""
    if os.environ.get("MAGICTODO_REGEN_SHOTS") == "1":
        return str(ROOT / "docs/design-v2" / name)
    d = Path(os.environ.get("TMPDIR") or "/tmp") / f"magictodo-shots-{os.getpid()}"
    d.mkdir(parents=True, exist_ok=True)
    return str(d / name)


# --- the committed build -------------------------------------------------------------------------

# Same list and hashing as web2/vite.config.ts (SOURCE_ROOTS, SKIP, sourceHash).
SOURCE_ROOTS = ["src", "public", "index.html", "package.json", "package-lock.json", "vite.config.ts",
                "tsconfig.json", "sw.template.js"]
SKIP = re.compile(r"(^|/)(\.~[^/]*|[^/]*\.insyncdl|__pycache__|\.DS_Store)$")


def source_hash() -> str:
    files: list[str] = []

    def walk(rel: str):
        if SKIP.search(rel):
            return
        p = WEB2 / rel
        if p.is_dir():
            for c in os.listdir(p):
                walk(f"{rel}/{c}")
        else:
            files.append(rel)

    for r in SOURCE_ROOTS:
        walk(r)
    h = hashlib.sha256()
    for rel in sorted(files, key=lambda s: s.encode()):
        h.update(rel.encode() + b"\0")
        h.update((WEB2 / rel).read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def test_dist_is_built_from_sources():
    """web2/dist is committed and served as is; it must come from the sources next to it.
    Fix: `web2/run build`, then commit web2/dist with the source change."""
    built = json.loads((WEB2 / "dist/build.json").read_text())
    assert built["sources"] == source_hash(), "web2/dist is stale: run web2/run build"
    sw = (WEB2 / "dist/sw.js").read_text()
    assert f'"{built["build"]}"' in sw
    for f in ("index.html", "assets/app.js", "assets/app.css", "manifest.json", "icons/icon-512.png"):
        assert (WEB2 / "dist" / f).is_file(), f
    m = json.loads((WEB2 / "dist/manifest.json").read_text())
    # The app installed from v1 is identified by these; changing them would orphan it.
    assert (m["id"], m["start_url"], m["scope"]) == ("/", "/", "/")


def test_fuzzy_and_frecency_units():
    """web2/tests/*.test.ts (the fuzzy matcher and frecency store, todo p87y) under node's runner."""
    node = shutil.which("node") or str(Path.home() / ".nvm/versions/node/v22.17.0/bin/node")
    if not Path(node).exists():
        pytest.skip("no node")
    r = subprocess.run([node, "--import", str(WEB2 / "tests" / "register.mjs"), "--experimental-strip-types", "--no-warnings", "--test", *map(str, sorted((WEB2 / "tests").glob("*.test.ts")))],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


# --- browser tests -------------------------------------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def browser_path() -> str | None:
    shells = sorted((Path.home() / ".cache/ms-playwright").glob(
        "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"))
    return str(shells[-1]) if shells else None


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """One server for the whole module: tests share its store, so every task one adds is still there
    for the next (title yours `ZZ test ...` and find it by name). A test whose layout depends on the whole
    list (what is on screen, what crowds a column) takes `fresh_server` instead (MTD-z0tqz9)."""
    yield from _serve(tmp_path_factory.mktemp("web"))


@pytest.fixture
def fresh_server(tmp_path_factory):
    """A server of its own with only the seed tasks: for a test that would otherwise depend on which tests
    ran before it on the shared `server` (MTD-z0tqz9: the week calendar's No date tray filled past the screen)."""
    yield from _serve(tmp_path_factory.mktemp("webfresh"))


def _serve(tmp):
    env = {**os.environ, "MAGICTODO_DATA": str(tmp / "data"), "MAGICTODO_CONFIG": str(tmp / "cfg"),
           "MAGICTODO_STATE": str(tmp / "state"), "MAGICTODO_TODAY": TODAY,
           # Settings (GET/PUT /api/settings): a temp dispatch.json, never the live one (MTD-hw6kd1).
           "MAGICTODO_DISPATCH_CONFIG": str(tmp / "dispatch.json"),
           # The Pebble view's scan: an empty tree here; test_pebble_view adds its own project.
           "MAGICTODO_LIFE": str(tmp / "life"),
           # Module-scoped, so built before conftest's per-test guards: never the live systemd units,
           # unit dir or Pause all flag (MTD-82uegb; tests/fakebin refuses anything that changes a unit).
           "PATH": f"{ROOT / 'tests' / 'fakebin'}{os.pathsep}{os.environ.get('PATH', '')}",
           "MAGICTODO_JOBS_PAUSED": str(tmp / "jobs.paused"), "MAGICTODO_UNIT_DIR": str(tmp / "units"),
           "MAGICTODO_SYSTEMCTL": "true",
           # The Outbox reads these logs: temp ones, never the live ones (test_claude_first_screen_is_short fills the first).
           "MAGICTODO_WEBDRIVE_LOG": str(tmp / "state" / "webdrive-pages.jsonl"),
           "MAGICTODO_GMAIL_LOG": str(tmp / "state" / "gmail-guard.jsonl"),
           "MAGICTODO_FAX_LOG": str(tmp / "state" / "faxes.jsonl"),
           # The usage meter (usage.py) reads the usage monitor's files: temp ones (test_usage_meter writes them).
           "MAGICTODO_USAGE_BAR": str(tmp / "usage-bar.json"), "MAGICTODO_USAGE_ANCHOR": str(tmp / "usage-anchor.json")}
    env.pop("MAGICTODO_SOURCE", None)
    env.pop("MAGICTODO_TEST_SYSTEMD_LOG", None)
    (tmp / "life").mkdir()

    def todo(*args):
        out = subprocess.run([str(ROOT / "bin/todo"), "--json", *args], env=env,
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out) if out.strip() else None

    todo("add", "Clean toilets", "--every", "3w", "--due", "2026-11-01", "--list", "house")
    todo("add", "Water plants", "--every", "1w", "--due", "today", "--list", "house")
    todo("add", "Things to polish", "--due", "2026-11-12")
    todo("add", "the widgets", "--parent", "Things to polish")
    todo("add", "Replace HVAC filter", "--every", "3m", "--due", "2026-11-05", "--list", "house")
    todo("done", "HVAC")

    port = free_port()
    proc = subprocess.Popen([str(ROOT / "bin/todo-server"), "--host", "127.0.0.1", "--port", str(port)],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.1)
    try:
        yield {"base": f"http://127.0.0.1:{port}", "todo": todo, "state": tmp / "state",
               "data": tmp / "data", "tmp": tmp, "pid": proc.pid}
    finally:
        proc.terminate()
        proc.wait(5)



def test_server_is_kept_off_live_systemd(server):
    """MTD-82uegb: the app server's Stop and Pause all run systemctl; here it finds the fakes."""
    env = dict(kv.split("=", 1) for kv in Path(f"/proc/{server['pid']}/environ").read_text().split("\0") if "=" in kv)
    assert env["PATH"].split(os.pathsep)[0] == str(ROOT / "tests" / "fakebin")
    assert env["MAGICTODO_JOBS_PAUSED"] == str(server["tmp"] / "jobs.paused")
    assert env["MAGICTODO_SYSTEMCTL"] == "true" and env["MAGICTODO_UNIT_DIR"] == str(server["tmp"] / "units")

@pytest.fixture(scope="module")
def pw():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        yield p


@pytest.fixture(scope="module")
def browser(pw):
    try:
        b = pw.chromium.launch()
    except Exception:
        path = browser_path()
        if not path:
            pytest.skip("no Chromium for Playwright")
        b = pw.chromium.launch(executable_path=path)
    yield b
    b.close()


@pytest.fixture
def page_factory(browser):
    contexts, errors = [], []

    def make(width, height, **kw):
        ctx = browser.new_context(viewport={"width": width, "height": height}, **kw)
        contexts.append(ctx)
        page = ctx.new_page()
        if THROTTLE:   # MAGICTODO_TEST_CPU_THROTTLE=8: a slow page, to bring out load-only failures (MTD-5rs8yn)
            ctx.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": THROTTLE})
        page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        return page

    yield make
    for c in contexts:
        c.close()
    assert not errors, errors


def eventually(fn, what="condition", timeout=30.0):
    """Poll fn() until it returns something truthy (the app saves asynchronously; a loaded machine is slow).
    Returns the value; fails with `what` after the deadline. Use instead of a fixed sleep before reading the store."""
    end = time.monotonic() + timeout
    while True:
        try:
            v = fn()
        except Exception:
            v = None
        if v:
            return v
        if time.monotonic() > end:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.1)


def row(page, title):
    """A task row by its exact title."""
    return page.locator("[role=row]").filter(has=page.get_by_text(title, exact=True))


def sheet_chip(page, name, exact=True):
    """Press a chip that lives in the Filter sheet (Quick, Show as: the chip row shows a quick chip only once it
    is on): open the sheet, press it, close the sheet. The chip's testid or its name."""
    page.get_by_test_id("filter-open").click()
    sheet = page.get_by_test_id("filter-sheet")
    sheet.wait_for()
    (sheet.get_by_test_id(name) if name.startswith("history-") else sheet.get_by_role("button", name=name, exact=exact)).click()
    page.keyboard.press("Escape")
    sheet.wait_for(state="detached")


def sheet_pressed(page, name):
    """Is a Filter-sheet chip on? (opens the sheet to look, then closes it)"""
    page.get_by_test_id("filter-open").click()
    sheet = page.get_by_test_id("filter-sheet")
    on = sheet.get_by_role("button", name=name, exact=True).get_attribute("aria-pressed") == "true"
    page.keyboard.press("Escape")
    sheet.wait_for(state="detached")
    return on


def popups(page):
    """Anything that pops up over the app: the red failure bar or a brief note. A change that worked
    shows neither (MTD-2x92vl): the row moves and the phone buzzes."""
    return page.locator("[data-testid=error-bar], [data-testid=note]")


def history_undo(page, text, n=1, back=True):
    """Undo through History, the only Undo there is: open it, press Undo on the n newest rows whose text
    has `text` (each is struck through when done), and return to the screen we were on."""
    here = page.evaluate("location.hash")
    page.evaluate("location.hash = '#/history'")
    for _ in range(n):
        r = page.locator("[data-testid=history-row]:not([data-undone])").filter(has_text=text).first
        ev = r.get_attribute("data-event")
        # press Undo on that row by its event: `r` resolves again at the click, and History filling in under load
        # can put another row first by then (MTD-plc73b)
        page.locator(f"[data-testid=history-row][data-event='{ev}']").get_by_test_id("history-undo").click()
        page.locator(f"[data-testid=history-row][data-event='{ev}'][data-undone]").wait_for()
    if back:
        page.evaluate("h => { location.hash = h }", here)


def task_page(page):
    return page.locator("[data-testid=task-page]")


def open_side(scope):
    """Open the task page's "Time and files" fold when the detail is narrow (todo tr0s); a no-op beside a side column."""
    side = scope.locator("[data-testid=detail-side]")
    side.wait_for(state="attached")
    if side.evaluate("e => e.tagName == 'DETAILS' && !e.open"):
        side.get_by_test_id("detail-side-open").click()
    elif side.get_by_test_id("side-expand").count():
        side.get_by_test_id("side-expand").click()


def editor(page, name):
    """A property's picker: its chip, or for an empty facet the + chip's entry (UI 8)."""
    chip = task_page(page).locator(f"[data-prop={name}]")
    if chip.count():
        chip.click()
    else:
        add_from_plus(page, name)
    ed = page.locator(f"[data-editor={name}]")
    ed.wait_for()
    return ed


def add_from_plus(page, name):
    """The task page's + chip: empty facets and empty notes sit behind it (UI 8)."""
    task_page(page).get_by_test_id("chip-add").click()
    page.get_by_role("menuitem", name=name, exact=True).click()


def new_task_box(page):
    """The capture box: on a phone, the centre + opens the sheet first (MTD-v1tm1e)."""
    plus = page.get_by_role("button", name="Add", exact=True)
    if plus.count():
        plus.click()
    box = page.get_by_label("Add a task")
    box.wait_for()
    return box


def send_add(page):
    page.get_by_test_id("send-add").click()


def send_claude(page):
    page.get_by_test_id("send-claude").click()


def test_phone_flows(server, page_factory):
    todo, page = server["todo"], page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"])
    row(page, "Clean toilets").wait_for()
    assert row(page, "Water plants").count() == 1
    assert row(page, "Replace HVAC filter").count() == 0  # resting until its next date, months away
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # capture: saved at once, exactly as typed; nothing is queued for Claude and no card shows
    box = new_task_box(page)
    box.fill("zz test water the ferns every 2 weeks")
    send_add(page)   # on touch Enter is a new line (MTD-a8yfeq)
    t = eventually(lambda: (lambda x: x if x and x.get("capture") else None)(todo("show", "zz test water the ferns")),
                   "the capture to be saved")
    assert t["title"] == "zz test water the ferns every 2 weeks" and t["repeat"] is None
    assert t["capture"]["source"] == "web" and not (server["state"] / "inbox.jsonl").exists()
    assert page.locator("[data-testid=tidied]").count() == 0
    todo("archive", t["id"])

    # a job for Claude, from any tab: the sheet's second button (MTD-v1tm1e)
    page.goto(server["base"] + "/#/claude")
    box = new_task_box(page)
    box.fill("zz test look into the garage sensor")
    send_claude(page)
    j = eventually(lambda: todo("show", "zz test look into the garage sensor"), "the job to be saved")
    assert j["assignee"] == "claude"
    todo("archive", j["id"])
    page.goto(server["base"])

    # tick: nothing pops up; Undo is in History
    todo("add", "ZZ quick", "--due", "today")
    row(page, "ZZ quick").wait_for(timeout=30000)  # a change made elsewhere shows up by polling
    page.get_by_label("Mark done: ZZ quick").click()
    eventually(lambda: todo("show", "ZZ quick")["status"] == "done", "ZZ quick to be done")
    page.wait_for_function("() => ![...document.querySelectorAll('[role=row]')].some(r => r.innerText.includes('ZZ quick'))")
    assert popups(page).count() == 0

    # the brief's case: a repeating chore ticked late is next due a full interval after today
    page.get_by_label("Mark done: Clean toilets").click()
    eventually(lambda: todo("show", "Clean toilets")["due"] == "2026-11-30", "toilets due Nov 30")
    history_undo(page, "Done Clean toilets")
    row(page, "Clean toilets").wait_for()
    eventually(lambda: todo("show", "Clean toilets")["due"] == "2026-11-01", "toilets due restored")

    # a task page: subtasks to depth 2, and the phone's back gesture goes back up
    todo("add", "ZZ chores")
    page.goto(server["base"] + "/#/all")
    row(page, "ZZ chores").click()
    task_page(page).wait_for()
    for s in ("ZZ sub one", "ZZ sub two"):
        page.get_by_label("Add a subtask").fill(s)
        page.get_by_label("Add a subtask").press("Enter")
        page.locator("[data-subtask]", has_text=s).wait_for()
    page.locator("[data-subtask]", has_text="ZZ sub one").get_by_role("button", name="ZZ sub one", exact=True).click()
    page.locator("[data-testid=crumbs]", has_text="ZZ chores").wait_for()
    page.get_by_label("Add a subtask").fill("ZZ grandchild")
    page.get_by_label("Add a subtask").press("Enter")
    page.locator("[data-subtask]", has_text="ZZ grandchild").wait_for()
    # a long subtask wraps and the box grows to show it all, then scrolls (todo task 383n)
    box = page.get_by_label("Add a subtask")
    one_line = box.evaluate("el => el.clientHeight")
    long = "ZZ long " + "words that keep going " * 12
    box.fill(long + "\nsecond line")
    assert box.evaluate("el => el.clientHeight") > 2 * one_line
    assert box.evaluate("el => el.scrollHeight <= el.clientHeight + 1")  # all of it is in view
    box.fill(long * 4)
    assert box.evaluate("el => el.scrollHeight > el.clientHeight && getComputedStyle(el).overflowY === 'auto'")
    box.fill(long + "\nsecond line")
    box.press("End")
    box.press("Enter")
    page.locator("[data-subtask]", has_text="second line").wait_for()
    assert box.evaluate("el => el.clientHeight") == one_line
    eventually(lambda: any(t["title"] == long.strip() + " second line" for t in todo("list", "--all")["tasks"]), "the long subtask on one line")
    page.go_back()
    page.locator("h1", has_text="ZZ chores").wait_for()

    # editors: each saves on its own
    ed = editor(page, "Due")
    ed.get_by_label("Due date").fill(TODAY)
    ed.get_by_role("button", name="Set").click()
    ed = editor(page, "Repeat")
    ed.get_by_label("Every how many").fill("2")
    ed.get_by_role("button", name="weeks").click()
    ed.get_by_role("button", name="Set").click()
    add_from_plus(page, "Notes")
    page.get_by_label("Notes").fill("line one\nline two")
    page.get_by_role("button", name="Save notes").click()
    ed = editor(page, "Tags")
    ed.get_by_label("Add tags").fill("zz, test")
    ed.get_by_label("Add tags").press("Enter")
    ed.get_by_text("#test").wait_for()
    page.keyboard.press("Escape")
    page.locator("[data-testid=notes]", has_text="line two").wait_for()
    t = eventually(lambda: (lambda x: x if x["notes"] == "line one\nline two" and x["tags"] == ["test", "zz"] else None)(
        todo("show", "ZZ chores")), "notes and tags to be saved")
    assert t["due"] == TODAY and t["repeat"] == {"every": "2w", "from": "completion"}

    # title, edited in place
    page.locator("h1", has_text="ZZ chores").click()
    page.get_by_label("Title").fill("ZZ chores renamed")
    page.get_by_label("Title").press("Enter")
    page.locator("h1", has_text="ZZ chores renamed").wait_for()
    eventually(lambda: todo("show", "ZZ chores renamed")["id"] == t["id"], 'todo("show", "ZZ chores renamed")["id"] == t["id"]')

    page.get_by_label("Back", exact=True).click()
    task_page(page).wait_for(state="detached")

    # fold and unfold the tree in Everything (remembered on the device)
    page.goto(server["base"] + "/#/all")
    r = row(page, "ZZ chores renamed")
    r.get_by_label("Collapse").click()
    assert row(page, "ZZ sub one").count() == 0
    page.reload()
    row(page, "ZZ chores renamed").wait_for()
    assert row(page, "ZZ sub one").count() == 0
    row(page, "ZZ chores renamed").get_by_label("Expand").click()
    row(page, "ZZ grandchild").wait_for()
    todo("archive", t["id"])


def test_history_is_a_view_with_find_and_by(server, page_factory):
    """MTD-k6qnao (UI 17): History is the `history` view record (kind:change by:me) over the item engine: the
    find line narrows it (words, /regex/), the Mine / Claude's / Everyone chips are a typed by:, and each
    change's button is named by its inverse."""
    todo, page = server["todo"], page_factory(1440, 900)
    mine = todo("add", "ZZ test hv mine", "--due", "today")["id"]
    todo("done", mine)
    theirs = todo("--source", "claude", "add", "ZZ test hv theirs")["id"]
    page.goto(server["base"] + "/#/history")
    rows = page.locator("[data-testid=history-row]")
    rows.filter(has_text="ZZ test hv mine").first.wait_for()
    # the record's by:me: Claude's change is not listed
    assert rows.filter(has_text="ZZ test hv theirs").count() == 0
    page.get_by_test_id("filter-open").click()
    assert page.get_by_test_id("history-by-me").get_attribute("aria-pressed") == "true"
    page.keyboard.press("Escape")
    label = lambda text: rows.filter(has_text=text).first.get_by_test_id("history-undo").inner_text().strip()
    assert label("Done ZZ test hv mine") == "Not done"
    assert label("Added ZZ test hv mine") == "Archive"
    assert rows.first.get_attribute("data-kind") == "change"

    # Claude's: only the change made from a session
    sheet_chip(page, "history-by-claude")
    rows.filter(has_text="ZZ test hv theirs").first.wait_for()
    eventually(lambda: rows.filter(has_text="ZZ test hv mine").count() == 0, "Claude's hides mine")
    assert "by:claude" in page.url.replace("%3A", ":")

    # Everyone, then find: a word, then a regex
    sheet_chip(page, "history-by-me-claude")
    rows.filter(has_text="ZZ test hv mine").first.wait_for()
    assert rows.filter(has_text="ZZ test hv theirs").count() >= 1
    # the typed word goes to the server too (MTD-2plvgl: find over the whole log), by: apart
    with page.expect_request(lambda r: "/api/history" in r.url and "q=theirs" in r.url and "by=" not in r.url.split("q=")[1]):
        page.goto(server["base"] + "/#/history?q=by%3Ame%2Cclaude%20theirs")
    rows.filter(has_text="ZZ test hv theirs").first.wait_for()
    eventually(lambda: rows.filter(has_text="ZZ test hv mine").count() == 0, "find narrows to the word")
    page.goto(server["base"] + "/#/history?q=by%3Ame%2Cclaude%20%2Fhv%20(mine%7Ctheirs)%2F")
    rows.filter(has_text="ZZ test hv theirs").first.wait_for()
    eventually(lambda: rows.filter(has_text="ZZ test hv mine").count() >= 1, "the regex finds both")
    page.goto(server["base"] + "/#/history?q=zzqqxx")
    page.get_by_test_id("history-empty").filter(has_text="No change matches").wait_for()
    todo("archive", mine)
    todo("archive", theirs)


def test_history_instead_of_toasts(server, page_factory):
    """MTD-2x92vl: no pop-up when a change works (the phone buzzes once); the menu's History lists every
    change newest first with Undo, from any distance back; a refused write is a red bar that stays."""
    todo, page = server["todo"], page_factory(412, 915, is_mobile=True, has_touch=True)
    page.add_init_script("window.__buzz = 0; navigator.vibrate = () => { window.__buzz++; return true; };")
    a = todo("add", "ZZ test hist toilets", "--every", "3w", "--due", "2026-11-01")["id"]
    b = todo("add", "ZZ test hist plain", "--due", "today")["id"]
    c = todo("add", "ZZ test hist third", "--due", "today")["id"]
    page.goto(server["base"] + "/#/today")
    row(page, "ZZ test hist toilets").wait_for(timeout=30000)
    page.evaluate("window.__buzz = 0")

    # three changes in a row; none pops anything up, each buzzes once
    page.get_by_label("Mark done: ZZ test hist toilets").click()
    eventually(lambda: todo("show", a)["due"] == "2026-11-30", "the tick")
    page.get_by_label("Mark done: ZZ test hist plain").click()
    eventually(lambda: todo("show", b)["status"] == "done", "the second tick")
    page.get_by_label("Mark done: ZZ test hist third").click()
    eventually(lambda: todo("show", c)["status"] == "done", "the third tick")
    page.wait_for_timeout(300)
    assert popups(page).count() == 0 and page.locator("[data-testid=toast]").count() == 0
    assert page.evaluate("window.__buzz") == 3

    # the menu's History: newest first, with the one-line texts
    page.get_by_test_id("title-browse").click()
    page.get_by_test_id("browse-more-toggle").click()   # History is a pin past the first five: under More
    page.get_by_test_id("browse-pin").filter(has_text="History").click()
    rows = page.locator("[data-testid=history-row]")
    rows.first.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    texts = [t.split("\n")[0] for t in rows.all_inner_texts()]
    assert texts[:3] == ["Done ZZ test hist third", "Done ZZ test hist plain", "Done ZZ test hist toilets"], texts

    # undoing the third-newest brings the repeating chore back due as before; the others stay done
    rows.nth(2).get_by_test_id("history-undo").click()
    eventually(lambda: todo("show", a)["due"] == "2026-11-01", "the chore due as before")
    assert todo("show", b)["status"] == "done" and todo("show", c)["status"] == "done"
    undone = page.locator("[data-testid=history-row][data-undone]", has_text="ZZ test hist toilets")
    undone.wait_for()
    assert undone.locator(".line-through").count() >= 1 and "Undone" in undone.inner_text()
    assert rows.nth(2).get_by_test_id("history-undo").count() == 0   # an undone row keeps no button

    # the newest, from History too
    rows.first.get_by_test_id("history-undo").click()
    eventually(lambda: todo("show", c)["status"] == "open", "the newest tick undone")

    # a refused write is a red bar that stays until dismissed
    page.route("**/api/tasks/*/done", lambda r: r.fulfill(status=409, content_type="application/json", body='{"error": "changed since"}'))
    page.evaluate("location.hash = '#/today'")
    row(page, "ZZ test hist third").wait_for()
    page.get_by_label("Mark done: ZZ test hist third").click()
    bar = page.locator("[data-testid=error-bar]")
    bar.wait_for()
    assert "Couldn't save that" in bar.inner_text() and "changed since" in bar.inner_text()
    page.wait_for_timeout(3000)
    assert bar.is_visible()
    bar.get_by_role("button", name="Dismiss").click()
    bar.wait_for(state="detached")
    for x in (a, b, c):
        todo("archive", x)


def test_not_today_on_a_phone(server, page_factory):
    todo, page = server["todo"], page_factory(412, 915, is_mobile=True, has_touch=True)
    title = "ZZ test sheets with a long title that wraps on a phone"
    t = todo("add", title, "--every", "2w", "--due", "today")
    page.goto(f"{server['base']}/#/today/t/{t['id']}")
    task_page(page).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("button", name="Snooze").click()
    page.get_by_text("stays due, comes back late").wait_for()
    weekend = page.get_by_role("button", name=re.compile("This weekend"))
    assert "Sat Nov 14" in weekend.inner_text()
    weekend.click()
    eventually(lambda: todo("show", title)["hide_until"] == "2026-11-14", "the snooze to be saved")
    t = todo("show", title)
    assert t["due"] == TODAY and not t["completions"]
    assert popups(page).count() == 0
    # Not today took it off Today: advance opened the next item of Due today in its place; it rests till Saturday
    eventually(lambda: t["id"] not in page.evaluate("location.hash"), "advance to the next item")
    page.goto(f"{server['base']}/#/all/t/{t['id']}")
    page.locator("[data-testid=resting]", has_text="Snoozed, back").wait_for()
    history_undo(page, "Snoozed until Sat Nov 14")
    eventually(lambda: todo("show", title)["hide_until"] is None, 'todo("show", title)["hide_until"] is None')

    # a picked day; the task page offers "Unsnooze", Tasks (Resting) says when it's back
    page.get_by_role("button", name="Snooze").click()
    page.get_by_label("Back on").fill("2026-11-20")
    page.get_by_role("button", name="Set").click()
    eventually(lambda: todo("show", title)["hide_until"] == "2026-11-20", "the picked day to be saved")
    page.get_by_label("Back", exact=True).click()
    page.goto(server["base"] + "/#/all?q=is%3Ahidden")   # Tasks lists the active ones; a resting task is under Resting (and Blocked > Snoozed)
    row(page, title).filter(has_text="back Nov 20").wait_for()
    row(page, title).click()
    page.get_by_role("button", name="Unsnooze").click()
    eventually(lambda: todo("show", title)["hide_until"] is None, 'todo("show", title)["hide_until"] is None')
    todo("archive", title)


def test_row_status_and_when(server, page_factory):
    """MTD-i4pv04: one Row everywhere. The glyph is the status, the when is one right-aligned value, a circle ticks and a
    spark opens; the same on the phone and the desktop."""
    todo = server["todo"]
    late = todo("add", "ZZ test row late", "--due", "2026-11-06")
    gate = todo("add", "ZZ test row gate")
    todo("add", "ZZ test row waits", "--blocked-by", gate["id"], "--tag", "rowtag")
    todo("add", "ZZ test row for claude", "--assign", "claude", "--due=+2d")
    for w, h, kw in ((412, 915, dict(is_mobile=True, has_touch=True)), (1440, 900, {})):
        page = page_factory(w, h, **kw)
        page.goto(server["base"] + "/#/all")
        r = row(page, "ZZ test row late")
        r.wait_for()
        assert r.get_attribute("data-status") == "open"
        assert r.get_by_test_id("row-when").inner_text() == "3d late" and r.get_by_test_id("row-when").get_attribute("data-tone") == "late"
        assert row(page, "ZZ test row waits").get_attribute("data-status") == "blocked"
        assert row(page, "ZZ test row waits").get_by_test_id("glyph-bar").count() == 1
        meta = row(page, "ZZ test row waits").inner_text()
        assert "#rowtag" in meta and " · " not in meta       # slots, not dots
        c = row(page, "ZZ test row for claude")
        assert c.get_attribute("data-status") == "queued"
        assert c.get_by_test_id("status-glyph").get_attribute("aria-label") == "Queued"
        assert c.get_by_role("checkbox").count() == 0                              # a spark is not tickable
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # a circle ticks, a spark opens
        c.click()
        task_page(page).wait_for()
        page.goto(server["base"] + "/#/all")
    r = row(page, "ZZ test row late")
    r.get_by_role("checkbox").click()
    eventually(lambda: todo("show", "ZZ test row late")["status"] == "done", "the tick to be saved")
    for t in ("ZZ test row late", "ZZ test row gate", "ZZ test row waits", "ZZ test row for claude"):
        todo("archive", t)


def test_desktop_flows(server, page_factory):
    todo = server["todo"]
    page = page_factory(1440, 900)
    polish = todo("show", "Things to polish")["id"]
    page.goto(f"{server['base']}/#/today/t/{polish}")
    task_page(page).wait_for()
    assert page.locator("nav[aria-label=Main]").is_visible() and row(page, "Things to polish").is_visible()

    page.get_by_label("Mark done: the widgets").click()
    page.locator("[data-subtask][data-done]", has_text="the widgets").wait_for()
    eventually(lambda: todo("show", "the widgets")["status"] == "done", 'todo("show", "the widgets")["status"] == "done"')
    page.get_by_label("Done: the widgets").click()  # untick = undo
    page.locator("[data-subtask]:not([data-done])", has_text="the widgets").wait_for()

    desk = todo("add", "ZZ desk", "--every", "2w", "--due", "today")
    page.goto(server["base"] + "/#/all")
    row(page, "ZZ desk").click()
    page.locator("h1", has_text="ZZ desk").wait_for()
    task_page(page).get_by_role("button", name=re.compile("^Done")).click()
    eventually(lambda: todo("show", "ZZ desk")["due"] == "2026-11-23", "ZZ desk due Nov 23")
    page.goto(f"{server['base']}/#/all/t/{desk['id']}")   # Done may advance to the next item (UI 9)
    open_side(task_page(page))
    page.locator("[data-testid=history]").wait_for()
    page.get_by_role("button", name="Undo last completion").click()
    eventually(lambda: todo("show", "ZZ desk")["due"] == TODAY, 'todo("show", "ZZ desk")["due"] == TODAY')

    # move under another task, and give it to Claude
    page.get_by_label("More").click()
    page.get_by_role("menuitem", name="Move to…").click()
    page.get_by_role("option", name=re.compile("Things to polish")).click()
    page.locator("[data-testid=crumbs]", has_text="Things to polish").wait_for()
    page.locator("#claude-" + todo("show", "ZZ desk")["id"]).click()
    t = eventually(lambda: (lambda x: x if x["assignee"] == "claude" else None)(todo("show", "ZZ desk")),
                   "the assignment to be saved")
    assert t["parent"] == polish and t["assignee"] == "claude"

    # keyboard: palette opens, Esc closes the task
    page.keyboard.press("Control+k")
    page.get_by_placeholder("Find tasks or type a command…").wait_for()
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    task_page(page).wait_for(state="detached")
    todo("archive", t["id"])


def test_desktop_panes_show_less_and_resize(server, page_factory):
    """todo q462: no detail pane (and no key chips) until something is open; both edges drag, and
    the widths are remembered; Settings > Keyboard hints brings the chips and the key sheet back."""
    todo = server["todo"]
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all")
    main = page.locator("#main-scroll")
    main.wait_for()
    assert page.locator("aside").count() == 0
    assert not page.locator("kbd.key-hint").first.is_visible()   # the capture bar's N
    wide = main.bounding_box()["width"]

    polish = todo("show", "Things to polish")["id"]
    page.goto(f"{server['base']}/#/all/t/{polish}")
    task_page(page).wait_for()
    aside = page.locator("aside")
    assert main.bounding_box()["width"] < wide - 300
    before = aside.bounding_box()["width"]
    handle = page.get_by_test_id("resize-w.detail").bounding_box()
    x, y = handle["x"] + handle["width"] / 2, handle["y"] + 200
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 120, y, steps=5)
    page.mouse.up()
    assert abs(aside.bounding_box()["width"] - (before + 120)) <= 2
    side = page.get_by_test_id("resize-w.sidebar").bounding_box()
    page.mouse.move(side["x"] + side["width"] / 2, side["y"] + 300)
    page.mouse.down()
    page.mouse.move(side["x"] + side["width"] / 2 - 50, side["y"] + 300, steps=5)
    page.mouse.up()
    assert abs(page.locator("nav[aria-label=Main]").bounding_box()["width"] - 202) <= 2
    page.reload()
    task_page(page).wait_for()
    assert abs(page.locator("aside").bounding_box()["width"] - (before + 120)) <= 2

    page.goto(server["base"] + "/#/settings")
    page.get_by_label("Show keyboard hints").click()
    page.goto(server["base"] + "/#/all")
    page.get_by_text("Pick a task, or drive it from the keyboard.").wait_for()   # the empty pane's key sheet
    assert page.locator("kbd.key-hint").first.is_visible()


def test_desktop_list_hides_beside_open_item(server, page_factory):
    """todo hjw1: the list beside an open item can be hidden (its button, or `\\`) so the item takes the
    width; it stays hidden while stepping to another item, shows again with nothing open, and comes back
    from the strip on the left."""
    todo = server["todo"]
    a = todo("add", "ZZ test list hide a", "--list", "house")["id"]
    b = todo("add", "ZZ test list hide b", "--list", "house")["id"]
    page = page_factory(1440, 900)
    page.goto(f"{server['base']}/#/all/t/{a}")
    task_page(page).wait_for()
    main, aside = page.locator("#main-scroll"), page.locator("aside")
    narrow = aside.bounding_box()["width"]
    page.get_by_test_id("list-hide").click()
    page.get_by_test_id("list-show").wait_for()
    assert not main.is_visible()
    assert aside.bounding_box()["width"] > narrow + 400
    assert page.get_by_test_id("resize-w.detail").count() == 0
    page.goto(f"{server['base']}/#/all/t/{b}")   # another item: the list stays away
    task_page(page).get_by_text("ZZ test list hide b").first.wait_for()
    assert not main.is_visible()
    page.get_by_test_id("list-show").click()
    main.wait_for()
    assert abs(aside.bounding_box()["width"] - narrow) <= 2
    page.locator("body").press("\\")   # the key does the same
    page.get_by_test_id("list-show").wait_for()
    page.goto(f"{server['base']}/#/all")   # nothing open: the list shows
    main.wait_for()
    assert page.get_by_test_id("list-show").count() == 0
    page.goto(f"{server['base']}/#/all/t/{a}")
    page.get_by_test_id("list-show").wait_for()
    page.locator("body").press("\\")
    main.wait_for()
    todo("done", a)
    todo("done", b)


def test_crumbs_reach_parent_and_root(server, page_factory):
    """todo g9rx: a subtask's top bar shows the whole chain, root first, each crumb opens its task;
    a deep chain folds its middle into "…"; g p / g o go up to the parent / out to the root."""
    todo = server["todo"]
    root = todo("add", "ZZ crumb root", "--list", "house")["id"]
    a = todo("add", "ZZ crumb a", "--parent", root)["id"]
    b = todo("add", "ZZ crumb b", "--parent", a)["id"]
    c = todo("add", "ZZ crumb c", "--parent", b)["id"]
    leaf = todo("add", "ZZ crumb leaf", "--parent", c)["id"]
    shown = todo("show", leaf)
    assert shown["root"] == root and shown["ancestors"] == [root, a, b, c]

    page = page_factory(1440, 900)
    page.goto(f"{server['base']}/#/all/t/{b}")
    crumbs = page.locator("[data-testid=crumbs]")
    crumbs.locator("[data-crumb=parent]", has_text="ZZ crumb a").wait_for()
    assert crumbs.locator("[data-crumb=root]").inner_text() == "ZZ crumb root"
    crumbs.locator("[data-crumb=root]").click()
    page.locator("h1", has_text="ZZ crumb root").wait_for()

    page.goto(f"{server['base']}/#/all/t/{leaf}")          # 4 above: the middle two fold
    page.locator("h1", has_text="ZZ crumb leaf").wait_for()
    assert crumbs.locator("[data-crumb]").all_inner_texts() == ["ZZ crumb root", "ZZ crumb c"]
    crumbs.get_by_role("button", name="2 more").click()
    page.get_by_role("menuitem", name="ZZ crumb b").click()
    page.locator("h1", has_text="ZZ crumb b").wait_for()

    page.locator("body").click(position={"x": 5, "y": 5})   # keys, not typing
    page.keyboard.press("g"); page.keyboard.press("p")
    page.locator("h1", has_text="ZZ crumb a").wait_for()
    page.goto(f"{server['base']}/#/all/t/{leaf}")
    page.locator("h1", has_text="ZZ crumb leaf").wait_for()
    page.keyboard.press("g"); page.keyboard.press("o")
    page.locator("h1", has_text="ZZ crumb root").wait_for()

    phone = page_factory(412, 915)
    phone.goto(f"{server['base']}/#/today/t/{leaf}")
    pc = phone.locator("[data-testid=crumbs]")
    pc.locator("[data-crumb=parent]", has_text="ZZ crumb c").wait_for()
    assert pc.locator("[data-crumb=root]").is_visible()
    todo("archive", root)


def test_claude_tab(server, page_factory):
    todo = server["todo"]
    page = page_factory(1440, 900)
    v = todo("add", "ZZ test violin cases", "--assign", "claude")
    todo("--source", "claude", "edit", "ZZ test violin cases", "--result",
         "| Case | Price |\n|---|---|\n| [Bobelock](https://example.com/b) | $189 |")
    todo("--source", "claude", "done", "ZZ test violin cases")
    th = todo("add", "ZZ test thanksgiving", "--tag", "needs-alex")
    todo("--source", "claude", "edit", "ZZ test thanksgiving", "--result", "Is it **6 or 8** people?")
    page.goto(server["base"] + "/#/claude")
    need = page.locator("[data-task=\"%s\"]" % th["id"])
    need.wait_for()
    assert need.get_attribute("data-status") == "needs"
    # the row says it in plain words (no markdown), and there is no answer box on a list row (UI 10)
    need.get_by_text("Is it 6 or 8 people?").wait_for()
    assert page.get_by_placeholder("Answer, and Claude takes it from there…").count() == 0
    page.locator("[data-task=\"%s\"]" % v["id"]).click()
    card = page.locator("[data-testid=summary-card]")   # a table opens the result: no gist, the card leads with it
    card.locator("[data-testid=summary-lead] table").wait_for()
    assert card.locator("a").first.get_attribute("href") == "https://example.com/b"

    # answering a handed-back job: open it, answer in the page; the answer goes into the notes and Claude gets it back
    page.goto(server["base"] + "/#/claude/t/" + th["id"])
    tp = task_page(page)
    answer = tp.locator("[data-testid=composer][data-mode=needs]").get_by_label("Reply", exact=True)
    answer.fill("8 people, one gluten-free")
    answer.press("Enter")
    eventually(lambda: todo("show", "ZZ test thanksgiving")["assignee"] == "claude", "the answer to be saved")
    t = todo("show", "ZZ test thanksgiving")
    assert t["assignee"] == "claude" and "needs-alex" not in t["tags"] and "8 people, one gluten-free" in t["notes"]
    for name in ("ZZ test violin cases", "ZZ test thanksgiving"):
        todo("archive", name)


def test_claude_scheduled_apart_from_queued(server, page_factory):
    """Todo task zkjj: queued Claude jobs held until a later day (their own hide_until, or the
    task they are under) say when they start; the one that can start now does not."""
    todo = server["todo"]
    ready = todo("add", "ZZ test ready job", "--assign", "claude")
    later = todo("add", "ZZ test later job", "--assign", "claude")
    todo("snooze", later["id"], "2026-11-20")
    parent = todo("add", "ZZ test snoozed parent")
    todo("snooze", parent["id"], "2026-11-12")
    kid = todo("add", "ZZ test job under it", "--assign", "claude", "--parent", parent["id"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/claude")
    page.locator("[data-task=\"%s\"]" % ready["id"]).wait_for()
    row = lambda t: page.locator("[data-task=\"%s\"]" % t["id"])
    row(later).filter(has_text="tarts").wait_for()
    assert "tarts" in row(kid).inner_text()
    assert "tarts" not in row(ready).inner_text()
    for t in (ready, later, kid, parent):
        todo("archive", t["id"])


def test_usage_meter(server, page_factory):
    """Todo task 0e13: the Claude screen says how much of the week's quota is used and whether it runs out."""
    anchor = server["tmp"] / "usage-anchor.json"
    try:
        _usage_meter(server, page_factory, anchor)
    finally:
        anchor.unlink(missing_ok=True)   # the shared server shows no meter to later tests (MTD-z0tqz9)
        from magictodo.server import SETTINGS_TTL
        time.sleep(SETTINGS_TTL + 0.2)   # ... once its memo of GET /api/settings (still "over") has run out


def _usage_meter(server, page_factory, anchor):
    now = time.time()
    anchor.write_text(json.dumps({"anchor_time": now - 600, "windows": {"seven_day": {
        "util": 70.0, "reset": now + 3.5 * 86400, "ratio": 1e-8}}}))   # half the week gone, 70% used -> 140%
    from magictodo.server import SETTINGS_TTL
    # The server reuses GET /api/settings (the meter) for SETTINGS_TTL: the test before this one left an
    # "unknown" one there in a serial run (MTD-ck2d4z).
    time.sleep(SETTINGS_TTL + 0.2)
    page = page_factory(412, 915)
    page.goto(server["base"] + "/#/claude")
    head = page.locator("[data-testid=usage-line-head]")   # the header element: one line, opens to the card (UI 10)
    head.wait_for()
    assert head.get_attribute("data-status") == "over"
    head.click()
    card = page.locator("[data-testid=usage]")
    card.wait_for()
    assert card.get_attribute("data-status") == "over"
    assert "runs out" in page.locator("[data-testid=usage-line]").inner_text()
    assert page.get_by_text("Over pace").is_visible() and page.get_by_text("70%", exact=False).count()
    page.locator("[data-testid=claude-quota-dot]").wait_for()    # the Claude tab warns from every screen
    anchor.write_text(json.dumps({"anchor_time": now - 600, "windows": {"seven_day": {
        "util": 20.0, "reset": now + 3.5 * 86400, "ratio": 1e-8}}}))
    time.sleep(SETTINGS_TTL + 0.2)   # GET /api/settings (the meter) is reused for SETTINGS_TTL (todo 6dwr)
    page.reload()
    eventually(lambda: page.locator("[data-testid=usage]").get_attribute("data-status") == "ok", "the meter to say on pace")   # stays open
    assert page.evaluate("localStorage.getItem('magictodo:usage-open')") == "1"
    assert page.locator("[data-testid=claude-quota-dot]").count() == 0


def test_result_leads_with_headline(server, page_factory):
    """A finished job's page shows the result's first one or two sentences in the summary card, the rest under the
    closed Details fold, open and flat in the transcript (todo task ezww, MTD-cymbmm); the Claude tab row shows
    the same headline."""
    todo = server["todo"]
    page = page_factory(412, 915)
    todo("add", "ZZ test range hood", "--assign", "claude")
    todo("--source", "claude", "edit", "ZZ test range hood", "--result",
         "## Range hood\n\nI fixed both range hood bugs. The hood now always turns off. "
         "It was the AppDaemon app all along.\n\n- **Bug 1:** speed 2 comes back.\n- **Bug 2:** off after a cook.")
    t = todo("--source", "claude", "done", "ZZ test range hood")
    page.goto(server["base"] + "/#/claude")
    row = page.locator("[data-task=\"%s\"]" % t["id"])
    
    row.get_by_text("I fixed both range hood bugs. The hood now always turns off.", exact=True).wait_for()
    row.click()
    head = page.locator("[data-testid=summary-card] [data-testid=summary-gist]")
    head.wait_for()
    assert head.inner_text().strip() == "I fixed both range hood bugs. The hood now always turns off."
    # the untitled prose after the gist is not in the card; it is an open "Details" part in the transcript
    assert page.locator("[data-testid=summary-card]").get_by_text("speed 2 comes back").count() == 0
    page.locator("[data-testid=details-fold] > summary").click()
    details = page.locator("[data-testid=result-rest] [data-testid=brief-part][data-kind=more]")
    assert details.locator("[data-testid=brief-title]").inner_text().strip() == "Details"
    details.get_by_text("speed 2 comes back").wait_for()
    details.get_by_text("It was the AppDaemon app all along.").wait_for()
    todo("archive", t["id"])


SHAPED = ("Spikes are real sound.\n\n**What I checked:** the 30 loudest minutes.\n\n"
          "**For you to listen to:** 8 clips in `~/clips/`.\n\n**Still missing:**\n- 11-12 19:35\n- 11-13 18:29\n\n"
          "**Changed:**\n- one\n- two\n- three\n- four\n- five")


def test_result_brief(server, page_factory):
    """A shaped result draws as a brief (todo cyfk): the summary card holds the gist, the accented For you part and
    Next; Changed and every other part are not in the card but open and flat in the transcript under the closed
    Details fold (MTD-cymbmm); a part's Chat button opens the new-chat screen about the task with that part
    quoted."""
    todo = server["todo"]
    page = page_factory(412, 915)
    todo("add", "ZZ test brief", "--assign", "claude")
    todo("--source", "claude", "edit", "ZZ test brief", "--result", SHAPED)
    t = todo("--source", "claude", "done", "ZZ test brief")
    page.goto(server["base"] + "/#/claude")
    page.locator("[data-task=\"%s\"]" % t["id"]).click()
    card = page.locator("[data-testid=summary-card]")
    card.wait_for()
    assert card.locator("[data-testid=summary-gist]").inner_text().strip() == "Spikes are real sound."
    you = card.locator("[data-testid=brief-part][data-kind=you]")
    assert "listen to" in you.locator("[data-testid=brief-title]").inner_text().lower() and you.get_by_text("8 clips").is_visible()
    assert "border-l-[3px]" in you.get_attribute("class")   # marked by a bar; grey since UI 19 (colour only in glyph/when/primary)
    assert card.locator("[data-testid=brief-part][data-kind=next]").get_by_text("11-12 19:35").is_visible()
    assert card.locator("[data-testid=brief-part][data-kind=changed], [data-testid=brief-part][data-kind=more]").count() == 0
    assert card.get_by_text("30 loudest minutes").count() == 0
    page.locator("[data-testid=details-fold] > summary").click()
    rest = page.locator("[data-testid=result-rest]")
    rest.wait_for()
    changed = rest.locator("[data-testid=brief-part][data-kind=changed]")
    assert changed.get_by_text("five").is_visible()   # open, and not cut to 3 lines
    assert changed.locator("details").count() == 0
    more = rest.locator("[data-testid=brief-part][data-kind=more]")
    assert more.locator("[data-testid=brief-title]").inner_text().strip() == "What I checked"
    assert more.get_by_text("30 loudest minutes").is_visible()
    more.get_by_label("Chat about this part").click()
    quote = page.get_by_test_id("chat-quote")   # the task's inline chat, with the part as the quote (design-panes F10)
    quote.wait_for()
    assert "What I checked" in quote.inner_text() and "30 loudest minutes" in quote.inner_text()
    assert page.get_by_test_id("chat-mode").is_visible() and "#/chat" not in page.url
    page.get_by_test_id("chat-mode-off").click()
    assert page.get_by_test_id("chat-quote").count() == 0
    todo("archive", t["id"])


def test_older_claude_messages_are_gists(server, page_factory):
    """Every Claude message but the last is its gist on one line with "more" (todo cyfk), and the notes' fold
    lists Claude's entries newest first, each a gist line opening to its brief."""
    todo = server["todo"]
    page = page_factory(412, 915)
    notes = ("Check the hood.\n[2026-11-10 Claude] Old answer one. It was fine.\n\n**For you:** pick a colour.\n\n"
             "**How I checked:** by looking.\n[2026-11-11 Claude] Old answer two.")
    todo("add", "ZZ test older", "--assign", "claude", "--notes", notes)
    todo("--source", "claude", "edit", "ZZ test older", "--result", SHAPED)
    t = todo("--source", "claude", "done", "ZZ test older")
    page.goto(server["base"] + "/#/claude")
    page.locator("[data-task=\"%s\"]" % t["id"]).click()
    page.locator("[data-testid=summary-card]").wait_for()
    page.locator("[data-testid=details-fold] > summary").click()   # the transcript is inside the closed Details fold
    older = page.locator("[data-testid=conversation] [data-testid=chat-claude][data-folded=true]")
    older.first.wait_for()
    assert older.first.locator("[data-testid=older-gist]").inner_text().strip() == "Old answer one. It was fine."
    assert not page.get_by_text("pick a colour").first.is_visible()
    first = page.locator("[data-testid=conversation] [data-testid=chat-claude]").first
    first.get_by_test_id("older-toggle").click()
    first.get_by_text("pick a colour").wait_for()
    page.locator("[data-testid=what-you-asked] summary").first.click()
    fold = page.locator("[data-testid=claude-notes]")
    fold.locator("summary").click()
    notes_list = fold.locator("[data-testid=claude-note]")
    assert notes_list.count() == 2
    assert notes_list.first.inner_text().startswith("Old answer two.")
    todo("archive", t["id"])


def test_find_inside_an_item(server, page_factory):
    """Find inside the open item (UI 13b): `/` on a page puts the line on the conversation; matches are highlighted,
    folds holding one open, `n of m` counts and Enter goes to the next; part: / from: / has:file narrow it."""
    todo = server["todo"]
    page = page_factory(412, 915)
    notes = ("Check the hood.\n[2026-11-10 Claude] Old answer one. It was fine.\n\n**For you:** pick a colour.\n\n"
             "**How I checked:** by looking.\n[2026-11-11 Claude] Old answer two.")
    todo("add", "ZZ test findin", "--assign", "claude", "--notes", notes)
    todo("--source", "claude", "edit", "ZZ test findin", "--result", SHAPED)
    t = todo("--source", "claude", "done", "ZZ test findin")
    page.goto(server["base"] + "/#/claude")
    page.locator("[data-task=\"%s\"]" % t["id"]).click()
    page.locator("[data-testid=summary-card]").wait_for()
    assert page.locator("[data-testid=item-find]").count() == 0
    page.locator("[data-testid=details-fold] > summary").click()
    folded = page.locator("[data-testid=conversation] [data-testid=chat-claude][data-folded=true]").first
    folded.wait_for()
    page.screenshot(path="/tmp/find13b-before-412.png")
    page.keyboard.press("/")
    line = page.locator("[data-testid=item-find-line] input")
    line.wait_for()
    assert page.evaluate("document.activeElement === document.querySelector('[data-testid=item-find-line] input')")
    line.fill("colour")
    count = page.locator("[data-testid=item-find] [data-testid=find-count]")
    eventually(lambda: count.inner_text().strip() == "1 of 1", "one match, in the older message's fold")
    assert page.locator("[data-testid=conversation] [data-testid=chat-claude][data-folded=false]").count() == 1   # its fold opened
    assert page.evaluate("CSS.highlights.get('find').size") == 1
    page.screenshot(path="/tmp/find13b-after-412.png")
    line.fill("/looking|colour/")
    eventually(lambda: count.inner_text().strip().endswith("of 2"), "two matches by regex")
    line.press("Enter")
    eventually(lambda: count.inner_text().strip() == "2 of 2", "Enter goes to the next match")
    # filters
    line.fill("part:you")
    eventually(lambda: page.locator("[data-testid=conversation] [data-testid=brief-part]").count() > 0
               and page.locator("[data-testid=conversation] [data-testid=brief-part][data-kind=changed]").count() == 0, "only the you parts")
    assert page.locator("[data-testid=conversation] [data-testid=chat-alex]").count() == 0
    line.fill("from:me")
    eventually(lambda: page.locator("[data-testid=conversation] [data-testid=chat-alex]").count() >= 1, "his words show")
    assert page.locator("[data-testid=conversation] [data-testid=result-rest]").count() == 0   # no Claude result
    line.fill("has:file")
    page.locator("[data-testid=find-none]").wait_for()
    line.fill("")
    page.locator("[data-testid=find-none]").wait_for(state="detached")
    line.press("Escape")
    page.locator("[data-testid=item-find]").wait_for(state="detached")
    page.locator("[data-testid=summary-card]").wait_for()
    todo("archive", t["id"])


def test_find_inside_a_ticket_and_the_pane(server, page_factory):
    """On the pane (1440) the bar's Find button opens the line; `/` stays the list's (UI 13b)."""
    todo = server["todo"]
    page = page_factory(1440, 900)
    todo("add", "ZZ test findpane", "--assign", "claude", "--notes", "Look at the pane word zebra.")
    t = todo("--source", "claude", "done", "ZZ test findpane")
    page.goto(server["base"] + "/#/claude")
    page.locator("[data-task=\"%s\"]" % t["id"]).click()
    page.locator("[data-testid=item-find-open]").click()
    line = page.locator("[data-testid=item-find-line] input")
    line.fill("zebra")
    count = page.locator("[data-testid=item-find] [data-testid=find-count]")
    eventually(lambda: count.inner_text().strip() == "1 of 1", "the match in the notes")
    page.screenshot(path="/tmp/find13b-after-1440.png")
    todo("archive", t["id"])


def test_markdown_is_sanitised(server, page_factory):
    todo = server["todo"]
    t = todo("add", "ZZ test markdown", "--notes",
             "**bold** <img src=x onerror=\"window.__pwned=1\"> <script>window.__pwned=2</script>\n\n"
             "[evil](javascript:window.__pwned=3) [ok](https://example.com)\n\n| a | b |\n|---|---|\n| 1 | 2 |")
    page = page_factory(1440, 900)
    page.goto(f"{server['base']}/#/all/t/{t['id']}")
    notes = page.locator("[data-testid=notes]")
    notes.locator("table").wait_for()
    assert notes.locator("strong").inner_text() == "bold"
    assert notes.locator("img, script").count() == 0
    hrefs = [a.get_attribute("href") for a in notes.locator("a").all()]
    assert "https://example.com" in hrefs and not any(h and h.startswith("javascript") for h in hrefs)
    notes.get_by_text("evil").click()
    page.wait_for_timeout(200)
    assert page.evaluate("window.__pwned") is None
    todo("archive", t["id"])


def test_markdown_maths(server, page_factory):
    """LaTeX renders with KaTeX (todo rmv6); prices and code stay as written; \\href never links."""
    todo = server["todo"]
    t = todo("add", "ZZ test maths", "--notes",
             "Quote $35 and $40, budget $20-$30.\n\nArea $\\pi r^2$ and \\(e^{i\\pi}\\).\n\n"
             "$$ \\int_0^1 x\\,dx = \\frac{1}{2} $$\n\n`echo $HOME`\n\n$\\href{javascript:alert(1)}{x}$")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/all/t/{t['id']}")
    notes = page.locator("[data-testid=notes]")
    notes.locator(".katex-display").wait_for()
    assert notes.locator(".katex").count() == 4  # pi r^2, e^{i pi}, the integral, the refused \href
    text = notes.inner_text()
    assert "$35 and $40" in text and "$20-$30" in text and "echo $HOME" in text
    assert notes.locator("a").count() == 0
    todo("archive", t["id"])


def test_login_screen_on_401(server, page_factory):
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.route("**/api/**", lambda r: r.fulfill(status=401, body='{"error": "unauthorised"}',
                                                headers={"Content-Type": "application/json"}))
    page.goto(server["base"])
    page.locator("[data-testid=login]").wait_for()
    page.get_by_label("Token").fill("not-the-token")
    with page.expect_navigation():
        page.get_by_role("button", name="Sign in").click()
    assert "/login?token=not-the-token" in page.url


def full_chromium() -> str | None:
    """The full Chromium build (the headless shell skips the installability checks)."""
    builds = sorted((Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux*/chrome"))
    return str(builds[-1]) if builds else None


def test_installable(server, pw, tmp_path):
    """Chrome's own installability check: the one that decides whether 'Install app' is offered.
    Needs a non-incognito profile (a persistent context) and full Chromium."""
    exe = full_chromium()
    if not exe:
        pytest.skip("no full Chromium in ~/.cache/ms-playwright")
    ctx = pw.chromium.launch_persistent_context(str(tmp_path / "profile"), executable_path=exe,
                                                args=["--headless=new"])
    try:
        page = ctx.new_page()
        page.add_init_script("window.__bip = false;"
                             "addEventListener('beforeinstallprompt', () => { window.__bip = true; });")
        page.goto(server["base"])
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        page.wait_for_function("window.__bip", timeout=10000)
        cdp = ctx.new_cdp_session(page)
        assert cdp.send("Page.getInstallabilityErrors")["installabilityErrors"] == []
        assert not cdp.send("Page.getAppManifest").get("errors")
    finally:
        ctx.close()


def test_manifest_shortcuts_and_share_target(server):
    """MTD-hxxf9f: long-press the icon for Add task / Claude job / Today / Needs you; share text into capture."""
    m = json.loads(urllib.request.urlopen(server["base"] + "/manifest.json").read())
    assert {s["name"]: s["url"] for s in m["shortcuts"]} == {
        "Add task": "/?capture=me", "Claude job": "/?capture=claude", "Today": "/#/today", "Needs you": "/#/claude"}
    st = m["share_target"]
    assert st["method"] == "GET" and st["action"] == "/?share=1"
    assert st["params"] == {"title": "title", "text": "text", "url": "url"}


def test_a_path_adds_that_task_once(server, page_factory):
    """todo ntes: d/todo/<text> passes /<text> through; the app saves it as a task, as the Add box would
    (typed terms and all), drops the path from the address and says Added. A reload adds nothing more.
    todo fe5d: it goes to Claude as Enter in the box would: Claude on a fresh device, plain after Add was used."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/ZZ%20test%20path%20add%20list:house%20p:high")
    t = eventually(lambda: todo("show", "ZZ test path add"), "the path as a task")
    assert t["title"] == "ZZ test path add" and t["list"] == "house" and t["priority"] == "high"
    assert t["capture"]["text"] == "ZZ test path add list:house p:high"
    assert t["assignee"] == "claude"   # a fresh device: Claude
    eventually(lambda: page.evaluate("location.pathname") == "/" or None, "the path dropped from the address")
    page.get_by_text("Added").first.wait_for()
    page.reload()
    page.wait_for_timeout(1500)
    assert [x["title"] for x in todo("list", "--all")["tasks"]].count("ZZ test path add") == 1

    page.evaluate("localStorage.setItem('magictodo.capture.last', 'add')")   # Add was the box's last button: Enter adds plain
    page.goto(server["base"] + "/ZZ%20test%20path%20hash%20#home")   # a typed "#" starts the hash; it comes back
    t2 = eventually(lambda: todo("show", "ZZ test path hash"), "the hashed path as a task")
    assert t2["title"] == "ZZ test path hash" and t2["tags"] == ["home"]
    assert not t2.get("assignee")
    todo("archive", t["id"])
    todo("archive", t2["id"])


def test_launch_shortcuts_and_share_open_the_box_with_nothing_saved(server, page_factory):
    todo = server["todo"]
    before = len(todo("list", "--all")["tasks"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/?capture=claude")
    box = page.get_by_label("Add a task")
    box.wait_for()
    assert box.evaluate("e => e === document.activeElement") and box.input_value() == ""
    assert page.get_by_test_id("send-claude").get_attribute("data-last") is not None
    assert page.evaluate("location.search") == ""                      # a reload does not apply it twice
    page.keyboard.press("Escape")
    page.get_by_test_id("capture-sheet").wait_for(state="detached")

    page.goto(server["base"] + "/?capture=me")
    page.get_by_label("Add a task").wait_for()
    assert page.get_by_test_id("send-add").get_attribute("data-last") is not None
    page.keyboard.press("Escape")

    page.goto(server["base"] + "/?share=1&title=Pipe%20fittings&text=Return%20these%20to%20Lowes&url=https%3A%2F%2Fexample.com%2Fp%2F1")
    box = page.get_by_label("Add a task")
    box.wait_for()
    assert box.evaluate("e => e === document.activeElement")
    assert box.input_value() == "Pipe fittings\nReturn these to Lowes\nhttps://example.com/p/1"
    page.wait_for_timeout(700)                                          # the sheet has finished sliding up
    page.screenshot(path=design_shot("share-target-phone.png"))
    assert len(todo("list", "--all")["tasks"]) == before                         # nothing is saved until he taps a button
    page.reload()
    assert page.get_by_label("Add a task").count() == 0                 # the sheet was a launch, not a route
    new_task_box(page)
    assert page.get_by_label("Add a task").input_value().startswith("Pipe fittings")   # but the draft is kept
    send_add(page)
    t = eventually(lambda: todo("show", "Pipe fittings"), "the shared text as a task")
    assert t["title"].startswith("Pipe fittings")
    todo("archive", t["id"])

    # Tablet and desktop: the bar takes focus, the text is in it
    for w, h in ((800, 1280), (1440, 900)):
        p2 = page_factory(w, h)
        p2.goto(server["base"] + "/?share=1&text=Look%20at%20this")
        bar = p2.get_by_label("Add a task")
        bar.wait_for()
        assert bar.evaluate("e => e === document.activeElement") and bar.input_value() == "Look at this"
        p2.screenshot(path=design_shot(f"share-target-{'tablet' if w == 800 else 'desktop'}.png"))
        p2.evaluate("localStorage.removeItem('magictodo.draft.main')")


def test_service_worker_replaces_v1_cache(server, browser):
    """An installed v1 app has the "mt-shell-v1" cache; the v2 worker deletes every older cache."""
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.goto(server["base"] + "/manifest.json")
        page.evaluate("caches.open('mt-shell-v1').then(c => c.put('/app.js', new Response('old')))")
        page.goto(server["base"])
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        page.wait_for_function("caches.keys().then(k => k.length === 1 && k[0].startsWith('mt2-'))", timeout=10000)
    finally:
        ctx.close()


def test_offline_shows_last_known_list(server, browser):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
    try:
        page = ctx.new_page()
        page.goto(server["base"])
        row(page, "Clean toilets").wait_for()
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        bar = page.locator("[data-testid=offline-bar]")
        assert bar.count() == 0
        titles = page.locator("[role=row]").all_inner_texts()

        ctx.set_offline(True)
        page.reload()  # the shell comes from the service worker's cache, the list from the saved copy
        bar.wait_for()
        assert "Offline, list from" in bar.inner_text()
        row(page, "Clean toilets").wait_for()
        assert page.locator("[role=row]").all_inner_texts() == titles
        assert page.evaluate("document.body.classList.contains('offline')")
        # Task writes still work offline (they wait on the device: test_offline_changes_are_sent_when_back)
        tick = page.get_by_label("Mark done: Clean toilets")
        assert tick.evaluate("e => getComputedStyle(e).pointerEvents") != "none"
        assert new_task_box(page).is_enabled()
        page.keyboard.press("Escape")

        ctx.set_offline(False)  # back online: the next poll clears the bar
        bar.wait_for(state="detached", timeout=10000)
        assert not page.evaluate("document.body.classList.contains('offline')")

        # Server down behind tailscale serve: the proxy answers 502, which also means offline.
        # A server going down also ends the open event stream; page.route only catches new
        # requests, so the window's offline and online events stand in for that (live.ts closes
        # the stream on "offline" and reopens it on "online"): the app reconnects into the 502s.
        # Dispatched, not ctx.set_offline(True/False): under load a fetch the real blip sent
        # failed while navigator.onLine was still false, which shows the bar at once (MTD-379hra).
        page.route("**/api/**", lambda r: r.fulfill(status=502, body="Bad Gateway"))
        # The browser is online here, so the app waits out its 10 s grace of failed requests
        # (OFFLINE_GRACE_MS in web2/src/data/store.tsx, todo ns24) before it says Offline.
        t0 = time.monotonic()
        page.evaluate("""() => {
            if (!navigator.onLine) throw new Error("still offline");
            window.dispatchEvent(new Event("offline"));
            window.dispatchEvent(new Event("online"));
        }""")
        assert bar.count() == 0
        bar.wait_for(timeout=25000)
        assert time.monotonic() - t0 > 5  # not at once: a 502 alone doesn't flash the bar
        assert page.locator("[role=row]").all_inner_texts() == titles
        page.unroute("**/api/**")
        bar.wait_for(state="detached", timeout=10000)
    finally:
        ctx.close()


class SlowFront:
    """MTD-94ue2k: a front for the app's files and API with a delay on every answer, and a shell
    folder (a copy of web2/dist) that a test can change to stand in for a new build. /api/events
    answers 404 so the app polls."""

    def __init__(self, dist: Path, upstream: str, folder: Path):
        import shutil
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        shutil.copytree(dist, folder)
        self.folder, self.delay = folder, 0.0
        front = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                time.sleep(front.delay)
                path = self.path.split("?")[0]
                if path == "/api/events":
                    return self.send(404, b"", "text/plain", {})
                if path.startswith("/api"):
                    req = urllib.request.Request(upstream + self.path)
                    if self.headers.get("If-None-Match"):
                        req.add_header("If-None-Match", self.headers["If-None-Match"])
                    try:
                        r = urllib.request.urlopen(req)
                    except urllib.error.HTTPError as err:   # a 304 is one too
                        r = err
                    return self.send(r.code, r.read(), r.headers.get("Content-Type", "application/json"),
                                     {"ETag": r.headers["ETag"]} if r.headers.get("ETag") else {})
                f = front.folder / ("index.html" if path == "/" else path.lstrip("/"))
                if not f.is_file():
                    return self.send(404, b"", "text/plain", {})
                kind = {".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".html": "text/html", ".png": "image/png", ".woff2": "font/woff2"}.get(f.suffix, "application/octet-stream")
                self.send(200, f.read_bytes(), kind, {"Cache-Control": "no-cache"})

            def send(self, code, body, kind, extra):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()

    def new_build(self, marker: str):
        """What a second `web2/run build` changes: the build hash in sw.js (a new worker) and the app."""
        sw = (self.folder / "sw.js").read_text()
        (self.folder / "sw.js").write_text(re.sub(r'const BUILD = "[0-9a-f]+";', f'const BUILD = "{marker}";', sw))
        with open(self.folder / "assets/app.js", "a") as f:
            f.write(f";window.__build='{marker}';")


@pytest.fixture
def slow_front(server, tmp_path):
    front = SlowFront(WEB2 / "dist", server["base"], tmp_path / "dist")
    yield front
    front.close()


def test_app_opens_at_once_when_the_server_is_slow(server, slow_front, browser):
    """MTD-94ue2k: the shell comes from the cache and the saved list is drawn at once, even though every
    answer takes 5 s; the fresh list then replaces it."""
    todo = server["todo"]
    for w, h, name in ((412, 915, "phone"), (800, 1280, "tablet"), (1440, 900, "desktop")):
        ctx = browser.new_context(viewport={"width": w, "height": h}, **({"is_mobile": True, "has_touch": True} if w < 500 else {}))
        try:
            slow_front.delay = 0.0
            page = ctx.new_page()
            page.goto(slow_front.base)
            row(page, "Clean toilets").wait_for()
            page.wait_for_function("navigator.serviceWorker.controller !== null")
            page.wait_for_function("localStorage.getItem('mt2.snapshot') !== null")
            t = todo("add", "ZZ test fresh after slow", "--due", "today")
            slow_front.delay = 5.0
            t0 = time.monotonic()
            page.goto(slow_front.base)
            row(page, "Clean toilets").wait_for(timeout=1000)
            row(page, "Water plants").wait_for(timeout=1000)
            assert time.monotonic() - t0 < 1.5
            assert page.locator("[data-testid=offline-bar]").count() == 0     # not marked: the fetch has not failed
            assert row(page, "ZZ test fresh after slow").count() == 0         # the saved list, not yet the fresh one
            page.screenshot(path=design_shot(f"opens-at-once-{name}.png"))
            # The fresh list replaces it. Even idle that takes ~10 s, two 5 s answers in a row: Chromium opens
            # 6 HTTP/1.1 connections per host, so /api/tasks waits behind the worker's and the app's other
            # fetches (the live app is HTTP/2 behind tailscale serve). 15 s left too little for a loaded
            # machine late in a full serial run (MTD-ck2d4z).
            row(page, "ZZ test fresh after slow").wait_for(timeout=30000)
            todo("archive", t["id"])
        finally:
            ctx.close()


def test_a_new_build_is_running_after_one_hide_and_show(server, slow_front, browser):
    """MTD-94ue2k: the page on screen may be a build behind (the cache answered first); it reloads into
    the new build when the app is next hidden, and no cache of the old build is left."""
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
    try:
        ctx.add_init_script("{const n = performance.now.bind(performance); performance.now = () => n() + 60000;}")   # an old page, not 'just loaded'
        page = ctx.new_page()
        page.goto(slow_front.base)
        row(page, "Clean toilets").wait_for()
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        page.reload()                                                     # a page the worker already controls (the next start)
        row(page, "Clean toilets").wait_for()
        page.evaluate("window.__same_page = true")
        slow_front.new_build("b2b2b2b2b2b2")
        page.evaluate("navigator.serviceWorker.getRegistration().then((r) => r.update())")
        page.wait_for_function("caches.keys().then((k) => k.length === 1 && k[0] === 'mt2-b2b2b2b2b2b2')", timeout=10000)
        page.wait_for_timeout(500)
        assert page.evaluate("window.__same_page === true")               # no reload while it is on screen
        page.evaluate("""() => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        page.wait_for_function("window.__build === 'b2b2b2b2b2b2'", timeout=10000)
        assert page.evaluate("window.__same_page === undefined")
        assert page.evaluate("caches.keys().then((k) => k)") == ["mt2-b2b2b2b2b2b2"]
        row(page, "Clean toilets").wait_for()
    finally:
        ctx.close()


def test_offline_changes_are_sent_when_back(server, browser):
    """MTD-khk7q7: with the network cut, tick a 3-week chore, capture a line and edit a note; they show
    at once, survive a reload, and reach the server when the network is back: one completion, dated
    when it was ticked, next due 3 weeks after that; the new task; the note."""
    todo = server["todo"]
    todo("add", "ZZ offline toilets", "--every", "3w", "--due", "2026-11-01")
    todo("add", "ZZ offline memo", "--due", TODAY)
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
    try:
        page = ctx.new_page()
        page.goto(server["base"])
        row(page, "ZZ offline toilets").wait_for()
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        ctx.set_offline(True)
        page.reload()
        bar = page.locator("[data-testid=offline-bar]")
        bar.wait_for()

        page.get_by_label("Mark done: ZZ offline toilets").click()
        bar.filter(has_text="1 change").wait_for()   # the tick is kept on the device
        ticked = time.strftime("%H:%M:%S")

        box = new_task_box(page)
        box.fill("ZZ offline captured line")
        send_add(page)
        bar.filter(has_text="2 changes").wait_for()   # kept on the device

        row(page, "ZZ offline memo").click()
        task_page(page).wait_for()
        add_from_plus(page, "Notes")
        page.get_by_label("Notes").fill("written offline")
        page.get_by_role("button", name="Save notes").click()
        page.locator("[data-testid=notes]", has_text="written offline").wait_for()

        # Kept on the device: a reload offline still shows all three, waiting.
        page.goto(server["base"] + "/#/all")
        page.reload()
        bar.wait_for()
        assert "3 changes saved here" in bar.inner_text(), bar.inner_text()
        r = row(page, "ZZ offline captured line")
        r.wait_for()
        assert r.locator("[data-testid=pending]").count() == 1
        page.goto(server["base"] + "/#/all?q=is%3Ahidden")   # a ticked chore rests until its next date: Tasks lists only the active
        row(page, "ZZ offline toilets").wait_for()
        assert row(page, "ZZ offline toilets").locator("[data-testid=pending]").count() == 1  # ticked, not sent
        page.goto(server["base"] + "/#/all")
        assert todo("show", "ZZ offline toilets")["due"] == "2026-11-01"  # nothing reached the server yet

        time.sleep(1.5)  # the tick is sent later than it was made; it must count from when it was made
        ctx.set_offline(False)
        bar.wait_for(state="detached", timeout=15000)
        t = eventually(lambda: (lambda x: x if x["due"] != "2026-11-01" else None)(todo("show", "ZZ offline toilets")),
                       "the tick to reach the server")
        assert t["due"] == "2026-11-30"  # TODAY + 3 weeks
        assert t["completed"][:10] == TODAY and t["completed"][11:19] <= ticked, t["completed"]
        log = todo("log", "ZZ offline toilets")
        assert len(log) == 1, log
        c = eventually(lambda: todo("show", "ZZ offline captured line"), "the capture to reach the server")
        assert c["capture"]["source"] == "web" and c["title"] == "ZZ offline captured line"
        assert eventually(lambda: todo("show", "ZZ offline memo")["notes"] == "written offline", "the note")
        page.locator("[data-testid=pending]").first.wait_for(state="detached", timeout=10000)
        for x in ("ZZ offline toilets", "ZZ offline memo", "ZZ offline captured line"):
            todo("archive", x)
    finally:
        ctx.close()


def test_offline_tick_of_a_task_done_elsewhere_is_refused(server, browser):
    """Ticked on the phone offline, ticked in Keep meanwhile: one completion, and the phone says so."""
    todo = server["todo"]
    todo("add", "ZZ offline twice", "--every", "3w", "--due", "2026-11-01")
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
    try:
        page = ctx.new_page()
        page.goto(server["base"])
        row(page, "ZZ offline twice").wait_for()
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        ctx.set_offline(True)
        page.reload()
        page.locator("[data-testid=offline-bar]").wait_for()
        page.get_by_label("Mark done: ZZ offline twice").click()
        page.locator("[data-testid=offline-bar]").filter(has_text="1 change").wait_for()
        todo("--source", "keep", "done", "ZZ offline twice")
        ctx.set_offline(False)
        rej = page.locator("[data-testid=rejected-bar]")
        rej.wait_for(timeout=15000)
        assert "changed since" in rej.inner_text()
        assert len(todo("log", "ZZ offline twice")) == 1
        rej.get_by_role("button", name="OK").click()
        rej.wait_for(state="detached")
        todo("archive", "ZZ offline twice")
    finally:
        ctx.close()


# --- Claude jobs, live (a fake run: what todo-dispatch writes, written here step by step) ---------

class FakeRun:
    """Writes a Claude run into the test server's database the way dispatch.py does (run record,
    steps, hand-back, reply turns), so the app can be watched following it live."""

    def __init__(self, server, tid: str, title: str):
        from magictodo.store import Store
        self.store, self.tid, self.title = Store(server["data"]), tid, title
        self.key = f"{tid}@new"
        self.cwd = server["tmp"] / "work" / tid
        self.cwd.mkdir(parents=True, exist_ok=True)
        self.turn = 0

    def now(self) -> str:
        import datetime as dt
        return dt.datetime.now().isoformat(timespec="seconds")

    def runs(self) -> dict:
        return self.store.runs()

    def start(self, model="haiku"):
        with self.store.dispatch_state() as box:
            box["state"]["runs"][self.key] = {
                "task": self.tid, "title": self.title, "status": "running", "attempts": 1,
                "starts": [self.now()], "cwd": str(self.cwd),
                # Not a real todo-dispatch-run-* name: Stop runs systemctl stop on it.
                "unit": "zz-test-fake-run-" + self.tid,
                "completed_at_dispatch": None, "model": model}
        return self.step("start", f"Started on {model}", {"attempt": 1, "model": model, "cwd": str(self.cwd)})

    def session(self, sid="5e55100d-fake"):
        with self.store.dispatch_state() as box:
            box["state"]["runs"][self.key]["session_id"] = sid

    def step(self, kind, summary, data):
        return self.store.add_step(self.tid, self.key, kind, summary, data, turn=self.turn)

    def text(self, text, final=False):
        return self.step("text", text.splitlines()[0], {"text": text, **({"final": True} if final else {})})

    def tool(self, name, summary, inp, file=None):
        return self.step("tool", summary, {"tool": name, "input": json.dumps(inp), **({"file": file} if file else {})})

    def tool_done(self, step, output, ok=True):
        self.store.update_step(step["id"], {"ok": ok, "output": output})

    def hand_back(self, body):
        from magictodo import dispatch
        self.step("result", body.splitlines()[0], {"status": "needs-alex", "text": body, "error": None,
                                                   "cost_usd": 0.01, "duration_ms": 4000, "turns": 3})
        with self.store.dispatch_state() as box:
            r = box["state"]["runs"][self.key]
            r.update(finished=self.now(), api_equiv_usd=0.01, result=body)
            dispatch.hand_back(self.store, self.tid, r, body, notify_too=False)

    def start_reply(self):
        """What the poller and run_reply do with a queued reply: mark it running, a start step."""
        with self.store.dispatch_state() as box:
            r = box["state"]["runs"][self.key]
            rep = next(x for x in r["replies"] if x["status"] == "queued")
            rep.update(status="running", started=self.now())
            r.update(status_before_reply=r["status"], status="running", reply_running=rep["id"])
            self.turn = r["replies"].index(rep) + 1
        self.step("start", "Continuing with your reply", {"reply": rep["id"], "model": "haiku", "cwd": str(self.cwd)})
        return rep

    def finish(self, body):
        from magictodo import dispatch
        self.text(body + "\nSTATUS: done", final=True)
        self.step("result", body.splitlines()[0], {"status": "done", "text": body, "error": None,
                                                   "cost_usd": 0.004, "duration_ms": 3000, "turns": 2})
        with self.store.dispatch_state() as box:
            r = box["state"]["runs"][self.key]
            if r.get("reply_running"):
                dispatch.end_reply(self.store, self.key, r, "done")
            r.update(status="finishing", result=body, finished=self.now(), api_equiv_usd=0.014)
            dispatch.finish_done(self.store, self.tid, r, body)


def test_claude_job_live(server, page_factory):
    """A job watched without reloading: the Claude tab's running card and the task page follow
    each step, subtasks tick as Claude works, files show up, a hand-back is answered in the app
    (POST /reply on the same session) and the reply turn streams in until the job is done."""
    todo = server["todo"]
    t = todo("add", "ZZ test live job", "--assign", "claude", "--tag", "model:haiku", "--notes", "Paint the fence")
    run = FakeRun(server, t["id"], t["title"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/claude")
    row = page.locator("[data-task=\"%s\"]" % t["id"])
    row.and_(page.locator("[data-status=queued]")).wait_for()
    page.evaluate("window.__same_page = true")
    dot = page.get_by_test_id("conn-dot")   # the words are its title now, not text in the sidebar
    eventually(lambda: (dot.get_attribute("title") or "").startswith("Live, "), "the dot to go live")
    # "Live, <host>, polling" also starts with "Live, ": the event stream may open a moment later (MTD-z0tqz9)
    eventually(lambda: "polling" not in (dot.get_attribute("title") or ""), "the event stream to open", timeout=15)

    # Running: the card shows the live last step and a ticking clock
    run.start()
    card = page.locator("[data-task=\"%s\"][data-status=running]" % t["id"])
    card.wait_for()
    run.text("Looking at the fence.")
    card.locator("[data-testid=row-message]", has_text="Looking at the fence.").wait_for()
    card.locator("[data-testid=row-when]", has_text="<1m").wait_for()   # elapsed, to the minute in a list row (UI 10)

    # The task page: one conversation (UI 9): Claude's words are messages, the stretch of work it is in is
    # the live line under them (showing the current step), and the checklist fills in live
    card.click()
    tp = task_page(page)
    conv = tp.get_by_test_id("conversation")
    conv.get_by_test_id("chat-claude").filter(has_text="Looking at the fence.").wait_for()
    a = run.tool("Bash", '$ todo add "ZZ prime the boards" --parent ' + t["id"], {"command": "todo add ..."})
    tp.locator("[data-testid=now] [data-testid=chat-thought]", has_text="todo add").wait_for()
    s1 = todo("--source", "claude", "add", "ZZ prime the boards", "--parent", t["id"])
    todo("--source", "claude", "add", "ZZ paint two coats", "--parent", t["id"])
    run.tool_done(a, "added " + s1["id"])
    tp.locator("[data-subtask]", has_text="ZZ paint two coats").wait_for()
    tp.locator("[data-subtask]", has_text="ZZ prime the boards").get_by_text("Working").wait_for()
    todo("--source", "claude", "done", s1["id"])
    tp.locator("[data-subtask][data-done]", has_text="ZZ prime the boards").wait_for()
    tp.get_by_text("1 of 2").wait_for()
    (run.cwd / "fence.md").write_text("# Fence\nBlue.\n")
    w = run.tool("Write", "Write fence.md", {"file_path": str(run.cwd / "fence.md")}, file=str(run.cwd / "fence.md"))
    run.tool_done(w, "written")
    open_side(tp)
    tp.locator("[data-testid=scratch-files] summary").wait_for()   # every touched file: collapsed (MTD-xgwht3)
    tp.locator("[data-testid=scratch-files] summary").click()
    tp.locator("[data-testid=files]", has_text="fence.md").wait_for()

    # Handed back: the question, answered in the app, continues the same session
    run.session()
    run.hand_back("Which colour: blue or green?")
    need = tp.locator("[data-testid=needs-you]")
    need.get_by_text("Which colour").wait_for()
    page.locator("[data-task=\"%s\"][data-status=needs]" % t["id"]).wait_for()
    # the answer box is pinned under the page, not under the question (todo task 2yjh)
    assert need.get_by_test_id("reply-box").count() == 0
    bar = tp.locator("[data-testid=composer][data-mode=needs]")
    assert bar.get_by_test_id("reply-chat").count() == 1   # chat about it (todo 8fgc)
    answer = bar.get_by_label("Reply", exact=True)
    answer.fill("Blue, two coats")
    answer.press("Enter")
    # advance (UI 9): the reply takes it out of Needs you, which is empty now, so the pane closes
    tp.wait_for(state="detached")
    page.evaluate("(id) => { location.hash = '#/claude/t/' + id; }", t["id"])
    tp.wait_for()
    conv.get_by_test_id("chat-alex").filter(has_text="Blue, two coats").wait_for()
    conv.get_by_test_id("reply-state").filter(has_text="Queued: Claude picks it up").wait_for()
    reps = run.runs()[run.key]["replies"]
    assert [(r["text"], r["status"]) for r in reps] == [("Blue, two coats", "queued")]
    tp.locator("[data-testid=job-status][data-status=queued]").wait_for()

    # The reply turn streams in like the job did, and the job finishes
    run.start_reply()
    tp.locator("[data-testid=job-status][data-status=running]").wait_for()
    conv.get_by_test_id("reply-state").filter(has_text="Claude is on it").wait_for()
    run.text("Painting it blue.")
    conv.get_by_test_id("chat-claude").filter(has_text="Painting it blue.").wait_for()
    # the stretch of work before the question is one closed line now
    assert conv.get_by_test_id("work").count() >= 1
    todo("--source", "claude", "done", "ZZ paint two coats")
    tp.locator("[data-subtask][data-done]", has_text="ZZ paint two coats").wait_for()
    run.finish("Painted the fence blue, two coats.")
    tp.locator("[data-testid=summary-card]", has_text="Painted the fence blue").wait_for()
    tp.locator("[data-testid=details-fold] > summary").click()   # the transcript, with its status line, is under Details
    tp.locator("[data-testid=job-status][data-status=done]").wait_for()
    # the follow-up box stays: a done job can be asked more on the same session
    tp.get_by_placeholder("Reply…").wait_for()
    page.locator("[data-task=\"%s\"][data-status=done]" % t["id"]).wait_for()
    assert page.evaluate("window.__same_page") is True   # all of it without a reload
    eventually(lambda: todo("show", t["id"])["status"] == "done", 'todo("show", t["id"])["status"] == "done"')
    todo("archive", t["id"])


def test_claude_finished_is_an_inbox(server, page_factory):
    """MTD-la9368: a job finishes and Finished shows a count and a lime dot without a reload; its
    subtask finishing adds nothing; opening it clears both, here and on a second device; Mark all
    read; a job Claude filed for Alex (outcome yours) says so."""
    todo = server["todo"]
    t = todo("add", "ZZ test inbox job", "--assign", "claude", "--tag", "model:haiku")
    sub = todo("add", "ZZ test inbox step", "--parent", t["id"])
    other = todo("add", "ZZ test filed one", "--assign", "claude")
    fr = FakeRun(server, t["id"], t["title"])
    fr.start()
    fr2 = FakeRun(server, other["id"], other["title"])
    fr2.start()
    a = page_factory(412, 915, is_mobile=True, has_touch=True)
    b = page_factory(1440, 900)
    unread = lambda pg, x: pg.locator(f"[data-section=unread] [data-task=\"{x['id']}\"]")
    for pg in (a, b):
        pg.goto(server["base"] + "/#/claude")
        pg.locator("[data-status=running]").first.wait_for()
        assert pg.locator("[data-section=unread]").count() == 0
    a.evaluate("window.__same_page = true")
    # a subtask Claude completes adds no Unread row and no dot
    todo("--source", "claude", "done", sub["id"])
    a.wait_for_timeout(600)
    assert a.locator("[data-section=unread]").count() == 0 and a.locator("[data-testid=claude-unread-dot]").count() == 0
    fr.finish("The inbox job is **done**.")
    unread(a, t).locator("[data-testid=unread-dot]").wait_for()
    a.locator("[data-testid=claude-unread-dot]").wait_for()
    unread(b, t).wait_for()
    assert a.evaluate("window.__same_page") is True
    # the filed-for-you run: done, open, outcome yours
    fr2.text("Filed it.", final=True)
    from magictodo import ops
    with fr2.store.transaction("claude") as txn:   # what dispatch.finish_yours does to the task
        ops.edit(txn, other["id"], assignee=None, assignee_result="Filed it.")
    with fr2.store.dispatch_state() as box:
        box["state"]["runs"][fr2.key].update(status="done", finished=fr2.now(), outcome="yours", result="Filed it.")
    unread(a, other).wait_for()
    # opening it marks it seen, here and on the other device
    unread(a, t).click()
    eventually(lambda: fr.runs()[fr.key]["seen"], "the run to be marked seen")
    unread(b, t).wait_for(state="detached")
    a.goto(server["base"] + "/#/claude")
    a.locator(f"[data-section=finished] [data-task=\"{t['id']}\"]").wait_for()
    assert a.locator(f"[data-task=\"{t['id']}\"] [data-testid=unread-dot]").count() == 0
    unread(a, other).wait_for()
    a.locator("[data-testid=mark-all-read]").click()
    eventually(lambda: fr2.runs()[fr2.key]["seen"], "Mark all read")
    for pg in (a, b):
        pg.locator("[data-section=unread]").wait_for(state="detached")
        pg.locator("[data-testid=claude-unread-dot]").wait_for(state="detached")
    for x in (t, other):
        todo("archive", x["id"])


def test_claude_view_on_the_engine(server, page_factory):
    """UI 10: the Claude view is a record drawn by the engine. The first phone screen holds six Needs you rows,
    the old seg= addresses open the matching section, project= and q=project: filter, and the usage line is the
    header (open or closed as it was left)."""
    todo = server["todo"]
    ids = []
    for i in range(7):
        t = todo("add", f"ZZ test needs row {i}", "--tag", "needs-alex")
        todo("--source", "claude", "edit", t["id"], "--result", f"Question number {i}: which one?")
        ids.append(t["id"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/claude")
    page.locator("[data-status=needs]").first.wait_for()
    rows = page.locator("[data-section=needs-you] [data-status=needs]")
    eventually(lambda: rows.count() >= 6, "six Needs you rows")
    shown = 0
    for i in range(rows.count()):
        b = rows.nth(i).bounding_box()
        if b and b["y"] + b["height"] <= 915:
            shown += 1
    assert shown >= 6, shown
    # old addresses
    page.goto(server["base"] + "/#/claude?seg=needs")
    eventually(lambda: "section=needs-you" in page.evaluate("location.hash"), "seg=needs to open Needs you")
    page.goto(server["base"] + "/#/claude?project=zzproj")
    eventually(lambda: "q=project" in page.evaluate("location.hash"), "project= to become a filter")
    page.goto(server["base"] + "/#/claude?q=project:nothing")
    page.locator("[data-status=needs]").wait_for(state="detached")
    for i in ids:
        todo("archive", i)


def test_claude_first_screen_is_short(server, page_factory):
    """With 3 handed-back jobs, 40 Pebble asks and 100 outbox rows, the phone's default segment is
    under 3 screens, Finished is one tap away and every old section is still reachable."""
    from magictodo import pebble
    if not Path(pebble.pb_bin()).exists():
        pytest.skip("pb is not installed")
    todo = server["todo"]
    ids = []
    for i in range(3):
        t = todo("add", f"ZZ test needs you {i} " + "long title about the widgets " * 4, "--tag", "needs-alex")
        todo("--source", "claude", "edit", t["id"], "--result", "\n".join(f"Line {n} of a very long question " * 3 for n in range(40)))
        ids.append(t["id"])
    proj = server["tmp"] / "life" / "area" / "zzmany"
    proj.mkdir(parents=True)
    for i in range(40):
        k = pebble.run_pb(proj, "create", f"Ask Alex: question number {i}?", "--description", "Blue or green?")["id"]
        pebble.run_pb(proj, "update", k, "--status", "blocked")
    import urllib.request
    base = server["base"]

    def api(method, path, body):
        req = urllib.request.Request(base + "/api" + path, method=method, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()

    api("PUT", "/pebble/settings", {"extra": [str(proj)]})
    log = server["state"] / "webdrive-pages.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    import datetime as dt
    stamp = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    log.write_text("".join(json.dumps({"time": stamp, "url": f"https://www.bestbuy.com/p/{i}", "host": "www.bestbuy.com",
                                       "job": "blackfriday", "allowed": True}) + "\n" for i in range(100)))
    try:
        page = page_factory(412, 915, is_mobile=True, has_touch=True)
        page.goto(base + "/#/claude")
        page.locator("[data-status=needs]").first.wait_for()
        cards = page.locator("[data-status=needs]")
        for i in range(cards.count()):
            assert cards.nth(i).bounding_box()["height"] <= 200, cards.nth(i).bounding_box()
        h = page.evaluate("document.getElementById('main-scroll').scrollHeight")
        assert h < 3 * 915, h
        # Questions show the first few asks with a Show all; the Finished section is on the first screen's way
        page.locator("[data-section=questions] [data-testid=ask]").first.wait_for()
        assert page.locator("[data-section=questions] [data-testid=ask]").count() <= 3
        page.locator("[data-section=questions] [data-testid=show-all]").click()
        page.locator("[data-testid=section-back]").wait_for()
        assert page.locator("[data-testid=ask]").count() == 40
        page.goto(base + "/#/claude?seg=system")
        out = page.locator("[data-testid=outbox]")
        out.wait_for(timeout=15000)
        group = out.locator("[data-testid=outbox-group][data-job=blackfriday]")
        assert "blackfriday 100 pages opened today" in group.inner_text()
        assert out.locator("[data-testid=outbox-row]").count() == 0
        group.get_by_role("button").first.click()
        assert out.locator("[data-testid=outbox-row]").count() == 40
        page.locator("[data-testid=projects]").wait_for()
    finally:
        # out of the scanned life/ tree, or its 40 asks stay in later tests' Questions (test_pebble_view, s0jz)
        shutil.move(str(proj), str(server["tmp"] / "zzmany-done"))
        api("PUT", "/pebble/settings", {"extra": [], "hidden": []})
        log.unlink()
        for i in ids:
            todo("archive", i)


def test_stop_a_running_job(server, page_factory):
    """Stop on a running job's page: a confirm first (Keep going leaves it alone), then the run is
    recorded stopped (not failed), the feed says "Stopped by you", the task comes back to Alex and
    the reply box stays, to continue the same session."""
    todo = server["todo"]
    t = todo("add", "ZZ stop me", "--assign", "claude")
    fr = FakeRun(server, t["id"], t["title"])
    fr.start()
    fr.session()
    fr.text("Reading the whole internet first.")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/claude/t/{t['id']}")
    status = page.locator("[data-testid=job-status]")
    status.and_(page.locator("[data-status=running]")).wait_for()
    page.get_by_test_id("stop").click()
    confirm = page.get_by_test_id("stop-confirm")
    confirm.wait_for()
    assert "Stop Claude now?" in confirm.inner_text()
    confirm.get_by_role("button", name="Keep going").click()
    confirm.wait_for(state="detached")
    assert fr.runs()[fr.key]["status"] == "running"
    page.get_by_test_id("stop").click()
    page.get_by_test_id("stop-confirm-button").click()
    page.locator("[data-testid=job-status][data-status=stopped]").wait_for()
    r = fr.runs()[fr.key]
    assert r["status"] == "stopped" and not r.get("error") and r["session_id"] == "5e55100d-fake"
    eventually(lambda: todo("show", t["id"])["assignee"] is None, 'todo("show", t["id"])["assignee"] is None')
    # UI 9: the stop is a line of the conversation; the steps before it are one closed line
    page.locator("[data-testid=conversation] [data-testid=chat-stopped]", has_text="Stopped by you").wait_for()
    assert page.get_by_test_id("stop").count() == 0
    page.get_by_label("Reply", exact=True).last.wait_for()   # the session can be continued
    page.goto(f"{server['base']}/#/claude")
    row = page.locator(f"[data-task=\"{t['id']}\"]")
    assert "Stopped by you" in row.inner_text()
    todo("archive", t["id"])


def test_claude_job_without_event_stream(server, page_factory):
    """No /api/events (a proxy that buffers it, an old browser): the app falls back to polling
    and the job still moves."""
    todo = server["todo"]
    t = todo("add", "ZZ test polled job", "--assign", "claude")
    run = FakeRun(server, t["id"], t["title"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.route("**/api/events**", lambda r: r.fulfill(status=503, body="no"))
    page.goto(f"{server['base']}/#/claude/t/{t['id']}")
    task_page(page).wait_for()
    run.start()
    run.text("Working without a stream.")
    task_page(page).locator("[data-testid=conversation] [data-testid=chat-claude]", has_text="Working without a stream.").wait_for(timeout=10000)
    run.session()
    run.hand_back("Done or not?")
    task_page(page).locator("[data-testid=needs-you]", has_text="Done or not?").wait_for(timeout=10000)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    todo("archive", t["id"])


def test_assign_to_claude_controls(server, page_factory):
    """Give to Claude, then pick the model (a `model:` tag) and the working folder."""
    todo = server["todo"]
    t = todo("add", "ZZ test assign controls")
    page = page_factory(1440, 900)
    page.goto(f"{server['base']}/#/all/t/{t['id']}")
    task_page(page).wait_for()
    page.locator("#claude-" + t["id"]).click()
    page.locator("[data-testid=job-status][data-status=queued]").wait_for()
    ed = editor(page, "Model")
    ed.get_by_role("radio", name=re.compile("^Opus")).click()
    page.locator("[data-prop=Model]", has_text="Opus").wait_for()
    ed = editor(page, "Model")
    ed.get_by_role("radio", name=re.compile("^Haiku")).click()
    page.locator("[data-prop=Model]", has_text="Haiku").wait_for()
    ed = editor(page, "Folder")
    ed.get_by_label("Project").fill("~/zz-test-folder")   # a typed path (no project matches it)
    ed.get_by_test_id("project-typed").wait_for()
    page.keyboard.press("Enter")
    page.locator("[data-prop=Folder]", has_text="~/zz-test-folder").wait_for()
    page.wait_for_timeout(500)
    got = todo("show", t["id"])
    assert got["assignee"] == "claude" and got["assignee_cwd"] == "~/zz-test-folder"
    assert [g for g in got["tags"] if g.startswith("model:")] == ["model:haiku"]
    todo("archive", t["id"])


# --- desktop power use and phone gestures (MTD-p6m3zp) -------------------------------------------

def zz_list(todo, name, titles, **kw):
    """Tasks in a list of their own, so their order is the test's alone."""
    return [todo("add", t, "--list", name, *sum(([f"--{k}", v] for k, v in kw.items()), []))["id"] for t in titles]


def titles_in(page, list_name):
    return page.locator(f"[data-list-group={list_name}] [role=row]").evaluate_all(
        "rows => rows.map(r => r.querySelector('.truncate, .font-\\[450\\]')?.textContent || r.textContent)")


def server_order(todo, list_name):
    return [r["title"] for r in todo("list", "--list", list_name)["tasks"] if r["depth"] == 0]


def test_keyboard_flows(server, page_factory):
    todo = server["todo"]
    ids = zz_list(todo, "zzkeys", ["ZZ test key one", "ZZ test key two", "ZZ test key three"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzkeys")
    row(page, "ZZ test key one").wait_for()

    # ? shows every shortcut; Esc closes it
    page.keyboard.press("?")
    sheet = page.locator("[data-testid=help-sheet]")
    sheet.get_by_text("Make it a subtask of the one above").wait_for()
    page.keyboard.press("Escape")
    sheet.wait_for(state="detached")

    # j moves the cursor, x completes it, u undoes this device's newest change (nothing pops up)
    page.keyboard.press("j")
    page.keyboard.press("x")
    eventually(lambda: todo("show", ids[0])["status"] == "done", "the tick to be saved")
    assert popups(page).count() == 0
    page.keyboard.press("u")
    eventually(lambda: todo("show", ids[0])["status"] == "open", "u to undo the tick")

    # d is the line's Due date… pick for the task under the cursor, without opening it (UI 14)
    row(page, "ZZ test key two").hover()
    page.locator("[role=row][data-cursor]").filter(has_text="ZZ test key two").wait_for()   # the hover moved the cursor (MTD-plc73b)
    page.keyboard.press("d")
    page.locator("[data-editor=Due]").wait_for()
    assert page.get_by_test_id("line-target").inner_text() == "ZZ test key two"
    assert task_page(page).count() == 0
    page.keyboard.press("Escape")
    page.locator("[data-editor=Due]").wait_for(state="detached")

    # F2 renames in the line, which opens holding the title, without opening the task (UI 15)
    page.mouse.move(5, 450)
    row(page, "ZZ test key two").hover()
    page.locator("[role=row][data-cursor]").filter(has_text="ZZ test key two").wait_for()
    page.keyboard.press("F2")
    title = page.get_by_label("Title")
    assert title.input_value() == "ZZ test key two"
    title.fill("ZZ test key two renamed")
    title.press("Enter")
    row(page, "ZZ test key two renamed").wait_for()
    assert task_page(page).count() == 0
    eventually(lambda: todo("show", ids[1])["title"] == "ZZ test key two renamed", "the rename to be saved")

    # Ctrl+arrows: your order, and nesting; Ctrl+Z undoes the last one
    row(page, "ZZ test key three").hover()
    page.keyboard.press("Control+ArrowUp")
    eventually(lambda: server_order(todo, "zzkeys") == ["ZZ test key one", "ZZ test key three", "ZZ test key two renamed"], "the new order")
    page.keyboard.press("Control+ArrowRight")  # under the one above
    eventually(lambda: todo("show", ids[2])["parent"] == ids[0], "the nesting")
    page.keyboard.press("Control+z")
    eventually(lambda: todo("show", ids[2])["parent"] is None, "Ctrl+Z to undo the nesting")

    # g c / g e go places; / searches
    page.keyboard.press("g")
    page.keyboard.press("c")
    page.wait_for_url(re.compile("#/claude"))
    # The Claude view's own Find: the URL changes before the screen does, and Tasks has the same button and box, so a
    # bare find-open can still be Tasks'. `/` would act on that one just before it goes (MTD-iwz6z2).
    page.locator("[data-view=claude] [data-testid=find-open]").wait_for()
    page.keyboard.press("/")   # the Claude view has a find line (hidden until asked for): `/` opens it and goes there
    page.wait_for_function("document.activeElement?.hasAttribute('data-filter-input')")
    page.evaluate("document.activeElement.blur(); location.hash = '#/settings'")
    # Settings drawn first: a `/` while the Claude view is still up goes to its box (MTD-5rs8yn, a loaded machine)
    page.locator("input[data-filter-input]").wait_for(state="hidden")
    page.keyboard.press("/")   # a screen without one: Search
    page.wait_for_url(re.compile("#/all"))
    page.wait_for_function("document.activeElement?.dataset.testid === 'find-input'")
    page.keyboard.type("key three")
    row(page, "ZZ test key three").wait_for()
    row(page, "ZZ test key one").wait_for(state="detached")        # the find narrows the list as it is typed
    for i in ids:
        todo("archive", i)


def test_the_line_do_go_and_pick(server, page_factory):
    """UI 14 (docs/design-ground-up-ui.md 4.6): view names are the first results of a find (`rea` Enter opens Ready),
    `>` turns the find line into Do, and a verb with a value is the line with its chip: Due date… reads "fri",
    Tags… adds what is typed, Blocked by… and Priority… pick from the line, Backspace on an empty pick goes back."""
    todo = server["todo"]
    ids = zz_list(todo, "zzline", ["ZZ test line one", "ZZ test line two", "ZZ test line blocker"])
    page = page_factory(1440, 900)
    try:
        # Go: a view's name in the find line, then Enter
        page.goto(server["base"] + "/#/all?q=list%3Azzline")
        row(page, "ZZ test line one").wait_for()
        find = page.get_by_test_id("find-input")
        find.fill("")
        find.type("rea")
        go = page.get_by_test_id("find-go").first
        go.wait_for()
        assert go.inner_text().startswith("Go to Ready") and go.get_attribute("data-on") == "true"
        find.press("Enter")
        page.wait_for_url(re.compile("#/ready"))

        # `>` typed first: Do, with what followed it
        page.goto(server["base"] + "/#/all?q=list%3Azzline")
        row(page, "ZZ test line two").wait_for()
        find = page.get_by_test_id("find-input")
        find.fill("")
        find.type(">")
        palette = page.get_by_placeholder("Find tasks or type a command…")
        palette.wait_for()
        assert palette.input_value() == ""
        page.keyboard.press("Escape")
        palette.wait_for(state="detached")

        # Due date… from Do becomes a chip; "fri" offers this Friday first
        row(page, "ZZ test line one").hover()
        page.keyboard.press("Control+k")
        palette.fill("due date")
        page.get_by_role("option", name=re.compile("^Due date…")).first.click()
        page.locator("[data-editor=Due]").wait_for()
        assert page.get_by_test_id("line-verb").inner_text() == "Due date…"
        assert page.get_by_test_id("line-target").inner_text() == "ZZ test line one"
        page.get_by_label("When").type("fri")
        t0 = datetime.date.fromisoformat(TODAY)
        fri = (t0 + datetime.timedelta(days=(4 - t0.weekday()) % 7 or 7)).isoformat()
        page.get_by_test_id("due-option").first.wait_for()
        page.keyboard.press("Enter")
        eventually(lambda: (todo("show", ids[0])["due"] or "")[:10] == fri, "due on Friday")

        # Backspace on an empty pick goes back to Do
        row(page, "ZZ test line two").hover()
        page.keyboard.press("t")
        page.locator("[data-editor=Tags]").wait_for()
        page.keyboard.press("Backspace")
        palette.wait_for()
        page.keyboard.press("Escape")

        # Tags… adds what is typed and stays open for more
        row(page, "ZZ test line two").hover()
        page.keyboard.press("t")
        tags = page.locator("[data-editor=Tags]")
        tags.get_by_label("Add tags").fill("zzline-a zzline-b")
        tags.get_by_label("Add tags").press("Enter")
        eventually(lambda: sorted(todo("show", ids[1])["tags"]) == ["zzline-a", "zzline-b"], "the tags")
        tags.get_by_test_id("tags-on").first.wait_for()
        page.keyboard.press("Escape")

        # Blocked by… picks a task from the line
        row(page, "ZZ test line two").hover()
        page.keyboard.press("Control+k")
        palette.fill("blocked by")
        page.get_by_role("option", name=re.compile("^Blocked by…")).first.click()
        page.get_by_placeholder(re.compile("waits for")).fill("line blocker")
        page.get_by_test_id("blocker-option").first.wait_for()
        page.keyboard.press("Enter")
        eventually(lambda: todo("show", ids[1]).get("blocked_by") == [ids[2]], "the blocker")

        # Priority… takes a digit
        row(page, "ZZ test line one").hover()
        page.keyboard.press("Control+k")
        palette.fill("priority")
        page.get_by_role("option", name=re.compile("^Priority…")).first.click()
        page.locator("[data-editor=Priority]").wait_for()
        page.keyboard.press("1")
        eventually(lambda: todo("show", ids[0])["priority"] == "high", "Important")
        page.locator("[data-editor=Priority]").wait_for(state="detached")
    finally:
        for i in ids:
            todo("archive", i)


def test_palette_covers_actions_navigation_and_search(server, page_factory):
    todo = server["todo"]
    ids = zz_list(todo, "zzpal", ["ZZ test palette alpha", "ZZ test palette beta"], tag="zzpaltag")
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzpal")
    row(page, "ZZ test palette alpha").wait_for()
    row(page, "ZZ test palette alpha").hover()

    palette = page.get_by_placeholder("Find tasks or type a command…")
    page.keyboard.press("Control+k")
    palette.wait_for()
    for name in ("Mark done", "Snooze…", "Due date…", "Repeat…", "List…", "Tags…", "Add a subtask", "Rename",
                 "Move…", "Give to Claude", "Copy link", "Archive", "Today", "Tasks", "Claude", "Settings",
                 "Zzpal", "#zzpaltag", "Keyboard shortcuts"):
        assert page.get_by_role("option", name=re.compile("^" + re.escape(name))).count() >= 1, name
    # a task action: Not today… opens the picker for the task under the cursor
    palette.fill("not today")
    page.keyboard.press("Enter")
    page.get_by_text("ZZ test palette alpha, stays due").wait_for()
    page.get_by_role("button", name=re.compile("Tomorrow")).click()
    eventually(lambda: todo("show", ids[0])["hide_until"] == "2026-11-10", "the snooze")

    # search: tasks match by title, path and tag, and fuzzily (todo p87y); Enter opens one
    page.keyboard.press("Control+k")
    palette.fill("plt bta")
    page.locator("[data-testid=palette-task]", has_text="ZZ test palette beta").wait_for()
    palette.fill("palette beta")
    page.locator("[data-testid=palette-task]", has_text="ZZ test palette beta").wait_for()
    page.keyboard.press("Enter")
    page.locator("h1", has_text="ZZ test palette beta").wait_for()
    # "Search everything for …" opens the Search screen with the words in its box
    page.keyboard.press("Control+k")
    palette.fill("palette")
    page.locator("[data-testid=palette-search]").click()
    page.wait_for_function("document.activeElement?.value === 'palette'")
    assert "in=all" in page.url and "list=" not in page.url  # everything, not just the list it was on
    # navigation: a list and a tag
    page.keyboard.press("Control+k")
    palette.fill("#zzpaltag")
    page.get_by_role("option", name="#zzpaltag", exact=True).click()
    page.wait_for_url(re.compile("q=%23zzpaltag"))
    for i in ids:
        todo("archive", i)


def test_multiselect_bulk_done_not_today_move(server, page_factory):
    todo = server["todo"]
    ids = zz_list(todo, "zzbulk", ["ZZ test bulk a", "ZZ test bulk b", "ZZ test bulk c"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzbulk")
    row(page, "ZZ test bulk a").wait_for()
    bar = page.locator("[data-testid=bulk-bar]")

    # click, then shift-click a range: three selected; bulk Done with one Undo for all
    row(page, "ZZ test bulk a").click(modifiers=["Control"])
    row(page, "ZZ test bulk c").click(modifiers=["Shift"])
    bar.get_by_text("3 selected").wait_for()
    assert page.locator("[role=row][data-selected]").count() == 3
    bar.get_by_role("button", name="Done").click()
    eventually(lambda: {todo("show", i)["status"] for i in ids} == {"done"}, "all three done")
    history_undo(page, "Done ZZ test bulk", n=3)   # History has one row per task
    eventually(lambda: {todo("show", i)["status"] for i in ids} == {"open"}, "all three reopened")

    # keyboard: Space + Shift+J, then s = Not today for both
    row(page, "ZZ test bulk a").hover()
    page.keyboard.press(" ")
    page.keyboard.press("Shift+j")
    bar.get_by_text("2 selected").wait_for()
    page.keyboard.press("s")
    page.get_by_text("2 tasks, stays due").wait_for()
    page.get_by_role("button", name=re.compile("Next week")).click()
    eventually(lambda: [todo("show", i)["hide_until"] for i in ids] == ["2026-11-16", "2026-11-16", None], "both snoozed")
    history_undo(page, "Snoozed until", n=2)
    eventually(lambda: [todo("show", i)["hide_until"] for i in ids] == [None, None, None], "both back")

    # Ctrl+A, then Move to a list (M)
    page.keyboard.press("Control+a")
    bar.get_by_text("3 selected").wait_for()
    page.keyboard.press("m")
    page.get_by_placeholder("Move 3 tasks to…").fill("zzbulk2")
    page.get_by_role("option", name=re.compile("New list “Zzbulk2”")).click()
    eventually(lambda: [todo("show", i)["list"] for i in ids] == ["zzbulk2"] * 3, "all three moved")
    assert server_order(todo, "zzbulk2") == ["ZZ test bulk a", "ZZ test bulk b", "ZZ test bulk c"]
    history_undo(page, "Moved to zzbulk2", n=3)
    eventually(lambda: [todo("show", i)["list"] for i in ids] == ["zzbulk"] * 3, "all three back")
    for i in ids:
        todo("archive", i)


def drag(page, src, dst, where="middle"):
    """A real mouse drag from one row to a band of another (top / middle / bottom)."""
    a, b = src.bounding_box(), dst.bounding_box()
    y = {"top": b["y"] + 3, "middle": b["y"] + b["height"] / 2, "bottom": b["y"] + b["height"] - 3}[where]
    page.mouse.move(a["x"] + 220, a["y"] + a["height"] / 2)
    page.mouse.down()
    page.mouse.move(a["x"] + 228, a["y"] + a["height"] / 2 + 8, steps=3)
    page.mouse.move(b["x"] + min(260, b["width"] / 2), y, steps=8)
    page.wait_for_timeout(100)
    page.mouse.up()


def test_drag_to_reorder_and_reparent(server, page_factory):
    todo = server["todo"]
    ids = zz_list(todo, "zzdrag", ["ZZ test drag one", "ZZ test drag two", "ZZ test drag three"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzdrag")
    row(page, "ZZ test drag one").wait_for()

    # above another task: your order (the whole list gets positions once)
    drag(page, row(page, "ZZ test drag three"), row(page, "ZZ test drag one"), "top")
    eventually(lambda: server_order(todo, "zzdrag") == ["ZZ test drag three", "ZZ test drag one", "ZZ test drag two"], "the new order")
    assert page.get_by_text("Your order").count() == 1
    rows = page.locator("[data-list-group=zzdrag] [role=row]")
    assert "ZZ test drag three" in rows.nth(0).inner_text()  # the list shows it without a reload

    # onto the middle of a task: a subtask; History's Undo puts it back through the server
    drag(page, row(page, "ZZ test drag two"), row(page, "ZZ test drag one"), "middle")
    eventually(lambda: todo("show", ids[1])["parent"] == ids[0], "the nesting")
    history_undo(page, "Moved under ZZ test drag one")
    eventually(lambda: todo("show", ids[1])["parent"] is None, "the nesting undone")
    assert server_order(todo, "zzdrag") == ["ZZ test drag three", "ZZ test drag one", "ZZ test drag two"]

    # a task's own subtask is not a drop target; Esc cancels a drag
    todo("move", ids[1], "--parent", ids[0])
    page.wait_for_timeout(500)
    a = row(page, "ZZ test drag one").bounding_box()
    b = row(page, "ZZ test drag two").bounding_box()
    page.mouse.move(a["x"] + 220, a["y"] + a["height"] / 2)
    page.mouse.down()
    page.mouse.move(b["x"] + 260, b["y"] + b["height"] / 2, steps=8)
    assert page.locator("[data-testid=drop-into], [data-testid=drop-line]").count() == 0
    page.keyboard.press("Escape")
    page.mouse.up()
    page.wait_for_timeout(300)
    assert todo("show", ids[0])["parent"] is None

    # onto a list in the sidebar: the end of that list
    drag(page, row(page, "ZZ test drag three"), page.locator("nav [data-drop-list=inbox]"), "middle")
    eventually(lambda: todo("show", ids[2])["list"] is None, "the move to Inbox")
    # "sort by due" drops the order
    page.get_by_role("button", name=re.compile("Your order")).click()
    eventually(lambda: todo("show", ids[0])["position"] is None, "the order to be dropped")
    for i in ids:
        todo("archive", i)


def touch_swipe(page, locator, dx):
    """A real touch swipe (CDP touch events, so the browser makes the pointer events)."""
    locator.scroll_into_view_if_needed()   # the module's server piles up rows: a row below the fold
    box = locator.bounding_box()           # would take the touch off screen and never swipe (todo s0jz)
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for i in range(1, 11):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x + dx * i / 10, "y": y}]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def test_touch_swipe_done_and_not_today(server, page_factory):
    todo = server["todo"]
    done_id = todo("add", "ZZ test swipe right", "--due", "today")["id"]
    snooze_id = todo("add", "ZZ test swipe left", "--due", "today")["id"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/today")
    row(page, "ZZ test swipe right").wait_for()

    # a short swipe does nothing
    touch_swipe(page, row(page, "ZZ test swipe right"), 60)
    page.wait_for_timeout(500)
    assert todo("show", done_id)["status"] == "open" and task_page(page).count() == 0

    # right = done, with Undo
    touch_swipe(page, row(page, "ZZ test swipe right"), 170)
    row(page, "ZZ test swipe right").wait_for(state="detached")
    eventually(lambda: todo("show", done_id)["status"] == "done", "the tick")
    assert popups(page).count() == 0
    history_undo(page, "Done ZZ test swipe right")
    row(page, "ZZ test swipe right").wait_for()
    assert todo("show", done_id)["status"] == "open"

    # left = not today (back tomorrow), with Undo, and Pick a day for another day
    touch_swipe(page, row(page, "ZZ test swipe left"), -170)
    eventually(lambda: todo("show", snooze_id)["hide_until"] == "2026-11-10", "the snooze")
    assert popups(page).count() == 0
    page.evaluate("location.hash = '#/history'")
    page.locator("[data-testid=history-row]").filter(has_text="ZZ test swipe left").first.get_by_role("button", name="Pick a day").click()
    page.get_by_role("button", name=re.compile("This weekend")).click()
    eventually(lambda: todo("show", snooze_id)["hide_until"] == "2026-11-14", "the picked day")
    history_undo(page, "Snoozed until Sat Nov 14 ZZ test swipe left")
    eventually(lambda: todo("show", snooze_id)["hide_until"] == "2026-11-10", "back to tomorrow")
    todo("archive", done_id)
    todo("archive", snooze_id)


def test_undo_pill_and_unarchive(server, page_factory):
    """Todo task bgxn: after an archive (or a tick, or "not today") a small Undo pill offers it back
    for a few seconds without covering the list; an archived task's page has Unarchive; History's
    button says what it will do (Undo on an "Added" row archives that task)."""
    todo = server["todo"]
    parent = todo("add", "ZZ test pill parent")
    sub = todo("add", "ZZ test pill sub", "--parent", parent["id"])
    todo("done", sub["id"])
    plain = todo("add", "ZZ test pill tick", "--due", "today")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all")
    sheet_chip(page, "Show done")   # done subtasks are hidden otherwise (todo vesr)
    r = row(page, "ZZ test pill sub")
    r.wait_for()
    touch_swipe(page, r, -170)
    r.wait_for(state="detached")
    eventually(lambda: todo("show", sub["id"])["archived"], "the archive")
    pill = page.get_by_test_id("undo-pill")
    pill.wait_for()
    assert "Archived" in pill.inner_text() and "ZZ test pill sub" in pill.inner_text()
    assert popups(page).count() == 0
    box, vw = pill.bounding_box(), page.viewport_size["width"]
    assert box["height"] <= 44 and box["width"] <= 345 and box["x"] + box["width"] > vw - 20, box   # small, in the corner
    pill.get_by_test_id("undo-pill-undo").click()
    pill.wait_for(state="detached")
    row(page, "ZZ test pill sub").wait_for()
    eventually(lambda: not todo("show", sub["id"])["archived"], "the pill's undo")

    # a tick: the pill again, and it goes by itself
    page.goto(server["base"] + "/#/today")
    page.get_by_label("Mark done: ZZ test pill tick").click()
    eventually(lambda: todo("show", plain["id"])["status"] == "done", "the tick")
    pill.wait_for()
    assert "Done" in pill.inner_text()
    pill.wait_for(state="detached", timeout=12000)
    assert todo("show", plain["id"])["status"] == "done"

    # an archived task's page: Unarchive
    todo("archive", parent["id"])
    page.goto(f"{server['base']}/#/all/t/{parent['id']}")
    page.get_by_test_id("archived-banner").wait_for()
    page.get_by_test_id("unarchive").click()
    eventually(lambda: not todo("show", parent["id"])["archived"], "Unarchive on the page")

    # History says what each button does
    todo("archive", plain["id"])
    page.goto(server["base"] + "/#/history")
    rows = page.locator("[data-testid=history-row]:not([data-undone])")
    label = lambda text: rows.filter(has_text=text).first.get_by_test_id("history-undo").inner_text().strip()
    rows.filter(has_text="Archived ZZ test pill tick").first.wait_for()
    assert label("Archived ZZ test pill tick") == "Unarchive"
    assert label("Added ZZ test pill tick") == "Archive"
    assert label("Done ZZ test pill tick") == "Not done"
    assert rows.filter(has_text=re.compile(r"^Unarchived.* ZZ test pill parent")).count() == 1


def test_undo_pill_goes_while_the_list_keeps_changing(server, page_factory):
    """Todo task yz5q: the pill hung around for good while anything else changed every few seconds
    (a Claude job streaming, edits elsewhere): each change restarted its 8-second timer."""
    todo = server["todo"]
    t = todo("add", "ZZ test pill busy", "--due", "today")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/today")
    page.get_by_label("Mark done: ZZ test pill busy").click()
    pill = page.get_by_test_id("undo-pill")
    pill.wait_for()
    shown = time.monotonic()
    i = 0
    while pill.count() and time.monotonic() - shown < 16:
        todo("add", f"ZZ test pill noise {i}")   # a change from elsewhere every ~second
        i += 1
        page.wait_for_timeout(1000)
    assert pill.count() == 0, f"the pill was still up after {i} changes from elsewhere"


def test_touch_swipe_archives_done(server, page_factory):
    """Todo task bxtt: a done task swipes left to archive (right does nothing), in a list and in
    Claude's Finished, where a swipe right still marks a job read. History has Undo."""
    todo = server["todo"]
    parent = todo("add", "ZZ test archive parent")
    sub = todo("add", "ZZ test archive done sub", "--parent", parent["id"])
    todo("done", sub["id"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all")
    sheet_chip(page, "Show done")   # done subtasks are hidden otherwise (todo vesr)
    r = row(page, "ZZ test archive done sub")
    r.wait_for()
    touch_swipe(page, r, 170)   # right on a done task: nothing
    page.wait_for_timeout(500)
    assert not todo("show", sub["id"])["archived"] and task_page(page).count() == 0
    touch_swipe(page, r, -170)
    r.wait_for(state="detached")
    eventually(lambda: todo("show", sub["id"])["archived"], "the archive")
    assert popups(page).count() == 0 and not todo("show", parent["id"])["archived"]
    history_undo(page, "ZZ test archive done sub")
    # back to the address it was left at, Show done still on (#/all?q=is:any)
    assert "is%3Aany" in page.evaluate("location.hash")
    row(page, "ZZ test archive done sub").wait_for()
    assert not todo("show", sub["id"])["archived"]

    # Claude › Finished: right = read (it stays), left = archive (it leaves)
    t = todo("add", "ZZ test archive finished job", "--assign", "claude")
    fr = FakeRun(server, t["id"], t["title"])
    fr.start()
    fr.finish("Archived job is **done**.")
    page.goto(server["base"] + "/#/claude")
    fin = page.locator(f"[data-task=\"{t['id']}\"]")
    fin.locator("[data-testid=unread-dot]").wait_for()
    touch_swipe(page, fin, 170)
    eventually(lambda: fr.runs()[fr.key]["seen"], "the swipe to mark it read")
    fin.locator("[data-testid=unread-dot]").wait_for(state="detached")
    assert task_page(page).count() == 0
    touch_swipe(page, fin, -170)
    fin.wait_for(state="detached")
    eventually(lambda: todo("show", t["id"])["archived"], "the finished job archived")
    assert popups(page).count() == 0
    for x in (parent, sub):
        todo("archive", x["id"])


def test_touch_swipe_left_undoes_a_change(server, page_factory):
    """MTD-4nvrc3 (UI 17c): on the phone a History row swipes left to its inverse, like its button; a short swipe
    or a swipe right does nothing, the swipe doesn't open the task, and an undone row no longer swipes."""
    todo = server["todo"]
    t = todo("add", "ZZ test swipe undo", "--due", "today")["id"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/today")
    page.get_by_label("Mark done: ZZ test swipe undo").click()
    eventually(lambda: todo("show", t)["status"] == "done", "the tick")
    page.evaluate("location.hash = '#/history'")
    r = page.locator("[data-testid=history-row]:not([data-undone])").filter(has_text="Done ZZ test swipe undo").first
    r.wait_for()
    ev = r.get_attribute("data-event")
    me = page.locator(f"[data-testid=history-row][data-event='{ev}']")
    assert me.get_by_test_id("history-undo").inner_text().strip() == "Not done"

    touch_swipe(page, me, -60)    # short: nothing
    touch_swipe(page, me, 170)    # right: nothing
    page.wait_for_timeout(500)
    assert todo("show", t)["status"] == "done" and me.get_attribute("data-undone") is None

    touch_swipe(page, me, -170)   # left: the inverse, by the button's name
    page.locator(f"[data-testid=history-row][data-event='{ev}'][data-undone]").wait_for()
    eventually(lambda: todo("show", t)["status"] == "open", "the swipe's undo")
    assert "#/history" in page.evaluate("location.hash") and task_page(page).count() == 0
    assert popups(page).count() == 0

    # an undone row stays, struck through, and swipes no more
    touch_swipe(page, me, -170)
    page.wait_for_timeout(500)
    assert todo("show", t)["status"] == "open" and page.get_by_test_id("swipe-reveal").count() == 0
    todo("archive", t)


def touch_long_press(page, locator, hold_ms=650, release=True, dx=0, dy=0):
    """A real touch press-and-hold (CDP touch events). release=False returns the open session so the
    finger can stay down; call touch_end(cdp) afterwards."""
    locator.scroll_into_view_if_needed()   # see touch_swipe
    box = locator.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    if dx or dy:
        for i in range(1, 6):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x + dx * i / 5, "y": y + dy * i / 5}]})
    page.wait_for_timeout(hold_ms)
    if not release:
        return cdp
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def touch_end(cdp):
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def touch_drag(page, src, dst, where="top"):
    """Hold a finger on `src` (a drag handle) and move it to a band of `dst`, then lift."""
    a, b = src.bounding_box(), dst.bounding_box()
    x0, y0 = a["x"] + a["width"] / 2, a["y"] + a["height"] / 2
    y1 = {"top": b["y"] + 3, "middle": b["y"] + b["height"] / 2, "bottom": b["y"] + b["height"] - 3}[where]
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y0}]})
    for i in range(1, 13):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0, "y": y0 + (y1 - y0) * i / 12}]})
        page.wait_for_timeout(15)
    page.wait_for_timeout(100)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def test_phone_long_press_sheet_swipe_and_select(server, page_factory):
    todo = server["todo"]
    ids = zz_list(todo, "zzlp", ["ZZ test lp a", "ZZ test lp b", "ZZ test lp c", "ZZ test lp d"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all?list=zzlp")
    row(page, "ZZ test lp a").wait_for()
    sheet = page.get_by_test_id("row-sheet")
    scroll0 = page.evaluate("document.getElementById('main-scroll').scrollTop")

    # a long-press opens the sheet; nothing scrolls, nothing is selected, no browser menu; lifting the finger keeps it open
    cdp = touch_long_press(page, row(page, "ZZ test lp a"), release=False)
    sheet.wait_for()
    assert page.evaluate("getSelection().toString()") == ""
    assert page.evaluate("document.getElementById('main-scroll').scrollTop") == scroll0
    assert page.evaluate("getComputedStyle(document.querySelector('[role=row]')).userSelect") == "none"
    # held well past the sheet opening: the lift lands on a sheet item (Snooze) and must not press it, however
    # long the hold (a 450 ms timer guard lost this on a loaded machine, MTD-plc73b)
    page.wait_for_timeout(900)
    touch_end(cdp)
    page.wait_for_timeout(300)
    sheet.wait_for()
    assert page.get_by_role("dialog", name=re.compile("snooze", re.I)).count() == 0
    assert task_page(page).count() == 0, "the click that ends a long-press must not open the task"
    # the sheet is SURFACES.sheet from the verb table (UI 15); Mark read shows only on an unread finished run
    for name in ["Done", "Snooze…", "Due date…", "Important", "Someday", "Give to Claude", "Chat",
                 "Move…", "Tags…", "Blocked by…", "Archive", "Select"]:
        assert sheet.get_by_role("button", name=name, exact=True).count() == 1, name
    assert sheet.get_by_role("button", name="Mark read", exact=True).count() == 0

    # a verb that takes a value opens the line for this one task, with no task page
    page.get_by_test_id("sheet-due").click()
    sheet.wait_for(state="detached")
    page.locator("[data-editor='Due']").wait_for()
    assert task_page(page).count() == 0
    page.keyboard.press("Escape")
    page.locator("[data-editor]").wait_for(state="detached")
    touch_long_press(page, row(page, "ZZ test lp a"))
    sheet.wait_for()

    # Give to Claude from the sheet assigns, and the sheet closes
    page.get_by_test_id("sheet-claude").click()
    sheet.wait_for(state="detached")
    eventually(lambda: todo("show", ids[0])["assignee"] == "claude", "assigned to Claude")
    assert popups(page).count() == 0

    # Important from the sheet uses the priority field
    touch_long_press(page, row(page, "ZZ test lp b"))
    page.get_by_test_id("sheet-important").click()
    eventually(lambda: todo("show", ids[1])["priority"] == "high", "important")

    # moving the finger first is a swipe, not a long-press; a swipe still completes
    touch_long_press(page, row(page, "ZZ test lp c"), hold_ms=100, dx=40)
    page.wait_for_timeout(600)
    assert sheet.count() == 0
    touch_swipe(page, row(page, "ZZ test lp c"), 170)
    eventually(lambda: todo("show", ids[2])["status"] == "done", "swiped done")

    # Not today from the sheet opens the day picker
    touch_long_press(page, row(page, "ZZ test lp d"))
    page.get_by_test_id("sheet-snooze").click()
    page.get_by_role("button", name=re.compile("Next week")).click()
    eventually(lambda: todo("show", ids[3])["hide_until"] == "2026-11-16", "snoozed from the sheet")

    # Select: long-press a, Select, tap b: two selected, Done completes both (a is Claude's now: still done)
    touch_long_press(page, row(page, "ZZ test lp a"))
    page.get_by_test_id("sheet-select").click()
    bar = page.get_by_test_id("bulk-bar")
    bar.get_by_text("1 selected").wait_for()
    row(page, "ZZ test lp b").tap()
    bar.get_by_text("2 selected").wait_for()
    assert task_page(page).count() == 0
    row(page, "ZZ test lp b").tap()
    bar.get_by_text("1 selected").wait_for()
    row(page, "ZZ test lp b").tap()
    bar.get_by_role("button", name="Done", exact=True).click()
    eventually(lambda: todo("show", ids[0])["status"] == "done" and todo("show", ids[1])["status"] == "done", "both done")
    bar.wait_for(state="detached")
    assert popups(page).count() == 0
    for i in ids:
        todo("archive", i)


def test_phone_select_back_gesture_leaves_and_cancel(server, page_factory):
    todo = server["todo"]
    ids = zz_list(todo, "zzsel", ["ZZ test sel a", "ZZ test sel b"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all?list=zzsel")
    row(page, "ZZ test sel a").wait_for()
    bar = page.get_by_test_id("bulk-bar")
    for how in ("back", "cancel"):
        touch_long_press(page, row(page, "ZZ test sel a"))
        page.get_by_test_id("sheet-select").click()
        bar.wait_for()
        if how == "back":
            page.go_back()
        else:
            bar.get_by_role("button", name="Done selecting").click()
        bar.wait_for(state="detached")
        assert page.locator("[role=row][data-selected]").count() == 0
        assert page.evaluate("location.hash") == "#/all?q=list%3Azzsel"
    for i in ids:
        todo("archive", i)


def test_phone_back_closes_the_capture_sheet(server, page_factory):
    """Back on a phone (the gesture, the Android app's Back) closes the add-task sheet and leaves the
    screen behind it alone; closing the sheet another way leaves no extra Back step (todo task 7mek)."""
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all")
    page.evaluate("location.hash = '#/today'")
    sheet = page.get_by_test_id("capture-sheet")
    for how in ("back", "escape"):
        new_task_box(page)
        if how == "back":
            page.go_back()
        else:
            page.keyboard.press("Escape")
        sheet.wait_for(state="detached")
        eventually(lambda: page.evaluate("location.hash") == "#/today", "still on Today")
    page.go_back()                                                      # the next Back is the screen before
    eventually(lambda: page.evaluate("location.hash") == "#/all", "back to Everything")

    page.goto(server["base"] + "/?capture=me")                          # opened by a launcher shortcut
    page.get_by_label("Add a task").wait_for()
    page.go_back()
    sheet.wait_for(state="detached")
    assert page.url.startswith(server["base"]) and "capture" not in page.url


def test_phone_select_handle_drag_reorders_and_history_undoes(server, page_factory):
    todo = server["todo"]
    ids = zz_list(todo, "zzhandle", ["ZZ test handle one", "ZZ test handle two", "ZZ test handle three"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all?list=zzhandle")
    row(page, "ZZ test handle one").wait_for()
    assert page.get_by_test_id("drag-handle").count() == 0, "handles only in Select mode"
    touch_long_press(page, row(page, "ZZ test handle one"))
    page.get_by_test_id("sheet-select").click()
    handles = page.get_by_test_id("drag-handle")
    eventually(lambda: handles.count() == 3, "a handle on every row")

    scroll0 = page.evaluate("document.getElementById('main-scroll').scrollTop")
    a = handles.nth(2).bounding_box()
    b = row(page, "ZZ test handle one").bounding_box()
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": a["x"] + 20, "y": a["y"] + 20}]})
    for i in range(1, 11):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": a["x"] + 20, "y": a["y"] + 20 + (b["y"] + 3 - a["y"] - 20) * i / 10}]})
        page.wait_for_timeout(15)
    page.get_by_test_id("drop-line").wait_for()   # the lime line shows where it lands
    touch_end(cdp)
    eventually(lambda: server_order(todo, "zzhandle") == ["ZZ test handle three", "ZZ test handle one", "ZZ test handle two"], "moved above the first")
    assert page.evaluate("document.getElementById('main-scroll').scrollTop") == scroll0
    assert popups(page).count() == 0
    assert task_page(page).count() == 0
    history_undo(page, "Reordered")
    eventually(lambda: server_order(todo, "zzhandle") == ["ZZ test handle one", "ZZ test handle two", "ZZ test handle three"], "order back")
    for i in ids:
        todo("archive", i)


def test_phone_subtasks_long_press_select_and_reorder(server, page_factory):
    todo = server["todo"]
    parent = todo("add", "ZZ test subs parent")["id"]
    for t in ["ZZ test sub x", "ZZ test sub y", "ZZ test sub z"]:
        todo("add", t, "--parent", parent)
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + f"/#/all/t/{parent}")
    sub = lambda t: page.locator("[data-subtask]").filter(has_text=t)
    sub("ZZ test sub x").wait_for()
    touch_long_press(page, sub("ZZ test sub x"))
    page.get_by_test_id("sheet-select").click()
    handles = task_page(page).get_by_test_id("drag-handle")
    eventually(lambda: handles.count() == 3, "a handle on every subtask")
    touch_drag(page, handles.nth(2), sub("ZZ test sub x"), "top")
    eventually(lambda: [t["title"] for t in todo("show", parent)["subtasks"]][:3] == ["ZZ test sub z", "ZZ test sub x", "ZZ test sub y"], "subtask moved first")
    page.go_back()
    for t in todo("show", parent)["subtasks"]:
        todo("archive", t["id"])
    todo("archive", parent)


# --- capture never drops dictated text (MTD-a8yfeq) -------------------------------------------

DICTATED = ["Look at my Lowe's order, I bought the wrong diameter.",
            " I needed 3 inch, so find out what their return policy is.",
            " Then put the pipe fittings on the list for Saturday"]


def test_capture_keeps_all_dictated_text(server, page_factory):
    """Compose three sentences through the IME path (what Gboard's voice typing does), with live events
    re-rendering the app in between; the saved capture is all of them."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"])
    row(page, "Clean toilets").wait_for()
    cdp = page.context.new_cdp_session(page)
    box = new_task_box(page)
    box.click()
    for i, piece in enumerate(DICTATED):
        # the live partial result, replaced as the recogniser refines it, then committed
        cdp.send("Input.imeSetComposition", {"text": piece[: len(piece) // 2], "selectionStart": 0, "selectionEnd": 0})
        n = todo("add", f"ZZ test churn {i}", "--due", "today")["id"]            # a live event lands mid-composition
        row(page, f"ZZ test churn {i}").wait_for(timeout=30000)
        cdp.send("Input.imeSetComposition", {"text": piece, "selectionStart": 0, "selectionEnd": 0})
        cdp.send("Input.insertText", {"text": piece})
        todo("archive", n)
    assert box.input_value() == "".join(DICTATED)
    send_add(page)
    want = "".join(DICTATED).strip()
    t = eventually(lambda: (lambda x: x if x and x.get("capture") else None)(todo("show", "Look at my Lowe's order")),
                   "the capture to be saved")
    assert t["capture"]["text"] == want, t["capture"]
    todo("archive", t["id"])


def _late_echo(cdp, box, send, phrase):
    """todo qnrg: Gboard voice typing leaves the last phrase composing; Send empties the box, then the
    keyboard commits that phrase again. Returns what is in the box after the echo."""
    box.click()
    cdp.send("Input.insertText", {"text": "zz test qnrg first part "})
    cdp.send("Input.imeSetComposition", {"text": phrase, "selectionStart": len(phrase), "selectionEnd": len(phrase)})
    send()
    eventually(lambda: box.input_value() == "", "the send to empty the box")
    box.focus()
    cdp.send("Input.insertText", {"text": phrase})   # the late commit
    return box.input_value()


def test_capture_drops_the_keyboards_late_echo(server, page_factory):
    todo = server["todo"]
    page = page_factory(1440, 900)
    page.goto(server["base"])
    row(page, "Clean toilets").wait_for()
    cdp = page.context.new_cdp_session(page)
    box = page.get_by_label("Add a task")
    assert _late_echo(cdp, box, lambda: send_add(page), "is certainly better if it gets done") == ""
    t = eventually(lambda: todo("show", "zz test qnrg first part is certainly better if it gets done"), "the capture")
    todo("archive", t["id"])
    box.type("zz test qnrg typing still works")          # typing right after a send is never taken for an echo
    assert box.input_value() == "zz test qnrg typing still works"
    box.fill("")


def test_reply_box_drops_the_keyboards_late_echo(server, page_factory):
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    cid = todo("chat", "ZZ test qnrg chat about the late echo")["id"]   # its own chat: the seeded ones are checked elsewhere
    page.goto(f"{server['base']}/#/claude/t/{cid}")
    chat = page.get_by_test_id("chat")
    chat.get_by_test_id("reply-box").wait_for()
    cdp = page.context.new_cdp_session(page)
    box = chat.get_by_label("Reply", exact=True)
    assert _late_echo(cdp, box, lambda: chat.get_by_role("button", name="Send").click(), "you can even switch during the episode") == ""
    eventually(lambda: chat.get_by_test_id("chat-alex").filter(has_text="first part you can even switch during the episode").count() == 1, "the message")
    todo("archive", cid)


def test_capture_draft_survives_reload(server, page_factory):
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"])
    row(page, "Clean toilets").wait_for()
    box = new_task_box(page)
    box.fill("zz test a draft that must survive")
    page.keyboard.press("Escape")                     # closing the sheet keeps the draft
    page.get_by_test_id("capture-sheet").wait_for(state="detached")
    assert new_task_box(page).input_value() == "zz test a draft that must survive"
    page.reload()
    box = new_task_box(page)
    assert box.input_value() == "zz test a draft that must survive"
    send_add(page)
    t = eventually(lambda: todo("show", "zz test a draft that must survive"), "the capture")
    page.get_by_test_id("capture-sheet").wait_for(state="detached")   # the sheet closes on send
    page.wait_for_function("() => !localStorage.getItem('magictodo.draft.main')")
    page.reload()
    assert new_task_box(page).input_value() == ""
    todo("archive", t["id"])


def test_capture_sent_text_never_comes_back(server, page_factory):
    """todo 930w: the keyboard's last words landed without an input event, so the saved draft was a
    shorter, older copy; the send left it behind and every new Add showed the sent message again."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"])
    row(page, "Clean toilets").wait_for()
    box = new_task_box(page)
    box.fill("zz test 930w the first part of a long dictated message")
    box.evaluate("el => { el.value += ' and the last words with no input event'; }")
    send_add(page)
    t = eventually(lambda: todo("show", "zz test 930w the first part of a long dictated message and the last words with no input event"), "the capture")
    page.get_by_test_id("capture-sheet").wait_for(state="detached")
    page.wait_for_function("() => !localStorage.getItem('magictodo.draft.main')")
    assert new_task_box(page).input_value() == ""      # a new Add starts empty
    page.keyboard.press("Escape")
    page.get_by_test_id("capture-sheet").wait_for(state="detached")
    # A stale draft left by the old code: the start of a message already sent is dropped on load.
    page.evaluate("() => localStorage.setItem('magictodo.draft.main', 'zz test 930w the first part of a long')")
    page.reload()
    row(page, "Clean toilets").wait_for()
    box = new_task_box(page)
    eventually(lambda: box.input_value() == "", "the stale draft dropped")
    page.wait_for_function("() => !localStorage.getItem('magictodo.draft.main')")
    page.keyboard.press("Escape")
    page.get_by_test_id("capture-sheet").wait_for(state="detached")
    # A real draft that only shares a few words with a sent task stays.
    page.evaluate("() => localStorage.setItem('magictodo.draft.main', 'zz test 930w something new I am still saying')")
    page.reload()
    row(page, "Clean toilets").wait_for()
    box = new_task_box(page)
    assert box.input_value() == "zz test 930w something new I am still saying"
    box.fill("")
    todo("archive", t["id"])


def test_phone_week_agenda(server, page_factory):
    """#/cal: the week as an agenda (MTD-8serzq): strip, an overdue tray, the day a task is due, a done chore in the past."""
    todo, page = server["todo"], page_factory(412, 915, is_mobile=True, has_touch=True)
    t = todo("add", "zz test week overdue", "--due", "2026-01-01")
    d = todo("add", "zz test week chore", "--due", "tomorrow")
    page.goto(server["base"] + "/#/cal")
    page.get_by_test_id("cal-strip").wait_for()
    assert page.get_by_test_id("cal-strip-day").count() == 7
    assert "zz test week overdue" in page.get_by_test_id("cal-overdue").inner_text()
    assert "zz test week chore" in page.locator("[data-cal-day]", has_text="zz test week chore").last.inner_text()
    page.get_by_test_id("cal-earlier").click()
    page.get_by_test_id("cal-prev").click()
    page.wait_for_url(re.compile(r"#/cal\?d="))
    todo("archive", t["id"])
    todo("archive", d["id"])


def test_phone_month_grid_and_projections(server, page_factory):
    """#/cal?v=month (MTD-x7bq0h) on a phone: the grid, a hollow dot for a projected repeat, a tap picks the day."""
    todo, page = server["todo"], page_factory(412, 915, is_mobile=True, has_touch=True)
    t = todo("add", "zz test month chore", "--due", "tomorrow", "--every", "1w")
    page.goto(server["base"] + "/#/cal?v=month")
    page.get_by_test_id("cal-month-grid").wait_for()
    assert page.get_by_test_id("cal-month-cell").count() in (28, 35, 42)
    page.locator("[data-testid=cal-month-cell][aria-label*='projected']").first.wait_for()
    # the chore's own day (tomorrow), then the same weekday a week on, hollow: tap that one
    nxt = (datetime.date.fromisoformat(t["due"][:10]) + datetime.timedelta(days=7)).isoformat()
    page.locator(f"[data-testid=cal-month-cell][data-cal-day='{nxt}']").click()
    text = page.get_by_test_id("cal-day").inner_text()
    assert "zz test month chore" in text and "~" in text
    todo("archive", t["id"])


def test_wide_month_titles_and_week_link(server, page_factory):
    """The wide month: a stored title, the same chore projected hollow a week on, a day's number opens that week."""
    todo, page = server["todo"], page_factory(1440, 900)
    t = todo("add", "zz test wide month", "--due", "tomorrow", "--every", "1w")
    page.goto(server["base"] + "/#/cal?v=month")
    page.get_by_test_id("cal-wide-month").wait_for()
    page.locator("[data-testid=cal-month-title][data-kind=due]", has_text="zz test wide month").first.wait_for()
    assert page.locator("[data-testid=cal-month-title][data-kind=projected]", has_text="zz test wide month").count() >= 1
    page.get_by_test_id("cal-month-num").nth(10).click()
    page.get_by_test_id("cal-wide").wait_for()
    todo("archive", t["id"])


def test_phone_bottom_bar_and_capture_sheet(server, page_factory):
    """MTD-v1tm1e: five slots, + opens the sheet with the box focused; Add and Claude work from any tab,
    each exactly as typed; the Today chip sets the due date; Settings is in the menu."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"])
    row(page, "Clean toilets").wait_for()
    nav = page.get_by_role("navigation", name="Main")
    labels = [re.sub(r"^\d+\s*", "", x) for x in nav.locator("a, button").all_inner_texts()]   # minus the badges
    assert labels == ["Today", "Tasks", "Claude", "Chats", ""], labels   # Search, Chat with Claude and Settings are in the menu (MTD-r3akfq); Tasks back on the bar (todo t43d); Chats (todo cbzw)
    box_h = nav.bounding_box()["height"]
    assert 55 <= box_h <= 57, box_h                                   # 56 px (no safe area in the test browser)
    assert page.get_by_label("Add a task").count() == 0               # no capture pill on the phone any more
    main = page.locator("#main-scroll").bounding_box()
    assert main["y"] + main["height"] >= 915 - 57                     # the list runs down to the bar: a row more than before

    page.get_by_role("button", name="Add", exact=True).click()
    box = page.get_by_label("Add a task")
    box.wait_for()
    assert box.evaluate("e => e === document.activeElement")
    assert page.get_by_test_id("send-add").is_visible() and page.get_by_test_id("send-claude").is_visible()
    box.fill("zz test sheet plain from today")
    page.get_by_role("button", name="Today", exact=True).last.click()   # the chip (the bar's tab is behind the sheet)
    send_add(page)
    t = eventually(lambda: todo("show", "zz test sheet plain from today"), "the plain task")
    assert t["title"] == "zz test sheet plain from today" and not t.get("assignee") and t["due"] == TODAY
    todo("archive", t["id"])
    page.get_by_test_id("capture-sheet").wait_for(state="detached")

    # a job for Claude from the Everything tab, no chip; the ringed button is the one used last
    page.goto(server["base"] + "/#/all")
    box = new_task_box(page)
    assert page.get_by_test_id("send-add").get_attribute("data-last") is not None
    box.fill("zz test sheet job\nsecond line")
    send_claude(page)
    j = eventually(lambda: todo("show", "zz test sheet job"), "the job")
    assert j["assignee"] == "claude" and j["capture"]["text"] == "zz test sheet job\nsecond line" and not j["due"]
    todo("archive", j["id"])
    new_task_box(page)
    assert page.get_by_test_id("send-claude").get_attribute("data-last") is not None
    page.keyboard.press("Escape")

    # inside a list in Everything the List chip is preset
    page.goto(server["base"] + "/#/all?list=house")
    new_task_box(page).fill("zz test sheet in a list")
    assert "House" in page.get_by_test_id("capture-chips").inner_text()
    send_add(page)
    k = eventually(lambda: todo("show", "zz test sheet in a list"), "the listed task")
    assert k["list"] == "house"
    todo("archive", k["id"])

    # The menu holds only tools now (UI 12); every destination is in Browse
    page.goto(server["base"] + "/#/today")
    page.get_by_label("Menu").click()
    texts = [" ".join(t.split()) for t in page.get_by_role("menuitem").all_inner_texts()]
    assert [t for t in texts if not t.startswith("Copy link")] == ["Hide subtasks", "Refresh", "Gestures", "Report a bug…"]   # Hide subtasks: the app-wide switch (todo 49fc); Report: todo yhtg; Copy link is the pane item (design-panes 6.2)
    page.get_by_role("menuitem", name="Gestures").click()
    page.locator("[data-testid=help-sheet]").wait_for()
    page.keyboard.press("Escape")
    page.get_by_test_id("title-browse").click()
    page.get_by_test_id("browse-settings").click()
    page.wait_for_url(re.compile("#/settings"))


def test_desktop_capture_bar_two_buttons(server, page_factory):
    todo = server["todo"]
    page = page_factory(1440, 900)
    page.goto(server["base"])
    row(page, "Clean toilets").wait_for()
    box = page.get_by_label("Add a task")
    box.click()
    assert page.get_by_test_id("send-add").is_visible() and page.get_by_test_id("send-claude").is_visible()
    box.fill("zz test desk plain")
    page.get_by_test_id("send-claude").click()       # a click on the other one: Claude, and now it is the ringed one
    j = eventually(lambda: todo("show", "zz test desk plain"), "the job")
    assert j["assignee"] == "claude"
    todo("archive", j["id"])
    box.fill("zz test desk enter")
    box.press("Enter")                                # Enter = the one used last
    j = eventually(lambda: todo("show", "zz test desk enter"), "Enter")
    assert j["assignee"] == "claude"
    todo("archive", j["id"])
    box.fill("zz test desk ctrl enter")
    box.press("Control+Enter")                        # Ctrl+Enter = the other one
    t = eventually(lambda: todo("show", "zz test desk ctrl enter"), "Ctrl+Enter")
    assert not t.get("assignee")
    todo("archive", t["id"])


def test_capture_enter_touch_vs_mouse(server, page_factory):
    todo = server["todo"]
    phone = page_factory(412, 915, is_mobile=True, has_touch=True)
    phone.goto(server["base"])
    box = new_task_box(phone)
    box.click()
    box.type("zz test enter line one")
    box.press("Enter")
    box.type("line two")
    assert box.input_value() == "zz test enter line one\nline two"
    phone.wait_for_timeout(800)
    with pytest.raises(subprocess.CalledProcessError):
        todo("show", "zz test enter line one")             # Enter saved nothing
    send_add(phone)
    t = eventually(lambda: todo("show", "zz test enter line one"), "the button to save")
    assert t["capture"]["text"] == "zz test enter line one\nline two"
    todo("archive", t["id"])

    desk = page_factory(1440, 900)
    desk.goto(server["base"])
    box = desk.get_by_label("Add a task")
    box.click()
    box.type("zz test enter desktop")
    box.press("Shift+Enter")
    box.type("second")
    box.press("Enter")
    t = eventually(lambda: todo("show", "zz test enter desktop"), "Enter to save")
    assert t["capture"]["text"] == "zz test enter desktop\nsecond"
    todo("archive", t["id"])


# --- Pebble view (MTD-sdk845) ------------------------------------------------------------------

def test_pebble_view(server, page_factory):
    """A temp project with an Ask Alex ticket and open work, added through Settings' API: the
    Claude tab shows the question with its whole description, answering by the recommended
    default writes a pb comment and reopens the ticket, Take back blocks it again; on a desktop
    the ticket opens in the detail pane and a typed answer goes in; Settings hides the project."""
    from magictodo import pebble
    if not Path(pebble.pb_bin()).exists():
        pytest.skip("pb is not installed")
    proj = server["tmp"] / "life" / "area" / "zzproj"
    proj.mkdir(parents=True)
    desc = ("One decision, about **the widgets**.\nLine two stays on its own line.\n\n"
            "Recommended default: (a) polish them. Options: (a) polish, (b) leave them.")
    ask = pebble.run_pb(proj, "create", "Ask Alex: polish the widgets?", "--description", desc)["id"]
    pebble.run_pb(proj, "update", ask, "--status", "blocked")
    ask2 = pebble.run_pb(proj, "create", "Ask Alex: which colour?", "--description", "Blue or green?")["id"]
    pebble.run_pb(proj, "update", ask2, "--status", "blocked")
    work = pebble.run_pb(proj, "create", "Build the widget shelf", "--description", "Read **plan.md**.")["id"]
    base = server["base"]

    def api(method, path, body=None):
        import urllib.request
        req = urllib.request.Request(base + "/api" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    api("PUT", "/pebble/settings", {"extra": [str(proj)]})
    for _ in range(300):
        v = api("GET", "/pebble")
        if not v["refreshing"] and any(p["key"] == "zzproj" and p["loaded"] for p in v["projects"]):
            break
        time.sleep(0.1)
    try:
        page = page_factory(412, 915, is_mobile=True, has_touch=True)
        page.goto(base + "/#/claude?seg=questions")   # the old address lands on the Questions section
        row = page.locator(f"[data-testid=ask][data-ticket=\"{ask}\"]")
        row.wait_for(timeout=10000)
        assert "section=questions" in page.url
        assert page.locator("[data-testid=ask]").count() == 2
        assert page.locator("[data-testid=claude-badge]").count() == 0   # questions are not in the tab badge
        assert "Polish the widgets?" in row.inner_text()   # "Ask Alex:" is the section's job
        assert "Recommended: (a) polish them." in row.inner_text()
        row.click()   # UI 17: the row opens on a tap (its title is text, as a task row's is)
        # UI 9 (MTD-lutage): a question opens in the detail frame, a page on a phone, with its place in the list
        tp = page.locator("[data-testid=ticket-pane]")
        body = tp.locator("[data-testid=ask-body]")
        body.wait_for()
        assert body.locator("strong", has_text="the widgets").count() == 1   # Markdown
        assert body.locator("br").count() >= 1   # a single newline is a line break
        assert "Options: (a) polish, (b) leave them." in body.inner_text()   # the whole description
        assert tp.get_by_test_id("position-from").inner_text() == "Questions"   # the list it came from, once
        assert tp.get_by_test_id("position").inner_text().endswith("of 2")
        assert page.get_by_role("dialog").count() == 0
        tp.get_by_role("button", name=re.compile("Use the recommended reply")).click()
        # advance: the answered question leaves the list and the other one opens in its place
        page.locator(f"[data-testid=ticket-pane][data-ticket=\"{ask2}\"]").wait_for()
        assert tp.get_by_test_id("position").inner_text() == "1 of 1"
        t = eventually(lambda: (lambda x: x if x["status"] == "open" else None)(pebble.run_pb(proj, "show", ask)), "the answer to reach the ticket")
        assert t["comments"][-1]["text"] == "Alex (in the to-do app): Go with your recommended default: (a) polish them."
        # Back is the list (advance replaced the address); the answered one shows what was sent, and Take back
        tp.get_by_role("button", name="Back").click()
        tp.wait_for(state="detached")
        row.wait_for(state="detached")   # an answered question leaves Questions; its page is still at its address
        page.goto(base + f"/#/claude?pt=zzproj:{ask}")
        tp.locator("[data-testid=ask-answered]").wait_for()
        tp.get_by_role("button", name="Take back").click()
        tp.locator("[data-testid=ask-answered]").wait_for(state="detached")
        t = eventually(lambda: (lambda x: x if x["status"] == "blocked" else None)(pebble.run_pb(proj, "show", ask)), "the withdrawal to reach the ticket")
        assert "withdrew" in t["comments"][-1]["text"]
        # todo 8fgc: beside Send, a chat about the ticket: what is typed starts it, in the ticket's project; since
        # design-panes F10 it stays in the pane (its Chats part), the box in chat mode until "x" brings the answer box back
        box = tp.get_by_label(f"Reply {ask}")
        assert box.get_attribute("placeholder") == "Reply…"
        box.fill("ZZ test what would polishing cost?")
        tp.get_by_test_id("reply-chat").click()
        tp.get_by_test_id("task-chats").get_by_text("ZZ test what would polishing cost?").wait_for()
        assert tp.get_by_test_id("chat-mode").is_visible()
        tp.get_by_test_id("chat-mode-off").click()
        tp.get_by_label(f"Reply {ask}").wait_for()
        ch = eventually(lambda: next((x for x in server["todo"]("list", "--all")["tasks"]
                                      if x["title"] == "ZZ test what would polishing cost?"), None), "the chat")
        assert ch["chat"]["ticket"] == {"project": str(proj), "id": ask, "title": "Ask Alex: polish the widgets?"}
        assert ch["assignee_cwd"] == str(proj)
        server["todo"]("archive", ch["id"])
        # UI 10: a project is a filter of the Claude view (the old project= address redirects to it): its questions
        # and tickets, and a box that gives Claude a job in the project's folder
        page.goto(base + "/#/claude?project=zzproj")
        eventually(lambda: "q=project" in page.evaluate("location.hash"), "project= to redirect")
        row = page.locator(f"[data-testid=ask][data-ticket=\"{ask}\"]")
        row.wait_for()
        assert page.locator(f"[data-testid=ask][data-ticket=\"{ask2}\"]").count() == 1   # its questions
        page.locator(f"[data-testid=ticket][data-ticket=\"{work}\"]").wait_for()   # and its other tickets
        box = page.get_by_label("Give to Claude in zzproj")
        box.fill("ZZ test add a widget shelf")
        box.press("Enter")
        page.locator("[data-status=queued]").get_by_text("ZZ test add a widget shelf").wait_for()
        job = next(t for t in server["todo"]("list", "--all")["tasks"] if t["title"] == "ZZ test add a widget shelf")
        assert job["assignee"] == "claude" and job["assignee_cwd"] == str(proj)
        server["todo"]("done", job["id"])

        # the rest of the project's tickets, under Projects (System)
        page.goto(base + "/#/claude?seg=system")
        page.locator("[data-testid=project-group][data-project=zzproj] [data-testid=fold]").click()
        tr = page.locator(f"[data-testid=ticket][data-ticket=\"{work}\"]")
        tr.click()
        page.locator(f"[data-testid=ticket-pane][data-ticket=\"{work}\"]").locator("strong", has_text="plan.md").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        # desktop: the ticket opens in the detail pane; a typed answer is sent with Enter
        desk = page_factory(1440, 900)
        desk.goto(base + "/#/claude?seg=questions")
        desk.locator(f"[data-testid=ask][data-ticket=\"{ask2}\"]").click()
        pane = desk.locator("[data-testid=ticket-pane]")
        pane.get_by_text("Which colour?").wait_for()
        assert "Blue or green?" in pane.inner_text() and "needs you" in pane.inner_text()
        box = pane.get_by_label(f"Reply {ask2}")
        assert box.evaluate("el => el === document.activeElement")
        box.fill("-1 for green; blue")
        box.press("Enter")
        # advance: the other question (taken back above, so waiting again) opens in the pane
        desk.locator(f"[data-testid=ticket-pane][data-ticket=\"{ask}\"]").wait_for(timeout=15000)
        t = eventually(lambda: (lambda x: x if x["status"] == "open" else None)(pebble.run_pb(proj, "show", ask2)), "the typed answer to reach the ticket")
        assert t["comments"][-1]["text"] == "Alex (in the to-do app): -1 for green; blue"
        desk.evaluate("document.activeElement.blur()")
        desk.keyboard.press("Escape")
        desk.locator("[data-testid=ticket-pane]").wait_for(state="detached")

        # Settings: the project is listed with its counts; switching it off hides it everywhere
        desk.goto(base + "/#/settings")
        srow = desk.locator("[data-testid=pebble-settings] [data-project=zzproj]")
        srow.wait_for()
        assert "1 asking you" in srow.inner_text() and "added" in srow.inner_text()
        srow.get_by_role("switch").click()
        srow.get_by_text("Hidden").wait_for()
        desk.goto(base + "/#/claude?seg=system")
        desk.locator("[data-testid=projects]").wait_for()
        assert desk.locator("[data-testid=ask]").count() == 0
    finally:
        api("PUT", "/pebble/settings", {"extra": [], "hidden": []})


def test_ticket_comments_fold_by_brief_rule(server, page_factory):
    """MTD-n18ad3 (UI 17b, docs/design-skimmable-output.md 2.2): a ticket's comments read oldest first, the
    older ones as one gist line each that opens to its brief, the newest as a brief: its gist and For you in the
    summary card under the ticket's props line, the rest (Decisions) open under the closed Details fold
    (MTD-cymbmm)."""
    from magictodo import pebble
    if not Path(pebble.pb_bin()).exists():
        pytest.skip("pb is not installed")
    proj = server["tmp"] / "life" / "area" / "zzcomments"
    proj.mkdir(parents=True)
    tid = pebble.run_pb(proj, "create", "Build the comment shelf", "--description", "Read plan.md.")["id"]
    pebble.run_pb(proj, "comments", "add", tid, "Started on the shelf. Two parts left.\n\n**Next:** the brackets.")
    pebble.run_pb(proj, "comments", "add", tid, "Brackets are up and level. The rest waits on paint.\n\n## Changed\n- shelf.md")
    pebble.run_pb(proj, "comments", "add", tid,
                  "The shelf is done and holds 20 kg. One call is yours.\n\n**For you:** pick the paint colour.\n\n"
                  "## Decisions\nWent with oak brackets because pine bent.")
    base = server["base"]

    def api(method, path, body=None):
        import urllib.request
        req = urllib.request.Request(base + "/api" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    api("PUT", "/pebble/settings", {"extra": [str(proj)]})
    eventually(lambda: (lambda v: not v["refreshing"] and any(p["key"] == "zzcomments" and p["loaded"] for p in v["projects"]))(api("GET", "/pebble")),
               "the temp project to load")
    try:
        page = page_factory(1440, 900)
        page.goto(base + "/#/claude?seg=system")
        page.locator("[data-testid=project-group]", has_text="zzcomments").first.click()
        page.locator(f"[data-testid=ticket][data-ticket=\"{tid}\"]").click()
        page.locator("[data-testid=ticket-pane] [data-testid=summary-card]").wait_for(timeout=15000)
        page.locator("[data-testid=ticket-pane] [data-testid=details-fold] > summary").click()
        box = page.locator("[data-testid=pebble-comments]")
        box.wait_for(timeout=15000)
        rows = box.locator("[data-testid=pebble-comment]")
        assert rows.count() == 3
        # older first, each one gist line
        assert rows.nth(0).get_attribute("data-folded") is not None and rows.nth(0).get_by_test_id("chat-claude").get_attribute("data-folded") == "true"
        assert rows.nth(0).get_by_test_id("older-gist").inner_text() == "Started on the shelf. Two parts left."
        assert rows.nth(1).get_by_test_id("older-gist").inner_text() == "Brackets are up and level. The rest waits on paint."
        assert rows.nth(0).locator("[data-testid=result]").count() == 0
        # the newest: its gist and For you are in the summary card, Decisions open and flat in the fold
        newest = rows.nth(2)
        assert newest.get_attribute("data-newest") is not None
        card = page.locator("[data-testid=ticket-pane] [data-testid=summary-card]")
        assert "The shelf is done and holds 20 kg." in card.locator("[data-testid=summary-gist]").inner_text()
        you = card.locator("[data-testid=brief-part][data-kind=you]")
        assert "pick the paint colour" in you.inner_text()
        assert card.get_by_text("oak brackets").count() == 0
        more = newest.locator("[data-testid=result-rest] [data-testid=brief-part][data-kind=more]")
        assert more.locator("[data-testid=brief-title]").inner_text().strip().startswith("Decisions")
        assert more.get_by_text("oak brackets").is_visible()
        assert more.locator("details").count() == 0
        # an older one opens to its brief
        rows.nth(1).get_by_test_id("older-toggle").click()
        rows.nth(1).locator("[data-testid=brief-part][data-kind=changed]").wait_for()
    finally:
        api("PUT", "/pebble/settings", {"extra": [], "hidden": []})


def test_files_view(server, page_factory):
    """MTD-n18ad3 (UI 17b, docs/design-skimmable-output.md 2.3): Files lists every deliverable newest first,
    the task it came from as the second line; Alex's own attachments are not listed; find narrows it."""
    todo = server["todo"]
    t1 = todo("--source", "claude", "add", "ZZ test files first task")["id"]
    t2 = todo("--source", "claude", "add", "ZZ test files second task")["id"]
    todo("artifact", "add", t1, "https://example.com/zz-old-report", "--label", "ZZ old report")
    time.sleep(1.1)   # artifact times are to the second
    todo("artifact", "add", t2, "https://example.com/zz-new-page", "--label", "ZZ new page")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/files")
    rows = page.locator("[data-testid=file-row]")
    rows.filter(has_text="ZZ old report").wait_for()
    labels = [t for t in rows.all_inner_texts() if "ZZ " in t]
    assert labels[0].startswith("ZZ new page") or "ZZ new page" in labels[0]
    assert "ZZ old report" in labels[1]
    new = rows.filter(has_text="ZZ new page")
    assert new.get_by_test_id("file-from").inner_text() == "ZZ test files second task"
    assert new.get_attribute("data-open") in ("tab", "drive", "read")
    # the task button opens the task it is filed under
    new.get_by_test_id("file-task").click()
    page.get_by_text("ZZ test files second task").last.wait_for()
    # find narrows by the task's words
    page.goto(server["base"] + "/#/files?q=first")
    rows.filter(has_text="ZZ old report").wait_for()
    eventually(lambda: rows.filter(has_text="ZZ new page").count() == 0, "find narrows to the first task's file")
    page.goto(server["base"] + "/#/files?q=zzqqxx")
    page.get_by_test_id("files-empty").filter(has_text="No file matches").wait_for()
    todo("archive", t1)
    todo("archive", t2)


def test_job_opens_in_the_detail_frame(server, page_factory):
    """MTD-7i2hc4 (UI 17b, design 4.4 and 4.8): a job's row on the System page opens the job in the detail
    frame (`?pt=job:<name>`), not inline: its purpose as notes, its runs oldest first as the conversation
    with the newest last, Pause / Resume and Edit as its verbs; on the phone it is a page Back closes."""
    todo, tmp = server["todo"], server["tmp"]
    name = "zz-test-frame-job"
    todo("job", "add", name, "--cwd", str(tmp), "--purpose", "ZZ test job: sweep the porch.", "--external", "--expect-every", "1d")
    todo("job", "report", name, "--outcome", "failed", "--summary", "ZZ broom missing")
    time.sleep(1.1)   # run times are to the second
    todo("job", "report", name, "--outcome", "done", "--summary", "ZZ porch swept")
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/claude?seg=system")
    page.locator(f"[data-testid=job-row][data-job=\"{name}\"] [role=row]").click()
    pane = page.locator(f"[data-testid=job-pane][data-job=\"{name}\"]")
    pane.wait_for()
    assert f"pt=job%3A{name}" in page.url or f"pt=job:{name}" in page.url
    assert page.locator("[data-testid=job-detail]").count() == 0   # nothing expands inline any more
    assert pane.get_by_test_id("job-purpose").inner_text() == "ZZ test job: sweep the porch."
    runs = pane.locator("[data-testid=job-run-row]")
    eventually(lambda: runs.count() == 2, "both runs in the conversation")
    assert "ZZ broom missing" in runs.nth(0).inner_text() and "ZZ porch swept" in runs.nth(1).inner_text()
    assert runs.nth(1).get_attribute("data-last-claude") == ""
    assert pane.get_by_test_id("job-run").count() == 0   # an external job is run by its own timer
    # Edit puts the cursor in the composer, which says what sending does
    pane.get_by_test_id("job-edit").click()
    box = pane.locator("[data-testid=composer] textarea")
    eventually(lambda: box.evaluate("e => e === document.activeElement"), "Edit focuses the composer")
    assert box.get_attribute("placeholder") == "How should this job change?"
    # Pause and Resume
    pane.get_by_test_id("job-pause").click()
    eventually(lambda: pane.get_by_test_id("job-state").inner_text() == "paused", "the job is paused")
    assert pane.get_by_test_id("job-pause").inner_text() == "Resume"
    pane.get_by_test_id("job-pause").click()
    eventually(lambda: pane.get_by_test_id("job-state").inner_text() != "paused", "the job is resumed")
    # Close leaves the list
    pane.get_by_role("button", name="Close").click()
    eventually(lambda: "pt=" not in page.url, "Close drops ?pt=")
    # the phone: a page over the list, Back closes it
    phone = page_factory(412, 915, is_mobile=True, has_touch=True)
    phone.goto(server["base"] + "/#/claude?seg=system")
    phone.locator(f"[data-testid=job-row][data-job=\"{name}\"] [role=row]").click()
    phone.locator(f"[data-testid=detail-page] [data-testid=job-pane][data-job=\"{name}\"]").wait_for()
    phone.get_by_role("button", name="Back").click()
    eventually(lambda: phone.locator("[data-testid=detail-page]").count() == 0, "Back closes the page")
    todo("job", "retire", name)


def test_history_detail_folds(server, page_factory):
    """MTD-n18ad3 (UI 17b): a History change that carries long text (a note added, Claude's result) shows it
    under the row by the brief rule: one gist line that opens to the brief."""
    todo, page = server["todo"], page_factory(1440, 900)
    tid = todo("--source", "claude", "add", "ZZ test history detail")["id"]
    todo("--source", "claude", "edit", tid, "--result",
         "Fixed the drain and tested it twice. Nothing else was touched.\n\n## Changed\n- the drain\n\n**For you:** buy a plunger.")
    page.goto(server["base"] + "/#/history?q=by%3Aclaude%20zz%20history%20detail")
    row = page.locator("[data-testid=history-row]", has_text="Claude's result")
    row.first.wait_for()
    d = page.locator("[data-testid=history-detail]").first
    assert d.get_by_test_id("older-gist").inner_text() == "Fixed the drain and tested it twice. Nothing else was touched."
    d.get_by_test_id("older-toggle").click()
    d.locator("[data-testid=brief-part][data-kind=you]", has_text="buy a plunger").wait_for()
    todo("archive", tid)


def test_general_search(server, page_factory):
    """todo b2tb: the Search screen finds open, done and archived tasks by title, notes, Claude's
    result and #tag (every word must match, done and archived in their own groups, the words found
    outside the title shown under it); Enter opens the first; the phone's magnifier opens it; a
    Pebble ticket is found by its description."""
    todo = server["todo"]
    a = todo("add", "ZZ test zebra open", "--list", "zzsearch")["id"]
    b = todo("add", "ZZ test zebra finished", "--list", "zzsearch")["id"]
    todo("done", b)
    c = todo("add", "ZZ test old one", "--list", "zzsearch")["id"]
    todo("edit", c, "--notes", "a striped zebra crossing, long gone")
    todo("archive", c)
    d = todo("add", "ZZ test dentist job", "--list", "zzsearch", "--tag", "zzstripe")["id"]
    todo("edit", d, "--result", "Booked the zebra dentist for Friday")
    todo("archive", d)

    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/today")
    row(page, "Water plants").wait_for()
    page.keyboard.press("/")                       # Today has a find line: `/` goes there
    page.wait_for_function("document.activeElement?.hasAttribute('data-filter-input')")
    page.goto(server["base"] + "/#/settings")     # a screen with no find line (History has one since UI 17): `/` opens Tasks with it
    page.get_by_label("Show keyboard hints").wait_for()
    page.keyboard.press("/")
    page.wait_for_url(re.compile("#/all"))
    box = page.get_by_test_id("find-input")
    page.wait_for_function("document.activeElement?.dataset.testid === 'find-input'")
    page.keyboard.type("zebra")
    row(page, "ZZ test zebra open").wait_for()                    # the find narrows the view as it is typed ...
    page.get_by_test_id("find-everywhere").wait_for()             # ... says what lies beyond ...
    assert "Everywhere:" in page.get_by_test_id("find-everywhere").inner_text()
    page.keyboard.press("Tab")                                    # ... and Tab widens to everywhere
    page.wait_for_url(re.compile("in=all"))
    grp = lambda g: page.locator(f"[data-search-group={g}]")
    grp("archived").wait_for()
    assert row(page, "ZZ test zebra open").count() == 1 and grp("open").locator(f"[data-task='{a}']").count() == 1
    assert grp("done").locator(f"[data-task='{b}']").count() == 1
    arch = grp("archived").inner_text()
    assert "ZZ test old one" in arch and "ZZ test dentist job" in arch
    assert "striped zebra crossing" in arch and "Booked the zebra dentist" in arch   # where it matched
    # in its own two snippets: an earlier test (line ~913) archives a zebra of its own (MTD-z0tqz9)
    assert grp("archived").locator("xpath=.//mark[contains(., 'zebra')][contains(.., 'striped zebra crossing') or contains(.., 'Booked the zebra dentist')]").count() == 2
    # every word must match; a #tag matches tags
    box.fill("zebra friday")
    page.wait_for_function("!document.querySelector('[data-search-group=open]')")
    assert row(page, "ZZ test dentist job").count() == 1 and row(page, "ZZ test old one").count() == 0
    box.fill("#zzstripe")
    row(page, "ZZ test dentist job").wait_for()
    assert page.locator("[data-search-group] [role=row]").count() == 1
    box.fill("nothing has this qqzx")
    page.get_by_text("Nothing has all of").wait_for()
    page.get_by_test_id("find-add").wait_for()                    # text is never thrown away: "Add as a task"
    # Enter opens the first result in the detail pane; the text stays for the next visit
    box.fill("zebra open")
    row(page, "ZZ test zebra open").wait_for()
    box.press("Enter")
    task_page(page).locator("h1", has_text="ZZ test zebra open").wait_for()
    page.keyboard.press("Escape")
    page.goto(server["base"] + "/#/all?list=zzsearch")
    page.get_by_test_id("find-input").fill("zebra")
    page.get_by_test_id("find-everywhere").click()
    page.wait_for_url(re.compile("in=all"))
    assert box.input_value() == "zebra"

    # phone: the bar's Search tab opens Search; the header menu has the palette
    phone = page_factory(412, 915, is_mobile=True, has_touch=True)
    phone.goto(server["base"] + "/#/today")
    phone.get_by_test_id("title-browse").click()
    phone.get_by_placeholder("Find or go to…").fill("zebra")
    phone.get_by_test_id("browse-search").click()
    phone.wait_for_url(re.compile("in=all"))
    phone.get_by_test_id("find-input").fill("zebra")
    phone.locator("[data-search-group=archived]").wait_for()
    assert phone.evaluate("document.documentElement.scrollWidth <= innerWidth")
    phone.get_by_test_id("title-browse").click()
    phone.get_by_test_id("browse-commands").click()
    phone.get_by_placeholder("Find tasks or type a command…").wait_for()

    # a Pebble ticket, by words in its description
    from magictodo import pebble
    if Path(pebble.pb_bin()).exists():
        import urllib.request
        proj = server["tmp"] / "life" / "area" / "zzsearchproj"
        proj.mkdir(parents=True)
        tid = pebble.run_pb(proj, "create", "Plan the shelf", "--description", "Measure the zebra wall first.")["id"]

        def api(method, path, body=None):
            req = urllib.request.Request(server["base"] + "/api" + path, method=method,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"null")

        api("PUT", "/pebble/settings", {"extra": [str(proj)]})
        try:
            for _ in range(300):
                v = api("GET", "/pebble")
                if not v["refreshing"] and any(p["key"] == "zzsearchproj" and p["loaded"] for p in v["projects"]):
                    break
                time.sleep(0.1)
            page.goto(server["base"] + "/#/search")
            page.reload()   # fetch the Pebble view again
            box.fill("zebra wall")
            t = page.locator(f"[data-search-group=tickets] [data-ticket=\"{tid}\"]")
            t.wait_for(timeout=10000)
            t.click()   # desktop: into the detail pane
            page.locator("[data-testid=ticket-pane]").get_by_text("Plan the shelf").wait_for()
        finally:
            api("PUT", "/pebble/settings", {"extra": [], "hidden": []})
    for i in (a, b):
        todo("archive", i)


# --- MTD-vj3et1: Today is Alex's list (the shots.py seed: housekeeper chores, Pebble asks, a handed-back job) ---

@pytest.fixture(scope="module")
def seeded():
    import importlib.util
    spec = importlib.util.spec_from_file_location("shots", WEB2 / "scripts" / "shots.py")
    shots = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shots)
    url, env, proc = shots.seeded_server()
    yield {"base": url.rstrip("/"), "env": env}
    proc.terminate()
    proc.wait(5)


def seeded_todo(seeded, *args):
    out = subprocess.run([str(ROOT / "bin/todo"), "--json", *args], env=seeded["env"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out) if out.strip() else None


def fully_visible_rows(page):
    """Task rows entirely on screen: below the top, above the capture bar and tabs."""
    return page.evaluate("""() => {
      const floor = Math.min(...[...document.querySelectorAll('textarea, nav[aria-label=Main]')].map(e => e.closest('form,div.fixed,nav')?.getBoundingClientRect().top ?? innerHeight), innerHeight);
      return [...document.querySelectorAll('[role=row]')].filter(r => { const b = r.getBoundingClientRect(); return b.top >= 0 && b.bottom <= floor && b.height > 0; }).length;
    }""")


def test_phone_today_is_alexs_list(seeded, page_factory):
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(seeded["base"] + "/#/today")
    row(page, "Clean toilets").wait_for()
    # the housekeeper's overdue chores are not above the fold, nor in the badge
    assert row(page, "Clean hallway toilet").count() == 0 and row(page, "Empty small trash cans").count() == 0
    fold = page.locator("[data-testid=housekeeper-fold]")
    assert "Housekeeper, 2 late" in fold.inner_text()
    badge = page.locator("nav[aria-label=Main] a", has_text="Today").locator("span.absolute")
    assert int(badge.inner_text()) == 6   # Clean toilets, Call dentist, Renew registration, + 3 due today; none of hers
    # one 48 px header line, no week strip
    h = page.locator("header").first
    assert h.bounding_box()["height"] <= 48 and page.locator("h1").inner_text().startswith("Today")
    assert page.get_by_text("Wed", exact=True).count() <= 1   # no seven-day strip (one 'Wed' at most: a day sub-header)
    assert page.locator("[data-testid=next-day]").count() >= 2
    # at least 9 rows fully on screen without scrolling (10 before the filter bar took a line, MTD-d6gpcu)
    assert fully_visible_rows(page) >= 9, fully_visible_rows(page)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Claude: 3+ Pebble asks and one handed-back job say 1, in the line and on the tab; questions are not in it
    asks = page.evaluate("fetch('/api/pebble').then(r => r.json()).then(v => JSON.stringify(v).split('Ask Alex:').length - 1)")
    assert asks >= 3
    assert page.locator("[data-testid=claude-line]").inner_text().startswith("1 needs you")
    assert page.locator("[data-testid=claude-badge]").inner_text() == "1"
    assert page.locator("[data-testid=claude-unread-dot]").count() == 1   # the finished violin research is unread
    # opening the folded line shows her chores in place, and they can be ticked
    fold.get_by_role("button").click()
    row(page, "Clean hallway toilet").wait_for()
    row(page, "Clean hallway toilet").get_by_role("checkbox").click()
    eventually(lambda: seeded_todo(seeded, "show", "Clean hallway toilet")["due"] > "2026-11-09", "the chore to be completed")
    assert page.locator("[data-testid=housekeeper-fold]").inner_text().startswith("Housekeeper, 1 late")


def test_phone_everything_shows_long_titles(seeded, page_factory):
    title = "ZZ test " + "dictated words that run on and on about the widgets and the hinge and the caulk " * 2
    title = title[:150]
    t = seeded_todo(seeded, "add", title)
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(seeded["base"] + "/#/all")
    r = page.locator(f"[data-task='{t['id']}']")
    r.wait_for()
    shown = page.evaluate("""(id) => {
      const el = document.querySelector(`[data-task='${id}'] .line-clamp-3`);
      const bottom = el.getBoundingClientRect().bottom + 1, node = el.firstChild, rg = document.createRange();
      let n = 0;
      for (let i = 0; i < node.length; i++) { rg.setStart(node, i); rg.setEnd(node, i + 1); const b = rg.getBoundingClientRect(); if (b.bottom <= bottom && b.height) n++; }
      return n;
    }""", t["id"])
    assert shown >= 90, shown
    seeded_todo(seeded, "archive", t["id"])


@pytest.mark.parametrize("size", [(800, 1280), (1440, 900)])
def test_tablet_and_desktop_today_keep_the_strip(seeded, page_factory, size):
    page = page_factory(*size)
    page.goto(seeded["base"] + "/#/today")
    row(page, "Clean toilets").wait_for()
    assert page.get_by_text("Today", exact=True).count() >= 1
    assert page.locator("h1").inner_text() == "Today"
    assert page.locator("main .grid-cols-7, .grid-cols-7").count() == 1   # the seven-day strip
    assert row(page, "Empty small trash cans").count() == 0
    assert "Housekeeper" in page.locator("[data-testid=housekeeper-fold]").inner_text()


# --- MTD-45b7fi: the task page on the phone ---------------------------------------------------------

def test_phone_task_page_chips_title_and_tell_claude(seeded, page_factory):
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    base, todo = seeded["base"], lambda *a: seeded_todo(seeded, *a)
    tid = todo("show", "Clean toilets")["id"]
    page.goto(f"{base}/#/today/t/{tid}")
    task_page(page).wait_for()
    # properties are one wrapping row of chips; they end >= 200 px higher than the property rows did in
    # docs/design-v3/now-task-chore-phone.png (whose first subtask, right under them, was centred at 613 px).
    # UI 8 put the notes above the subtasks (one order, design 4.4), so the subtask itself is no longer the measure.
    chips = page.get_by_test_id("chips")
    assert chips.locator("[data-chip]").count() >= 5
    props = page.locator("[data-part=properties]").bounding_box()
    assert props["y"] + props["height"] <= 613 - 200, props
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    editor(page, "Repeat")   # a chip opens its editor
    page.keyboard.press("Escape")
    # a plain chore: Tell Claude… hands it over with the message in the notes
    z = todo("add", "ZZ test tell claude plain")
    page.goto(f"{base}/#/today/t/{z['id']}")
    box = page.get_by_label("Reply", exact=True)   # not the row "ZZ test tell claude plain" on Today behind
    box.wait_for()
    assert page.get_by_label("Reply", exact=True).count() == 1
    box.fill("use the 3 inch ones")
    page.get_by_role("button", name="Send").click()
    got = eventually(lambda: (lambda x: x if x["assignee"] == "claude" else None)(todo("show", z["id"])), "the task to go to Claude")
    assert re.search(r"\[\d{4}-\d\d-\d\d Alex\] use the 3 inch ones", got["notes"])
    todo("archive", z["id"])
    # a 300-character capture: its words are on the page once, title block 20 px, no Notes card
    words = " ".join(f"word{i}" for i in range(48))[:300]
    c = page.evaluate("t => fetch('/api/capture', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({text: t, source: 'web'})}).then(r => r.json())", words + " ZZENDMARK")
    cid = c["id"] if "id" in c else c["task"]["id"]
    page.goto(f"{base}/#/today/t/{cid}")
    task_page(page).wait_for()
    page.get_by_test_id("title").wait_for()
    assert task_page(page).inner_text().count("word5 ") + task_page(page).inner_text().count("word5\n") <= 1
    assert page.locator("[data-testid=notes]").count() == 0
    assert page.get_by_test_id("title").evaluate("e => getComputedStyle(e).fontSize") == "20px"
    page.get_by_test_id("title-more").click()
    assert "ZZENDMARK" in page.get_by_test_id("title").inner_text()
    assert task_page(page).inner_text().count("ZZENDMARK") == 1
    todo("archive", cid)


@pytest.mark.parametrize("size", [(412, 915), (800, 1280), (1440, 900)])
def test_detail_is_one_frame(seeded, page_factory, size):
    """UI 8 (docs/design-ground-up-ui.md 4.4): every item's page has its parts in one order, the properties
    are chips at every width (no property rows), empty facets sit behind one +, and one composer is
    mounted under the page with the placeholder that says what sending does."""
    phone = size[0] < 600
    page = page_factory(*size, **({"is_mobile": True, "has_touch": True} if phone else {}))
    order = ["header", "properties", "notes", "subtasks", "conversation", "files", "history"]
    for title, mode, placeholder in (("Clean toilets", "tell", "Say what Claude should do…"),
                                     ("Plan the Thanksgiving grocery order", "needs", "Reply to Claude…"),
                                     ("Research violin cases under $200", "follow-up", "Reply…")):
        tid = seeded_todo(seeded, "show", title)["id"]
        page.goto(f"{seeded['base']}/#/today/t/{tid}")
        tp = page.locator(f"[data-testid=task-page][data-task-id='{tid}']")
        tp.get_by_test_id("chips").wait_for()
        parts = tp.locator("[data-part]").evaluate_all("els => els.filter(e => e.offsetHeight > 0).map(e => e.dataset.part)")
        assert parts == sorted(parts, key=order.index) and parts[:2] == ["header", "properties"], (title, parts)
        assert tp.locator("[data-prop]:not([data-chip])").count() == 0, "no property rows"
        assert tp.get_by_test_id("composer").count() == 1 and tp.get_by_test_id("reply-box").count() == 1, title
        assert tp.get_by_test_id("composer").get_attribute("data-mode") == mode
        tp.get_by_test_id("composer").get_by_placeholder(placeholder).wait_for()
        assert tp.get_by_test_id("composer").get_by_test_id("reply-chat").count() == 1   # Chat beside Send (todo 8fgc)
        if mode == "needs":
            assert tp.locator("[data-part=conversation] [data-testid=needs-you]").count() == 1
            # the page draws from the cache, then the conversation loads and the page may scroll once more
            # (Frame.useOpenAt): measure once it has settled; bounding_box() is None mid-render (MTD-y8embk)
            needs = tp.get_by_test_id("needs-you")
            needs.wait_for()
            eventually(lambda: (b := needs.bounding_box()) and b["y"] >= 0 and b["y"] + b["height"] <= size[1],
                       "Needs you opens with the question in view", timeout=10)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Clean toilets has no priority: no Priority chip; the + chip offers it and opens its picker
    tid = seeded_todo(seeded, "show", "Clean toilets")["id"]
    page.goto(f"{seeded['base']}/#/today/t/{tid}")
    tp = task_page(page)
    tp.get_by_test_id("chips").wait_for()
    assert tp.locator("[data-prop=Priority]").count() == 0 and tp.locator("[data-prop=Due]").count() == 1
    tp.get_by_test_id("chip-add").click()
    items = page.get_by_role("menuitem").all_inner_texts()
    assert "Priority" in items and "Due" not in items and "Notes" not in items, items   # it has notes
    page.get_by_role("menuitem", name="Priority", exact=True).click()
    page.locator("[data-editor=Priority]").wait_for()
    page.keyboard.press("Escape")
    tp.locator("[data-prop=Priority]").wait_for()
    assert seeded_todo(seeded, "show", tid)["priority"] is None   # opening the picker changes nothing


# --- UI 9: one conversation (MTD-lutage, docs/design-ground-up-ui.md 4.4) ---------------------------

@pytest.mark.parametrize("size", [(412, 915), (800, 1280), (1440, 900)])
def test_one_conversation_page_or_pane(seeded, page_factory, size):
    """A Claude task and a chat draw the same transcript (Alex's words, Claude's work folded to a line,
    Claude's answer) in the same frame; under 1200 px the item is a page over the screen, from 1200 px the
    pane beside the list, never a dialog; the page opens at the start of Claude's last message."""
    phone = size[0] < 600
    page = page_factory(*size, **({"is_mobile": True, "has_touch": True} if phone else {}))
    base = seeded["base"]
    job = seeded_todo(seeded, "show", "Research violin cases under $200")["id"]
    chat = seeded_todo(seeded, "show", "What would it take to run the dentist search again every spring?")["id"]
    for tid, root, placeholder in ((job, "task-page", "Reply…"), (chat, "chat", "Message…")):
        page.goto(f"{base}/#/claude/t/{tid}")
        tp = page.locator(f"[data-testid={root}]")
        conv = tp.locator("[data-part=conversation]")
        if root == "task-page":   # a finished job: the summary card leads, the transcript is under Details (MTD-cymbmm)
            tp.get_by_test_id("summary-card").wait_for()
            conv.locator("[data-testid=details-fold] > summary").click()
        conv.get_by_test_id("chat-alex").first.wait_for()
        conv.get_by_test_id("work").first.wait_for()   # Claude's steps: one closed line per stretch of work
        assert conv.get_by_test_id("work").first.get_attribute("open") is None
        assert conv.locator("[data-last-claude]").count() == 1
        assert tp.get_by_test_id("claude-log").count() == 0 and tp.get_by_test_id("now").count() == 0
        tp.get_by_test_id("composer").get_by_placeholder(placeholder).wait_for()
        assert page.get_by_role("dialog").count() == 0
        if size[0] < 1200:
            page.get_by_test_id("detail-page").wait_for()
            assert tp.get_by_role("button", name="Back").is_visible()
        else:
            assert page.locator("aside").locator(f"[data-testid={root}]").count() == 1
            assert tp.get_by_role("button", name="Close").is_visible()
        # opens at the start of Claude's last message: it is on screen
        box = conv.locator("[data-last-claude]").bounding_box()
        assert box and 0 <= box["y"] < size[1] - 40, (tid, box)
    # the job's answer is the summary card that leads the page
    page.goto(f"{base}/#/claude/t/{job}")
    page.locator("[data-testid=summary-card]").wait_for()


def test_position_previous_next_and_advance(server, page_factory):
    """The bar says where the item was opened from and its place there, with previous and next; Done opens
    the next item of the section in its place (Back is still the list); the device pref "back to the list"
    closes it instead."""
    todo = server["todo"]
    ids = [todo("add", f"ZZ test adv {n}", "--due", "today")["id"] for n in ("one", "two", "three", "four")]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/today")
    row(page, "ZZ test adv two").click()
    tp = task_page(page)
    tp.locator("h1", has_text="ZZ test adv two").wait_for()
    bar = tp.get_by_test_id("detail-bar")
    assert bar.get_by_test_id("position-from").inner_text().startswith("Today")
    at, n = map(int, bar.get_by_test_id("position").inner_text().split(" of "))
    # Next and Previous step through the list in place
    bar.get_by_role("button", name="Next").click()
    eventually(lambda: tp.locator("h1").inner_text() != "ZZ test adv two", "the next item")
    after_two = tp.locator("h1").inner_text()
    bar.get_by_role("button", name="Previous").click()
    tp.locator("h1", has_text="ZZ test adv two").wait_for()
    # Done: the item leaves Today and the next one of the section opens
    tp.get_by_role("button", name=re.compile("^Done")).click()
    tp.locator("h1", has_text=after_two).wait_for()
    eventually(lambda: todo("show", ids[1])["status"] == "done", "two done")
    assert bar.get_by_test_id("position").inner_text() == f"{at} of {n - 1}"
    # Back is the list, not the item that was done
    bar.get_by_role("button", name="Back").click()
    tp.wait_for(state="detached")
    assert "/t/" not in page.evaluate("location.hash")
    # the device pref: back to the list
    page.goto(server["base"] + "/#/settings")
    sw = page.get_by_role("switch", name="Open the next item after Done, Archive or a reply")
    assert sw.get_attribute("aria-checked") == "true"
    sw.click()
    assert sw.get_attribute("aria-checked") == "false"
    page.goto(server["base"] + "/#/today")
    row(page, "ZZ test adv three").click()
    tp.locator("h1", has_text="ZZ test adv three").wait_for()
    tp.get_by_role("button", name=re.compile("^Done")).click()
    tp.wait_for(state="detached")
    row(page, "ZZ test adv four").wait_for()
    for i in ids:
        todo("archive", i)


def test_detail_first_paint_makes_no_request(seeded, page_factory):
    """The page paints from the cache: opening a Claude task fetches nothing for it before the first paint,
    and with its detail requests held the title, Alex's words and Claude's answer are already there."""
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    base = seeded["base"]
    tid = seeded_todo(seeded, "show", "Research violin cases under $200")["id"]
    page.goto(f"{base}/#/claude")
    rowl = page.locator(f"[data-task=\"{tid}\"]")
    rowl.wait_for()
    held = []
    page.route(f"**/api/tasks/{tid}**", lambda r: held.append(r))
    page.evaluate("""(id) => {
      window.__reqs = [];
      const f = window.fetch;
      window.fetch = (...a) => { const u = String(a[0] instanceof Request ? a[0].url : a[0]); if (u.includes('/api/tasks/' + id)) window.__reqs.push(u); return f(...a); };
      window.__atPaint = null;
      new MutationObserver((_, o) => {
        if (!document.querySelector('[data-testid=task-page]')) return;
        o.disconnect();
        requestAnimationFrame(() => { window.__atPaint = window.__reqs.length; });
      }).observe(document.body, { childList: true, subtree: true });
    }""", tid)
    rowl.click()
    tp = task_page(page)
    tp.locator("h1", has_text="Research violin cases").wait_for()
    eventually(lambda: page.evaluate("window.__atPaint") is not None, "the first paint")
    assert page.evaluate("window.__atPaint") == 0, "no request before the first paint"
    eventually(lambda: page.evaluate("window.__reqs.length") > 0, "the detail fetched after it")
    conv = tp.locator("[data-part=conversation]")
    tp.get_by_test_id("summary-card").wait_for()   # Claude's answer, from the cached run
    conv.locator("[data-testid=details-fold] > summary").click()
    conv.get_by_test_id("chat-alex").filter(has_text="full-size violin").wait_for()
    assert held, "the detail requests were held"
    page.unroute(f"**/api/tasks/{tid}**")
    for r in held:
        try:
            r.continue_()
        except Exception:
            pass


def test_phone_tell_claude_with_a_session_replies(seeded, page_factory):
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    base = seeded["base"]
    # a finished job with a session keeps today's pinned reply box, and only one box
    page.goto(f"{base}/#/claude")
    page.wait_for_timeout(300)
    ids = page.evaluate("fetch('/api/runs').then(r => r.json()).then(v => (v.runs || v).filter(r => r.session_id && r.status === 'done' && !/every spring/.test(r.title)).map(r => r.task))")
    assert ids, "the seed has a finished job with a session"
    page.goto(f"{base}/#/claude/t/{ids[0]}")
    task_page(page).wait_for()
    task_page(page).get_by_test_id("reply-box").first.wait_for()
    assert task_page(page).get_by_test_id("reply-box").count() == 1
    assert task_page(page).get_by_test_id("composer").get_attribute("data-mode") == "follow-up"


def test_chat_messages_wait_offline_and_send_when_back(seeded, browser):
    """todo xs4j: offline, a message in a chat and a new chat are kept on the phone, shown as waiting
    (also after a reload, when the runs can't be fetched), and reach the server when it is back."""
    base = seeded["base"]
    cid = seeded_todo(seeded, "show", "What would it take to run the dentist search again every spring?")["id"]
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
    try:
        page = ctx.new_page()
        page.goto(f"{base}/#/claude/t/{cid}")
        chat = page.get_by_test_id("chat")
        chat.get_by_test_id("reply-box").wait_for()
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        ctx.set_offline(True)
        page.reload()
        page.locator("[data-testid=offline-bar]").wait_for()
        chat.get_by_label("Reply", exact=True).fill("ZZ offline follow-up")
        page.keyboard.press("Enter")
        page.get_by_test_id("chat-alex").filter(has_text="ZZ offline follow-up").wait_for()
        page.get_by_test_id("chat-waiting").wait_for()

        page.goto(f"{base}/#/chat")
        page.get_by_label("Reply", exact=True).fill("ZZ offline new chat")
        page.keyboard.press("Enter")
        eventually(lambda: re.fullmatch(r"#/claude/t/\w{4}", page.evaluate("location.hash")), "the new chat opened")
        new = page.evaluate("location.hash").rsplit("/", 1)[1]
        page.get_by_test_id("chat-alex").filter(has_text="ZZ offline new chat").wait_for()
        page.get_by_test_id("chat-waiting").wait_for()
        # todo szs8: the new chat takes a second message at once, though Claude hasn't started it (nor has
        # the server seen it yet); it waits behind the chat in the outbox.
        page.get_by_label("Reply", exact=True).fill("ZZ offline second message")
        page.keyboard.press("Enter")
        page.get_by_test_id("chat-alex").filter(has_text="ZZ offline second message").wait_for()
        assert seeded_todo(seeded, "show", cid)["id"] == cid
        msgs = lambda tid: page.evaluate(f"fetch('/api/tasks/{tid}/activity').then(r => r.json()).then(a => a.steps.filter(s => s.kind === 'message').map(s => s.data.text))")
        runs = lambda: msgs(cid)

        ctx.set_offline(False)
        made = eventually(lambda: seeded_todo(seeded, "show", new), "the new chat to reach the server")
        assert made["title"] == "ZZ offline new chat" and made["chat"]["about"] is None
        assert eventually(lambda: "ZZ offline follow-up" in runs(), "the follow-up to reach the server")
        page.get_by_test_id("chat-waiting").wait_for(state="detached", timeout=10000)
        assert runs().count("ZZ offline follow-up") == 1
        assert eventually(lambda: msgs(new) == ["ZZ offline second message"], "the second message to reach the new chat")
        seeded_todo(seeded, "archive", new)
    finally:
        ctx.close()


def test_chat_message_shows_once_when_its_answer_is_slow_or_lost(seeded, page_factory):
    """todo mbag: a chat message the server has (its step came over the event stream) while the POST's
    answer is still on its way showed twice, the second copy "Waiting to send: ... back online". Now it
    shows once. And when the answer is lost, the outbox sends it again and the server keeps one message."""
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    base = seeded["base"]
    cid = seeded_todo(seeded, "show", "What would it take to run the dentist search again every spring?")["id"]
    msgs = lambda: page.evaluate(f"fetch('/api/tasks/{cid}/activity').then(r => r.json()).then(a => a.steps.filter(s => s.kind === 'message').map(s => s.data.text))")
    page.goto(f"{base}/#/claude/t/{cid}")
    chat = page.get_by_test_id("chat")
    chat.get_by_test_id("reply-box").wait_for()
    bubbles = lambda text: chat.get_by_test_id("chat-alex").filter(has_text=text).count()

    # 1. Slow answer: the server has the message, the app hasn't heard back yet.
    held = []
    def hold(route):
        held.append((route, route.fetch()))
    page.route(f"**/api/tasks/{cid}/reply", hold)
    chat.get_by_label("Reply", exact=True).fill("ZZ mbag slow answer")
    page.keyboard.press("Enter")
    eventually(lambda: page.wait_for_timeout(50) or held, "the message to reach the server")   # handlers run inside page calls
    assert msgs().count("ZZ mbag slow answer") == 1
    eventually(lambda: bubbles("ZZ mbag slow answer") >= 1, "the bubble")
    page.wait_for_timeout(1500)   # the step over the event stream, the queued copy beside it before the fix
    assert bubbles("ZZ mbag slow answer") == 1
    assert "back online" not in chat.inner_text()
    route, resp = held.pop()
    route.fulfill(response=resp)
    page.unroute(f"**/api/tasks/{cid}/reply")
    eventually(lambda: chat.get_by_test_id("chat-waiting").count() == 0, "the outbox to clear")
    assert bubbles("ZZ mbag slow answer") == 1

    # 2. Lost answer: the server got it, the app didn't; the outbox sends it again (same op id).
    lost = []
    def drop(route):
        if not lost:
            lost.append(route.fetch())
            route.abort()
        else:
            lost.append(None)
            route.continue_()
    page.route(f"**/api/tasks/{cid}/reply", drop)
    chat.get_by_label("Reply", exact=True).fill("ZZ mbag lost answer")
    page.keyboard.press("Enter")
    eventually(lambda: page.wait_for_timeout(50) or lost, "the first send")
    eventually(lambda: page.wait_for_timeout(50) or len(lost) > 1, "the outbox to send it again", timeout=60)
    eventually(lambda: chat.get_by_test_id("chat-waiting").count() == 0, "the outbox to clear")
    assert msgs().count("ZZ mbag lost answer") == 1
    eventually(lambda: bubbles("ZZ mbag lost answer") == 1, "one bubble")
    page.wait_for_timeout(500)
    assert bubbles("ZZ mbag lost answer") == 1
    page.unroute(f"**/api/tasks/{cid}/reply")


def test_phone_handed_back_job_leads_with_the_question(seeded, page_factory):
    """todo task 2yjh: on a handed-back job's page the answer box is pinned in view, not under the
    question; Claude's ticked steps, its copies of its answers in the notes and its step log are
    folded, and Alex's own words stay open."""
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    base = seeded["base"]
    t = seeded_todo(seeded, "show", "Thanksgiving")
    before = t["notes"]
    seeded_todo(seeded, "edit", t["id"], "--add-note", "[2026-11-09 Claude] ZZCLAUDECOPY of the question")
    seeded_todo(seeded, "edit", t["id"], "--add-note", "[2026-11-09 Alex] ZZALEXREPLY eight people")
    try:
        page.goto(f"{base}/#/claude/t/{t['id']}")
        tp = task_page(page)
        tp.locator("[data-testid=needs-you]").wait_for()
        assert tp.locator("[data-testid=needs-you] [data-testid=reply-box]").count() == 0
        bar = tp.locator("[data-testid=composer][data-mode=needs]")
        box = bar.get_by_label("Reply", exact=True).bounding_box()
        assert box and box["y"] + box["height"] <= 915, "the answer box is on screen without scrolling"
        assert tp.get_by_test_id("reply-box").count() == 1
        # Claude's done step is behind "1 done"; the open one shows
        tp.get_by_test_id("done-fold").wait_for()
        assert tp.locator("[data-subtask]", has_text="Draft the menu").count() == 0
        tp.locator("[data-subtask]", has_text="Quantities per guest").wait_for()
        tp.get_by_test_id("done-fold").click()
        tp.locator("[data-subtask][data-done]", has_text="Draft the menu").wait_for()
        # his words are the conversation's first bubble; the notes editor is one tap away (MTD-r3akfq)
        assert "Order from the usual store" in tp.get_by_test_id("chat-alex").first.inner_text()
        # UI 9 (MTD-lutage): Claude's copies and his answers in the notes are messages of the one conversation
        conv = tp.get_by_test_id("conversation")
        conv.get_by_test_id("chat-claude").filter(has_text="ZZCLAUDECOPY").wait_for()
        conv.get_by_test_id("chat-alex").filter(has_text="ZZALEXREPLY").wait_for()
        tp.locator("[data-testid=what-you-asked] > summary").click()
        notes = tp.get_by_test_id("notes")
        assert "ZZALEXREPLY" in notes.inner_text() and "Order from the usual store" in notes.inner_text()
        assert "ZZCLAUDECOPY" not in notes.inner_text()
        # Claude's steps are one closed line per stretch of work
        work = tp.get_by_test_id("work").first
        assert work.get_attribute("open") is None
        assert not tp.get_by_test_id("activity").is_visible()
        work.locator("summary").click()
        tp.get_by_test_id("activity").wait_for()
    finally:
        seeded_todo(seeded, "edit", t["id"], "--notes", before)


def test_task_page_quotes_what_was_said_on_the_watch(seeded, page_factory):
    """MTD-70x36f: a watch capture that was retitled shows the words it was said in."""
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    base = seeded["base"]
    said = "return the four inch pipe fittings to lowes"
    page.goto(f"{base}/#/today")
    r = page.evaluate("t => fetch('/api/capture', {method:'POST', headers:{'content-type':'application/json','x-todo-source':'watch'}, body: JSON.stringify({text: t})}).then(r => r.json())", said)
    tid = r["id"]
    seeded_todo(seeded, "edit", tid, "--title", "Return the 4 inch pipe fittings to Lowe's")
    page.goto(f"{base}/#/today/t/{tid}")
    page.get_by_test_id("said-on-watch").wait_for()
    assert said in page.get_by_test_id("said-on-watch").inner_text()
    seeded_todo(seeded, "archive", tid)


# --- MTD-5jmti3: priority (Important / Someday) -------------------------------------------------------

def test_phone_important_from_the_task_page_reaches_todays_section(server, page_factory):
    todo = server["todo"]
    imp = todo("add", "ZZ test house insurance quotes")
    plain = todo("add", "ZZ test plain thing")
    low = todo("add", "ZZ test tidy cables", "--priority", "low")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/today/t/{imp['id']}")
    task_page(page).wait_for()
    ed = editor(page, "Priority")
    ed.get_by_role("option", name=re.compile("Important")).click()   # the line's Priority… pick (UI 14)
    eventually(lambda: todo("show", imp["id"])["priority"] == "high", "priority saved")
    page.goto(f"{server['base']}/#/today")
    sec = page.get_by_test_id("important-section")
    sec.wait_for()
    assert "ZZ test house insurance quotes" in sec.inner_text() and "ZZ test plain thing" not in sec.inner_text()
    assert sec.locator("[data-priority=high]").count() >= 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # someday and normal rows are told apart: weight and colour (spot-check in Everything)
    page.goto(f"{server['base']}/#/all")
    page.locator(f"[data-task='{plain['id']}']").wait_for()
    w = lambda i: page.locator(f"[data-task='{i}'] div.max-w-full").first.evaluate(
        "e => [getComputedStyle(e).fontWeight, getComputedStyle(e).color]")
    wi, wp, wl = w(imp["id"]), w(plain["id"]), w(low["id"])
    assert int(wi[0]) >= 600 > int(wp[0]) and wp[0] == wl[0] and wl[1] != wp[1]
    # the capture sheet's Important chip, and nothing happens to a plain capture
    page.goto(f"{server['base']}/#/today")
    new_task_box(page).fill("zz test captured important")
    page.get_by_test_id("chip-important").click()
    send_add(page)
    t = eventually(lambda: todo("show", "zz test captured important"), "the captured task")
    assert t["priority"] == "high" and t["capture"]["text"] == "zz test captured important"
    for x in (imp["id"], plain["id"], low["id"], t["id"]):
        todo("archive", x)


def test_phone_today_lists_undated_tasks_newest_first(server, page_factory):
    """todo t43d: a capture with no date was nowhere on Today, so Alex could not find his tasks."""
    todo = server["todo"]
    old = todo("add", "ZZ test undated older")
    new = todo("add", "ZZ test undated newer")
    dated = todo("add", "ZZ test undated dated", "--due", "today")
    someday = todo("add", "ZZ test undated someday", "--priority", "low")
    mine = todo("add", "ZZ test undated claudes")
    todo("edit", mine["id"], "--hide-until", "2099-01-01", "--assign", "claude")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/today")
    sec = page.get_by_test_id("undated-section")
    sec.wait_for()
    text = sec.inner_text()
    for t in ("ZZ test undated dated", "ZZ test undated someday", "ZZ test undated claudes"):
        assert t not in text, t
    if "ZZ test undated older" in text:   # past the first five it is behind "Show all N" (the section on its own page)
        assert text.index("ZZ test undated newer") < text.index("ZZ test undated older")
    else:
        sec.get_by_test_id("show-all").click()
        eventually(lambda: "section=no-date" in page.url, "the section is in the address")
        eventually(lambda: "ZZ test undated older" in sec.inner_text(), "the older one after Show all")
        page.get_by_test_id("section-back").click()
        eventually(lambda: "section=" not in page.url, "back to Today")
    assert "ZZ test undated newer" in sec.inner_text()
    page.get_by_test_id("today-everything").click()
    eventually(lambda: "#/all" in page.url, "Everything opens")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for x in (old, new, dated, someday, mine):
        todo("archive", x["id"])


def test_desktop_verbs_on_a_selection_with_the_detail_closed(server, page_factory):
    # UI 15: the new keys (Shift+R repeat, B blocked by, A add a subtask, R reply, Shift+C chat), all in the line, on
    # the selection, without opening a task; the bulk bar's buttons are the table's (SURFACES.bar) plus More.
    todo = server["todo"]
    ids = zz_list(todo, "zzverbs", ["ZZ test verbs one", "ZZ test verbs two", "ZZ test verbs blocker"])
    bot = todo("add", "ZZ test verbs for claude", "--list", "zzverbs", "--assign", "claude")["id"]
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzverbs")
    row(page, "ZZ test verbs one").wait_for()
    sel = lambda: [row(page, t).click(modifiers=["Control"]) for t in ("ZZ test verbs one", "ZZ test verbs two")]
    editor_open = lambda name: page.locator(f"[data-editor='{name}']").wait_for()
    sel()
    bar = page.get_by_test_id("bulk-bar")
    verbs = bar.locator("[data-verb]").evaluate_all("bs => bs.map(b => b.dataset.verb)")
    assert verbs == ["done", "snooze", "due", "move", "priority", "tags", "claude", "archive"], verbs
    bar.get_by_role("button", name="More").wait_for()
    # Shift+R: the repeat pick, 3 weeks for both, counted from completion
    page.keyboard.press("Shift+R")
    editor_open("Repeat")
    page.get_by_label("Repeat every").fill("3w")
    page.keyboard.press("Enter")
    eventually(lambda: all(todo("show", i)["repeat"] == {"every": "3w", "from": "completion"} for i in ids[:2]), "both repeat every 3 weeks")
    assert task_page(page).count() == 0
    # the line's value picks keep the selection, so edits chain on it. B: both wait for the blocker
    assert page.locator('[role="row"][aria-selected="true"]').count() == 2
    page.keyboard.press("b")
    page.get_by_placeholder(re.compile("waits for")).fill("verbs blocker")
    page.get_by_role("option", name=re.compile("ZZ test verbs blocker")).click()
    eventually(lambda: all(todo("show", i)["blocked_by"] == [ids[2]] for i in ids[:2]), "both blocked")
    # A: a subtask under each; the line stays open for the next
    page.keyboard.press("a")
    page.get_by_role("combobox", name="Subtask").fill("ZZ test verbs sub")
    page.keyboard.press("Enter")
    eventually(lambda: all([t["title"] for t in todo("show", i)["subtasks"]] == ["ZZ test verbs sub"] for i in ids[:2]), "a subtask under each")
    assert page.get_by_role("combobox", name="Subtask").input_value() == ""
    page.keyboard.press("Escape")
    assert task_page(page).count() == 0
    # R replies only to Claude's tasks: on plain ones it does nothing; on Claude's it opens the Reply pick
    page.keyboard.press("Escape")
    row(page, "ZZ test verbs one").click(modifiers=["Control"])
    page.keyboard.press("r")
    assert page.locator("[data-editor]").count() == 0
    page.keyboard.press("Escape")
    eventually(lambda: page.locator('[role="row"][aria-selected="true"]').count() == 0, "selection cleared")
    row(page, "ZZ test verbs for claude").click(modifiers=["Control"])
    page.keyboard.press("r")
    editor_open("Reply")
    page.keyboard.press("Escape")
    # Shift+C: chat with Claude about it, in the task's page (docs/design-panes.md 7.2)
    page.keyboard.press("Shift+C")
    page.get_by_test_id("chat-mode").wait_for()
    assert not page.evaluate("location.hash").startswith("#/chat")
    for i in ids + [bot]:
        todo("archive", i)


def test_desktop_p_cycles_priority_with_undo(server, page_factory):
    # UI 15: P opens the line's Priority pick (1 Important, 2 Normal, 3 Someday); every verb works on a selection
    # with the detail closed, and `.` repeats the last verb with its value on what is selected now.
    todo = server["todo"]
    ids = zz_list(todo, "zzprio", ["ZZ test prio one", "ZZ test prio two", "ZZ test prio three"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzprio")
    row(page, "ZZ test prio one").wait_for()
    page.keyboard.press("j")
    prio = lambda i: todo("show", i)["priority"]
    page.keyboard.press("p")
    page.locator("[data-editor]").wait_for()
    page.keyboard.press("1")
    eventually(lambda: prio(ids[0]) == "high", "important")
    assert row(page, "ZZ test prio one").get_attribute("data-priority") == "high"
    assert task_page(page).count() == 0
    page.keyboard.press("u")                                   # undoes this device's newest change
    eventually(lambda: prio(ids[0]) is None, "undone")
    page.keyboard.press("p")
    page.locator("[data-editor]").wait_for()
    page.keyboard.press("3")
    eventually(lambda: prio(ids[0]) == "low", "someday")
    # `.` on what is selected now: the same verb, the same value (Someday reorders the list, so pick by hand)
    row(page, "ZZ test prio two").click(modifiers=["Control"])
    page.keyboard.press(".")
    eventually(lambda: prio(ids[1]) == "low", "repeated on the next row")
    assert prio(ids[2]) is None
    # multi-select, detail closed: both get the same
    page.keyboard.press("Escape")
    eventually(lambda: page.locator('[role="row"][aria-selected="true"]').count() == 0, "selection cleared")
    row(page, "ZZ test prio one").click(modifiers=["Control"])
    row(page, "ZZ test prio three").click(modifiers=["Control"])
    page.keyboard.press("p")
    page.locator("[data-editor]").wait_for()
    page.keyboard.press("1")
    eventually(lambda: prio(ids[0]) == "high" and prio(ids[2]) == "high", "both important")
    assert prio(ids[1]) == "low" and task_page(page).count() == 0
    # the palette
    page.keyboard.press("Control+a")
    page.keyboard.press("Control+k")
    page.get_by_placeholder("Find tasks or type a command…").fill("someday")
    page.get_by_role("option", name=re.compile("Mark 3 Someday")).click()
    eventually(lambda: all(prio(i) == "low" for i in ids), "palette someday")
    for i in ids:
        todo("archive", i)


def test_attachments_photo_recording_file_and_remove(server, page_factory, tmp_path):
    """Todo task fmpa: any task page takes files, photos and voice recordings, lists them and removes them."""
    todo = server["todo"]
    t = todo("add", "ZZ test fix the leaky tap")
    page = page_factory(412, 915, is_mobile=True, has_touch=True, permissions=["microphone"])
    page.goto(f"{server['base']}/#/today/t/{t['id']}")
    task_page(page).wait_for()
    open_side(task_page(page))
    sec = page.get_by_test_id("attachments")
    for b in ("attach-photo", "attach-record", "attach-file"):
        assert sec.get_by_test_id(b).is_visible()
    pic = tmp_path / "tap.png"
    pic.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                  "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"))
    sec.get_by_test_id("attach-input").set_input_files(str(pic))
    sec.locator("[data-testid=artifact]").filter(has_text="tap.png").wait_for()
    assert sec.locator("img").count() == 1   # a photo shows as a thumbnail
    shown = todo("show", t["id"])["artifacts"]
    assert [(a["label"], a["attached"]) for a in shown] == [("tap.png", True)]
    assert (server["data"] / "attachments" / t["id"] / "tap.png").read_bytes() == pic.read_bytes()

    # a voice note: Record, Stop and attach (Chromium's fake microphone)
    page.evaluate("""() => { navigator.mediaDevices.getUserMedia = async () => {
        const c = new AudioContext(); const o = c.createOscillator(); const d = c.createMediaStreamDestination();
        o.connect(d); o.start(); return d.stream; }; }""")
    sec.get_by_test_id("attach-record").click()
    page.get_by_test_id("recording").wait_for()
    # the clock and Stop wait for the recorder to really run: headless Chromium here takes over a
    # second, and a recorder stopped before then hands back nothing (MTD-ogg1d9)
    page.get_by_test_id("recording").filter(has_text="Recording 0:").wait_for()
    page.wait_for_timeout(1200)
    page.get_by_role("button", name="Stop and attach").click()
    sec.get_by_test_id("attachment-audio").wait_for()
    rec = eventually(lambda: [a for a in todo("show", t["id"])["artifacts"] if a["label"].startswith("Recording ")], "the recording")
    assert rec[0]["mime"].startswith("audio/") and rec[0]["size"] > 0

    # remove asks once more, then the file goes to _removed/, not away
    row_ = sec.locator("[data-testid=artifact]").filter(has_text="tap.png")
    sec.get_by_role("button", name="Remove tap.png").click()
    sec.get_by_role("button", name="Really remove tap.png").click()
    row_.wait_for(state="detached")
    assert (server["data"] / "attachments" / "_removed" / t["id"] / "tap.png").exists()
    assert len(todo("show", t["id"])["artifacts"]) == 1
    todo("archive", t["id"])


def test_file_opens_in_app_and_downloads(server, page_factory, tmp_path):
    """Todo task snz4: a picture on a task opens in the app's viewer (not away from the app), and
    every file has a Download button, on the row and in the viewer, that saves it."""
    todo = server["todo"]
    t = todo("add", "ZZ test look at the photo")
    pic = tmp_path / "leak.png"
    pic.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                  "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"))
    todo("attach", t["id"], str(pic))
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/today/t/{t['id']}")
    task_page(page).wait_for()
    open_side(task_page(page))
    art = page.locator("[data-testid=artifact]").filter(has_text="leak.png")
    assert art.get_attribute("data-open") == "read"
    with page.expect_download() as d:
        art.get_by_test_id("artifact-download").click()
    assert d.value.suggested_filename == "leak.png" and Path(d.value.path()).read_bytes() == pic.read_bytes()
    art.locator("a").first.click()
    viewer = page.get_by_test_id("artifact-viewer")
    viewer.get_by_test_id("viewer-image").wait_for()
    assert "/t/" in page.url   # still in the app
    with page.expect_download() as d:
        viewer.get_by_test_id("viewer-download").click()
    assert d.value.suggested_filename == "leak.png"
    todo("archive", t["id"])


def test_side_panel_collapses_pops_and_goes_full(server, page_factory, tmp_path):
    """Todo tr0s: the task page's "Time and files" side panel is a pane like the others: its collapse button (and `i`)
    folds it to a rail and back, its "..." has Full screen, Pop out and Copy link, and `?only=info` in the solo
    layout shows the panel alone (no composer); leaving full screen brings the whole page back."""
    todo = server["todo"]
    t = todo("add", "ZZ test side panel pane")
    pic = tmp_path / "side.png"
    pic.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                  "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"))
    todo("attach", t["id"], str(pic))
    shots = os.environ.get("MAGICTODO_TEST_SHOTS")
    page = page_factory(1100, 900)
    page.goto(f"{server['base']}/#/today/t/{t['id']}")
    task_page(page).wait_for()
    frame = page.locator("[data-side]")
    eventually(lambda: frame.get_attribute("data-side") == "column", "a side column at 1100 px")
    art = page.locator("[data-testid=artifact]").filter(has_text="side.png")
    art.wait_for()
    shots and page.screenshot(path=f"{shots}/side-column.png")
    page.get_by_test_id("side-collapse").click()
    eventually(lambda: frame.get_attribute("data-side") == "rail", "collapsed to a rail")
    assert not art.is_visible() and page.get_by_test_id("side-expand").is_visible()
    shots and page.screenshot(path=f"{shots}/side-rail.png")
    page.locator("body").click(position={"x": 5, "y": 300})
    page.keyboard.press("i")
    eventually(lambda: frame.get_attribute("data-side") == "column", "`i` brings the column back")
    art.wait_for()
    # the "...": Pop out on a tablet-width browser, Full screen shows the panel alone
    page.get_by_test_id("side-menu").click()
    menu = page.get_by_role("menu")
    assert menu.get_by_role("menuitem", name="Copy link").is_visible()
    menu.get_by_role("menuitem", name="Full screen").click()
    eventually(lambda: frame.get_attribute("data-side") == "only", "the panel alone, full screen")
    assert "only=info" in page.url and "full=1" in page.url
    assert page.get_by_test_id("composer").count() == 0 and art.is_visible()
    shots and page.screenshot(path=f"{shots}/side-only.png")
    page.keyboard.press("Escape")
    eventually(lambda: frame.get_attribute("data-side") == "column", "the whole page again")
    eventually(lambda: "only=" not in page.url, "the stray only= cleared")
    page.get_by_test_id("composer").wait_for()
    # Pop out: its own window, the panel alone
    page.get_by_test_id("side-menu").click()
    with page.expect_popup() as pop:
        page.get_by_role("menu").get_by_role("menuitem", name="Pop out").click()
    eventually(lambda: pop.value.locator("[data-side]").get_attribute("data-side") == "only", "the pop-out shows the panel alone")
    assert pop.value.get_by_test_id("composer").count() == 0
    pop.value.close()
    # the link opens the panel alone, as Copy link gives it
    page.goto(f"{server['base']}/#/i/task/{t['id']}?full=1&only=info")
    eventually(lambda: page.locator("[data-side]").get_attribute("data-side") == "only", "the link opens the panel alone")
    # narrow: the fold's "..." opens its menu without opening or closing the fold
    phone = page_factory(412, 915, is_mobile=True, has_touch=True)
    phone.goto(f"{server['base']}/#/today/t/{t['id']}")
    fold = phone.locator("details[data-testid=detail-side]")
    fold.wait_for(state="attached")
    was = fold.evaluate("e => e.open")
    phone.get_by_test_id("side-menu").click()
    phone.get_by_role("menu").get_by_role("menuitem", name="Full screen").wait_for()
    assert fold.evaluate("e => e.open") == was
    todo("archive", t["id"])


def test_chat_screen_new_chat_posts_and_opens(server, page_factory):
    """#/chat: the composer sends POST /api/chats (stubbed here), then the chat's address opens."""
    page = page_factory(412, 915)
    sent = []

    def stub(route):   # the server keeps the id the app chose (chat.create tid)
        sent.append(route.request.post_data_json)
        route.fulfill(status=201, content_type="application/json", body=json.dumps({"id": sent[-1]["id"]}))

    page.route("**/api/chats", stub)
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-new").wait_for()
    assert page.get_by_test_id("chat-project").get_attribute("data-value") == ""
    assert "Let Claude pick" in page.get_by_test_id("chat-project").inner_text()
    page.get_by_label("Reply", exact=True).fill("hello there")
    page.keyboard.press("Enter")
    # the chat is stored on the device before it is sent (outbox), so let Playwright run the stub meanwhile
    eventually(lambda: page.wait_for_timeout(100) or sent, "the chat was posted")
    # the app names the chat (todo xs4j: so it can be started offline) and opens it by that name
    assert {k: v for k, v in sent[0].items() if k != "id"} == {"text": "hello there"} and len(sent[0]["id"]) == 4
    eventually(lambda: page.evaluate("location.hash") == f"#/claude/t/{sent[0]['id']}", "the chat opened")
    page.goto(server["base"] + "/#/chat?about=abc")
    assert "About this task" in page.get_by_test_id("chat-about-card").inner_text()



def test_new_chat_opens_before_the_server_answers(server, page_factory):
    """todo sb04: Enter on a new chat opened it only when POST /api/chats answered (about 2 s on the
    live server). Now it opens as soon as it is stored on the device, with Alex's message showing."""
    page = page_factory(412, 915)
    held = []
    page.route("**/api/chats", lambda route: held.append(route))   # never answered until the end
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-new").wait_for()
    page.get_by_label("Reply", exact=True).fill("ZZ test sb04 opens at once")
    page.keyboard.press("Enter")
    eventually(lambda: page.wait_for_timeout(50) or held, "the chat to be posted")
    cid = held[0].request.post_data_json["id"]
    eventually(lambda: page.evaluate("location.hash") == f"#/claude/t/{cid}", "the chat opened", timeout=2)
    page.get_by_test_id("chat-alex").filter(has_text="ZZ test sb04 opens at once").wait_for(timeout=2000)
    assert page.get_by_test_id("chat-waiting").inner_text() == "Sending…"   # online: on its way, not "back online"
    route = held.pop()
    route.continue_()
    page.unroute("**/api/chats")
    eventually(lambda: server["todo"]("show", cid)["id"] == cid, "the server to make the chat under the app's id")
    server["todo"]("done", cid)


def test_chats_view_lists_chats_with_a_docked_composer_and_option_chips(server, page_factory):
    """UI 11: Chats is one view: its open chats, the search, and the composer docked at the bottom with
    the project and Incognito as chips (not form rows); no chat shows anywhere but here."""
    todo = server["todo"]
    c = todo("chat", "ZZ test chat about otters")["id"]
    page = page_factory(412, 915)
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-row").filter(has_text="otters").wait_for()
    assert "Chats" in page.locator("h1").inner_text() and "open" in page.get_by_test_id("count-line").inner_text()
    # MTD-6ctd8f: a long title truncates instead of widening the list past the phone's edge, and so does the find line
    long = todo("chat", "ZZ test chat with a very long title " + "about the pelicans and the narwhals 6ctd " * 4)["id"]
    page.get_by_test_id("chat-row").filter(has_text="narwhals 6ctd").wait_for()
    fits = """() => document.documentElement.scrollWidth <= innerWidth
        && [...document.querySelectorAll('[data-testid=recent-chats], [data-testid=chat-row], [data-testid=chat-find], [data-testid=chat-search-count]')].every(e => e.getBoundingClientRect().right <= innerWidth)"""
    assert page.evaluate(fits), "the chats list fits the phone"
    page.goto(server["base"] + "/#/chat?q=pelicans")
    page.get_by_test_id("chat-search-count").wait_for()
    assert page.evaluate(fits), "the chats list fits the phone while finding"
    todo("archive", long)
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-row").filter(has_text="otters").wait_for()
    opts = page.get_by_test_id("chat-options")
    assert opts.get_by_test_id("chat-project").is_visible()
    sw = opts.get_by_role("switch", name="Incognito")
    assert sw.get_attribute("aria-checked") == "false"
    sw.click()
    assert sw.get_attribute("aria-checked") == "true" and page.get_by_test_id("chat-keep-new").is_visible()
    box, opt = page.get_by_label("Reply", exact=True).bounding_box(), opts.bounding_box()
    assert opt["y"] < box["y"] and box["y"] + box["height"] > 915 - 80   # chips above the box, box at the bottom
    page.get_by_test_id("chat-row").filter(has_text="otters").click()
    eventually(lambda: page.evaluate("location.hash") == f"#/claude/t/{c}", "the chat opened")
    # todo jes5: Chat from a task opens straight into that chat, with no list of other chats
    t = todo("add", "ZZ test jes5 task")["id"]
    page.goto(server["base"] + f"/#/chat?about={t}")
    page.get_by_test_id("chat-about-card").get_by_text("ZZ test jes5 task").wait_for()
    assert page.get_by_test_id("recent-chats").count() == 0 and page.get_by_test_id("chat-row").count() == 0
    eventually(lambda: page.evaluate("document.activeElement?.getAttribute('aria-label')") == "Reply", "the composer has focus")
    todo("archive", c)
    todo("archive", t)


def test_chat_sends_files_with_a_message(server, page_factory, tmp_path):
    """Todo ge9a: a chat takes files as a task does (Photo / Record / File). They wait as chips, go up
    when the message is sent (the new chat is made held, then started with their ids) and show on
    Alex's message."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-new").wait_for()
    for b in ("attach-photo", "attach-record", "attach-file"):
        assert page.get_by_test_id(b).is_visible()
    pic = tmp_path / "rash.png"
    pic.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                  "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"))
    page.get_by_test_id("attach-input").set_input_files(str(pic))
    chip = page.get_by_test_id("chat-staged-file")
    chip.filter(has_text="rash.png").wait_for()
    assert chip.locator("img").count() == 1                  # a photo previews before it is sent
    page.get_by_label("Reply", exact=True).fill("ZZ test what is this?")
    page.keyboard.press("Enter")
    eventually(lambda: "#/claude/t/" in page.evaluate("location.hash"), "the chat opened")
    cid = page.evaluate("location.hash").split("/t/")[1]
    t = todo("show", cid)
    (aid,) = t["chat"]["files"]
    assert "hold" not in t["chat"] and [a["label"] for a in t["artifacts"]] == ["rash.png"]
    assert (server["data"] / "attachments" / cid / "rash.png").read_bytes() == pic.read_bytes()
    page.get_by_test_id("chat-files").locator("[data-testid=artifact]").filter(has_text="rash.png").wait_for()
    # incognito takes no files
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("attach-file").wait_for()
    page.get_by_test_id("chat-incognito-toggle").get_by_role("switch").click()
    assert page.get_by_test_id("attach-file").count() == 0
    todo("archive", cid)


def test_task_message_box_takes_files_like_chat(server, page_factory, tmp_path):
    """todo qtam: a task page's Tell Claude / reply box has the chat's Photo / Record / File buttons.
    Files wait as chips, go up to the task on Send, and the message goes with them (words optional)."""
    todo = server["todo"]
    t = todo("add", "ZZ test what is this rash")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/today/t/{t['id']}")
    bar = page.locator("[data-testid=composer][data-mode=tell]")
    bar.wait_for()
    for b in ("attach-photo", "attach-record", "attach-file"):
        assert bar.get_by_test_id(b).is_visible()
    pic = tmp_path / "rash.png"
    pic.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                  "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"))
    bar.get_by_test_id("attach-input").set_input_files(str(pic))
    bar.get_by_test_id("chat-staged-file").filter(has_text="rash.png").wait_for()
    assert bar.get_by_role("button", name="Send").is_enabled()          # files alone can be sent
    bar.get_by_role("button", name="Send").click()
    got = eventually(lambda: (lambda x: x if x["assignee"] == "claude" else None)(todo("show", t["id"])), "the task to go to Claude")
    assert re.search(r"\[\d{4}-\d\d-\d\d Alex\] See the attached file\.", got["notes"])
    assert [a["label"] for a in got["artifacts"]] == ["rash.png"]
    assert (server["data"] / "attachments" / t["id"] / "rash.png").read_bytes() == pic.read_bytes()
    eventually(lambda: bar.get_by_test_id("chat-staged-file").count() == 0, "the chip to clear")
    open_side(task_page(page))
    page.get_by_test_id("attachments").get_by_text("rash.png").first.wait_for()  # and it is in the page's Attachments
    todo("archive", t["id"])


def test_new_task_takes_files(server, page_factory, tmp_path):
    """todo rrfw: the phone's new-task sheet has the chat's Photo / Record / File icons beside Add and
    Claude. Staged files go up to the new task once it is made; a job for Claude is only handed over
    after its files are up."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/today")
    page.get_by_role("button", name="Add", exact=True).click()
    sheet = page.get_by_test_id("capture-sheet")
    for b in ("attach-photo", "attach-record", "attach-file"):
        assert sheet.get_by_test_id(b).is_visible()
    pic = tmp_path / "receipt.png"
    pic.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                  "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"))
    for kind, title in (("add", "ZZ test return the fittings"), ("claude", "ZZ test read this receipt")):
        if kind == "claude":
            page.get_by_role("button", name="Add", exact=True).click()
        sheet.get_by_label("Add a task").fill(title)
        sheet.get_by_test_id("attach-input").set_input_files(str(pic))
        sheet.get_by_test_id("chat-staged-file").filter(has_text="receipt.png").wait_for()
        sheet.get_by_test_id(f"send-{kind}").click()
        t = eventually(lambda: (lambda x: x if [a["label"] for a in x["artifacts"]] == ["receipt.png"] else None)(todo("show", title)),
                       f"{kind}: the task with its file")
        assert (server["data"] / "attachments" / t["id"] / "receipt.png").read_bytes() == pic.read_bytes()
        if kind == "claude":
            eventually(lambda: todo("show", t["id"])["assignee"] == "claude", "handed to Claude after the upload")
        else:
            assert t["assignee"] is None
        todo("archive", t["id"])


def test_chats_only_on_chat_screen_and_in_search_as_chats(server, page_factory):
    """todo d295: the Claude screen shows no chats (its Finished list is for jobs and their files); search
    lists a chat under Chats, and tapping it opens the chat, not its task page."""
    todo = server["todo"]
    c = todo("chat", "ZZ test chat about walruses")["id"]
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-row").filter(has_text="walruses").wait_for()
    page.goto(server["base"] + "/#/claude")
    page.get_by_test_id("chat-with-claude").wait_for()
    assert page.get_by_test_id("chat-row").count() == 0
    page.goto(server["base"] + "/#/claude?seg=chats")   # the old address for the Chats list now lands on the Chats screen
    eventually(lambda: page.evaluate("location.hash") == "#/chat", "the old Chats address to redirect")
    page.get_by_test_id("chat-row").filter(has_text="walruses").wait_for()
    # todo cbzw: and a top-level Chats entry opens that segment, lit instead of Claude.
    page.goto(server["base"] + "/#/today")
    nav = page.get_by_role("navigation", name="Main")
    nav.get_by_role("link", name="Chats").click()
    eventually(lambda: page.evaluate("location.hash") == "#/chat", "Chats opened its screen")
    page.get_by_test_id("chat-row").filter(has_text="walruses").wait_for()
    assert nav.get_by_role("link", name="Chats").get_attribute("aria-current") == "page"
    # the sidebar's usage line (data-testid=usage-mini, shown once there is usage data) also opens Claude: not it (MTD-z0tqz9)
    claude = nav.get_by_role("link", name=re.compile(r"^Claude\b")).and_(page.locator(":not([data-testid=usage-mini])"))
    assert claude.get_attribute("aria-current") is None
    page.goto(server["base"] + "/#/search")
    page.get_by_test_id("find-input").fill("walruses")
    grp = page.locator("[data-search-group=chats]")
    grp.wait_for()
    assert page.locator(f"[data-search-group=open] [data-task='{c}']").count() == 0
    grp.get_by_test_id("chat-row").click()
    eventually(lambda: page.evaluate("location.hash") == f"#/claude/t/{c}", "the chat opened")
    todo("archive", c)

def test_chats_claude_mode_finds_as_you_type(server, page_factory):
    """todo 3wrp: the sparkles button on the chats find line turns on Claude mode (in the address); typing then
    asks the fast Claude (?ai=quick, stubbed here) and shows its picks, which word matches would miss."""
    todo = server["todo"]
    a = todo("chat", "ZZ test chat about capybaras")["id"]
    b = todo("chat", "ZZ test chat about the dryer's power draw")["id"]
    asked = []

    def quick(route):
        q = route.request.url
        asked.append(q)
        hits = [] if "q=&" in q else [{"id": b, "title": "x", "created": "2026-11-19", "archived": None}]
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"query": "", "results": hits, "cost": 0}))

    page = page_factory(1440, 900)
    page.route("**/api/chats/search?*ai=quick*", quick)
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-row").filter(has_text="capybaras").wait_for()
    page.get_by_test_id("find-open").click()          # the find line (and its sparkles) waits for Find (MTD-i3hy0d)
    page.get_by_test_id("chat-claude-toggle").click()
    page.wait_for_function("location.hash.includes('by=claude')")
    eventually(lambda: any("q=&" in u for u in asked), "Claude mode warms the process up")
    page.get_by_test_id("find-input").fill("how much electricity the laundry uses")
    page.get_by_test_id("chat-search-count").filter(has_text="Claude found 1").wait_for()
    rows = page.get_by_test_id("chat-row")
    assert rows.count() == 1 and "dryer" in rows.first.inner_text()
    assert page.get_by_test_id("chat-search-ai").inner_text().strip() == "Look deeper"
    page.get_by_test_id("chat-claude-toggle").click()                       # off: word matches again
    page.get_by_test_id("chat-search-count").filter(has_text="No chat has those words").wait_for()
    for i in (a, b):
        todo("archive", i)


def test_chat_working_line_says_what_a_command_is_for(server, page_factory):
    """todo j37p: the chat's working line shows a Bash call's description ("Simulating the stopping
    distance"), not `$ cd "/home/you/Insync/..." && ...`, which read the same every time."""
    c = server["todo"]("chat", "ZZ test chat about braking")["id"]
    run = FakeRun(server, c, "ZZ test chat about braking")
    run.start()
    run.tool("Bash", '$ cd "/home/you/Insync/x/Google Drive/life/cars" && python sim.py',
             {"command": 'cd "/home/you/Insync/x/Google Drive/life/cars" && python sim.py',
              "description": "Simulate the stopping distance"})
    page = page_factory(412, 915)
    page.goto(server["base"] + f"/#/chat?c={c}")
    eventually(lambda: page.evaluate("location.hash") == f"#/claude/t/{c}", "the old chat link redirected to the job page")
    line = page.get_by_test_id("chat-thought")
    line.filter(has_text="Simulating the stopping distance").wait_for(timeout=10000)
    assert "cd " not in line.inner_text()
    server["todo"]("archive", c)


def test_chat_header_shows_where_it_is_filed_and_changes_it(server, page_factory):
    """todo pq1p: the chat header names the folder the chat is filed in (its project or topic folder,
    else the path under life/) and opens the folder picker; a change shows at once."""
    a = server["tmp"] / "life" / "house" / "zzrecipes"
    b = server["tmp"] / "life" / "house" / "zzlawn"
    a.mkdir(parents=True), b.mkdir(parents=True)
    c = server["todo"]("chat", "ZZ test chat filed", "--cwd", str(a))["id"]
    page = page_factory(412, 915)
    page.goto(server["base"] + f"/#/claude/t/{c}")
    btn = page.get_by_test_id("chat-folder")
    btn.wait_for(timeout=10000)
    assert "house/zzrecipes" in btn.inner_text() and btn.get_attribute("data-value") == str(a)
    btn.click()
    page.get_by_test_id("project-picker").wait_for()
    page.keyboard.press("Escape")
    server["todo"]("edit", c, "--cwd", str(b))
    eventually(lambda: "house/zzlawn" in page.get_by_test_id("chat-folder").inner_text(), "the new folder shows")
    server["todo"]("archive", c)


def test_claude_message_being_read_does_not_fold(server, page_factory):
    """todo f48k: a message of Claude's that is on screen in full doesn't fold to its gist when a newer one
    arrives. In a chat every message stays in full (they are the conversation; only the work folds); in a
    job the one Alex was reading stays open, and the older ones are gists again when the page is opened anew."""
    todo = server["todo"]
    first = ("Old answer one. It was fine.\n\n**For you:** pick a colour.\n\n**How I checked:** by looking.")
    conv_of = lambda p: p.locator("[data-testid=conversation]")
    # a chat
    c = todo("chat", "ZZ test chat folds")["id"]
    run = FakeRun(server, c, "ZZ test chat folds")
    run.start()
    run.text(first)
    page = page_factory(412, 915)
    page.goto(server["base"] + f"/#/claude/t/{c}")
    conv = conv_of(page)
    conv.get_by_text("pick a colour").wait_for(timeout=10000)
    run.tool("Bash", "$ ls", {"command": "ls", "description": "List the files"})
    run.text("Second answer.")
    conv.get_by_test_id("chat-claude").filter(has_text="Second answer.").wait_for()
    assert conv.get_by_text("pick a colour").is_visible()
    assert conv.locator("[data-testid=chat-claude][data-folded=true]").count() == 0
    page.reload()
    conv.get_by_test_id("chat-claude").filter(has_text="Second answer.").wait_for(timeout=10000)
    assert conv.get_by_text("pick a colour").is_visible()           # a chat's older messages are never gists
    todo("archive", c)
    # a job
    t = todo("add", "ZZ test job folds", "--assign", "claude", "--tag", "model:haiku", "--notes", "Look at it")
    run = FakeRun(server, t["id"], t["title"])
    run.start()
    run.text(first)
    page.goto(server["base"] + f"/#/claude/t/{t['id']}")
    conv.get_by_text("pick a colour").wait_for(timeout=10000)
    run.text("Second answer.")
    conv.get_by_test_id("chat-claude").filter(has_text="Second answer.").wait_for()
    assert conv.get_by_text("pick a colour").is_visible()           # the one being read stays open
    page.reload()
    conv.get_by_test_id("chat-claude").filter(has_text="Second answer.").wait_for(timeout=10000)
    older = conv.locator("[data-testid=chat-claude][data-folded=true]")
    older.first.wait_for()
    assert older.first.get_by_test_id("older-gist").inner_text().strip() == "Old answer one. It was fine."
    todo("archive", t["id"])


# --- todo task v9sa: dependencies, the Ready and Blocked screens ---------------------------------------

def test_desktop_blocked_and_ready_screens_and_blocker_picker(server, page_factory):
    todo = server["todo"]
    first, then = zz_list(todo, "zzdeps", ["ZZ test deps buy paint", "ZZ test deps paint the wall"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + f"/#/all/t/{then}")
    task_page(page).wait_for()
    assert page.get_by_test_id("blockers").count() == 0          # nothing waits: no section
    task_page(page).get_by_label("More").click()
    page.get_by_role("menuitem", name="Blocked by…").click()
    page.get_by_placeholder(re.compile("waits for")).fill("buy paint")
    page.get_by_role("option", name=re.compile("ZZ test deps buy paint")).click()
    eventually(lambda: todo("show", then)["blocked_by"] == [first], "blocked on the server")
    page.get_by_test_id("blocker").filter(has_text="ZZ test deps buy paint").wait_for()
    page.goto(server["base"] + "/#/blocked")
    page.locator("[data-testid=view-section][data-section=blocked]").get_by_text("ZZ test deps paint the wall").wait_for()
    page.goto(server["base"] + "/#/ready")
    row(page, "ZZ test deps buy paint").wait_for()
    assert row(page, "ZZ test deps paint the wall").count() == 0
    todo("done", first)
    row(page, "ZZ test deps paint the wall").wait_for()             # released live, no reload
    todo("done", then)


# --- todo task p87y: fuzzy find and frecency in the pickers ----------------------------------------

def test_project_picker_is_fuzzy_and_frecent(server, page_factory):
    from magictodo import pebble
    if not Path(pebble.pb_bin()).exists():
        pytest.skip("pb is not installed")
    base = server["base"]
    projs = []
    for name in ("zzalpha-garden", "zzbeta-house", "zzmagic-todo-proj"):
        p = server["tmp"] / "life" / "area" / name
        p.mkdir(parents=True)
        pebble.run_pb(p, "create", "ZZ test ticket", "--description", "x")
        projs.append(p)

    def api(method, path, body):
        req = urllib.request.Request(base + "/api" + path, method=method, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()

    api("PUT", "/pebble/settings", {"extra": [str(p) for p in projs]})
    sent = []

    def stub(route):   # the server keeps the id the app chose (chat.create tid, todo sb04)
        sent.append(route.request.post_data_json)
        route.fulfill(status=201, content_type="application/json", body=json.dumps({"id": sent[-1]["id"]}))

    try:
        page = page_factory(1440, 900)
        page.route("**/api/chats", stub)
        page.goto(base + "/#/chat")
        page.get_by_test_id("chat-project").click()
        picker = page.get_by_test_id("project-picker")
        picker.get_by_test_id("project-option").first.wait_for()
        # letters in order, not a substring: "zmtp" is zz-Magic-Todo-Proj
        picker.get_by_label("Project").fill("zmtp")
        opts = picker.get_by_test_id("project-option")
        eventually(lambda: opts.count() == 1 and "zzmagic-todo-proj" in opts.first.inner_text(), "fuzzy match")
        page.keyboard.press("Enter")
        eventually(lambda: page.get_by_test_id("chat-project").get_attribute("data-value") == str(projs[2]), "picked")
        page.get_by_label("Reply", exact=True).fill("hello there")
        page.get_by_label("Reply", exact=True).press("Enter")
        eventually(lambda: page.wait_for_timeout(100) or sent, "the chat was posted")  # kept on the device first (outbox)
        assert sent[0]["cwd"] == str(projs[2])
        eventually(lambda: page.evaluate("location.hash") == f"#/claude/t/{sent[0]['id']}", "the chat opened")
        # next time, with nothing typed, the folder just used comes first
        page.goto(base + "/#/chat")
        page.reload()                                   # kept on this device, across reloads
        page.get_by_test_id("chat-project").click()
        first = page.get_by_test_id("project-picker").get_by_test_id("project-option").first
        first.wait_for()
        assert "zzmagic-todo-proj" in first.inner_text()
    finally:
        api("PUT", "/pebble/settings", {"extra": [], "hidden": []})


# --- todo task 7y9a: every list sorts by a field, either way ---------------------------------------

def test_ready_sorts_by_title_and_flips_and_remembers(server, page_factory):
    todo = server["todo"]
    zz_list(todo, "zzsort", ["ZZ test sort bravo", "ZZ test sort charlie", "ZZ test sort alpha"])
    mine = ["ZZ test sort alpha", "ZZ test sort bravo", "ZZ test sort charlie"]

    def order(page):
        got = page.locator("[role=row]").evaluate_all("rs => rs.map(r => r.innerText)")
        return [t for line in got for t in mine if t in line]

    def pick(page, key, phone):
        if phone:   # MTD-7ln4cv: the phone's Sort is the Filter sheet's first group, not a header icon
            page.get_by_test_id("filter-open").click()
            page.get_by_test_id("sheet-sort").locator(f"[data-sort-key={key}]").click()
            page.keyboard.press("Escape")
            page.get_by_test_id("filter-sheet").wait_for(state="hidden")
        else:
            page.get_by_test_id("sort-menu").click()
            page.locator(f"[data-sort-key={key}]").click()

    for width, height in ((1440, 900), (412, 915)):   # desktop header, phone Filter sheet
        phone = width < 500
        page = page_factory(width, height)
        page.goto(server["base"] + "/#/ready")
        row(page, "ZZ test sort alpha").wait_for()
        assert order(page) == ["ZZ test sort bravo", "ZZ test sort charlie", "ZZ test sort alpha"]   # server order
        if phone:
            page.get_by_test_id("filter-open").wait_for()
            assert page.get_by_test_id("sort-menu").count() == 0          # not in the phone's header
        pick(page, "title", phone)
        eventually(lambda: order(page) == mine, "A to Z")
        if phone:
            assert page.get_by_test_id("sort-chip").is_visible()          # a non-default sort still shows
        else:
            assert page.get_by_test_id("sort-menu").get_attribute("data-sort") == "title:asc"
        pick(page, "title", phone)                                        # the same field again: flipped
        eventually(lambda: order(page) == mine[::-1], "Z to A")
        page.reload()
        row(page, "ZZ test sort alpha").wait_for()
        assert order(page) == mine[::-1]                                  # kept (in the address)
        pick(page, "default", phone)
        eventually(lambda: order(page)[0] == "ZZ test sort bravo", "back to the default order")
    for t in todo("list", "--list", "zzsort")["tasks"]:
        todo("done", t["id"])


def test_sort_is_in_the_address_and_old_device_sorts_move_into_the_views(server, page_factory):
    """MTD-m4prwm: the sort is `?sort=` (nothing per device); the old mtd.sort.* values are carried into the view records once."""
    import urllib.request

    def views():
        with urllib.request.urlopen(server["base"] + "/api/views", timeout=30) as r:
            return {v["slug"]: v for v in json.loads(r.read())["views"] if v["slug"]}

    assert views()["ready"]["builtin"] and views()["ready"]["sort"] == ""
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/ready")
    page.get_by_test_id("sort-menu").click()
    page.locator("[data-sort-key=title]").click()
    eventually(lambda: "sort=title" in page.evaluate("location.hash"), "the sort is in the address")
    assert page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('mtd.sort.'))") == []
    page.goto(server["base"] + "/#/ready?sort=-created")            # a link carries it
    eventually(lambda: page.get_by_test_id("sort-menu").get_attribute("data-sort") == "created:desc", "from the address")
    # the old per-device choice, once
    page.evaluate("localStorage.setItem('mtd.sort.blocked', JSON.stringify({key: 'title', desc: true}))")
    page.reload()
    eventually(lambda: views()["blocked"]["sort"] == "-title", "carried into the Blocked view")
    eventually(lambda: page.evaluate("localStorage.getItem('mtd.sort.blocked')") is None, "the device key is gone")
    page.goto(server["base"] + "/#/blocked")
    eventually(lambda: page.get_by_test_id("sort-menu").get_attribute("data-sort") == "title:desc", "the view's sort applies")
    server["todo"]("view", "reset", "blocked", "--json")
    eventually(lambda: views()["blocked"]["sort"] == "", "reset puts it back")


def test_everything_fun_and_responsibilities_chips(server, page_factory):
    """todo 8kmp: one category axis, the `fun` tag; Responsibilities is everything else."""
    todo = server["todo"]
    ids = zz_list(todo, "zzfun", ["ZZ test fun toy"], tag="fun") + zz_list(todo, "zzfun", ["ZZ test fun chore"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzfun")
    row(page, "ZZ test fun chore").wait_for()
    chip = lambda name: sheet_chip(page, name)   # the saved-view chips are in the Filter sheet's "Show as"
    shown = lambda: [t for t in ("ZZ test fun toy", "ZZ test fun chore") if row(page, t).count()]
    chip("Fun")
    eventually(lambda: shown() == ["ZZ test fun toy"], "only fun")
    chip("Responsibilities")                     # the two are either/or
    eventually(lambda: shown() == ["ZZ test fun chore"], "only responsibilities")
    assert not sheet_pressed(page, "Fun")
    chip("Responsibilities")
    eventually(lambda: len(shown()) == 2, "both again")
    for i in ids:
        todo("archive", i)


def test_filter_bar_lives_in_the_address(server, page_factory):
    """MTD-mnzris: Everything's filter is the `q` of the address; chips both ways; a typo shows as text."""
    todo = server["todo"]
    ids = zz_list(todo, "zzfq", ["ZZ test fq toy"], tag="fun") + zz_list(todo, "zzfq", ["ZZ test fq chore"])
    other = zz_list(todo, "zzfq2", ["ZZ test fq other"])
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzfq")             # an old link is read as a filter
    row(page, "ZZ test fq chore").wait_for()
    page.wait_for_function("location.hash.includes('q=list%3Azzfq')")
    assert row(page, "ZZ test fq other").count() == 0
    box = page.get_by_test_id("find-input")
    assert box.input_value() == "list:zzfq"
    # a chip is a term: Fun adds #fun, the box shows it, reload keeps it
    sheet_chip(page, "Fun")
    eventually(lambda: row(page, "ZZ test fq chore").count() == 0, "only fun")
    assert box.input_value() == "list:zzfq #fun"
    page.reload()
    row(page, "ZZ test fq toy").wait_for()
    assert sheet_pressed(page, "Fun")
    page.go_back()                                              # Back undoes the chip
    row(page, "ZZ test fq chore").wait_for()
    # typing: completion, and a mistyped key is a text chip that finds nothing
    box.fill("lst:zzfq")
    page.get_by_test_id("filter-count").filter(has_text="0 of").wait_for()      # "0 of N tasks": the count says it is filtered
    assert page.locator("[data-testid=filter-term][data-kind=typo]").count() == 1
    page.get_by_test_id("filter-empty").wait_for()                               # and the empty list says the filter did it
    assert page.get_by_test_id("filter-empty-clear").is_visible()
    box.fill("li")
    page.get_by_role("option", name="list:").click()
    page.keyboard.type("zzf")
    page.get_by_role("option", name="list:zzfq", exact=True).click()
    row(page, "ZZ test fq chore").wait_for()
    page.get_by_role("button", name="Remove list:zzfq").click()
    row(page, "ZZ test fq other").wait_for()
    # the sidebar's list link emits a filter
    page.locator("nav a[href='#/all?q=list%3Azzfq2']").click()
    page.wait_for_function("location.hash.includes('q=list%3Azzfq2')")
    for i in ids + other:
        todo("archive", i)


def test_same_filter_on_today_ready_blocked_search(server, page_factory):
    """MTD-d6gpcu: `q` narrows Today's sections, Ready and Blocked; Search takes key terms as limits, #tag as before."""
    todo = server["todo"]
    ids = zz_list(todo, "zzsf", ["ZZ test sf toy"], tag="fun") + zz_list(todo, "zzsf2", ["ZZ test sf other"])
    page = page_factory(1440, 900)
    for screen in ("today", "ready"):
        page.goto(server["base"] + f"/#/{screen}")
        row(page, "ZZ test sf other").wait_for()
        page.goto(server["base"] + f"/#/{screen}?q=list%3Azzsf")
        row(page, "ZZ test sf toy").wait_for()
        assert row(page, "ZZ test sf other").count() == 0
    page.goto(server["base"] + "/#/blocked?q=list%3Azzsf")
    page.get_by_test_id("filter-bar").wait_for()
    page.goto(server["base"] + "/#/search")
    page.get_by_test_id("find-input").fill("sf #fun")
    row(page, "ZZ test sf toy").wait_for()
    assert row(page, "ZZ test sf other").count() == 0
    page.get_by_test_id("find-input").fill("sf list:zzsf2")
    row(page, "ZZ test sf other").wait_for()
    assert row(page, "ZZ test sf toy").count() == 0
    for i in ids:
        todo("archive", i)


def test_find_line_arrows_enter_widen_add_and_alias(server, page_factory):
    """UI 13: one line narrows the open view ("N of M"), the arrows move through the rows and Enter opens one,
    Tab widens to everywhere, text lives in the address, an empty find offers "Add as a task", #/search is an
    alias of the widened find, and Chats has the same line."""
    todo = server["todo"]
    ids = zz_list(todo, "zzfind", ["ZZ test find otter one", "ZZ test find otter two", "ZZ test find mole"])
    d = todo("add", "ZZ test find otter old", "--list", "zzfind")["id"]
    todo("done", d)
    c = todo("chat", "ZZ test find chat about narwhals")["id"]
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all")
    row(page, "ZZ test find mole").wait_for()
    assert page.get_by_test_id("find-input").count() == 0   # the find line waits for Find or `/`
    page.get_by_test_id("find-open").click()
    box = page.get_by_test_id("find-input")
    assert page.get_by_test_id("find-chip").inner_text().strip() == "Find"
    box.fill("zz test find otter")
    row(page, "ZZ test find mole").wait_for(state="detached")
    page.get_by_test_id("find-count").filter(has_text=" of ").wait_for()       # "2 of N"
    page.wait_for_function("location.hash.includes('q=')")                     # the text is in the address
    page.get_by_test_id("find-everywhere").filter(has_text="done").wait_for()  # the finished one lies beyond
    box.press("ArrowDown")
    box.press("ArrowDown")
    assert page.evaluate("document.activeElement.dataset.testid") == "find-input"   # the focus stays in the line
    box.press("Enter")
    task_page(page).locator("h1", has_text="ZZ test find otter").wait_for()
    box.focus()
    box.press("Tab")                                                           # widen
    page.wait_for_function("location.hash.includes('in=all')")
    page.locator("[data-search-group=done]").wait_for()
    page.get_by_test_id("find-wide").wait_for()
    page.reload()                                                              # Back and reload keep it
    page.locator("[data-search-group=done]").wait_for()
    page.get_by_test_id("find-wide").get_by_role("button").click()             # the chip's x: back to the list
    page.wait_for_function("!location.hash.includes('in=all')")
    row(page, "ZZ test find otter one").wait_for()
    # nothing matches: the text is offered as a task, and is not lost
    box.fill("qqzx walrus errand")
    page.get_by_test_id("filter-empty").wait_for()
    page.get_by_test_id("find-add").click()
    eventually(lambda: any(t["title"] == "qqzx walrus errand" for t in todo("list", "--all")["tasks"]), "the text became a task")
    # the old address
    page.goto(server["base"] + "/#/search?q=narwhals")
    page.wait_for_function("location.hash.includes('in=all') && location.hash.includes('narwhals')")
    page.locator("[data-search-group=chats]").wait_for()
    # Chats: the same line, its text in the address
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-row").filter(has_text="find chat about narwhals").wait_for()
    assert page.get_by_test_id("find-input").count() == 0   # as on every list, the line waits for Find (MTD-i3hy0d)
    page.get_by_test_id("find-open").click()
    page.get_by_test_id("find-input").fill("narwhals")
    page.wait_for_function("location.hash.includes('q=narwhals')")
    page.get_by_test_id("chat-row").filter(has_text="find chat about narwhals").wait_for()
    # phone: the Find button opens the line
    phone = page_factory(412, 915, is_mobile=True, has_touch=True)
    phone.goto(server["base"] + "/#/all")
    assert phone.get_by_test_id("find-input").count() == 0
    phone.get_by_test_id("find-open").click()
    phone.get_by_test_id("find-input").fill("mole")
    row(phone, "ZZ test find mole").wait_for()
    assert phone.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for i in ids + [d, c]:
        todo("archive", i)


def test_filter_sheet_on_the_phone(server, page_factory):
    """MTD-mnzris: the phone's funnel opens a sheet of real values; no typing needed."""
    todo = server["todo"]
    ids = zz_list(todo, "zzfs", ["ZZ test fs toy"], tag="fun") + zz_list(todo, "zzfs", ["ZZ test fs chore"])
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all")
    page.get_by_test_id("filter-open").click()
    page.get_by_test_id("filter-sheet").get_by_role("button", name="Zzfs").click()
    page.get_by_test_id("filter-sheet").get_by_role("button", name="#fun").click()
    page.wait_for_function("decodeURIComponent(location.hash).includes('q=list:zzfs #fun') || decodeURIComponent(location.hash).includes('q=list:zzfs+#fun')")
    page.get_by_test_id("filter-sheet-count").filter(has_text="1 task").wait_for()
    page.get_by_role("button", name="Show 1 task").click()
    row(page, "ZZ test fs toy").wait_for()
    assert row(page, "ZZ test fs chore").count() == 0
    page.get_by_role("button", name="Fun", exact=True).click()   # Everything's quick chip: the same term
    row(page, "ZZ test fs chore").wait_for()
    for i in ids:
        todo("archive", i)


def test_show_done_hides_done_subtasks(server, page_factory):
    """Everything's Show done chip governs done subtasks as well as top-level tasks (todo vesr)."""
    todo = server["todo"]
    (parent,) = zz_list(todo, "zzdone", ["ZZ test done parent"])
    todo("add", "ZZ test open kid", "--parent", parent)
    done_kid = todo("add", "ZZ test done kid", "--parent", parent)["id"]
    todo("done", done_kid)
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?list=zzdone")
    row(page, "ZZ test open kid").wait_for()
    assert row(page, "ZZ test done kid").count() == 0
    sheet_chip(page, "Show done")
    row(page, "ZZ test done kid").wait_for()
    sheet_chip(page, "Show done")
    row(page, "ZZ test done kid").wait_for(state="detached")


def test_capture_pill_opens_the_new_task(server, page_factory):
    """todo n46f: after adding, the pill says "Added" and the title and Open goes to the new task."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/today")
    row(page, "Clean toilets").wait_for()
    box = new_task_box(page)
    box.fill("ZZ test pill capture")
    send_add(page)
    pill = page.get_by_test_id("undo-pill")
    pill.wait_for()
    assert "Added" in pill.inner_text() and "ZZ test pill capture" in pill.inner_text()
    pill.get_by_test_id("undo-pill-open").click()
    t = eventually(lambda: todo("show", "ZZ test pill capture"), "the capture to be saved")
    eventually(lambda: f"/t/{t['id']}" in page.url, "Open goes to the task")
    todo("archive", t["id"])


def test_today_just_added_and_tasks_recent_view(server, page_factory):
    """todo n46f: a fresh capture is first under Just added on Today (not at the end of No date), and
    Tasks' Recent view lists every recent capture newest first, Claude jobs and done ones too."""
    todo = server["todo"]
    old = todo("capture", "ZZ test recent older")
    new = todo("capture", "ZZ test recent newer")
    job = todo("capture", "ZZ test recent job", "--claude")
    plain = todo("add", "ZZ test recent not a capture")   # what Claude files by hand: not "added by Alex"
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/today")
    sec = page.get_by_test_id("just-added-section")
    sec.wait_for()
    eventually(lambda: "ZZ test recent newer" in sec.inner_text(), "the new capture under Just added")
    text = sec.inner_text()
    assert "ZZ test recent job" not in text and "ZZ test recent not a capture" not in text
    undated = page.get_by_test_id("undated-section")
    assert not undated.count() or "ZZ test recent newer" not in undated.inner_text()   # listed once
    sec.get_by_test_id("just-added-recent").click()
    eventually(lambda: "#/recent" in page.url, "the Recently added view opens")
    grp = page.locator("[data-view=recent]")
    grp.wait_for()
    eventually(lambda: "ZZ test recent job" in grp.inner_text(), "Claude's job in Recent")
    text = grp.inner_text()
    assert text.index("ZZ test recent job") < text.index("ZZ test recent newer") < text.index("ZZ test recent older")
    assert "ZZ test recent not a capture" not in text
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for x in (old, new, job, plain):
        todo("archive", x["id"])


def test_tasks_folds_claude_jobs_steps_by_default(server, page_factory):
    """todo n46f: a Claude job's subtasks (its progress steps) start folded on Tasks; Alex's own open."""
    todo = server["todo"]
    lst = "zzfold"
    mine = todo("add", "ZZ test fold mine", "--list", lst)
    todo("add", "ZZ test fold my step", "--parent", mine["id"])
    job = todo("add", "ZZ test fold job", "--list", lst)
    todo("add", "ZZ test fold claude step", "--parent", job["id"])
    todo("edit", job["id"], "--hide-until", "2099-01-01", "--assign", "claude")
    page = page_factory(1440, 900)
    page.goto(f"{server['base']}/#/all?q=list%3A{lst}+is%3Aany")   # the job is snoozed (so no dispatcher takes it): is:any widens Tasks' is:active
    row(page, "ZZ test fold my step").wait_for()
    assert row(page, "ZZ test fold claude step").count() == 0
    row(page, "ZZ test fold job").get_by_role("button", name="Expand").click()
    row(page, "ZZ test fold claude step").wait_for()
    for x in (mine, job):
        todo("archive", x["id"])


def test_phone_move_to_a_day_sheet_and_select_offline(server, browser):
    """MTD-1909k9: at 412x915, the long-press sheet's Move to… moves one task to a day; Select three rows and
    tap a day in the strip moves them, offline too (kept on the device, sent when back). Each move is in
    History with an undo."""
    todo = server["todo"]
    one = todo("add", "ZZ test mv one", "--due", TODAY)["id"]
    three = [todo("add", f"ZZ test mv sel {c}", "--due", TODAY)["id"] for c in "abc"]
    d2, d4 = "2026-11-11", "2026-11-13"   # TODAY + 2, + 4
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, is_mobile=True, has_touch=True)
    try:
        page = ctx.new_page()
        page.goto(server["base"] + "/#/cal")
        row(page, "ZZ test mv one").wait_for()
        page.wait_for_function("navigator.serviceWorker.controller !== null")

        touch_long_press(page, row(page, "ZZ test mv one"))
        page.get_by_test_id("sheet-move").click()
        page.get_by_test_id(f"move-day-{d2}").click()
        eventually(lambda: todo("show", one)["due"] == d2, "moved by the sheet")
        history_undo(page, "ZZ test mv one")
        eventually(lambda: todo("show", one)["due"] == TODAY, "undone from History")

        ctx.set_offline(True)
        touch_long_press(page, row(page, "ZZ test mv sel a"))
        page.get_by_test_id("sheet-select").click()
        row(page, "ZZ test mv sel b").click()
        row(page, "ZZ test mv sel c").click()
        page.get_by_text("3 selected").wait_for()
        page.get_by_test_id("cal-move-hint").wait_for()
        page.locator(f"[data-testid=cal-strip-day][data-cal-day='{d4}']").click()
        page.locator("[data-testid=offline-bar]").filter(has_text="3 changes").wait_for()
        assert {todo("show", i)["due"] for i in three} == {TODAY}  # nothing reached the server yet
        ctx.set_offline(False)
        eventually(lambda: {todo("show", i)["due"] for i in three} == {d4}, "the three moved when back")
        history_undo(page, "ZZ test mv sel", n=3)
        eventually(lambda: {todo("show", i)["due"] for i in three} == {TODAY}, "all three undone")
        for i in [one, *three]:
            todo("archive", i)
    finally:
        ctx.close()


def test_wide_week_drag_chips_to_a_day(fresh_server, page_factory):
    """MTD-c71kld: at 1440x900 the calendar is seven columns. Drag an overdue chip to Saturday, an undated task
    from the folded No date tray onto a day, and two selected chips at once; a task opens as a dialog; the + in a
    day header adds a task due that day; Today's week strip takes a drop; a past day takes nothing."""
    server = fresh_server        # the No date tray lists every undated task: on the shared server it ran off the screen (MTD-z0tqz9)
    todo = server["todo"]
    sat, mon, tue = "2026-11-14", "2026-11-09", "2026-11-10"
    over = todo("add", "ZZ test wide over", "--due", "2026-11-05")["id"]
    nodate = todo("add", "ZZ test wide nodate")["id"]
    a = todo("add", "ZZ test wide sel a", "--due", mon)["id"]
    b = todo("add", "ZZ test wide sel b", "--due", mon)["id"]
    page = page_factory(1440, 900)

    def chip(title):
        return page.locator("[data-testid=cal-chip]").filter(has=page.get_by_text(title, exact=True))

    def col(day):
        return page.locator(f"[data-testid=cal-col][data-cal-day='{day}']")

    def drag(src, target, modifiers=()):
        s, t = src.bounding_box(), target.bounding_box()
        page.mouse.move(s["x"] + s["width"] / 2 + 10, s["y"] + s["height"] / 2)
        page.mouse.down()
        page.mouse.move(t["x"] + t["width"] / 2, t["y"] + 40, steps=12)
        page.mouse.up()

    page.goto(server["base"] + "/#/cal")
    page.get_by_test_id("cal-wide").wait_for()
    assert page.get_by_test_id("cal-col").count() == 7
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # an overdue chip to Saturday
    chip("ZZ test wide over").wait_for()
    drag(chip("ZZ test wide over"), col(sat))
    eventually(lambda: todo("show", over)["due"] == sat, "overdue chip moved to Saturday")
    col(sat).get_by_text("ZZ test wide over", exact=True).wait_for()

    # an undated task, from the folded No date tray
    page.get_by_test_id("cal-tray-nodate").get_by_role("button").first.click()
    drag(chip("ZZ test wide nodate"), col(tue))
    eventually(lambda: todo("show", nodate)["due"] == tue, "undated task got its first date")

    # two selected chips at once
    chip("ZZ test wide sel a").click(modifiers=["Control"])
    chip("ZZ test wide sel b").click(modifiers=["Control"])
    assert page.get_by_text("2 selected").count()
    drag(chip("ZZ test wide sel a"), col(sat))
    eventually(lambda: {todo("show", i)["due"] for i in (a, b)} == {sat}, "both selected chips moved")

    # a past day takes nothing: go to next week's Monday view and drag onto the (past) Sunday before today
    page.get_by_test_id("cal-prev").click()
    page.get_by_test_id("cal-wide").wait_for()
    assert not page.locator("[data-testid=cal-col][data-cal-day='2026-11-08'] [data-testid=cal-add]").count()
    page.get_by_test_id("cal-today").click()

    # + in a day header
    col(tue).get_by_test_id("cal-add").click()
    page.get_by_test_id("cal-add-input").fill("ZZ test wide added")
    page.get_by_test_id("cal-add-input").press("Enter")
    eventually(lambda: any(t["title"] == "ZZ test wide added" and t["due"] == tue for t in todo("list", "--all")["tasks"]), "+ added a task due that day")

    # a task opens in the right-hand pane, by width alone (UI 9: no dialogs); the week makes room for it
    chip("ZZ test wide added").click()
    task_page(page).wait_for()
    assert page.locator("aside").first.is_visible() and page.get_by_role("dialog").count() == 0
    page.keyboard.press("Escape")
    task_page(page).wait_for(state="detached")
    page.get_by_test_id("cal-wide").wait_for()

    # Today's week strip: a cell opens the calendar on that day and takes a drop
    page.goto(server["base"] + "/#/today")
    cell = page.locator("[data-testid=week-strip-day][data-drop-day='2026-11-12']")
    cell.wait_for()
    assert cell.get_attribute("href").endswith("d=2026-11-12")
    for x in (over, nodate, a, b):
        todo("archive", x)
    for t in todo("list", "--all")["tasks"]:
        if t["title"] == "ZZ test wide added":
            todo("archive", t["id"])


def test_engine_draws_view_records(server, page_factory):
    """MTD-8rladv (UI 5): one component draws a view record. Blocked: the count line from its named sections,
    a cap with "Show all" that puts the section in the address (uncapped, alone, with a way back); an empty
    view says what fills it and offers one action; the old Tasks?recent=1 address opens Recently added."""
    todo = server["todo"]
    gate = todo("add", "ZZ test eng gate")
    waits = [todo("add", f"ZZ test eng waits {c}", "--blocked-by", gate["id"], "--tag", "zzeng")["id"] for c in "abc"]
    later = todo("add", "ZZ test eng later", "--tag", "zzeng")["id"]
    todo("edit", later, "--hide-until", "2099-01-01")
    todo("view", "save", "blocked", "--sections", json.dumps(
        [{"name": "Blocked", "query": "is:blocked", "cap": 2}, {"name": "Snoozed", "query": "is:snoozed", "cap": 0}]))
    # by its name: `view save recent` made a new view called "recent" and left the built-in one listing every
    # captured task, so the empty state showed only if no earlier test had captured one (MTD-z0tqz9)
    todo("view", "save", "Recently added", "#zz-engine-matches-nothing")
    try:
        page = page_factory(1440, 900)
        page.goto(f"{server['base']}/#/blocked?q=%23zzeng")
        line = page.get_by_test_id("count-line")
        eventually(lambda: line.inner_text() == "3 blocked, 1 snoozed", "the count line from the sections")
        sec = page.locator("[data-testid=view-section][data-section=blocked]")
        eventually(lambda: sec.locator("[role=row]").count() == 2, "the record's cap (the saved one, after /api/views answers)")
        sec.get_by_test_id("show-all").click()
        eventually(lambda: "section=blocked" in page.url, "the focused section in the address")
        eventually(lambda: page.locator("[data-testid=view-section]").count() == 1, "that section alone")
        assert sec.locator("[role=row]").count() == 3
        assert line.inner_text() == "3 tasks"
        page.get_by_test_id("section-back").click()
        eventually(lambda: "section=" not in page.url, "back to the whole view")
        eventually(lambda: page.locator("[data-testid=view-section]").count() == 2, "both sections again")
        # an empty view: its text and one action (Add a task focuses the capture box)
        page.goto(f"{server['base']}/#/all?recent=1")
        page.locator("[data-view=recent]").wait_for()
        assert page.url.endswith("#/recent"), page.url   # the old address is Recently added
        page.get_by_test_id("view-empty").wait_for()
        assert "Nothing added in the last 14 days" in page.get_by_test_id("view-empty").inner_text()
        page.get_by_test_id("view-empty-action").click()
        eventually(lambda: page.evaluate("document.activeElement?.tagName") in ("INPUT", "TEXTAREA"), "the capture box")
    finally:
        todo("view", "reset", "blocked")
        todo("view", "reset", "recent")
        for x in [*waits, later, gate["id"]]:
            todo("archive", x)


def test_today_is_a_view_record(server, page_factory):
    """MTD-jsrznm (UI 7): Today is the `today` record on the engine at 412x915 and 1440x900: Important is capped at 5
    with Show all (its own page, a way back), a task is listed once, upkeep is one folded line at the end, an empty
    Due today still says so, the header counts come from the sections, the week strip is on the desktop only."""
    todo = server["todo"]
    imps = [todo("add", f"ZZ test today imp {i}", "--priority", "high")["id"] for i in range(7)]
    late = todo("add", "ZZ test today late", "--due", "2020-01-01")["id"]
    soon = todo("add", "ZZ test today soon", "--due", "+2d")["id"]
    soon2 = todo("add", "ZZ test today soon2", "--due", "+3d")["id"]
    coffee = todo("add", "ZZ test today coffee", "--due", "2020-01-01", "--tag", "upkeep")["id"]
    try:
        page = page_factory(412, 915, is_mobile=True, has_touch=True)
        page.goto(f"{server['base']}/#/today")
        sec = page.get_by_test_id("important-section")
        sec.wait_for()
        assert sec.locator("[role=row]").count() == 5
        assert page.locator("[data-view=today]").count() == 1 and page.locator("[data-testid=week-strip]").count() == 0
        over = page.locator("[data-section=overdue]")
        assert "ZZ test today late" in over.inner_text() and "ZZ test today coffee" not in over.inner_text()
        fold = page.get_by_test_id("upkeep-fold")
        assert "Upkeep" in fold.inner_text() and "ZZ test today coffee" not in fold.inner_text()
        fold.get_by_role("button").click()
        eventually(lambda: "ZZ test today coffee" in fold.inner_text(), "the upkeep line opens in place")
        assert page.get_by_role("heading", name="Due today").count() == 1   # drawn even when nothing is due
        assert page.locator("[data-testid=view-section], [data-testid=upkeep-fold]").last.get_attribute("data-testid") == "upkeep-fold"   # the fold is last
        assert page.get_by_test_id("next-day").count() >= 2   # the phone's Next up has a line per day
        # Show all: Important on its own page, uncapped, with a way back
        sec.get_by_test_id("show-all").click()
        eventually(lambda: "section=important" in page.url, "the section in the address")
        eventually(lambda: sec.locator("[role=row]").count() >= 7, "all the Important ones")
        assert page.get_by_test_id("today-everything").count() == 0
        page.get_by_test_id("section-back").click()
        eventually(lambda: sec.locator("[role=row]").count() == 5, "capped again")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        big = page_factory(1440, 900)
        big.goto(f"{server['base']}/#/today")
        big.get_by_test_id("week-strip").wait_for()
        assert big.get_by_test_id("today-week-link").count() == 0   # the declutter removed the "this week" link
        assert big.get_by_test_id("today-due").inner_text().strip().lstrip(",").strip().endswith("due")
    finally:
        for x in [*imps, late, soon, soon2, coffee]:
            todo("archive", x)


def test_tasks_is_a_view_record(server, page_factory):
    """MTD-nh17hc (UI 6): Tasks is a view record on the engine: grouped by list (a section per list), one count line,
    `#/tasks` is the same screen, Show done replaces the record's is:active, a snoozed task rests (Blocked has it)."""
    todo = server["todo"]
    ids = zz_list(todo, "zztk1", ["ZZ test tk open", "ZZ test tk done"]) + zz_list(todo, "zztk2", ["ZZ test tk other"])
    rest = todo("add", "ZZ test tk resting", "--list", "zztk1")["id"]
    todo("edit", rest, "--hide-until", "2099-01-01")
    todo("done", ids[1])
    try:
        page = page_factory(1440, 900)
        page.goto(server["base"] + "/#/tasks")
        page.locator("[data-view=tasks]").wait_for()
        row(page, "ZZ test tk open").wait_for()
        assert page.locator("[data-testid=view-section][data-section=zztk1] [role=row]").count() == 1
        assert page.locator("[data-testid=view-section][data-section=zztk2]").count() == 1   # one section per list
        assert row(page, "ZZ test tk done").count() == 0 and row(page, "ZZ test tk resting").count() == 0
        assert re.fullmatch(r"\d+ tasks?", page.get_by_test_id("count-line").inner_text())
        sheet_chip(page, "Show done")
        row(page, "ZZ test tk done").wait_for()
        sheet_chip(page, "Show done")
        eventually(lambda: row(page, "ZZ test tk done").count() == 0, "done hidden again")
        page.goto(server["base"] + "/#/calendar")
        eventually(lambda: page.evaluate("location.hash").startswith("#/cal"), "calendar alias")
        page.get_by_test_id("cal-strip").or_(page.get_by_test_id("layout-week")).first.wait_for()
    finally:
        for x in [*ids, rest]:
            todo("archive", x)


def _pin_names(page, testid):
    return [t.strip().split("\n")[-1] for t in page.get_by_test_id(testid).all_inner_texts()]


def test_navigation_is_generated_from_the_pins(server, page_factory):
    """UI 12: the phone bar (first four pins), the rail, the sidebar and the g chords all read the pinned
    views; dragging a pin in Browse changes all four; Browse opens from the title, the find button and a
    pull down; the old menu's eleven items are each somewhere."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/today")
    page.get_by_test_id("pin-bar").wait_for()
    names = lambda: [n.strip() for n in page.get_by_test_id("pin-bar").locator("a").all_inner_texts()]
    eventually(lambda: [n.split("\n")[-1] for n in names()] == ["Today", "Tasks", "Claude", "Chats"], "the shipped bar")
    assert page.get_by_label("Add").is_visible()

    # Browse from the title and a pull down (the find button now opens the find line); Escape closes it
    for opener in (lambda: page.get_by_test_id("title-browse").click(),):
        opener()
        page.get_by_test_id("browse").wait_for()
        shown = lambda: [re.sub(r"^\d*\s+", "", " ".join(t.split())) for t in page.get_by_test_id("browse-pin").all_inner_texts()]
        want = ["Today", "Tasks", "Claude", "Chats", "Calendar", "Ready", "Blocked", "Recently added", "History"]
        pins = shown()   # the sidebar's order (MTD-7ln4cv): the first five, then More (folded)
        assert len(pins) == 5 and all(p.startswith(n) for p, n in zip(pins, want)), pins
        page.get_by_test_id("browse-more-toggle").click()
        eventually(lambda: len(shown()) >= 9, "More opens")
        pins = shown()
        assert all(p.startswith(n) for p, n in zip(pins, want)), pins
        assert page.get_by_test_id("browse-bar-line").inner_text().strip() == "on the bar above"
        page.keyboard.press("Escape")
        page.get_by_test_id("browse").wait_for(state="hidden")
    page.evaluate("""() => {
        const el = document.getElementById('main-scroll');
        const t = (y) => new Touch({ identifier: 1, target: el, clientX: 200, clientY: y });
        el.dispatchEvent(new TouchEvent('touchstart', { touches: [t(200)], bubbles: true }));
        el.dispatchEvent(new TouchEvent('touchmove', { touches: [t(330)], bubbles: true }));
    }""")
    page.get_by_test_id("browse").wait_for()
    # narrowed as he types; Enter opens the first match
    page.get_by_placeholder("Find or go to…").fill("block")
    assert page.get_by_test_id("browse-pin").count() == 1
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile("#/blocked"))

    # the old menu's eleven items: each is in Browse, a pin, or the tools menu
    page.get_by_test_id("title-browse").click()
    seen = " | ".join(page.get_by_test_id("browse").inner_text().split("\n"))
    for word in ("Calendar", "Tasks", "Ready", "Blocked", "History", "Settings", "Commands", "Gestures and keys", "Chats"):
        assert word in seen, word
    page.keyboard.press("Escape")

    # dragging a pin in Browse: Claude to the front. The bar, the rail, the sidebar and the chords follow.
    try:
        page.get_by_test_id("title-browse").click()
        pin = lambda n: page.get_by_test_id("browse-pin").filter(has_text=n)
        pin("Today").wait_for()
        page.wait_for_timeout(500)   # the dialog's opening animation moves the rows
        saved = lambda: [v["name"] for v in todo("view", "list")["views"] if v["pinned"]][:2] == ["Claude", "Today"]
        for _ in range(3):   # HTML5 drag is timing-sensitive on a loaded machine
            pin("Claude").drag_to(pin("Today"))
            try:
                eventually(saved, "the new order is saved", timeout=8)
                break
            except AssertionError:
                if _ == 2: raise
        assert saved()
        page.keyboard.press("Escape")
        eventually(lambda: [n.split("\n")[-1] for n in names()] == ["Claude", "Today", "Tasks", "Chats"], "the bar follows")
        page.keyboard.press("g")
        page.get_by_test_id("chord-hint").wait_for()
        page.keyboard.press("1")
        page.wait_for_url(re.compile("#/claude"))

        tablet = page_factory(800, 1280)
        tablet.goto(server["base"] + "/#/today")
        tablet.get_by_test_id("pin-rail").wait_for()
        eventually(lambda: [n.split("\n")[-1] for n in _pin_names(tablet, "nav-pin")][:3] == ["Claude", "Today", "Tasks"], "the rail follows")
        desk = page_factory(1440, 900)
        desk.goto(server["base"] + "/#/today")
        desk.get_by_test_id("sidebar-pins").wait_for()
        eventually(lambda: [n.split("\n")[0] for n in desk.get_by_test_id("sidebar-pins").locator("a").all_inner_texts()][:2] == ["Claude", "Today"], "the sidebar follows")
        desk.keyboard.press("g")
        desk.keyboard.press("1")
        desk.wait_for_url(re.compile("#/claude"))
        desk.keyboard.press("g")
        desk.keyboard.press("t")
        desk.wait_for_url(re.compile("#/today"))
    finally:
        todo("view", "pin", "Today", "--position", "1")


def test_browse_mirrors_the_sidebar_and_the_tablet_rail_hides(server, page_factory):
    """MTD-7ln4cv (docs/design-declutter.md 4.4): phone Browse lists places in the sidebar's order, the first five
    pins and Projects, then the More, Lists and Tags folds, open or closed as the sidebar's (the same prefs);
    typing opens them all. The tablet rail hides with its button or `[`, and stays hidden after a reload."""
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/today")
    page.get_by_test_id("title-browse").click()
    page.get_by_test_id("browse").wait_for()
    order = page.evaluate("""() => [...document.querySelectorAll('[data-testid=browse-primary], [data-testid=browse-more],'
        + ' [data-testid=browse-lists], [data-testid=browse-tags]')].map((e) => e.dataset.testid)""")
    assert order[:3] == ["browse-primary", "browse-more", "browse-lists"], order
    primary = page.get_by_test_id("browse-primary")
    assert primary.get_by_test_id("browse-pin").count() == 5 and primary.get_by_test_id("browse-projects").is_visible()
    assert page.get_by_test_id("browse-view").count() == 0                      # More starts folded
    assert page.get_by_test_id("browse-list").count() > 0                       # Lists starts open
    assert page.get_by_test_id("browse-tag").count() == 0                       # Tags starts folded
    page.get_by_test_id("browse-lists-toggle").click()
    eventually(lambda: page.get_by_test_id("browse-list").count() == 0, "Lists folds")
    assert page.evaluate("localStorage.getItem('mtd.pref.side.lists')") == "0"  # the sidebar's own pref
    page.get_by_placeholder("Find or go to…").fill("inbox")                     # typing searches folded places too
    eventually(lambda: page.get_by_test_id("browse-list").count() >= 1, "a folded list is found")
    page.keyboard.press("Escape")
    page.reload()
    page.get_by_test_id("title-browse").click()
    page.get_by_test_id("browse").wait_for()
    assert page.get_by_test_id("browse-list").count() == 0                      # remembered

    tablet = page_factory(800, 1280)
    tablet.goto(server["base"] + "/#/today")
    tablet.get_by_test_id("pin-rail").wait_for()
    tablet.get_by_test_id("rail-fold").click()
    tablet.get_by_test_id("rail-show").wait_for()
    assert tablet.get_by_test_id("pin-rail").count() == 0
    eventually(lambda: _sidebar_folds(server["base"]) == {"tablet"}, "synced as pane:sidebar, scope tablet (F2)")
    tablet.reload()
    tablet.get_by_test_id("rail-show").wait_for()                               # stays hidden
    tablet.evaluate("document.activeElement && document.activeElement.blur()")
    tablet.keyboard.press("[")
    tablet.get_by_test_id("pin-rail").wait_for()
    tablet.keyboard.press("[")
    tablet.get_by_test_id("rail-show").wait_for()
    tablet.get_by_test_id("rail-show").click()
    tablet.get_by_test_id("pin-rail").wait_for()
    eventually(lambda: _sidebar_folds(server["base"]) == set(), "shown again on the server")


def _sidebar_folds(base):
    """The layout classes whose sidebar is folded: hidden `pane:sidebar` rows in ref_state (scope = layout class)."""
    with urllib.request.urlopen(base + "/api/refs?hidden=1", timeout=30) as r:
        return {x.get("scope", "") for x in json.loads(r.read())["refs"] if x["ref"] == "pane:sidebar"}


def test_sidebar_fold_is_synced_per_layout(server, page_factory):
    """MTD-s14ufr (docs/design-panes.md F2): `[` folds the desktop sidebar as `pane:sidebar` hidden in ref_state, scope
    'desktop', so another desktop-sized window (another device: no shared localStorage) opens folded and the first
    follows live when it unfolds, while the tablet's rail keeps its own scope. A device folded under the old
    per-device key `mtd.pref.side.folded` keeps its fold once, synced, and the key goes."""
    base = server["base"]
    desk = page_factory(1440, 900)
    desk.goto(base + "/#/today")
    desk.get_by_test_id("sidebar-pins").wait_for()
    desk.evaluate("document.activeElement && document.activeElement.blur()")
    desk.keyboard.press("[")
    desk.get_by_test_id("sidebar-folded").wait_for()
    eventually(lambda: _sidebar_folds(base) == {"desktop"}, "the desktop fold reaches the server")
    other = page_factory(1440, 900)
    other.goto(base + "/#/today")
    other.get_by_test_id("sidebar-folded").wait_for()                          # follows to another desktop
    tablet = page_factory(800, 1280)
    tablet.goto(base + "/#/today")
    tablet.get_by_test_id("pin-rail").wait_for()                               # the tablet is not touched
    other.get_by_test_id("sidebar-unfold").click()
    eventually(lambda: _sidebar_folds(base) == set(), "unfolded on the server")
    desk.get_by_test_id("sidebar-pins").wait_for()                             # live, from the refs event

    tablet.evaluate("localStorage.setItem('mtd.pref.side.folded', '1')")       # as an old build left it
    tablet.reload()
    tablet.get_by_test_id("rail-show").wait_for()
    eventually(lambda: _sidebar_folds(base) == {"tablet"}, "the old fold is carried over, for the tablet")
    assert tablet.evaluate("localStorage.getItem('mtd.pref.side.folded')") is None
    assert desk.get_by_test_id("sidebar-pins").is_visible()                   # the desktop keeps its own
    tablet.reload()
    tablet.get_by_test_id("rail-show").wait_for()                              # now from ref_state alone
    tablet.get_by_test_id("rail-show").click()
    tablet.get_by_test_id("pin-rail").wait_for()
    eventually(lambda: _sidebar_folds(base) == set(), "and back")


# --- UI 15b: Chat about anything (MTD-o673qf, docs/design-skimmable-output.md 2.3) --------------------------

SELECT_TEXT = """(el, t) => {
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const i = n.data.indexOf(t);
    if (i < 0) continue;
    const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + t.length);
    const s = getSelection(); s.removeAllRanges(); s.addRange(r);
    return true;
  }
  return false;
}"""


def _unfocus(page):
    page.evaluate("document.activeElement && document.activeElement.blur()")


def test_chat_about_a_view(server, page_factory):
    """Shift+C on a list with nothing chosen starts a chat about the view: its name, its filter and the ids it
    shows go on the chat (chat.view) and into its prompt; the palette offers the same."""
    todo = server["todo"]
    a = todo("add", "ZZ test 15b alpha", "--tag", "zz15b")
    b = todo("add", "ZZ test 15b beta", "--tag", "zz15b")
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?q=%23zz15b")
    page.locator(f"[data-task=\"{b['id']}\"]").first.wait_for()
    _unfocus(page)
    page.keyboard.press("Shift+C")
    card = page.get_by_test_id("chat-about-view")
    card.wait_for()
    assert "#zz15b" in card.get_by_test_id("chat-about-view-query").inner_text()
    assert card.get_by_test_id("chat-about-view-count").inner_text() == "2 items shown"
    page.get_by_label("Reply", exact=True).fill("ZZ test 15b which first?")
    page.get_by_label("Reply", exact=True).press("Enter")
    chat = eventually(lambda: todo("show", "ZZ test 15b which first?"), "the view chat")
    assert chat["chat"]["view"]["query"].endswith("#zz15b") and sorted(chat["chat"]["view"]["ids"]) == sorted([a["id"], b["id"]])
    todo("archive", chat["id"])
    # the palette: Chat with Claude about the list
    page.goto(server["base"] + "/#/all?q=%23zz15b")
    page.locator(f"[data-task=\"{a['id']}\"]").first.wait_for()
    _unfocus(page)
    page.keyboard.press("Control+k")
    page.get_by_test_id("palette-chat-view").click()
    page.get_by_test_id("chat-about-view").wait_for()
    for t in (a, b):
        todo("archive", t["id"])


def test_chat_about_a_selection_and_any_row(server, page_factory):
    """Selecting text in an item's frame offers Chat about this with the text quoted (a button beside it on a
    phone, Shift+C on a desktop): the task's inline chat turns on with the text as the next message's quote
    (design-panes F10); Shift+C on a row's cursor is about that row, whatever its kind."""
    todo = server["todo"]
    t = todo("add", "ZZ test 15b tiles", "--notes", "Pick the blue tiles. Grout is grey.")
    job = todo("add", "ZZ test 15b job", "--assign", "claude")
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(f"{server['base']}/#/all/t/{t['id']}")
    notes = page.get_by_test_id("notes")
    notes.wait_for()
    assert page.get_by_test_id("selection-chat").count() == 0
    assert notes.evaluate(SELECT_TEXT, "blue tiles")
    page.get_by_test_id("selection-chat").click()
    quote = page.get_by_test_id("chat-quote")
    quote.wait_for()
    assert quote.inner_text() == "blue tiles" and page.get_by_test_id("chat-mode").is_visible()
    assert f"/t/{t['id']}" in page.url and "#/chat" not in page.url
    box = page.get_by_label("Reply", exact=True)
    box.fill("ZZ test 15b which blue?")
    box.press("Enter")
    chat = eventually(lambda: todo("show", "ZZ test 15b which blue?"), "the chat")
    assert chat["chat"]["about"] == t["id"] and chat["chat"]["quote"] == "blue tiles"
    eventually(lambda: page.get_by_test_id("chat-quote").count() == 0, "the quote gone with the message")
    page.get_by_test_id("task-chats").get_by_test_id("chat-alex-quote").first.wait_for()

    desk = page_factory(1440, 900)
    desk.goto(f"{server['base']}/#/all/t/{t['id']}")
    notes = desk.get_by_test_id("notes")
    notes.wait_for()
    assert notes.evaluate(SELECT_TEXT, "Grout is grey")
    _unfocus(desk)
    desk.keyboard.press("Shift+C")
    desk.get_by_test_id("chat-quote").wait_for()
    assert desk.get_by_test_id("chat-quote").inner_text() == "Grout is grey"
    # the next message continues the chat, quoting it (POST /reply's quote)
    box = desk.get_by_label("Reply", exact=True)
    box.fill("ZZ test 15b and the grout?")
    box.press("Enter")
    thread = desk.get_by_test_id("task-chat")
    eventually(lambda: "Grout is grey" in " ".join(thread.get_by_test_id("chat-alex-quote").all_inner_texts()), "the quoted reply")
    # a Claude task's row, from the list's cursor: about it, nothing quoted
    desk.goto(f"{server['base']}/#/all?q=%22ZZ%20test%2015b%20job%22")
    desk.locator(f"[data-task=\"{job['id']}\"]").first.wait_for()
    _unfocus(desk)
    desk.keyboard.press("j")
    desk.keyboard.press("Shift+C")
    # a plain row's chat opens in the task (docs/design-panes.md 7.2), with nothing quoted
    desk.get_by_test_id("chat-mode").wait_for()
    assert f"/t/{job['id']}" in desk.url and desk.get_by_test_id("chat-about-card").count() == 0
    for x in (t, job, chat):
        todo("archive", x["id"])


def _tasks_of(data):
    return data["tasks"] if isinstance(data, dict) else data


def test_chat_about_a_ticket(fresh_server, page_factory):
    """A ticket's pane has Chat about this (the bar's button and Shift+C), and a selection in it is quoted."""
    from magictodo import pebble
    if not Path(pebble.pb_bin()).exists():
        pytest.skip("pb is not installed")
    server = fresh_server
    proj = server["tmp"] / "life" / "area" / "zz15bproj"
    proj.mkdir(parents=True)
    work = pebble.run_pb(proj, "create", "Build the widget shelf", "--description", "Read plan.md before the shelf.")["id"]
    base = server["base"]
    import urllib.request

    def api(method, path, body=None):
        req = urllib.request.Request(base + "/api" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    api("PUT", "/pebble/settings", {"extra": [str(proj)]})
    for _ in range(300):
        v = api("GET", "/pebble")
        if not v["refreshing"] and any(p["key"] == "zz15bproj" and p["loaded"] for p in v["projects"]):
            break
        time.sleep(0.1)
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/claude?pt=zz15bproj:{work}")
    pane = page.locator(f"[data-testid=ticket-pane][data-ticket=\"{work}\"]")
    pane.get_by_test_id("ask-body").wait_for(timeout=15000)
    # the bar's button: the pane's composer chats about the ticket, in place (design-panes F10)
    pane.get_by_test_id("ticket-chat").click()
    pane.get_by_test_id("chat-mode").wait_for()
    assert "Chat about this ticket" in pane.get_by_test_id("chat-mode").inner_text() and "#/chat" not in page.url
    pane.get_by_test_id("chat-mode-off").click()
    assert pane.get_by_test_id("composer").count() == 0     # a plain ticket has no box otherwise
    # a selection and Shift+C: chat mode with the text as the quote
    assert pane.get_by_test_id("ask-body").evaluate(SELECT_TEXT, "plan.md")
    _unfocus(page)
    page.keyboard.press("Shift+C")
    pane.get_by_test_id("chat-quote").wait_for()
    assert pane.get_by_test_id("chat-quote").inner_text() == "plan.md"
    box = pane.get_by_label("Reply", exact=True)
    assert box.get_attribute("placeholder") == "Ask Claude about this ticket…"
    box.fill("ZZ test 15b what is in it?")
    box.press("Enter")
    chats = pane.get_by_test_id("task-chats")
    chats.wait_for()
    assert "what is in it?" in chats.inner_text() and "#/chat" not in page.url
    for _ in range(100):
        made = [t for t in _tasks_of(api("GET", "/tasks")) if ((t.get("chat") or {}).get("ticket") or {}).get("id") == work]
        if made:
            break
        time.sleep(0.1)
    assert len(made) == 1 and made[0]["chat"]["quote"] == "plan.md" and made[0]["chat"]["ticket"]["title"] == "Build the widget shelf"
    # a second message continues the same chat
    box.fill("ZZ test 15b and then?")
    for _ in range(100):   # the box ignores Enter while the first message is still on its way
        if box.input_value():
            box.press("Enter")
        if "and then?" in chats.inner_text():
            break
        time.sleep(0.1)
    assert "and then?" in chats.inner_text()
    assert len([t for t in _tasks_of(api("GET", "/tasks")) if ((t.get("chat") or {}).get("ticket") or {}).get("id") == work]) == 1
    # todo jxsx: chat mode outlives the pane being re-drawn (reload), until "x" ends it
    page.reload()
    page.locator(f"[data-testid=ticket-pane][data-ticket=\"{work}\"]").get_by_test_id("chat-mode").wait_for(timeout=15000)
    page.locator(f"[data-testid=ticket-pane][data-ticket=\"{work}\"]").get_by_test_id("chat-mode-off").click()
    page.reload()
    pane = page.locator(f"[data-testid=ticket-pane][data-ticket=\"{work}\"]")
    pane.get_by_test_id("ask-body").wait_for(timeout=15000)
    assert pane.get_by_test_id("chat-mode").count() == 0
    # nothing stored (a fresh tab) and the chat was just used: the pane opens in chat mode (chatModeAtOpen)
    fresh = page_factory(1440, 900)
    fresh.goto(f"{base}/#/claude?pt=zz15bproj:{work}")
    fresh.locator(f"[data-testid=ticket-pane][data-ticket=\"{work}\"]").get_by_test_id("chat-mode").wait_for(timeout=15000)


def test_add_inherits_the_view_on_a_phone(server, page_factory):
    """UI 16: the sheet opens with the view's filing terms; who: never comes along; one tap removes a chip."""
    todo = server["todo"]
    page = page_factory(412, 915, is_mobile=True, has_touch=True)
    page.goto(server["base"] + "/#/all?q=" + quote("who:me list:house #cleaning #zzkeep p:high due:today"))
    new_task_box(page).fill("zz test inherit phone")
    chips = page.get_by_test_id("capture-chips")
    assert "House" in chips.inner_text()                                      # the List chip, preset
    assert page.get_by_role("button", name="Today", exact=True).last.get_attribute("aria-pressed") == "true"
    assert page.get_by_test_id("chip-important").get_attribute("aria-pressed") == "true"
    assert sorted(chips.get_by_test_id("capture-chip").evaluate_all("es => es.map(e => e.dataset.chip)")) == ["#cleaning", "#zzkeep"]
    assert "who" not in chips.inner_text().lower() and "me" not in chips.inner_text().split()
    chips.locator("[data-chip='#zzkeep']").click()                           # one tap removes it
    assert chips.locator("[data-chip='#zzkeep']").count() == 0
    send_add(page)
    t = eventually(lambda: todo("show", "zz test inherit phone"), "the task")
    assert t["list"] == "house" and t["tags"] == ["cleaning"] and t["priority"] == "high" and t["due"] == TODAY
    assert not t.get("assignee") and t["capture"]["text"] == "zz test inherit phone"
    todo("archive", t["id"])


def test_add_inherits_the_view_and_reads_typed_terms_on_desktop(server, page_factory):
    """UI 16 + 7.2 (default yes): the bar shows the view's chips; explicit typed terms become chips and leave the
    title, the capture record keeps the line as typed; removing a typed chip leaves the word in the title."""
    todo = server["todo"]
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/all?q=" + quote("who:me list:errands p:low -#upkeep"))
    box = page.get_by_label("Add a task")
    box.click()
    chips = page.get_by_test_id("capture-chips")
    assert chips.get_by_test_id("capture-chip").evaluate_all("es => es.map(e => e.dataset.chip)") == ["list:errands", "p:low"]
    box.press_sequentially("zz test typed bar #zzfix due:tomorrow every:3w and #zzword")
    typed = chips.locator("[data-typed]")
    assert typed.evaluate_all("es => es.map(e => e.dataset.chip)") == ["#zzfix", "due:tomorrow", "every:3w", "#zzword"]
    chips.locator("[data-chip='#zzword']").click()                           # keep it as a word
    chips.locator("[data-chip='p:low']").click()                             # and drop the view's priority
    box.press("Enter")
    t = eventually(lambda: todo("show", "zz test typed bar and #zzword"), "the typed task")
    assert t["list"] == "errands" and t["tags"] == ["zzfix"] and not t.get("priority")
    assert t["due"] == "2026-11-10" and t["repeat"]["every"]
    assert t["capture"]["text"] == "zz test typed bar #zzfix due:tomorrow every:3w and #zzword"
    todo("archive", t["id"])
    # the removed view chip stays removed in this view; the view's list is still there for the next one
    box.click()
    assert chips.get_by_test_id("capture-chip").evaluate_all("es => es.map(e => e.dataset.chip)") == ["list:errands"]
    # a Claude job from a plain view: nothing inherited, a term-only line is saved whole
    page.goto(server["base"] + "/#/today")
    box.click()
    box.fill("#zzonly")
    assert page.get_by_test_id("capture-chips").count() == 0
    page.get_by_test_id("send-add").click()
    t = eventually(lambda: todo("show", "#zzonly"), "the term-only task")
    assert t["title"] == "#zzonly" and t["tags"] == []
    todo("archive", t["id"])


def test_coordinator_review_in_app(server, page_factory):
    """MTD-hw6kd1: the coordinator's review steps are a line of their own in the conversation (not Claude's
    words, never the run's live line), the send-back turn starts "Continuing after review", and Settings
    has the review, sizing and follow-through switches; a hand-set coord_intake=split shows as on."""
    from magictodo.server import SETTINGS_TTL
    todo = server["todo"]
    t = todo("add", "ZZ test reviewed job", "--assign", "claude")
    run = FakeRun(server, t["id"], t["title"])
    run.start()
    run.text("Did step 1 of 2.")
    rev = lambda **o: {"verdict": "accept", "reason": "", "message": "", "shadow": False, "round": 1, "model": "haiku", **o}
    run.step("text", "Review: sent back. Do step 2.", {"review": rev(verdict="send_back", reason="Step 2 was skipped",
                                                                     message="Do step 2, then finish.")})
    run.step("start", "Continuing after review", {"after_review": 1, "model": "haiku", "cwd": str(run.cwd)})
    run.text("Did step 2 as well.")
    run.step("text", "Review: accepted. Both steps done.", {"review": rev(reason="Both steps done.", round=2)})
    page = page_factory(1440, 900)
    page.goto(server["base"] + "/#/claude")
    card = page.locator("[data-task=\"%s\"][data-status=running]" % t["id"])
    card.locator("[data-testid=row-message]", has_text="Did step 2 as well.").wait_for()   # not the review
    card.click()
    conv = task_page(page).get_by_test_id("conversation")
    sent = conv.get_by_test_id("chat-review").filter(has_text="Sent back: Step 2 was skipped")
    sent.wait_for()
    assert "To Claude: Do step 2, then finish." in sent.inner_text()
    assert sent.get_by_test_id("review").get_attribute("data-tone") == "claude"
    conv.get_by_test_id("chat-review").filter(has_text="Accepted: Both steps done.").wait_for()
    assert conv.get_by_test_id("chat-claude").filter(has_text="Review:").count() == 0

    cfg = server["tmp"] / "dispatch.json"
    page.goto(server["base"] + "/#/settings")
    review = page.get_by_role("switch", name="Review Claude's results before ticking them")
    review.wait_for()
    assert review.get_attribute("aria-checked") == "true"          # default on
    intake = page.get_by_role("switch", name="Size new tasks (small ones run on Sonnet)")
    assert intake.get_attribute("aria-checked") == "false"         # default off
    review.click()
    eventually(lambda: cfg.exists() and json.loads(cfg.read_text()).get("coord_review") == "off", "coord_review off saved")
    cfg.write_text(json.dumps({**json.loads(cfg.read_text()), "coord_intake": "split"}))
    time.sleep(SETTINGS_TTL + 0.2)
    page.reload()
    page.get_by_role("switch", name="Size new tasks (small ones run on Sonnet)").wait_for()
    assert page.get_by_role("switch", name="Size new tasks (small ones run on Sonnet)").get_attribute("aria-checked") == "true"   # split shows as on
    page.get_by_text("may also be split").wait_for()
    assert json.loads(cfg.read_text())["coord_intake"] == "split"   # and nothing rewrote it
    follow = page.get_by_role("switch", name="Follow up answered Ask Alex tickets")   # MTD-t7svgo
    assert follow.get_attribute("aria-checked") == "true"          # default on (the server's own DEFAULTS)
    follow.click()
    eventually(lambda: json.loads(cfg.read_text()).get("coord_followup") == "off", "coord_followup off saved")
    todo("done", t["id"])


# Look (design-ground-up-ui.md 4.11, UI 19 MTD-mbpuwu). The hues and the places colour may appear; everything
# else on screen is grey. web2/tests/look.test.ts checks the sources (case, dots, mono, cards); this checks pixels.
LOOK_HUES = {"accent": (200, 241, 105), "late": (255, 122, 102), "today": (255, 198, 92), "claude": (184, 164, 255), "repeat": (124, 198, 255)}
LOOK_VIEWS = ("#/today", "#/all", "#/claude", "#/claude?seg=finished", "#/ready", "#/blocked", "#/recent", "#/cal",
              "#/cal?v=month", "#/chat", "#/files", "#/history", "#/settings", "#/search")
# Where colour belongs: the glyph column, the when slot, the one primary button; plus focus, selection, switches,
# links in notes and the live dot. A colour outside these is a finding.
LOOK_ALLOWED = ", ".join((
    "[data-testid=status-glyph]", "[role=checkbox]", "[data-testid=unread-dot]", "[data-testid=row-when]",
    "[data-slot=glyph]", "[data-glyph]", "[data-when]", "[data-primary]", "[role=switch]", ".prose-mtd a", "[data-conn]",
    "svg",  # an icon in a row's leading slot is its glyph; icons elsewhere are checked through their text colour
))
LOOK_JS = """([hues, allowed]) => {
  const cv = document.createElement('canvas').getContext('2d');
  const rgb = (c) => { cv.clearRect(0, 0, 1, 1); cv.fillStyle = '#000'; cv.fillStyle = c; cv.fillRect(0, 0, 1, 1);
    const d = cv.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3]]; };
  const hueOf = (c) => { if (!c || c === 'transparent') return null; const [r, g, b, a] = rgb(c); if (a < 40) return null;
    for (const [n, h] of Object.entries(hues)) if (Math.abs(h[0] - r) + Math.abs(h[1] - g) + Math.abs(h[2] - b) < 40) return n;
    return null; };
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.bottom < 0 || r.top > innerHeight) continue;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || +s.opacity === 0) continue;
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    const text = own ? [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join('').trim() : '';
    if (own && s.textTransform === 'uppercase') out.push(['uppercase', text]);
    if (own && /\\s[·•]\\s|^[·•]$/.test(text)) out.push(['dot', text]);
    if (el.closest(allowed)) continue;
    if (r.width <= 10 && r.height <= 10) continue;  // a status dot is a glyph
    const fg = own && hueOf(s.color), bg = hueOf(s.backgroundColor), bd = +s.borderTopWidth > 0 && hueOf(s.borderTopColor);
    if (fg) out.push(['colour ' + fg, text.slice(0, 40)]);
    if (bg && el.tagName !== 'BUTTON') out.push(['fill ' + bg, (el.textContent || el.getAttribute('aria-label') || el.className).slice(0, 40)]);
    if (bd) out.push(['border ' + bd, (el.textContent || el.className).slice(0, 40)]);
  }
  return out;
}"""


def test_look_colour_only_in_glyph_when_and_primary(server, page_factory):
    """UI 19: sentence case, no dot joins, and colour only in the glyph column, the when slot and the primary button,
    on every view at the phone and desktop widths."""
    todo = server["todo"]
    todo("add", "ZZ test look late", "--due", "2026-11-06")
    todo("add", "ZZ test look claude", "--assign", "claude")
    found = {}
    for w, h, kw in ((412, 915, dict(is_mobile=True, has_touch=True)), (1440, 900, {})):
        page = page_factory(w, h, **kw)
        for v in LOOK_VIEWS:
            page.goto(server["base"] + "/" + v)
            page.locator("[role=row], [data-testid=task-page], h1, h2").first.wait_for()
            page.wait_for_timeout(300)
            for kind, text in page.evaluate(LOOK_JS, [LOOK_HUES, LOOK_ALLOWED]):
                found.setdefault(f"{w} {v} {kind}", set()).add(text)
    for t in ("ZZ test look late", "ZZ test look claude"):
        todo("archive", t)
    assert not found, "\n".join(f"{k}: {sorted(v)[:4]}" for k, v in sorted(found.items()))


def test_look_focus_ring_and_reduced_motion(server, page_factory):
    """UI 19: every control Tab reaches shows a focus ring, and with reduced motion nothing animates longer than 1 ms."""
    missing = {}
    page = page_factory(1440, 900, reduced_motion="reduce")
    for v in LOOK_VIEWS:
        page.goto(server["base"] + "/" + v)
        page.locator("[role=row], [data-testid=task-page], h1, h2").first.wait_for()
        for _ in range(12):
            page.keyboard.press("Tab")
            page.wait_for_timeout(30)  # reduced motion still runs 1 ms transitions
            ring = page.evaluate("""() => { const el = document.activeElement; if (!el || el === document.body) return 'none';
              const ring = (e) => { const s = getComputedStyle(e); return (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || s.boxShadow !== 'none'; };
              // A text field shows focus on its box (focus-within: a brighter border or a glow), not on itself;
              // a control that draws its own mark (the resizer's bar) says so with data-focus-mark.
              const box = (e) => { const s = getComputedStyle(e); return s.boxShadow !== 'none'
                || (parseFloat(s.borderTopWidth) > 0 && !['rgb(28, 28, 33)', 'rgba(0, 0, 0, 0)'].includes(s.borderTopColor)); };
              let ok = ring(el) || el.hasAttribute('data-focus-mark');
              if (!ok && el.matches('input, textarea, [contenteditable]'))
                for (let a = el.parentElement, i = 0; a && i < 4 && !ok; a = a.parentElement, i++) ok = box(a);
              return ok ? '' : (el.getAttribute('aria-label') || el.textContent || el.tagName).trim().slice(0, 40); }""")
            if ring and ring != "none":
                missing.setdefault(v, set()).add(ring)
        slow = page.evaluate("""() => document.getAnimations().map((a) => a.effect && a.effect.getTiming())
            .filter((t) => t && typeof t.duration === 'number' && t.duration > 1).length""")
        if slow:
            missing.setdefault(v, set()).add(f"{slow} animations longer than 1 ms")
    assert not missing, "\n".join(f"{k}: {sorted(s)}" for k, s in sorted(missing.items()))


def test_lists_and_projects_as_one(server, page_factory):
    """UI 20 (MTD-mw94ha): a list with a folder is a project. Claude's work in a project's folder and in no list is
    grouped under that project's list on Tasks, shows it on its row, the sidebar lists it, `project:` finds the same
    as `list:`, and Move… offers the project (with its folder) to a chore. No stored data changes."""
    from magictodo import pebble
    if not Path(pebble.pb_bin()).exists():
        pytest.skip("pb is not installed")
    todo, base = server["todo"], server["base"]
    proj = server["tmp"] / "life" / "area" / "zzlists"
    proj.mkdir(parents=True)
    pebble.run_pb(proj, "create", "A ticket so the project has one")

    def api(method, path, body=None):
        import urllib.request
        req = urllib.request.Request(base + "/api" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    api("PUT", "/pebble/settings", {"extra": [str(proj)]})
    eventually(lambda: any(p["key"] == "zzlists" for p in api("GET", "/pebble")["projects"]), "the project to be indexed")
    work = todo("add", "ZZ test lists claude work", "--assign", "claude", "--cwd", str(proj))
    chore = todo("add", "ZZ test lists chore")
    try:
        assert todo("show", work["id"])["list"] is None           # derived, not stored
        assert [r["id"] for r in todo("list", "-f", "list:zzlists")["tasks"]] == [work["id"]]
        assert [r["id"] for r in todo("list", "-f", "project:zzlists")["tasks"]] == [work["id"]]
        page = page_factory(1440, 900)
        page.goto(base + "/#/all")
        def in_group(group, title):
            return page.locator(f"[data-list-group={group}] [role=row]").filter(has=page.get_by_text(title, exact=True)).count()
        eventually(lambda: in_group("zzlists", "ZZ test lists claude work") == 1, "Claude's work under its project's list")
        assert in_group("inbox", "ZZ test lists claude work") == 0 and in_group("inbox", "ZZ test lists chore") == 1
        # the sidebar's Lists (the folder tree, todo 84aj): area > zzlists, both counting Claude's work
        area = page.locator("[data-testid=sidebar-node][data-node=area]")
        assert re.fullmatch(r"area\s*1", area.locator("> div a").inner_text().strip())
        area.locator("> div [data-testid=sidebar-node-fold]").click()
        node = page.locator("[data-testid=sidebar-node][data-node='area/zzlists'] a")
        assert re.fullmatch(r"zzlists\s*1", node.inner_text().strip())
        assert "list%3Azzlists" in node.get_attribute("href")         # a leaf project opens as its list
        # Move… offers the project, folder shown; choosing it files the chore there
        row(page, "ZZ test lists chore").click()
        task_page(page).wait_for()
        page.keyboard.press("m")
        opt = page.locator(f"[role=option][data-folder='{proj}']")
        opt.wait_for()
        assert "area/zzlists" in opt.inner_text()
        opt.click()
        eventually(lambda: todo("show", chore["id"])["list"] == "zzlists", "the chore moved to the project's list")
        assert todo("show", work["id"])["list"] is None and todo("show", work["id"])["assignee_cwd"] == str(proj)
    finally:
        todo("archive", work["id"])
        todo("archive", chore["id"])
        api("PUT", "/pebble/settings", {"extra": [], "hidden": []})


def test_one_markdown_viewer_docs_links_raw_outline(seeded, page_factory):
    """MTD-aztc61: a project's doc opens over any screen (?doc=), with an outline once long and a Raw toggle;
    links between docs and `docs/x.md` in code open the next doc, Back returns; a task's notes link its project's
    docs; Projects lists a project's docs."""
    page = page_factory(1440, 900)
    page.goto(seeded["base"] + "/#/projects?doc=magic-todo%3Adocs%2Fdesign.md")
    sheet = page.get_by_test_id("doc-route")
    sheet.locator("table").wait_for()
    assert sheet.get_by_test_id("doc-outline").locator("button").count() == 5
    sheet.get_by_role("link", name="README").click()
    sheet.get_by_role("heading", name="Magic to-do").wait_for()
    assert "doc=magic-todo%3AREADME.md" in page.url
    page.go_back()
    sheet.locator("table").wait_for()
    sheet.locator("a[data-doc='magic-todo:docs/plan.md']").click()
    sheet.get_by_role("heading", name="The v1 plan").wait_for()
    page.go_back()
    sheet.locator("table").wait_for()
    sheet.get_by_test_id("doc-raw-toggle").click()
    assert sheet.get_by_test_id("doc-raw").inner_text().startswith("# Design: the one Markdown viewer")
    page.keyboard.press("Escape")
    sheet.wait_for(state="detached")
    assert "doc=" not in page.url

    # a path outside the project is refused by the server, and the sheet says why
    page.goto(seeded["base"] + "/#/projects?doc=magic-todo%3Adocs%2Fnope.md")
    sheet.get_by_text("no file docs/nope.md").wait_for()
    page.keyboard.press("Escape")

    # Projects: the project's docs, each opening in the viewer
    proj = page.locator("[data-testid=project-row]").filter(has=page.locator("span", has_text="magic-todo")).first
    proj.locator("button").first.click()
    proj.get_by_test_id("project-details-toggle").click()   # docs are behind Details (MTD-r2d57p)
    docs = proj.get_by_test_id("project-docs")
    docs.locator("[data-doc='magic-todo:README.md']").wait_for()
    docs.locator("[data-doc='magic-todo:docs/design.md']").click()
    sheet.locator("table").wait_for()
    page.keyboard.press("Escape")

    # a task working in the project: `docs/plan.md` in its notes opens that doc (phone: the sheet fills the screen)
    life = Path(seeded["env"]["MAGICTODO_LIFE"])
    t = seeded_todo(seeded, "add", "ZZ test doc link in notes", "--assign", "claude", "--cwd", str(life / "personal" / "magic-todo"),
                    "--notes", "The plan is in `docs/plan.md`.")
    phone = page_factory(412, 915, is_mobile=True, has_touch=True)
    phone.goto(f"{seeded['base']}/#/all/t/{t['id']}")
    phone.locator("[data-testid=what-you-asked] summary").click()   # a job folds its notes under What you asked
    phone.locator("[data-testid=notes] a[data-doc='magic-todo:docs/plan.md']").click()
    phone.get_by_test_id("doc-route").get_by_role("heading", name="The v1 plan").wait_for()
    seeded_todo(seeded, "archive", t["id"])


def test_project_page_leads_with_its_state(seeded, page_factory):
    """MTD-r2d57p: a project's page opens on its State doc (the one Markdown viewer), then Right now (running and
    queued jobs, Ask Alex tickets), the rest behind Details, and its tickets and jobs after; the Projects screen
    opens a project on the same State, with a link to the page."""
    page = page_factory(1440, 900)
    page.goto(seeded["base"] + "/#/claude?project=magic-todo")
    state = page.get_by_test_id("project-state")
    state.get_by_role("heading", name="Works now").wait_for()
    assert "written" in state.get_by_test_id("project-state-when").inner_text()
    now = page.get_by_test_id("project-inflight")
    now.get_by_test_id("inflight-ask").first.wait_for()
    assert now.get_by_test_id("inflight-ask").count() == 2               # the seed's two Ask Alex tickets
    assert "Ask Alex" not in now.inner_text()
    assert now.get_by_test_id("inflight-queued").count() == 1
    # the State comes first: above Right now, the find line and the tickets
    top = lambda loc: loc.first.bounding_box()["y"]
    page.get_by_test_id("project-tickets").wait_for()
    assert top(state) < top(now) < top(page.get_by_test_id("project-tickets"))
    assert top(now) < top(page.locator("[data-testid=view] input").first)
    # Details: closed, then the docs and where the State came from
    details = page.get_by_test_id("project-details")
    assert details.get_by_test_id("project-details-body").count() == 0
    details.get_by_test_id("project-details-toggle").click()
    details.get_by_test_id("project-docs").locator("[data-doc='magic-todo:README.md']").wait_for()
    assert "Written" in details.get_by_test_id("project-state-meta").inner_text()
    # an Ask Alex line opens the ticket in the detail frame
    now.get_by_test_id("inflight-ask").first.locator("button").click()
    eventually(lambda: "pt=magic-todo" in page.evaluate("location.hash"), "the ask to open in the detail frame")

    # Projects: a project opens on its State; Open project page goes to the page above
    page.goto(seeded["base"] + "/#/projects")
    proj = page.locator("[data-testid=project-row]").filter(has=page.locator("span", has_text="magic-todo")).first
    proj.locator("button").first.click()
    proj.get_by_test_id("project-state").get_by_role("heading", name="Works now").wait_for()
    assert proj.get_by_test_id("project-details-body").count() == 0
    proj.get_by_test_id("project-open-page").click()
    eventually(lambda: "project%3Amagic-todo" in page.evaluate("location.hash") or "project:magic-todo" in page.evaluate("location.hash"),
               "the project page")
    page.get_by_test_id("project-front").wait_for()


def test_same_list_header_on_projects_chats_and_tickets(server, seeded, page_factory):
    """MTD-i3hy0d: Projects, Chats and the System ticket list have the header every list has (Sort, Find,
    Filter): Find opens the shared find line, Filter its sheet of quick terms, and the terms of lib/items.ts
    (is:running, is:archived, p:high...) narrow the list; the find line's text is in the address."""
    from magictodo import pebble
    # Projects (the seeded data has the magic-todo project)
    page = page_factory(1440, 900)
    page.goto(seeded["base"] + "/#/projects")
    page.get_by_test_id("project-row").first.wait_for()
    n = page.get_by_test_id("project-row").count()
    for tid in ("projects-sort", "find-open", "filter-open"):
        page.get_by_test_id(tid).wait_for()
    assert page.get_by_test_id("find-input").count() == 0          # the find line waits for Find
    page.get_by_test_id("find-open").click()
    page.wait_for_function("document.activeElement?.dataset.testid === 'find-input'")
    page.keyboard.type("magic-todo")
    page.wait_for_function("location.hash.includes('q=magic-todo')")
    page.locator("[data-testid=project-row][data-project$='magic-todo']").wait_for()
    page.get_by_test_id("find-input").fill("qqzx no such project")
    page.get_by_test_id("filter-empty").wait_for()
    page.get_by_test_id("find-input").fill("")
    eventually(lambda: page.get_by_test_id("project-row").count() == n, "every project back")
    page.get_by_test_id("filter-open").click()
    page.get_by_role("button", name="Running", exact=True).click()   # a quick chip: the same term as typing it
    page.wait_for_function("decodeURIComponent(location.hash).includes('is:running')")
    page.keyboard.press("Escape")
    page.get_by_test_id("projects-sort").click()
    page.locator("[data-sort-key=name]").click()
    eventually(lambda: page.get_by_test_id("projects-sort").get_attribute("data-sort") == "name", "the sort to change")
    page.evaluate("localStorage.removeItem('mtd.projects.sort')")

    # Chats: an archived chat shows only through the filter
    todo = server["todo"]
    a = todo("chat", "ZZ test hdr chat about otters")["id"]
    b = todo("chat", "ZZ test hdr chat about beavers")["id"]
    todo("archive", b)
    page.goto(server["base"] + "/#/chat")
    page.get_by_test_id("chat-row").filter(has_text="hdr chat about otters").wait_for()
    assert page.get_by_test_id("chat-row").filter(has_text="beavers").count() == 0
    for tid in ("sort-menu", "find-open", "filter-open"):
        page.get_by_test_id(tid).wait_for()
    page.get_by_test_id("filter-open").click()
    page.get_by_role("button", name="Archived", exact=True).click()
    page.wait_for_function("decodeURIComponent(location.hash).includes('is:archived')")
    page.keyboard.press("Escape")
    page.get_by_test_id("chat-row").filter(has_text="beavers").wait_for()
    assert page.get_by_test_id("chat-row").filter(has_text="hdr chat about otters").count() == 0
    page.goto(server["base"] + "/#/chat?q=hdr%20is%3Aany")             # words and terms together
    page.get_by_test_id("chat-row").filter(has_text="beavers").wait_for()
    page.get_by_test_id("chat-row").filter(has_text="hdr chat about otters").wait_for()
    todo("archive", a)

    # the System ticket list: is:running and p:high narrow it, Sort orders each project's tickets
    if not Path(pebble.pb_bin()).exists():
        return
    import urllib.request
    proj = server["tmp"] / "life" / "area" / "zzhdr"
    proj.mkdir(parents=True)
    run = pebble.run_pb(proj, "create", "ZZ hdr bravo running", "-p", "3")["id"]
    pebble.run_pb(proj, "update", run, "--status", "in_progress")
    hi = pebble.run_pb(proj, "create", "ZZ hdr alpha urgent", "-p", "0")["id"]

    def api(method, path, body=None):
        req = urllib.request.Request(server["base"] + "/api" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    api("PUT", "/pebble/settings", {"extra": [str(proj)]})
    try:
        eventually(lambda: any(p["key"] == "zzhdr" and p["loaded"] for p in api("GET", "/pebble")["projects"]), "the project to be indexed")
        page.goto(server["base"] + "/#/claude?seg=system")
        page.reload()   # a hash change keeps the Pebble view fetched before the project was added
        page.locator("[data-testid=project-group][data-project=zzhdr]").wait_for()
        for tid in ("sort-menu", "find-open", "filter-open"):
            page.get_by_test_id(tid).wait_for()
        page.get_by_test_id("find-open").click()
        page.wait_for_function("document.activeElement?.dataset.testid === 'find-input'")
        page.keyboard.type("zz hdr is:running")
        tick = lambda i: page.locator(f"[data-testid=ticket][data-ticket=\"{i}\"]")
        tick(run).wait_for()                                          # finding opens the project's fold
        assert tick(hi).count() == 0
        page.get_by_test_id("find-input").fill("zz hdr p:high")
        tick(hi).wait_for()
        assert tick(run).count() == 0
        page.get_by_test_id("find-input").fill("zz hdr")
        tick(run).wait_for()
        tick(hi).wait_for()
        order = lambda: [i for i in page.locator("[data-testid=ticket]").evaluate_all("els => els.map(e => e.dataset.ticket)") if i in (run, hi)]
        assert order() == [run, hi]                                   # in progress first
        page.get_by_test_id("sort-menu").click()
        page.locator("[data-sort-key=title]").click()
        eventually(lambda: order() == [hi, run], "the tickets sorted by title")
        page.get_by_test_id("find-input").fill("zz hdr -is:running -p:high")
        page.get_by_test_id("filter-empty").wait_for()
    finally:
        api("PUT", "/pebble/settings", {"extra": [], "hidden": []})


# --- panes: Link, Full screen, Pop out, Hide (docs/design-panes.md 6.4 to 6.7; todo v11m) ---------------------

def _pane_menu_names(page, scope):
    """The names in the open "..." menu of `scope` (a locator), as the menu items read."""
    scope.get_by_role("button", name="More").first.click()
    menu = page.get_by_role("menu")
    menu.wait_for()
    raw = [" ".join(t.split()) for t in menu.get_by_role("menuitem").all_inner_texts()]
    names = [v for r in raw for v in ("Full screen", "Pop out", "Copy link", "Hide") if r == v or r.startswith(v + " ")]
    page.keyboard.press("Escape")
    menu.wait_for(state="detached")
    return names


def test_pane_link_full_and_pop_out(server, page_factory):
    """Every item has Full screen, Pop out, Copy link and Hide in its "..." menu; the link is #/i/<kind>/<id> and lands
    on the item; F fills the window (no sidebar) and Esc gives it back; Pop out opens a live solo window."""
    from magictodo import pebble
    todo, base = server["todo"], server["base"]
    tid = todo("add", "ZZ test pane menu task")["id"]
    name = "zz-test-pane-job"
    todo("job", "add", name, "--cwd", str(server["tmp"]), "--purpose", "ZZ test pane job.", "--external", "--expect-every", "1d")
    todo("job", "report", name, "--outcome", "done", "--summary", "ZZ pane job ran")
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/all/t/{tid}")
    tp = page.locator(f"[data-testid=task-page][data-task-id=\"{tid}\"]")
    tp.wait_for()
    assert page.get_by_test_id("sidebar").is_visible()
    names = _pane_menu_names(page, tp)
    assert names == ["Full screen", "Pop out", "Copy link", "Hide"], names
    # Copy link: the notice carries the permalink
    tp.get_by_role("button", name="More").first.click()
    page.get_by_role("menuitem", name=re.compile(r"^Copy link")).click()
    note = page.locator("[data-testid=note], [data-testid=error-bar]").filter(has_text=f"#/i/task/{tid}")
    note.wait_for()
    # the permalink lands on the task's page, in the app's own address
    page.goto(f"{base}/#/i/task/{tid}")
    tp.wait_for()
    eventually(lambda: "/i/" not in page.url and page.url.endswith(f"/t/{tid}"), "the link to become the task's home address")
    # F fills the window, Esc gives the sidebar back
    _unfocus(page)
    page.keyboard.press("f")
    solo = page.locator("[data-testid=solo][data-solo=full]")
    solo.wait_for()
    assert page.get_by_test_id("sidebar").count() == 0
    tp.wait_for()
    assert "full=1" in page.url
    page.get_by_test_id("full-exit").wait_for()
    page.keyboard.press("Escape")
    solo.wait_for(state="detached")
    page.get_by_test_id("sidebar").wait_for()
    tp.wait_for()
    # Pop out: a window of its own showing the task, solo, no navigation, and live
    with page.expect_popup() as info:
        tp.get_by_role("button", name="More").first.click()
        page.get_by_role("menuitem", name=re.compile(r"^Pop out")).click()
    pop = info.value
    pop.wait_for_load_state()
    ptp = pop.locator(f"[data-testid=task-page][data-task-id=\"{tid}\"]")
    ptp.wait_for()
    pop.locator("[data-testid=solo][data-solo=pop]").wait_for()
    assert pop.evaluate("window.name") == f"mtd-pop:desktop|task:{tid}"   # the opener's layout class (F11)
    assert pop.get_by_test_id("sidebar").count() == 0
    todo("edit", tid, "--title", "ZZ test pane renamed")
    pop.get_by_text("ZZ test pane renamed").first.wait_for()
    pop.close()
    # a job pane has the same menu
    page.goto(f"{base}/#/claude?pt=job:{name}")
    jp = page.locator(f"[data-testid=job-pane][data-job=\"{name}\"]")
    jp.wait_for()
    assert _pane_menu_names(page, jp) == ["Full screen", "Pop out", "Copy link", "Hide"]
    # a ticket pane too (a work ticket: a question waiting on Alex cannot be hidden)
    if not Path(pebble.pb_bin()).exists():
        return
    proj = server["tmp"] / "life" / "area" / "zzpanes"
    proj.mkdir(parents=True)
    work = pebble.run_pb(proj, "create", "Build the pane shelf", "--description", "Plain work.")["id"]

    def api(method, path, body=None):
        req = urllib.request.Request(base + "/api" + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    api("PUT", "/pebble/settings", {"extra": [str(proj)]})
    try:
        eventually(lambda: any(p["key"] == "zzpanes" and p["loaded"] for p in api("GET", "/pebble")["projects"]), "the project to be indexed")
        page.goto(f"{base}/#/claude?pt=zzpanes:{work}")
        page.reload()
        tk = page.locator(f"[data-testid=ticket-pane][data-ticket=\"{work}\"]")
        tk.wait_for()
        assert _pane_menu_names(page, tk.locator("[data-testid=pane-menu]").locator("xpath=..")) == ["Full screen", "Pop out", "Copy link", "Hide"]
    finally:
        api("PUT", "/pebble/settings", {"extra": [], "hidden": []})
    todo("job", "retire", name)


def test_remembered_layout_per_ref(fresh_server, page_factory):
    """F11: in full screen the menu has Always open full screen; set, the task opens full screen by itself on this
    layout class (not on another), and Stop opening full screen takes it back. A popped-out window saves its size and
    place as it closes, and the next Pop out of it asks for them. Own server: a pop-out another test saved on the shared
    one would be the "newest window of the same shape" and give this first Pop out left/top (MTD-23nq6c)."""
    todo, base = fresh_server["todo"], fresh_server["base"]
    tid = todo("add", "ZZ test remembered layout")["id"]
    ref = f"task:{tid}"

    def row(scope):
        with urllib.request.urlopen(base + "/api/refs", timeout=30) as r:
            return next((x for x in json.loads(r.read())["refs"] if x["ref"] == ref and x.get("scope") == scope), None)

    page = page_factory(1440, 900)
    page.goto(f"{base}/#/all/t/{tid}")
    tp = page.locator(f"[data-testid=task-page][data-task-id=\"{tid}\"]")
    tp.wait_for()
    assert "Always open full screen" not in _pane_menu_names(page, tp)   # offered only while full screen
    _unfocus(page)
    page.keyboard.press("f")
    solo = page.locator("[data-testid=solo][data-solo=full]")
    solo.wait_for()
    tp.get_by_role("button", name="More").first.click()
    page.get_by_role("menuitem", name=re.compile(r"^Always open full screen")).click()
    eventually(lambda: (row("desktop") or {}).get("state", {}).get("full") is True, "full to be saved for the desktop")
    assert row("") is None   # a layout class's choice, not every device's
    page.keyboard.press("Escape")
    solo.wait_for(state="detached")
    tp.wait_for()   # Exit full screen sticks while it stays open
    page.goto(f"{base}/#/all")
    page.get_by_test_id("sidebar").wait_for()
    page.goto(f"{base}/#/all/t/{tid}")
    solo.wait_for()   # opened again: full screen by itself
    tp.wait_for()
    # the tablet layout class has its own choice: opened there it is not full screen
    tab = page_factory(1000, 1280)
    tab.goto(f"{base}/#/all/t/{tid}")
    tab.locator(f"[data-testid=task-page][data-task-id=\"{tid}\"]").wait_for()
    assert tab.locator("[data-testid=solo]").count() == 0
    tp.get_by_role("button", name="More").first.click()
    page.get_by_role("menuitem", name=re.compile(r"^Stop opening full screen")).click()
    eventually(lambda: row("desktop") is None, "the desktop's full to be dropped")
    page.keyboard.press("Escape")
    solo.wait_for(state="detached")
    # Pop out remembers its window
    page.evaluate("""() => { const o = window.open; window.__opened = []; window.open = (...a) => { window.__opened.push(a); return o.apply(window, a); }; }""")
    with page.expect_popup() as info:
        tp.get_by_role("button", name="More").first.click()
        page.get_by_role("menuitem", name=re.compile(r"^Pop out")).click()
    pop = info.value
    pop.locator("[data-testid=solo][data-solo=pop]").wait_for()
    assert page.evaluate("window.__opened[0][2]") == "popup=yes,width=560,height=860"
    w, h = pop.evaluate("[innerWidth, innerHeight]")
    pop.close(run_before_unload=True)
    eventually(lambda: (row("desktop") or {}).get("state", {}).get("pop", {}).get("w") == w, "the pop-out's size to be saved")
    page.goto(f"{base}/#/all/t/{tid}")
    tp.wait_for()
    page.evaluate("""() => { const o = window.open; window.__opened = []; window.open = (...a) => { window.__opened.push(a); return o.apply(window, a); }; }""")
    eventually(lambda: page.evaluate("(ref) => !!(JSON.parse(localStorage.getItem('mtd.refs') || '[]').find((r) => r.ref === ref && r.scope === 'desktop')?.state?.pop)", ref),
               "the saved window to reach the app (the refs live event)")
    tp.wait_for()
    with page.expect_popup() as info:
        tp.get_by_role("button", name="More").first.click()
        page.get_by_role("menuitem", name=re.compile(r"^Pop out")).click()
    info.value.close()
    feats = page.evaluate("window.__opened[0][2]")
    assert feats.startswith(f"popup=yes,width={w},height={h}"), feats


def test_hide_and_unhide(server, page_factory):
    """H on a row hides the task and its subtask from Today and Tasks; #/hidden lists it with Unhide; its own page
    says Hidden; GET /api/refs?hidden=1 agrees at each step. Phone and desktop."""
    todo, base = server["todo"], server["base"]

    def refs():
        with urllib.request.urlopen(base + "/api/refs?hidden=1", timeout=30) as r:
            return [x["ref"] for x in json.loads(r.read())["refs"]]

    for width, height, kw, label in ((1440, 900, {}, "desk"), (412, 915, {"is_mobile": True, "has_touch": True}, "phone")):
        title = f"ZZ test hide {label}"
        tid = todo("add", title, "--due", "today")["id"]
        sub = todo("add", f"ZZ test hide {label} step", "--parent", tid)["id"]
        page = page_factory(width, height, **kw)
        page.goto(f"{base}/#/today")
        row(page, title).wait_for()
        if label == "desk":
            row(page, title).hover()
            page.locator("[role=row][data-cursor]").filter(has_text=title).wait_for()
            page.keyboard.press("h")
        else:   # no keys on a phone: the task page's menu
            page.goto(f"{base}/#/all/t/{tid}")
            tp = page.locator(f"[data-testid=task-page][data-task-id=\"{tid}\"]")
            tp.wait_for()
            tp.get_by_role("button", name="More").first.click()
            page.get_by_role("menuitem", name=re.compile(r"^Hide\b")).click()
            page.goto(f"{base}/#/today")
        eventually(lambda: f"task:{tid}" in refs(), "the server to know it is hidden")
        eventually(lambda: row(page, title).count() == 0, "the row to leave Today")
        page.goto(f"{base}/#/all")
        page.get_by_text("Water plants", exact=True).first.wait_for()
        assert row(page, title).count() == 0 and row(page, f"ZZ test hide {label} step").count() == 0
        # the Hidden screen lists it; its page carries the banner
        page.goto(f"{base}/#/hidden")
        hr = page.locator(f"[data-testid=hidden-row][data-ref='task:{tid}']")
        hr.wait_for()
        assert title in hr.inner_text()
        page.goto(f"{base}/#/all/t/{tid}")
        page.get_by_test_id("hidden-banner").wait_for()
        # Unhide from the screen brings it back
        page.goto(f"{base}/#/hidden")
        hr.get_by_test_id("unhide").click()
        eventually(lambda: f"task:{tid}" not in refs(), "the server to know it is shown again")
        eventually(lambda: hr.count() == 0, "the row to leave Hidden")
        page.goto(f"{base}/#/today")
        row(page, title).wait_for()
        todo("archive", sub)
        todo("archive", tid)
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/hidden")
    page.get_by_test_id("hidden-empty").filter(has_text="Nothing is hidden.").wait_for()


def test_hidden_pill_and_hidden_match(server, page_factory):
    """F13: a find that would have found hidden tasks says "1 hidden match" under the line; it opens the same find with
    is:hidden, where the hidden task and its subtask carry a Hidden pill. A find naming is:hidden says nothing more."""
    todo, base = server["todo"], server["base"]
    tid = todo("add", "ZZ test quokka hidden")["id"]
    sub = todo("add", "ZZ test quokka hidden step", "--parent", tid)["id"]
    shown = todo("add", "ZZ test quokka shown")["id"]
    todo("hide", tid)
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/all?q=quokka")
    row(page, "ZZ test quokka shown").wait_for()
    assert row(page, "ZZ test quokka hidden").count() == 0
    line = page.get_by_test_id("find-hidden")
    line.wait_for()
    assert line.inner_text().strip() == "2 hidden match"   # the task and its subtask
    # ... and not counted again as "other open" in the Everywhere line
    page.get_by_test_id("find-everywhere").filter(has_text="other open").wait_for(state="detached")
    assert page.get_by_test_id("row-hidden").count() == 0
    line.click()
    page.wait_for_function("() => new URLSearchParams(location.hash.split('?')[1] || '').get('q') === 'quokka is:hidden'")
    row(page, "ZZ test quokka hidden").first.wait_for()
    assert row(page, "ZZ test quokka shown").count() == 0
    hidden_row = page.locator(f"[data-task='{tid}']").first
    hidden_row.get_by_test_id("row-hidden").wait_for()
    assert "Hidden" in hidden_row.get_by_test_id("row-hidden").inner_text()
    assert page.get_by_test_id("find-hidden").count() == 0
    for t in (sub, tid, shown):
        todo("archive", t)
    todo("unhide", tid)


def test_hide_sections_and_parts(server, page_factory):
    """Hide on a section (design-panes F1): the header's "..." (hover on desktop, a long-press on a phone) has Hide and
    Copy link; the section leaves Today, a quiet "1 hidden: Due today" line opens Hidden, which lists it under Sections
    with Unhide. Hide on a part of the detail: Notes leaves every task's detail, a line at the foot says so, and the
    Hidden screen lists it under Parts of the detail. GET /api/refs?hidden=1 agrees."""
    todo, base = server["todo"], server["base"]

    def refs():
        with urllib.request.urlopen(base + "/api/refs?hidden=1", timeout=30) as r:
            return [x["ref"] for x in json.loads(r.read())["refs"]]

    title = "ZZ test hide section"
    tid = todo("add", title, "--due", "today", "--notes", "ZZ test the notes here")["id"]
    other = todo("add", "ZZ test hide part other", "--notes", "ZZ test other notes")["id"]
    for width, height, kw, label in ((1440, 900, {}, "desk"), (412, 915, {"is_mobile": True, "has_touch": True}, "phone")):
        page = page_factory(width, height, **kw)
        page.goto(f"{base}/#/today")
        row(page, title).wait_for()
        sec = page.locator("section[data-section]").filter(has=row(page, title)).first
        slug = sec.get_attribute("data-section")
        ref = f"section:today/{slug}"
        head = sec.get_by_test_id("section-header")
        if label == "desk":
            head.hover()
            head.get_by_test_id("inside-menu").click()
        else:
            touch_long_press(page, head)
        menu = page.get_by_role("menu")
        menu.get_by_role("menuitem", name=re.compile(r"^Copy link\b")).wait_for()
        assert menu.get_by_role("menuitem", name=re.compile(r"^(Pop out|Full screen)\b")).count() == 0
        menu.get_by_role("menuitem", name=re.compile(r"^Hide\b")).click()
        eventually(lambda: ref in refs(), "the server to know the section is hidden")
        eventually(lambda: row(page, title).count() == 0, "the section to leave Today")
        foot = page.get_by_test_id("hidden-here")
        assert "1 hidden" in foot.inner_text()
        foot.click()
        page.wait_for_url(re.compile(r"#/hidden"))
        hr = page.locator(f"[data-testid=hidden-row][data-ref='{ref}']")
        hr.wait_for()
        assert page.locator("[data-testid=hidden-group][data-kind=Sections]").count() == 1
        assert ", on Today" in hr.inner_text()
        # its link still opens it, focused
        page.goto(f"{base}/#/i/section/today/{slug}")
        row(page, title).wait_for()
        page.goto(f"{base}/#/hidden")
        hr.get_by_test_id("unhide").click()
        eventually(lambda: ref not in refs(), "the server to know the section is shown again")
        page.goto(f"{base}/#/today")
        row(page, title).wait_for()
        assert page.get_by_test_id("hidden-here").count() == 0

    # a part of the detail: Notes, hidden from the task page's notes part, leaves every task's detail
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/all/t/{tid}")
    tp = page.locator(f"[data-testid=task-page][data-task-id=\"{tid}\"]")
    notes = tp.locator("[data-part=notes]")
    notes.wait_for()
    notes.hover()
    notes.get_by_test_id("inside-menu").click()
    menu = page.get_by_role("menu")
    menu.get_by_role("menuitem", name=re.compile(r"^Hide\b")).wait_for()
    assert menu.get_by_role("menuitem", name=re.compile(r"^(Copy link|Pop out|Full screen)\b")).count() == 0
    menu.get_by_role("menuitem", name=re.compile(r"^Hide\b")).click()
    eventually(lambda: "part:task/notes" in refs(), "the server to know the part is hidden")
    eventually(lambda: notes.count() == 0, "Notes to leave the detail")
    assert "Notes" in tp.get_by_test_id("hidden-parts").inner_text()
    page.goto(f"{base}/#/all/t/{other}")
    tp2 = page.locator(f"[data-testid=task-page][data-task-id=\"{other}\"]")
    tp2.get_by_test_id("hidden-parts").wait_for()
    assert tp2.locator("[data-part=notes]").count() == 0
    page.goto(f"{base}/#/hidden")
    hr = page.locator("[data-testid=hidden-row][data-ref='part:task/notes']")
    hr.wait_for()
    assert "Notes, in tasks" in hr.inner_text()
    hr.get_by_test_id("unhide").click()
    eventually(lambda: "part:task/notes" not in refs(), "the server to know the part is shown again")
    page.goto(f"{base}/#/all/t/{other}")
    tp2.locator("[data-part=notes]").wait_for()
    todo("archive", tid)
    todo("archive", other)


def test_chat_inside_a_task(server, page_factory):
    """Chat about a task happens in the task (docs/design-panes.md 7): the Chat button with text and Enter keep
    the address on the task, the Chats part shows the one chat, a second message goes into the same chat, "x"
    on the chip restores the box, "New chat" starts a second chat and the first becomes a row; the Chats
    screen's About link opens the task with the chat inline. Nothing typed: the button and Shift+C only turn
    chat mode on. The chat is a task the dispatcher would run; this server has none, so no Claude starts."""
    todo, base = server["todo"], server["base"]
    import urllib.request

    def chats_about(tid):
        with urllib.request.urlopen(base + "/api/tasks", timeout=30) as r:
            data = json.loads(r.read())
        return [t for t in (data["tasks"] if isinstance(data, dict) else data) if (t.get("chat") or {}).get("about") == tid]

    t = todo("add", "ZZ test chat inside")["id"]
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/all/t/{t}")
    tp = page.locator(f"[data-testid=task-page][data-task-id=\"{t}\"]")
    tp.wait_for()
    box = page.get_by_label("Reply", exact=True)
    assert page.get_by_test_id("task-chats").count() == 0 and page.get_by_test_id("chat-mode").count() == 0
    plain = box.get_attribute("placeholder")
    assert plain == "Say what Claude should do…"
    # nothing typed: Chat only turns chat mode on, the address stays
    page.get_by_test_id("reply-chat").click()
    page.get_by_test_id("chat-mode").wait_for()
    assert page.url.endswith(f"/t/{t}") and box.get_attribute("placeholder") == "Ask Claude about this…"
    eventually(lambda: page.evaluate("document.activeElement?.getAttribute('aria-label')") == "Reply", "the caret in the box")
    # "x" brings the old placeholder back
    page.get_by_test_id("chat-mode-off").click()
    assert page.get_by_test_id("chat-mode").count() == 0 and box.get_attribute("placeholder") == plain
    # the menu item and Shift+C do the same, without leaving
    tp.get_by_role("button", name="More").first.click()
    page.get_by_role("menuitem", name=re.compile(r"^Chat with Claude")).click()
    page.get_by_test_id("chat-mode").wait_for()
    page.get_by_test_id("chat-mode-off").click()
    _unfocus(page)
    page.keyboard.press("Shift+C")
    page.get_by_test_id("chat-mode").wait_for()
    assert page.url.endswith(f"/t/{t}") and page.get_by_test_id("chat-about-card").count() == 0
    page.get_by_test_id("chat-mode-off").click()
    # type and press Chat: a chat is made in place
    box.fill("ZZ test chat inside first question")
    page.get_by_test_id("reply-chat").click()
    chats = page.get_by_test_id("task-chats")
    chats.wait_for()
    assert page.url.endswith(f"/t/{t}") and page.get_by_test_id("chat-mode").is_visible()
    assert "ZZ test chat inside first question" in chats.inner_text()
    eventually(lambda: len(chats_about(t)) == 1, "one chat about the task")
    assert page.get_by_test_id("reply-chat").count() == 0   # no Chat button in chat mode
    assert box.get_attribute("placeholder") == "Message…"
    # the open chat has the pane menu
    chats.get_by_test_id("pane-menu").click()
    assert page.get_by_role("menuitem", name=re.compile(r"^Copy link")).is_visible()
    page.keyboard.press("Escape")

    def sent():   # the box ignores Enter while the previous message is still on its way; press again until it took it
        if box.input_value():
            box.press("Enter")
        return not box.input_value()

    # a second message, with Enter, lands in the same chat (the first can still be on its way: the chat is drawn
    # before the server answers, MTD-gewesc)
    box.fill("ZZ test chat inside second message")
    eventually(sent, "the second message to leave the box")
    eventually(lambda: "second message" in chats.inner_text(), "the second message in the thread")
    assert len(chats_about(t)) == 1 and page.url.endswith(f"/t/{t}")
    # "New chat" then a message: a second chat, the first is a row
    chats.get_by_test_id("chat-new-here").click()
    assert box.get_attribute("placeholder") == "Ask Claude about this…"
    box.fill("ZZ test chat inside other topic")
    eventually(sent, "the message to leave the box")
    eventually(lambda: len(chats_about(t)) == 2, "a second chat")
    eventually(lambda: chats.get_by_test_id("task-chat-row").count() == 1, "the first chat as a row")
    assert "other topic" in chats.get_by_test_id("task-chat").inner_text()
    assert "first question" in chats.get_by_test_id("task-chat-row").inner_text()
    # a click on the row makes that chat the open one
    chats.get_by_test_id("task-chat-row").click()
    eventually(lambda: "second message" in chats.get_by_test_id("task-chat").inner_text(), "the first chat opened")
    # the chat's own page: About opens the task with the chat inline
    first = next(c for c in chats_about(t) if "first question" in c["title"])["id"]
    page.goto(f"{base}/#/claude/t/{first}")
    page.get_by_test_id("chat-about").click()
    page.get_by_test_id("task-chats").wait_for()
    assert "ZZ test chat inside" in page.locator("[data-testid=task-page]").inner_text()
    # (the task was just chatted about, so it opens in chat mode: 5df03d07, todo jxsx)
    assert page.get_by_test_id("chat-mode").count() == 1
    # the old links still work
    page.goto(f"{base}/#/chat?about={t}")
    assert "About this task" in page.get_by_test_id("chat-about-card").inner_text()
    for c in chats_about(t):
        todo("archive", c["id"])
    todo("archive", t)


def test_run_permalink_scrolls_to_the_run(server, page_factory):
    """F12: #/i/run/<key> (keys as runner.py makes them, `<task>@<completed|new>`) opens the run's task with ?run=,
    shows an earlier run's steps too (a repeating task has one run per cycle) and scrolls the transcript to where that
    run starts; GET /api/refs/run:<key> names the task."""
    todo, base = server["todo"], server["base"]
    t = todo("add", "ZZ test run permalink", "--assign", "claude", "--tag", "model:haiku", "--notes", "Two cycles of work")
    first = FakeRun(server, t["id"], t["title"])
    first.key = f"{t['id']}@2026-11-20T10:00:00-08:00"   # an earlier cycle
    first.start()
    for n in range(12):
        first.text(f"ZZ first cycle paragraph {n}.\n\n" + "A long line of the first cycle's words. " * 12)
    first.hand_back("ZZ first cycle handed back")
    second = FakeRun(server, t["id"], t["title"])
    second.start()
    for n in range(12):
        second.text(f"ZZ second cycle paragraph {n}.\n\n" + "A long line of the second cycle's words. " * 12)
    second.hand_back("ZZ second cycle handed back")
    with urllib.request.urlopen(f"{base}/api/refs/run:{urllib.parse.quote(first.key)}", timeout=30) as r:
        got = json.loads(r.read())
    assert got["task"] == t["id"] and got["title"] == t["title"] and got["exists"] is True

    page = page_factory(1440, 900)
    page.goto(f"{base}/#/i/run/{urllib.parse.quote(first.key, safe=':')}")
    # location.replace: read the page's own address (page.url does not follow a replaced hash)
    hashed = lambda: page.evaluate("location.hash")
    eventually(lambda: hashed().startswith(("#/all/t/", "#/claude/t/")) and f"/t/{t['id']}?run=" in hashed(), "the link to become the task's home with ?run=")
    target = page.locator("[data-run-target]")
    target.wait_for()
    assert "ZZ first cycle paragraph 0" in target.inner_text()
    assert page.locator(f"[data-run-start=\"{first.key}\"]").count() == 1
    assert page.locator(f"[data-run-start=\"{second.key}\"]").count() == 1   # every cycle is drawn, so both have a mark
    eventually(lambda: page.evaluate("""() => { const b = document.querySelector('[data-run-target]').getBoundingClientRect();
                                               return b.top >= 0 && b.top < innerHeight / 2; }"""), "the first cycle to be scrolled into view")
    # without ?run= the page shows the latest cycle only, as before
    page.goto(f"{base}/#/claude/t/{t['id']}")
    page.get_by_text("ZZ second cycle paragraph 0.").first.wait_for()
    assert page.get_by_text("ZZ first cycle paragraph 0.").count() == 0


def test_hide_a_doc_and_the_state_docs_menu(seeded, page_factory):
    """F12: Hide in a doc's pane menu closes it and takes it out of the project's doc list ("1 hidden" opens Hidden,
    which lists it under Docs with Unhide); the State doc has the pane menu (Full screen, Pop out, Copy link)."""
    base = seeded["base"]
    page = page_factory(1440, 900)
    page.goto(base + "/#/claude?project=magic-todo")
    details = page.get_by_test_id("project-details")
    details.get_by_test_id("project-details-toggle").click()
    docs = details.get_by_test_id("project-docs")
    docs.locator("[data-doc='magic-todo:docs/plan.md']").click()
    sheet = page.get_by_test_id("doc-route")
    sheet.get_by_role("heading", name="The v1 plan").wait_for()
    assert _pane_menu_names(page, sheet) == ["Full screen", "Pop out", "Copy link", "Hide"]
    sheet.get_by_role("button", name="More").first.click()
    page.get_by_role("menuitem", name=re.compile(r"^Hide\b")).click()
    sheet.wait_for(state="detached")
    eventually(lambda: docs.locator("[data-doc='magic-todo:docs/plan.md']").count() == 0, "the doc to leave the list")
    docs.locator("[data-doc='magic-todo:README.md']").wait_for()
    docs.get_by_test_id("doc-list-hidden").filter(has_text="1 hidden").click()
    eventually(lambda: page.evaluate("location.hash").startswith("#/hidden"), "Hidden")
    group = page.locator("[data-testid=hidden-group][data-kind=Docs]")
    hid = group.locator("[data-testid=hidden-row][data-ref='doc:magic-todo:docs/plan.md']")
    hid.wait_for()
    hid.get_by_role("button", name=re.compile("Unhide")).click()
    group.wait_for(state="detached")
    page.goto(base + "/#/claude?project=magic-todo")
    page.get_by_test_id("project-details-toggle").click()
    page.locator("[data-testid=project-docs] [data-doc='magic-todo:docs/plan.md']").wait_for()
    assert page.get_by_test_id("doc-list-hidden").count() == 0

    # the State doc: its own pane menu, no Hide; Copy link is state:<project>; Full screen fills the window with it
    state = page.get_by_test_id("project-state")
    state.get_by_role("heading", name="Works now").wait_for()
    assert _pane_menu_names(page, state) == ["Full screen", "Pop out", "Copy link"]
    state.get_by_role("button", name="More").first.click()
    page.get_by_role("menuitem", name=re.compile(r"^Copy link")).click()
    page.locator("[data-testid=note], [data-testid=error-bar]").filter(has_text="#/i/state/magic-todo").wait_for()
    state.get_by_role("button", name="More").first.click()
    page.get_by_role("menuitem", name=re.compile(r"^Full screen")).click()
    page.locator("[data-testid=solo][data-solo=full]").wait_for()
    page.get_by_test_id("project-state").get_by_role("heading", name="Works now").wait_for()
    assert page.get_by_test_id("sidebar").count() == 0


def test_markdown_links_use_permalinks(server, page_factory):
    """Panes F9: an id the app links in Markdown has the #/i/ permalink as its address (a click still opens it in
    place), and a permalink Claude cites (what `todo link` prints, full URL) opens in the app, not a new tab."""
    todo, base = server["todo"], server["base"]
    a = todo("add", "ZZ test linked target")["id"]
    b = todo("add", "ZZ test cited target")["id"]
    src = todo("add", "ZZ test link source", "--notes",
               f"see task {a} and [the other](https://desktop.example.ts.net:8445/#/i/task/{b})")["id"]
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/all/t/{src}")
    tp = page.locator(f"[data-testid=task-page][data-task-id=\"{src}\"]")
    tp.wait_for()
    link = tp.locator(f"a[data-ref='task:{a}']")
    link.wait_for()
    assert link.get_attribute("href") == f"#/i/task/{a}"
    link.click()
    page.locator(f"[data-testid=task-page][data-task-id=\"{a}\"]").wait_for()
    eventually(lambda: page.url.endswith(f"#/all/t/{a}"), "the id link to open the task in place")
    page.go_back()
    cited = tp.locator("a[data-permalink]")
    cited.wait_for()
    assert cited.get_attribute("href") == f"#/i/task/{b}" and cited.get_attribute("target") is None
    cited.click()
    page.locator(f"[data-testid=task-page][data-task-id=\"{b}\"]").wait_for()
    eventually(lambda: page.url.endswith(f"/t/{b}"), "the cited permalink to land on the task's home")


def test_hide_a_saved_view(server, page_factory):
    """Hide on a view (design-panes F6): every saved view has a slug, so its ref is `view:<slug>`. The screen's "..."
    hides it: it leaves the sidebar's pins, the phone's Browse and the chip row, the Hidden screen lists it under Views,
    and its permalink `#/i/view/<slug>` still opens it (an unpinned view too). Unhide brings it back."""
    todo, base = server["todo"], server["base"]

    def refs():
        with urllib.request.urlopen(base + "/api/refs?hidden=1", timeout=30) as r:
            return [x["ref"] for x in json.loads(r.read())["refs"]]

    name = "ZZ test hide view"
    v = todo("view", "save", name, "#zz-hide-view", "--pin")
    slug = (v.get("view") or v)["slug"]
    assert slug == "zz-test-hide-view"
    loose = (lambda r: (r.get("view") or r)["slug"])(todo("view", "save", "ZZ test loose view", "#zz-loose"))
    ref = f"view:{slug}"
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/i/view/{slug}")
    page.wait_for_url(re.compile(r"#/all\?.*view=ZZ"))
    pins = page.get_by_test_id("sidebar")
    pins.get_by_text(name).first.wait_for()
    page.get_by_test_id("header-menu").first.click()
    page.get_by_role("menu").get_by_role("menuitem", name=re.compile(r"^Hide\b(?! subtasks)")).click()
    eventually(lambda: ref in refs(), "the server to know the view is hidden")
    eventually(lambda: pins.get_by_text(name).count() == 0, "the view to leave the sidebar")
    page.goto(f"{base}/#/hidden")
    hr = page.locator(f"[data-testid=hidden-row][data-ref='{ref}']")
    hr.wait_for()
    assert page.locator("[data-testid=hidden-group][data-kind=Views]").count() == 1 and name in hr.inner_text()
    # the permalinks still open them: the hidden one, and one that was never pinned
    page.goto(f"{base}/#/i/view/{loose}")
    page.wait_for_url(re.compile(r"#/all\?.*view=ZZ(\+|%20)test(\+|%20)loose"))

    phone = page_factory(412, 915, is_mobile=True, has_touch=True)
    phone.goto(f"{base}/#/all")
    phone.get_by_test_id("title-browse").click()
    phone.get_by_test_id("browse-more-toggle").click()
    phone.get_by_test_id("browse-pin").first.wait_for()
    assert phone.get_by_test_id("browse-pin").filter(has_text=name).count() == 0
    assert phone.get_by_test_id("browse-view").filter(has_text="ZZ test loose view").count() == 1
    assert phone.get_by_test_id("view-chip").filter(has_text=name).count() == 0

    page.goto(f"{base}/#/hidden")
    hr.get_by_test_id("unhide").click()
    eventually(lambda: ref not in refs(), "the server to know the view is shown again")
    page.goto(f"{base}/#/i/view/{slug}")   # open, so the sidebar's More (where a sixth pin sits) is open too
    pins.get_by_text(name).first.wait_for()
    todo("view", "rm", name)
    todo("view", "rm", "ZZ test loose view")


def test_a_saved_view_with_sections_draws_its_sections(server, page_factory):
    """todo xpeq: Alex's own view opens on the Tasks screen (#/all?view=NAME), which drew the Tasks record with only the
    view's top filter, so a view made of sections (Started today: an empty filter, a Chats and a Tasks section) listed
    every active task and none of the done ones. Now its sections are drawn, done ones included, and nothing else."""
    todo, base = server["todo"], server["base"]
    a = todo("add", "ZZ test sec in", "--tag", "zz-sec")["id"]
    todo("done", a)
    todo("add", "ZZ test sec out")
    name = "ZZ test sectioned view"
    secs = json.dumps([{"name": "Picked", "query": "is:any #zz-sec", "cap": 0}])
    slug = (lambda r: (r.get("view") or r)["slug"])(todo("view", "save", name, "", "--sections", secs, "--sort=-created"))
    page = page_factory(1440, 900)
    page.goto(f"{base}/#/i/view/{slug}")
    page.wait_for_url(re.compile(r"#/all\?.*view=ZZ"))
    sec = page.locator("[data-view=tasks] [data-section=picked]")
    sec.get_by_text("ZZ test sec in").wait_for()
    body = page.locator("[data-view=tasks]").inner_text()
    assert "ZZ test sec out" not in body and "Clean toilets" not in body, body[:400]
    todo("view", "rm", name)


# todo rkcq: typing in a growing box (reply, notes, subtask add, capture) jumped the view up. Each box measures
# its text by collapsing itself for a moment; near the bottom of a scroller that pulled the scroll up, and it
# did not come back down. lib/autogrow.ts holdScroll keeps the layout still while the box measures.
WATCH_SCROLL = """(box) => {
  let s = box.parentElement;
  while (s && !(s.scrollHeight > s.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(s).overflowY))) s = s.parentElement;
  s = s || document.scrollingElement;
  s.scrollTop = s.scrollHeight;
  const w = { el: s, start: s.scrollTop, min: s.scrollTop };
  s.addEventListener("scroll", () => { w.min = Math.min(w.min, s.scrollTop); });
  window.__rkcq = w;
  return w.start;
}"""


def test_typing_in_a_growing_box_does_not_scroll_up(server, page_factory):
    todo, page = server["todo"], page_factory(412, 915, is_mobile=True, has_touch=True)
    tid = todo("add", "ZZ test rkcq scroll")["id"]
    nid = todo("add", "ZZ test rkcq long memo", "--notes", "\n".join(f"note line {i}" for i in range(40)))["id"]
    for i in range(25):
        todo("add", f"ZZ test rkcq step {i}", "--parent", tid)
    words = "polish the widgets and the other widgets and then the ones after those " * 3

    def typed_without_jump(box):
        box.click()
        start = box.evaluate(WATCH_SCROLL)
        assert start > 0, "the page should be scrolled for this test to mean anything"
        page.wait_for_timeout(100)
        page.evaluate("() => { window.__rkcq.min = window.__rkcq.el.scrollTop; }")
        box.press("Control+End")   # the caret at the end of the text, so following it scrolls nowhere
        box.press_sequentially(words, delay=5)
        page.wait_for_timeout(200)
        return [start, *page.evaluate("() => [window.__rkcq.min, window.__rkcq.el.scrollTop]")]

    page.goto(f"{server['base']}/#/i/task/{tid}")
    add = page.get_by_label("Add a subtask")
    add.wait_for()
    before, low, end = typed_without_jump(add)
    assert low >= before - 1 and end >= before - 1, (before, low, end)

    # the notes box last on a long page (the subtasks would sit below it): the end of the notes is the bottom
    page.goto(f"{server['base']}/#/i/task/{nid}")
    task_page(page).get_by_test_id("notes").dblclick()
    notes = page.get_by_role("textbox", name="Notes")
    notes.wait_for()
    before, low, end = typed_without_jump(notes)
    assert low >= before - 1 and end >= before - 1, (before, low, end)
    page.keyboard.press("Escape")
    todo("done", tid)
    todo("done", nid)


def test_task_chat_mode_outlives_the_page(server, page_factory):
    """todo jxsx: chat mode on a task's page survives leaving the page and coming back (and a reload), a new window
    opens in it while the chat is fresh, and outside it a chip says Send goes to the task, not the chat on screen."""
    todo = server["todo"]
    t = todo("add", "ZZ test sticky chat")
    page = page_factory(412, 915)
    page.goto(server["base"] + f"/#/i/task/{t['id']}")
    box = page.get_by_test_id("composer").locator("textarea")
    box.fill("ZZ test sticky question")
    page.get_by_test_id("reply-chat").click()
    page.get_by_test_id("task-chats").get_by_text("ZZ test sticky question").wait_for()
    assert page.get_by_test_id("chat-mode").is_visible()
    # leave the page and come back: still talking to the chat
    page.get_by_role("button", name="Back").click()
    task_page(page).wait_for(state="detached")
    page.goto(server["base"] + f"/#/i/task/{t['id']}")
    page.get_by_test_id("chat-mode").wait_for()
    # a new window (no choice stored) opens in chat mode too: the chat was just used
    other = page_factory(412, 915)
    other.goto(server["base"] + f"/#/i/task/{t['id']}")
    other.get_by_test_id("chat-mode").wait_for()
    # "x" ends it, and the chip says where Send goes; that choice also survives a reload
    page.get_by_test_id("chat-mode-off").click()
    assert "not the chat" in page.get_by_test_id("task-mode").inner_text()
    page.reload()
    page.get_by_test_id("task-mode").wait_for()
    assert page.get_by_test_id("chat-mode").count() == 0
    page.get_by_test_id("chat-mode-on").click()
    page.get_by_test_id("chat-mode").wait_for()
    chat = eventually(lambda: next((x for x in todo("list", "--all")["tasks"] if x["title"] == "ZZ test sticky question"), None), "the chat")
    todo("archive", chat["id"])
    todo("archive", t["id"])
