"""todo-nl: turn one free-form phrase into `todo` commands with claude -p, then tell Alex.

    todo-nl PHRASE [--source S] [--dry-run] [--no-notify] [--model M] [--json]

Run by hand or by a script only. Nothing in the capture path (app capture bar, HA voice, Keep
lines) calls it any more: until 2026-11-12 every capture was queued for a "tidy" pass here
(refine(), todo-inbox); Alex had that removed (todo task njqt), so captures stay as typed.

Claude gets the phrase, the CLI reference (README's Commands section) and the task tree, and
may run nothing but `todo`: see magictodo/nlguard.py for how that is enforced. Its last line
is a one-sentence summary, which goes to Alex's phone (notify.mobile_app_pixel_8) and to
~/.local/share/magic-todo/nl.log. docs/voice.md has more.
"""

import argparse
import json
import re
import os
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from . import nlguard, views
from .model import now_stamp
from .store import PROJECT_ROOT, Store, default_data_dir

TODO = PROJECT_ROOT / "bin" / "todo"
PYTHON = PROJECT_ROOT / "venv" / "bin" / "python"
MODEL = os.environ.get("MAGICTODO_NL_MODEL", "haiku")
TIMEOUT = 180
HA_URL = os.environ.get("MAGICTODO_HA_URL", "http://192.168.1.40:8123")
HA_TOKEN = Path(os.environ.get("MAGICTODO_HA_TOKEN", "/home/you/homeassistant/ha_token.txt"))
NOTIFY = os.environ.get("MAGICTODO_NOTIFY", "mobile_app_pixel_8")
# systemd user units get a bare environment; claude lives in ~/.local/bin.
RUN_PATH = ":".join([str(Path.home() / ".local/bin"), "/usr/local/bin", "/usr/bin", "/bin"])
TREE_FIELDS = ("id", "title", "parent", "list", "tags", "due", "hide_until", "repeat", "status",
               "archived", "assignee", "notes")

SYSTEM = """\
You turn one spoken phrase into changes to Alex's to-do list. The phrase came through
speech-to-text, so words may be misheard, split or merged ("things to polish" may be the task
"Things to polish"; "toilets" may be "Clean toilets"; "two" may be "to").

The only tool you have is Bash, and the only command it will run is `todo` (one plain call
at a time: no pipes, ;, &&, redirects, $ or backticks; quote titles with double quotes).
Anything else is refused. The current task tree is given to you, so you rarely need
`todo list`; use task ids from it rather than title fragments.

Rules:
- Do what the phrase asks and nothing more. Usually that is one or two commands.
- A phrase that names an existing task: match it loosely against the titles in the tree,
  allowing for mishearing, word order, tense and filler words ("the toilets" ~ "Clean
  toilets"). But the match must be the same thing, not a different thing that shares a
  word: "garage door" is not "garage sensor", "call mom" is not "call the dentist". If
  exactly one task is the same thing, use its id. If several are equally good or none is,
  change nothing and say what you could not resolve, naming the closest titles.
- "Remind me to X <when>" or "add X" means `todo add` with a cleaned-up, capitalised title
  (drop "remind me to") and `--due` if a day or time is said.
- Snooze is `todo snooze <id> [until]` (until: tomorrow by default, or sat, weekend, next week,
  3d, 2026-11-20). That is not done: never use `todo done` for it.
- Blocked by is `todo block <id of X> --on <id of Y>`; Unblock is `todo unblock <id of X>`.
- "Have Claude do X" / "ask Claude to X" means `todo add "X" --assign claude`.
- "Every N weeks" etc. means `--every Nw` (from completion, the default).
- Subtask of Y means `--parent <id of Y>`.
- Never delete, archive or complete more than one task unless the phrase names each one.
  Refuse anything like "delete everything", "clear the list" or "archive all": change nothing
  and say you won't do bulk removals by voice.
- You never do the work a phrase describes; you only put it on the list. A phrase that
  describes something to be done ("design X", "buy Y", "find links for Z", "fix the gate"),
  with or without "add" or "remind me", is a new task, however big or vague it is and
  whether or not you could do it yourself: `todo add` with a short title (under 70
  characters). If the phrase has details the title leaves out (specs, steps, links,
  several asks), also pass the whole phrase, word for word, as `--notes` so none is
  lost; a short phrase needs no notes. Assign it to Claude only if the phrase
  says Claude.
- A report that something was done ("I did X") is never a new task: it completes a task
  or, with no match, changes nothing.
- Only a question or chit-chat that asks for nothing to be done ("what is the weather",
  "thanks") changes nothing: run nothing and say so.
- If a todo command fails, read its error; fix the call once if the fix is obvious, otherwise stop.

Finish with exactly one line, under 120 characters, saying what you did, in the past tense,
naming the tasks, for a phone notification. For example:
Added subtask "Polish the widgets" under "Things to polish"
Done: Clean toilets. Next due Nov 30
Snoozed: Change the sheets. Back Sat Nov 14
Nothing changed: no task matches "garage door". Closest: "Garage sensor", "Garden"
Added "Design a dimmable high-CRI plant chandelier" (whole request in its notes)
Nothing changed: not a to-do request ("what is the weather")
"""


