"""Which model a Claude task's run uses (todo 6fn9, docs/quota.md "Tasks and chats: Sonnet or Opus per task").

Opus was 96% of magic-todo's Claude spend in the week to 2026-11-27. Backlog tickets moved to Sonnet under
todo zcm5 (backlog.session_model); this does the same for everything else the dispatcher runs:

- a task Alex assigns: the intake call (coordinator.intake, haiku, one call before its first run) sizes it
  trivial | routine | hard. trivial: tags model:sonnet + effort:low (as before); routine: tags model:sonnet;
  hard (or unsure, or the call failed): no tag, so claude's default, Opus. The reason is on the intake
  record, in the task's notes and on the run (`model_pick`), and the run's first step says it.
- a chat: Sonnet (they are quick lookups by design), unless its task has a model: tag. The chat session is
  told to tag its own chat model:opus when Alex asks for Opus or the talk turns into real thinking; the
  next reply turn reads the tag (Tasks.reply_model).
- escalation, never the other way: a retry after a failed or interrupted run on a model this module (or
  the intake, or the backlog) picked cheap runs on Opus, and so does a run that ended
  `STATUS: needs-opus <why>` (a cheap session that found the work too hard; it resumes the same session).
- Alex's own model: tag (the app's model picker) always wins and is never escalated.
- setting `task_model`: auto (all of the above) | default (only the old trivial sizing; chats on the
  default). `todo settings task_model=default` flips it back.

`pick` returns {"model", "by", "why"}: by is tag (a model: tag nobody here set), intake, backlog, chat,
escalated or default. dispatch stores it on the run as `model_pick`; runner shows `why` on the run's first
step and records by and why in metrics.db (claude_calls.extra).
"""
from __future__ import annotations

SETTING = "task_model"
CHOICES = ("auto", "default")
CHEAP = ("sonnet", "haiku")
STRONG = "opus"
CHAT_MODEL = "sonnet"
BACKLOG_TAG = "backlog"   # backlog.TAG / dispatch.BACKLOG_TAG
SIZE_TAGS = {"trivial": ("model:sonnet", "effort:low"), "routine": ("model:sonnet",)}
NEEDS_OPUS = "Needs Opus: "   # runner.parse_result puts what the session said after this


def is_auto(cfg: dict) -> bool:
    return str(cfg.get(SETTING) or "auto").strip().lower() != "default"


def size_tags(size: str | None, cfg: dict) -> tuple[str, ...]:
    """The tags an intake size puts on a task: routine gets Sonnet only under task_model=auto."""
    if size == "routine" and not is_auto(cfg):
        return ()
    return SIZE_TAGS.get(size or "", ())


def tag_model(t: dict, models=("sonnet", "haiku", "opus", "fable")) -> str | None:
    for tag in t.get("tags") or []:
        if tag.startswith("model:") and tag[6:] in models:
            return tag[6:]
    return None


def tag_by(t: dict, intake: dict | None) -> str:
    """Who put the task's model: tag there: backlog, intake (it still matches what the intake applied),
    or tag (Alex, or a session: theirs is never escalated)."""
    m = tag_model(t)
    if BACKLOG_TAG in (t.get("tags") or []):
        return "backlog"
    rec = intake or {}
    applied = [x for x in (rec.get("tags") or SIZE_TAGS.get(rec.get("size") or "", ())) if x.startswith("model:")]
    if rec.get("applied") and not rec.get("skipped") and m and f"model:{m}" in applied:
        return "intake"
    return "tag"


def pick(t: dict, cfg: dict, *, chat: bool = False, intake: dict | None = None,
         escalate: str | None = None) -> dict:
    """The model run `t` starts on. `escalate`: why the previous run of this cycle calls for Opus (it
    failed on a cheap model, or asked for Opus); only a model picked here, by the intake or by the
    backlog is raised."""
    m = tag_model(t)
    reason = ((intake or {}).get("reason") or "").strip()
    if m:
        by = tag_by(t, intake)
        why = (f"picked at intake: {reason}" if by == "intake" and reason else
               "sized at intake" if by == "intake" else
               "the backlog's choice" if by == "backlog" else "the task's model: tag")
    elif chat and is_auto(cfg):
        m, by, why = CHAT_MODEL, "chat", "chats run on Sonnet"
    else:
        m, by = cfg.get("model"), "default"
        size = (intake or {}).get("size")
        why = (f"judged hard at intake: {reason}" if size in ("hard", "normal") and reason and is_auto(cfg)
               else "the default model")
    if escalate and by != "tag" and (m in CHEAP) and is_auto(cfg):
        return {"model": STRONG, "by": "escalated", "why": f"{escalate} (was {m})"}
    return {"model": m, "by": by, "why": why}


def shown_why(p: dict | None) -> str:
    """What the run's first step says about the choice: nothing for a plain tag or the plain default."""
    p = p or {}
    return "" if p.get("by") == "tag" or p.get("why") in (None, "", "the default model") else p["why"]


def escalation(prev: dict | None) -> str | None:
    """Why the next run of this cycle should go to Opus, from the previous run's record, or None. A cut-off
    that was nobody's fault (a reboot, a launch fault, the usage limit, the read-only lane asking for the
    folder) is not a reason."""
    if not prev:
        return None
    p = prev.get("model_pick") or {}
    if prev.get("opus_needed"):
        return f"the {p.get('model') or 'cheaper'} session asked for Opus"
    if p.get("by") == "escalated":
        return p.get("why") or "escalated earlier in this cycle"   # never back down within a cycle
    ran = (prev.get("model_pick") or {}).get("model") or prev.get("model")
    if ran not in CHEAP or (prev.get("model_pick") or {}).get("by") == "tag":
        return None
    if prev["status"] == "failed":
        return "retry after a failed run"
    if prev["status"] == "interrupted" and not (prev.get("reboot_interrupted") or prev.get("launch_fault")
                                                or prev.get("write_needed")):
        return "retry after an interrupted run"
    if prev["status"] == "handed_back":
        return "rerun after a hand-back"
    return None


RUN_NOTE = """

## This run is on {model}

It runs on {model} to save quota ({why}; docs/quota.md, todo 6fn9). If the task turns out to need deeper
reasoning than you can give it (a design call, a subtle bug, changes across many files, a money, legal or
health decision you are unsure of), don't push on blindly: put what you found and what is hard in your final
message and make its last line `STATUS: needs-opus <what is hard>`. The same session then continues on Opus.
"""

CHAT_NOTE = """
This chat runs on Sonnet to save quota (todo 6fn9). If Alex asks for Opus (or a smarter or deeper model),
or the talk turns into real thinking (design trade-offs, debugging, a money, legal or health decision)
rather than quick lookups, run `{todo} edit {chat} --tag model:opus` and tell him his next message is
answered by Opus. Work you file as a job picks its own model.
"""


def run_note(p: dict) -> str:
    """The prompt section for a run the intake put on a cheap model (none for Alex's own tag, Opus, a chat
    or a backlog ticket: those two have their own notes, chat.CHAT_NOTE above and backlog.CHEAP_NOTE)."""
    if p.get("model") not in CHEAP or p.get("by") != "intake":
        return ""
    return RUN_NOTE.format(model=p["model"].capitalize(), why=p.get("why") or "picked per task")
