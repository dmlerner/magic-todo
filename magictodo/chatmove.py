"""Refiling a chat out of a scratch folder into the folder its topic belongs in (todo pq1p, 2026-11-27;
docs/chat.md "Topic folders").

Alex: "are you sure you cant move old things correctly somehow? try." A chat that ran in a scratch folder
(`~/.local/share/magic-todo/work/<id>`: routed "none" before chats were routed by topic, a walkie-talkie
chat, which is never routed up front, or a routing call that failed) is refiled:

1. route.route picks its folder by topic (route.CHAT_PROMPT), making a topic folder when none fits;
2. the scratch folder's files are COPIED to `<folder>/chats/<chat id>/` (the scratch folder is kept: the
   transcript's earlier turns name paths in it, and the about job may still use a shared one);
3. its Claude sessions' transcripts (`~/.claude/projects/<slug>/<session>.jsonl` and the `<session>/`
   folder of subagent transcripts) move to the new folder's slug. Everything else Claude Code keeps per
   session (file-history, todos, session-env) is keyed by session id only. `--resume` finds a session
   from any folder anyway (checked 2026-11-27); the move keeps the transcripts with the folder's;
4. the run records' `cwd` and the task's folder (assignee_cwd) become the new folder, with a note.

Never while a turn is starting, running or finishing, or a message waits for one (checked inside the
state transaction, so a reply sent meanwhile waits for the move, then resumes in the new folder).
`todo chat --refile ID|all` does it by hand (the 2026-11-27 backfill); the poll's `sweep` refiles idle
chats still in scratch, a few a poll (`chat_refile: false` in dispatch.json turns that off).
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
from pathlib import Path

from . import chat, route, runner, topics
from .runner import log, state_lock

ACTIVE = ("starting", "running", "finishing")
SKIP_COPY = shutil.ignore_patterns(".claude", "node_modules", "venv", ".venv", "__pycache__", ".cache")
COPY_MAX = 200 * 1024 * 1024     # a scratch folder bigger than this is not copied (its files stay in scratch)
SWEEP_MAX = 1                    # chats the poll refiles at once (each waits on a routing call)


def chat_runs(runs: dict, tid: str) -> dict:
    return {k: r for k, r in runs.items() if r.get("task") == tid}


def busy(state: dict, tid: str) -> str | None:
    """Why the chat can't be moved now, or None."""
    for k, r in chat_runs(state["runs"], tid).items():
        if r["status"] in ACTIVE:
            return f"its turn is {r['status']}"
        if runner.queued_reply(r):
            return "a message waits for an answer"
        if (state.get("early") or {}).get(k):
            return "messages wait for its first turn"
    return None


def sessions(rs: dict) -> list[str]:
    out = []
    for r in rs.values():
        for sid in (r.get("session_id"), r.get("resumed_from")):
            if sid and sid not in out:
                out.append(sid)
    return out


def where(tasks: dict, t: dict) -> Path:
    from . import dispatch
    return dispatch.task_cwd(tasks, t)


def in_scratch(tasks: dict, t: dict) -> bool:
    return chat.is_chat(t) and not chat.is_incognito(t) and chat.is_scratch(where(tasks, t))


def tree_size(p: Path, cap: int) -> int:
    """Bytes under `p` (what copytree would copy), counting up to just past `cap`."""
    total = 0
    for root, dirs, files in os.walk(p):
        dirs[:] = [d for d in dirs if d not in (".claude", "node_modules", "venv", ".venv", "__pycache__", ".cache")]
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
            if total > cap:
                return total
    return total


def copy_files(old: Path, dest: Path, tid: str) -> dict:
    """Copy the scratch folder's files to dest/chats/<tid>/. {"copied": path|None, "files": n, "why": ...}."""
    if not old.is_dir() or not any(e for e in old.iterdir() if e.name not in (".claude",)):
        return {"copied": None, "files": 0, "why": "nothing in the scratch folder"}
    size = tree_size(old, COPY_MAX)
    if size > COPY_MAX:
        return {"copied": None, "files": 0, "why": f"scratch folder over {COPY_MAX >> 20} MB: left in place"}
    target = dest / "chats" / tid
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(old, target, symlinks=True, dirs_exist_ok=True, ignore=SKIP_COPY)
    n = sum(len(fs) for _, _, fs in os.walk(target))
    return {"copied": str(target), "files": n, "bytes": size}


def move_sessions(sids: list[str], old: Path, dest: Path, own: bool) -> dict:
    """Move the sessions' transcripts (and their <sid>/ folders) to dest's slug dir. `own`: the scratch
    folder was the chat's alone, so every transcript in its slug dir is the chat's and moves too."""
    base = topics.projects_dir()
    to = base / topics.slug(dest)
    ids = list(sids)
    if own:
        try:
            ids += [f.stem for f in sorted((base / topics.slug(old)).glob("*.jsonl")) if f.stem not in ids]
        except OSError:
            pass
    moved, there, missing, clash = [], [], [], []
    for sid in ids:
        found = next(iter(base.glob(f"*/{sid}.jsonl")), None)
        if found is None:
            missing.append(sid)
            continue
        if found.parent == to:
            there.append(sid)
            continue
        if (to / found.name).exists():
            clash.append(sid)
            continue
        to.mkdir(parents=True, exist_ok=True)
        found.rename(to / found.name)
        side = found.parent / sid
        if side.is_dir() and not (to / sid).exists():
            side.rename(to / sid)
        moved.append(sid)
    return {"moved": moved, "there": there, "missing": missing, "clash": clash}