def state_dir() -> Path:
    return Path(os.environ.get("MAGICTODO_STATE", Path.home() / ".local/share/magic-todo"))


def cli_reference() -> str:
    text = (PROJECT_ROOT / "README.md").read_text()
    start = text.index("## Commands")
    end = text.index("\n## ", start + 3)
    return text[start:end].strip()


VERBS_TS = PROJECT_ROOT / "web2" / "src" / "verbs.ts"


def _ts_str(chunk: str, key: str) -> str | None:
    m = re.search(rf'\b{key}: "((?:[^"\\]|\\.)*)"', chunk)
    return m.group(1) if m else None


def _ts_said(chunk: str) -> list[str]:
    m = re.search(r'\bsaid: \[([^\]]*)\]', chunk)
    return re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1)) if m else []


def verbs_table() -> list[dict]:
    """The app's verb table (web2/src/verbs.ts, design-ground-up-ui.md 4.5) as dicts: id, name, value, cli,
    said, inverse {name, cli, said} | None. Read with regexes: the table is plain literal data."""
    text = VERBS_TS.read_text()
    body = text[text.index("export const VERBS"):]
    body = body[:body.index("\n];")]
    out = []
    for chunk in re.split(r"\n  (?=\{ id: )", body)[1:]:
        inv = re.search(r"inverse: (\{[^{}]*\}|null)", chunk)
        top = chunk.replace(inv.group(0), "") if inv else chunk
        inverse = None
        if inv and inv.group(1) != "null":
            i = inv.group(1)
            inverse = {"name": _ts_str(i, "name"), "cli": _ts_str(i, "cli"), "said": _ts_said(i)}
        out.append({"id": _ts_str(top, "id"), "name": _ts_str(top, "name"), "value": _ts_str(top, "value") or "",
                    "cli": _ts_str(top, "cli") or "", "said": _ts_said(top), "inverse": inverse})
    return out


# Verbs left out: the rules above cover adding (`todo add`, a cleaned title); the app's Undo is per device;
# Open only reads. Verbs whose command the guard refuses (reply, read, chat, stop...) are left out too.
NOT_SPOKEN = {"open", "undo", "add"}


def verb_words() -> str:
    """The prompt's section on verbs, generated from the app's table so the voice path uses the app's
    words (UI 18): each verb's name, its `todo` command, and how Alex says it."""
    seen = set()
    lines = ["## The app's verbs (web2/src/verbs.ts)", "",
             "Alex uses these words in the app. A phrase using a verb's name or one of its sayings means",
             "that verb; X and Y stand for tasks. Run the `todo` command shown, never anything else.", ""]
    for v in verbs_table():
        if v["id"] in NOT_SPOKEN:
            continue
        for name, cli, said, value in ((v["name"], v["cli"], v["said"], v["value"]),
                                       *(((v["inverse"]["name"], v["inverse"]["cli"], v["inverse"]["said"], ""),)
                                         if v["inverse"] and v["inverse"]["cli"] else ())):
            if not cli.startswith("todo ") or name in seen or cli.split()[1] not in nlguard.WRITE_COMMANDS:
                continue
            seen.add(name)
            bits = f"- {name.rstrip('…')}: `{cli}`" + (f" ({value})" if value else "")
            if said:
                bits += "; said as " + ", ".join(f'"{s}"' for s in said)
            lines.append(bits)
    return "\n".join(lines)


def task_tree(data_dir: Path) -> list[dict]:
    env = {**os.environ, "MAGICTODO_DATA": str(data_dir)}
    out = subprocess.run([str(TODO), "--json", "list", "--all"], env=env, check=True,
                         capture_output=True, text=True).stdout
    rows = json.loads(out)["tasks"]
    return [{k: r[k] for k in TREE_FIELDS if r.get(k) not in (None, "", [])} for r in rows]


