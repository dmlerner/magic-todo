"""PreToolUse hook for todo-nl's claude -p run: the only thing it may run is `todo`.

claude -p is also limited by --tools Bash, --allowedTools and --permission-mode dontAsk. This
hook is the second wall, and the one that decides what actually runs:

- The tool must be Bash and the command must be one plain `todo <subcommand> ...` call: no
  pipes, `;`, `&&`, redirects, `$`, backticks, subshells or environment assignments.
- The command is parsed into words and rebuilt from them, every word shell-quoted, as
  `MAGICTODO_SOURCE=nl MAGICTODO_DATA=<dir> <project>/bin/todo <words>`. That rebuilt
  command is what runs, so the shell never sees anything Claude typed except as literal
  arguments to bin/todo.
- At most MAX_WRITES changing commands, and MAX_ARCHIVES archives, per phrase. A misheard
  "delete everything" can't empty the list even if the model tries.

Every decision is appended to $MAGICTODO_NL_TRACE (JSON lines) so todo-nl can report and
log the commands that ran. Run as `python -m magictodo.nlguard`; reads the hook JSON on stdin.
Any error exits 2, which blocks the call. Claude Code's own permission layer alone is not
enough: in dontAsk mode it still auto-allows read-only commands such as `echo` and `cat`.
"""

import json
import os
import shlex
import sys
from pathlib import Path

from .store import PROJECT_ROOT

TODO = PROJECT_ROOT / "bin" / "todo"
READ_COMMANDS = {"list", "show", "log", "ready", "blocked", "summary", "glance", "history"}
WRITE_COMMANDS = {"add", "capture", "done", "undo", "snooze", "unsnooze", "edit", "move", "archive", "unarchive", "block", "unblock"}
MAX_WRITES = 6
MAX_ARCHIVES = 2
# Unquoted, these are shell syntax. `$` and backticks also expand inside double quotes, so
# they are refused anywhere; the model can drop them from a title.
FORBIDDEN_ANYWHERE = ("$", "`", "\n", "\r", "\\")
OPERATOR_CHARS = set("();<>|&")


class Refused(Exception):
    pass


def parse(command: str) -> list[str]:
    """`todo ...` -> the words after `todo`. Raises Refused for anything else."""
    for ch in FORBIDDEN_ANYWHERE:
        if ch in command:
            raise Refused(f"the command may not contain {ch!r}")
    lex = shlex.shlex(command, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        words = list(lex)
    except ValueError as e:  # unbalanced quotes
        raise Refused(f"could not parse the command: {e}") from None
    # With punctuation_chars, unquoted ();<>|& come out as their own tokens. A quoted
    # "a (b)" stays one word, so titles with brackets still work.
    for w in words:
        if w and set(w) <= OPERATOR_CHARS:
            raise Refused("only one plain `todo` command, no pipes, ;, && or redirects")
    if not words or words[0] not in ("todo", str(TODO)):
        raise Refused("the only command you may run is `todo`")
    args = words[1:]
    sub = next((a for a in args if not a.startswith("-")), None)
    if sub is None and not any(a in ("-h", "--help") for a in args):
        raise Refused("name a todo subcommand")
    if sub is not None and sub not in READ_COMMANDS | WRITE_COMMANDS:
        raise Refused(f"unknown todo subcommand {sub!r}")
    if "--source" in args or any(a.startswith("--source=") for a in args):
        raise Refused("--source is set for you")
    return args


def subcommand(args: list[str]) -> str | None:
    return next((a for a in args if not a.startswith("-")), None)


def read_trace(path: Path | None) -> list[dict]:
    if not path or not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def decide(event: dict, trace: list[dict], data_dir: str) -> tuple[bool, str, str | None]:
    """(allowed, reason, rebuilt command)."""
    if event.get("tool_name") != "Bash":
        return False, f"tool {event.get('tool_name')!r} is not available; only `todo` via Bash", None
    command = str((event.get("tool_input") or {}).get("command", ""))
    try:
        args = parse(command)
    except Refused as e:
        return False, str(e), None
    sub = subcommand(args)
    allowed = [t for t in trace if t.get("allowed")]
    if sub in WRITE_COMMANDS:
        writes = sum(1 for t in allowed if t.get("sub") in WRITE_COMMANDS)
        if writes >= MAX_WRITES:
            return False, f"at most {MAX_WRITES} changes per phrase; stop and say what is left", None
        if sub == "archive":
            # `archive A B` archives two: count tasks named, not calls.
            named = sum(1 for a in args[args.index("archive") + 1:] if not a.startswith("-"))
            if sum(t.get("n", 1) for t in allowed if t.get("sub") == "archive") + named > MAX_ARCHIVES:
                return False, f"at most {MAX_ARCHIVES} archives per phrase", None
    # Quote the value, not the whole NAME=value word: a quoted word is a command, not an assignment.
    rebuilt = (f"MAGICTODO_SOURCE=nl MAGICTODO_DATA={shlex.quote(data_dir)} "
               + shlex.join([str(TODO), *args]))
    return True, "ok", rebuilt


def main() -> int:
    event = json.load(sys.stdin)
    trace_path = Path(os.environ["MAGICTODO_NL_TRACE"]) if os.environ.get("MAGICTODO_NL_TRACE") else None
    data_dir = os.environ.get("MAGICTODO_DATA") or str(PROJECT_ROOT / "data")
    trace = read_trace(trace_path)
    allowed, reason, rebuilt = decide(event, trace, data_dir)
    command = (event.get("tool_input") or {}).get("command")
    sub = None
    if allowed:
        sub = subcommand(parse(command))
    if trace_path:
        with open(trace_path, "a") as fh:
            fh.write(json.dumps({"tool": event.get("tool_name"), "command": command,
                                 "allowed": allowed, "reason": reason, "sub": sub,
                                 "n": sum(1 for a in parse(command)[1:] if not a.startswith("-")) if allowed and sub == "archive" else 1}) + "\n")
    if not allowed:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                      "permissionDecisionReason": reason}}
    else:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                      "permissionDecisionReason": "plain todo command",
                                      "updatedInput": {**event["tool_input"], "command": rebuilt}}}
    print(json.dumps(out))
    return 0


def deny_on_error() -> int:
    """Fail closed: a crashed hook would otherwise let the tool call through."""
    try:
        return main()
    except Exception as e:
        print(f"todo-nl guard error, refusing: {type(e).__name__}: {e}", file=sys.stderr)
        return 2  # exit 2 blocks the tool call


if __name__ == "__main__":
    sys.exit(deny_on_error())