def refile(store, tid: str, rec: dict, dry_run: bool = False, again: bool = False) -> dict:
    """Move chat `tid` to the folder of routing record `rec` (route.route's: existing or topic). Returns
    {"id", "status": moved|skipped|would-move, "why", "to", ...}. `again`: a chat this already refiled
    may be moved on (a pick put right by hand): its transcripts and its `chats/<id>/` files go along."""
    from . import dispatch, ops
    tasks = store.read()
    t = tasks.get(tid)
    out = {"id": tid, "title": (t or {}).get("title", ""), "decision": rec.get("decision"), "rel": rec.get("rel"),
           "reason": rec.get("reason")}
    if not t or not chat.is_chat(t) or chat.is_incognito(t):
        return {**out, "status": "skipped", "why": "not a chat that can be filed"}
    old = where(tasks, t)
    if not chat.is_scratch(old):
        with state_lock(store) as box:
            prev = (box["state"].get("routes") or {}).get(tid) or {}
            box["state"] = None
        if not (again and prev.get("refiled")):
            return {**out, "status": "skipped", "why": "not in a scratch folder"}
    else:
        again = False
    if rec.get("decision") not in ("existing", "topic") or not rec.get("folder"):
        return {**out, "status": "skipped", "why": rec.get("error") or f"routing said {rec.get('decision')}"}
    dest = Path(rec["folder"])
    if dry_run:
        return {**out, "status": "would-move", "to": str(dest), "from": str(old)}
    if rec["decision"] == "topic":
        topics.make(rec["rel"], rec.get("about") or "", tid)
    if not dest.is_dir():
        return {**out, "status": "skipped", "why": f"no folder {dest}"}
    with state_lock(store) as box:   # a quick look first: don't copy for a chat that is talking
        why = busy(box["state"], tid)
        box["state"] = None
    if why:
        return {**out, "status": "skipped", "why": why, "busy": True}
    if again and dest.resolve() == old.resolve():
        return {**out, "status": "skipped", "why": "already there"}
    files = {} if again else copy_files(old, dest, tid)
    own = not again and old.name == tid
    with state_lock(store) as box:
        st = box["state"]
        why = busy(st, tid)
        if why:
            box["state"] = None
            return {**out, "status": "skipped", "why": why, "busy": True, **files}
        rs = chat_runs(st["runs"], tid)
        moved = move_sessions(sessions(rs), old, dest, own)
        for r in rs.values():
            if r.get("cwd") and (chat.is_scratch(r["cwd"]) or (again and Path(r["cwd"]) == old)):
                r["cwd"] = str(dest)
        if again and (old / "chats" / tid).is_dir() and not (dest / "chats" / tid).exists():
            (dest / "chats").mkdir(parents=True, exist_ok=True)
            shutil.move(str(old / "chats" / tid), str(dest / "chats" / tid))
            files = {"copied": str(dest / "chats" / tid)}
        routes = st.setdefault("routes", {})
        was = routes.get(tid)
        routes[tid] = {**rec, "refiled": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                       "from": (was or {}).get("from") if again else str(old),
                       **({"was": {k: was.get(k) for k in ("decision", "reason", "at", "rel")}} if was else {})}
        with store.transaction("claude") as txn:
            cur = txn.tasks[tid]
            label = f"life/{rec['rel']}" if rec.get("rel") and not str(rec["rel"]).startswith("/") else str(dest)
            kept = f" Its files are copied to {label}/chats/{tid}/." if files.get("copied") else ""
            note = (f"[{dt.date.today().isoformat()} Claude] Moved from {'' if again else 'its scratch folder '}{old} to {label}"
                    f"{', a new topic folder' if rec['decision'] == 'topic' else ''} (filed by topic"
                    f"{': ' + rec['reason'] if rec.get('reason') else ''}).{kept} Change the folder to file it elsewhere.")
            ops.edit(txn, tid, assignee_cwd=str(dest), notes=dispatch.add_note(cur["notes"], note))
    dispatch.link_scratch_memory(dest)
    ok = not moved["clash"] and all(any(topics.projects_dir().glob(f"*/{s}.jsonl")) for s in sessions(rs))
    return {**out, "status": "moved", "to": str(dest), "from": str(old), **files, "sessions": moved, "verified": ok}


def candidates(store, archived: bool = False) -> list[dict]:
    """Chats in a scratch folder (archived ones too with `archived`)."""
    tasks = store.read()
    return [t for t in tasks.values() if in_scratch(tasks, t) and (archived or not t["archived"])]