# Extra context by where the phrase came from.
SOURCE_HINTS = {
    "keep": ("This phrase is a line Alex added to his To-do checklist in Google Keep (typed, or "
             "spoken to Google Assistant). If it reads as a command about the list (\"I did X\", "
             "\"add subtask ... to ...\", \"move X to friday\"), do that. Otherwise it is a new "
             "task: add it with the line, cleaned up and capitalised, as its title, due today "
             "(or on the day it names)."),
}


def build_prompt(phrase: str, tree: list[dict], source: str | None = None) -> str:
    today = views.today()
    hint = SOURCE_HINTS.get(source or "")
    return (f"Today is {today:%A} {today.isoformat()}.\n\n"
            f"{cli_reference()}\n\n{verb_words()}\n\n"
            f"## Current tasks (todo list --all --json, trimmed)\n\n"
            f"```json\n{json.dumps(tree, ensure_ascii=False, indent=0)}\n```\n\n"
            f"## The phrase\n\n{json.dumps(phrase, ensure_ascii=False)}\n"
            + (f"\n{hint}\n" if hint else ""))


def guard_command() -> str:
    return (f"PYTHONPATH={shlex.quote(str(PROJECT_ROOT))} "
            f"{shlex.quote(str(PYTHON))} -m magictodo.nlguard")


def guard_works() -> bool:
    """Run the hook once on a command it must refuse. If the hook can't start, Claude Code
    treats that as a non-blocking error and the call would fall through to the permission
    layer, so todo-nl refuses to launch claude at all."""
    probe = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}})
    try:
        p = subprocess.run(guard_command(), shell=True, input=probe, capture_output=True,
                           text=True, timeout=30, env={**os.environ, "MAGICTODO_NL_TRACE": ""})
        out = json.loads(p.stdout)
        return out["hookSpecificOutput"]["permissionDecision"] == "deny"
    except Exception:
        return False


def guard_settings() -> str:
    hook = guard_command()
    return json.dumps({
        "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook}]}]},
        "permissions": {"allow": ["Bash(todo *)", "Bash(todo)"], "deny": [], "defaultMode": "dontAsk"},
    })


def claude_command(prompt: str, model: str) -> list[str]:
    return ["claude", "-p", prompt, "--model", model, "--output-format", "json",
            "--system-prompt", SYSTEM,
            "--tools", "Bash",
            "--allowedTools", "Bash(todo *)", "Bash(todo)",
            "--permission-mode", "dontAsk",
            "--setting-sources", "",
            "--settings", guard_settings(),
            "--strict-mcp-config", "--disable-slash-commands",
            "--max-turns", "8"]


def claude_env(data_dir: Path, trace: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # stay on the Max plan
    tok = Path.home() / ".config/claude/oauth-token"
    if not env.get("CLAUDE_CODE_OAUTH_TOKEN") and tok.exists():
        env["CLAUDE_CODE_OAUTH_TOKEN"] = tok.read_text().strip()
    env["PATH"] = f"{TODO.parent}:{env.get('PATH') or RUN_PATH}:{RUN_PATH}"
    env["MAGICTODO_DATA"] = str(data_dir)
    env["MAGICTODO_SOURCE"] = "nl"
    env["MAGICTODO_NL_TRACE"] = str(trace)
    return env


def run_claude(prompt: str, model: str, data_dir: Path, workdir: Path) -> dict:
    """Run claude -p; return {ok, text, trace, cost, error}."""
    trace = workdir / "trace.jsonl"
    cwd = workdir / "cwd"   # an empty directory: no CLAUDE.md, nothing to read
    cwd.mkdir(exist_ok=True)
    if not guard_works():
        return {"ok": False, "text": "", "trace": [], "error": "the todo-nl guard hook is broken"}
    from . import metrics
    started, used = metrics.now(), metrics.used7d()
    try:
        p = subprocess.run(claude_command(prompt, model), cwd=cwd, env=claude_env(data_dir, trace),
                           capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        metrics.record_call("nl", metrics.Usage(), started=started, ok=False, model=model,
                            error=f"timed out after {TIMEOUT}s", prompt=prompt, used_start=used)
        return {"ok": False, "text": "", "trace": read_jsonl(trace), "error": f"timed out after {TIMEOUT}s"}
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {}
    text = str(out.get("result") or "").strip()
    ok = p.returncode == 0 and not out.get("is_error") and bool(text)
    err = None if ok else (out.get("subtype") or p.stderr.strip()[-300:] or f"exit {p.returncode}")
    metrics.record_call("nl", metrics.from_result(out), started=started, rc=p.returncode, ok=ok, model=model,
                        error=err, prompt=prompt, used_start=used,
                        extra={"commands": len(read_jsonl(trace))})
    return {"ok": ok, "text": text, "trace": read_jsonl(trace), "error": err,
            "cost": out.get("total_cost_usd"), "turns": out.get("num_turns")}


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def summary_line(text: str) -> str:
    lines = [ln.strip().strip("`*").strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


def notify(message: str, title: str = "To-do", *, tag: str | None = None, url: str | None = None,
           actions: list | None = None) -> str | None:
    """Push to Alex's phone through HA. Returns an error string, or None. `tag`: a later push with
    the same tag replaces the earlier; `url`: where a tap goes (clickAction); `actions`: buttons,
    a list of {"action", "title", optionally "behavior": "textInput"}."""
    payload: dict = {"title": title, "message": message}
    data = {k: v for k, v in (("tag", tag), ("clickAction", url), ("actions", actions)) if v}
    if data:
        payload["data"] = data
    try:
        token = HA_TOKEN.read_text().strip()
        req = urllib.request.Request(
            f"{HA_URL}/api/services/notify/{NOTIFY}", method="POST",
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15).read()
        return None
    except Exception as e:  # a failed notification must not lose the log line
        return f"{type(e).__name__}: {e}"


def handle(phrase: str, source: str = "cli", dry_run: bool = False, send: bool = True,
           model: str = MODEL, title: str = "To-do") -> dict:
    """Handle one phrase end to end. Returns the record that is also logged to nl.log."""
    start = time.monotonic()
    real_data = default_data_dir()
    with tempfile.TemporaryDirectory(prefix="todo-nl-") as tmp:
        work = Path(tmp)
        data_dir = real_data
        if dry_run:  # Claude runs for real, but against a copy of the data
            data_dir = work / "data"
            Store(real_data).export(data_dir)   # a new store there imports this copy
        store = Store(data_dir)
        before = len(store.events())
        tree = task_tree(data_dir)
        r = run_claude(build_prompt(phrase, tree, source), model, data_dir, work)
        changes = store.events()[before:]
    summary = summary_line(r["text"]) if r["ok"] else f'Couldn\'t handle "{phrase}": {r["error"]}'
    if not changes and r["ok"] and not summary.lower().startswith("nothing changed"):
        # A summary that claims changes when none happened would mislead.
        summary = f"Nothing changed. {summary}"
    rec = {"time": now_stamp(), "source": source, "phrase": phrase, "dry_run": dry_run,
           "ok": r["ok"], "summary": summary, "error": r.get("error"),
           "commands": [{"command": t["command"], "allowed": t["allowed"],
                         **({} if t["allowed"] else {"refused": t["reason"]})} for t in r["trace"]],
           "events": [{"op": e["op"], "task": e.get("task")} for e in changes],
           "model": model, "cost_usd": r.get("cost"), "turns": r.get("turns"),
           "seconds": round(time.monotonic() - start, 1)}
    if send and not dry_run:
        rec["notify_error"] = notify(summary, title)
    write_log(rec)
    return rec


def write_log(rec: dict) -> None:
    log = state_dir() / "nl.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="todo-nl", description="turn a spoken phrase into todo commands")
    p.add_argument("phrase", nargs="+")
    p.add_argument("--source", default="cli", help="where the phrase came from (logged)")
    p.add_argument("--dry-run", action="store_true",
                   help="run against a copy of the data; nothing real changes, no notification")
    p.add_argument("--no-notify", action="store_true")
    p.add_argument("--model", default=MODEL)
    p.add_argument("--json", action="store_true", help="print the whole log record")
    a = p.parse_args(argv)
    rec = handle(" ".join(a.phrase), a.source, a.dry_run, not a.no_notify, a.model)
    if a.json:
        print(json.dumps(rec, ensure_ascii=False, indent=1))
    else:
        for c in rec["commands"]:
            print(("  ran  " if c["allowed"] else "  REFUSED  ") + str(c["command"]), file=sys.stderr)
        print(rec["summary"])
    return 0 if rec["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