def refile_cmd(store, which: str, to: str | None = None, dry_run: bool = False, archived: bool = False,
               model: str = route.MODEL) -> list[dict]:
    """`todo chat --refile ID|all [--to FOLDER]`: route (or take FOLDER) and move each chat."""
    from . import model as m
    tasks = store.read()
    if which == "all":
        todo = candidates(store, archived)
    else:
        todo = [m.resolve(tasks, x.strip()) for x in which.split(",") if x.strip()]
    cands = route.candidates()
    out = []
    for t in todo:
        if to:
            p = Path(os.path.expanduser(to))
            p = p if p.is_absolute() else topics.life_root() / to
            rel = str(p.relative_to(topics.life_root())) if str(p).startswith(str(topics.life_root()) + "/") else str(p)
            rec = {"decision": "existing", "folder": str(p), "rel": rel, "reason": "chosen by hand"}
        else:
            rec = route.route(t, model, cands=cands)
            if rec.get("decision") == "topic":   # later chats in this batch may reuse it
                cands["allowed"].setdefault(rec["rel"], rec["folder"])
                cands["projects"].append((rec["rel"], rec.get("about") or ""))
        res = refile(store, t["id"], rec, dry_run=dry_run, again=bool(to))
        res["cost"] = rec.get("cost")
        log(f"refile {t['id']} {t['title'][:50]!r}: {res['status']} {res.get('rel') or ''} {res.get('why') or ''}".rstrip())
        out.append(res)
    return out


def follow(store) -> list[dict]:
    """A chat whose folder Alex changed (the chat header's folder, `todo edit --cwd`) takes its
    conversation along before its next turn: its runs' cwd becomes the new folder, its transcripts
    move to that folder's slug and its `chats/<id>/` files go too. Otherwise a reply would resume in
    the old folder (runner.run_reply runs in the run's cwd, not the task's)."""
    tasks = store.read()
    out = []
    with state_lock(store) as box:
        st = box["state"]
        for t in tasks.values():
            if not chat.is_chat(t) or chat.is_incognito(t) or t["archived"] or not t["assignee_cwd"]:
                continue
            rs = chat_runs(st["runs"], t["id"])
            dest = Path(os.path.expanduser(t["assignee_cwd"]))
            olds = sorted({r["cwd"] for r in rs.values() if r.get("cwd") and Path(r["cwd"]) != dest})
            if not olds or not dest.is_dir() or any(r["status"] in ACTIVE for r in rs.values()):
                continue   # a message waiting is fine: it starts after this, in the new folder
            for old in olds:
                mine = {k: r for k, r in rs.items() if r.get("cwd") == old}
                moved = move_sessions(sessions(mine), Path(old), dest, own=False)
                src = Path(old) / "chats" / t["id"]
                if src.is_dir() and not (dest / "chats" / t["id"]).exists():
                    (dest / "chats").mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dest / "chats" / t["id"]))
                for r in mine.values():
                    r["cwd"] = str(dest)
                out.append({"id": t["id"], "from": old, "to": str(dest), "sessions": moved})
                log(f"chat {t['id']} follows its folder: {old} -> {dest} ({len(moved['moved'])} transcripts)")
        if not out:
            box["state"] = None
    for o in out:
        from . import dispatch
        dispatch.link_scratch_memory(Path(o["to"]))
    return out


def sweep(store, cfg: dict) -> list[dict]:
    """The poll's refiling (outside its state transaction): open chats still in scratch whose turn has
    ended and that were not refiled (or tried) before, SWEEP_MAX at a time. Mostly walkie-talkie chats
    (never routed up front) and routing calls that failed."""
    if not cfg.get("chat_refile", True):
        return []
    follow(store)
    tasks = store.read()
    with state_lock(store) as box:
        st = box["state"]
        box["state"] = None
    routes = st.get("routes") or {}
    todo = []
    for t in tasks.values():
        if t["archived"] or t["status"] != "open" or not in_scratch(tasks, t):
            continue
        rec = routes.get(t["id"]) or {}
        if rec.get("refiled") or rec.get("refile_tried"):
            continue
        rs = chat_runs(st["runs"], t["id"])
        if not rs or busy(st, t["id"]) or not sessions(rs):
            continue   # never ran (route_new places it), or talking now
        todo.append(t)
    out = []
    for t in todo[:SWEEP_MAX]:
        rec = route.route(t, cfg.get("route_model") or route.MODEL)
        res = refile(store, t["id"], rec)
        if res["status"] != "moved" and not res.get("busy"):   # talking again: try next poll
            with state_lock(store) as box:
                r = box["state"].setdefault("routes", {}).setdefault(t["id"], {})
                r["refile_tried"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
                r.setdefault("decision", rec.get("decision"))
                if res.get("why"):
                    r["refile_why"] = res["why"][:200]
        log(f"refile {t['id']} {t['title'][:50]!r}: {res['status']} {res.get('rel') or ''} {res.get('why') or ''}".rstrip())
        out.append(res)
    return out
