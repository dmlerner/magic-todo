"""Past work: find what earlier tasks already found or made (todo 3rkw, docs/past-work.md).

`todo search WORDS` looks through every task, open, done or archived (never a chat: `todo chat
--search` has those): its title, notes and Claude's result, and the label and path of every file
it named (ARTIFACT lines). Every word must match somewhere; plain lower-case substrings, or one
"/regex/" (textmatch.py). Ranked: all words in the title first, then the most recently touched.

Each hit says where the work is: the task's folder (a project under life/, or its scratch folder
~/.local/share/magic-todo/work/<id> when that still exists), the files it named, and a snippet of
the result around the first word the title lacks. Every session todo-dispatch starts is told to
run it before research or an errand (runner.QUEUE), so work done once is built on, not redone.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import chat, projects, textmatch
from .model import TodoError
from .nl import state_dir

SNIPPET = 220
RESULT_HEAD = 160


def _flat(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def snippet(text: str, find) -> str:
    flat = _flat(text)
    if isinstance(find, re.Pattern):
        m = find.search(flat)
        i = m.start() if m else -1
    else:
        i = flat.lower().find(find)
    if i < 0:
        return flat[:SNIPPET] + ("…" if len(flat) > SNIPPET else "")
    a = max(0, i - SNIPPET // 3)
    b = min(len(flat), a + SNIPPET)
    return ("…" if a else "") + flat[a:b].strip() + ("…" if b < len(flat) else "")


def scratch_dir(tid: str) -> Path:
    return state_dir() / "work" / tid   # dispatch.work_root()


def folder(t: dict) -> str | None:
    """Where the task's work is: its folder as Alex says it (projects.rel), or its scratch folder."""
    cwd = t.get("assignee_cwd")
    if cwd:
        return cwd if cwd.startswith(projects.SCRATCH) else projects.rel(cwd)
    d = scratch_dir(t["id"])
    if d.is_dir() and any(d.iterdir()):
        return str(d)
    return None


def _when(t: dict) -> str:
    return str(t.get("completed") or t.get("archived") or t.get("created") or "")


def search(store, q: str, limit: int = 20) -> dict:
    """{"query", "results": [{id, title, status, when, folder, result, snippet, files: [{label, path}]}], "more"}."""
    rx = textmatch.query_regex(q)
    if isinstance(rx, str):
        raise TodoError(f"bad regex: {rx}")
    ws = [w for w in q.lower().split() if w] if rx is None else []
    if rx is None and not ws:
        raise TodoError("search for what? (empty query)")
    tasks = store.read()
    files: dict[str, list[dict]] = {}
    for a in store.artifacts():
        files.setdefault(a["task"], []).append(a)
    found = []
    for t in tasks.values():
        if chat.is_chat(t):
            continue
        fs = files.get(t["id"], [])
        title = t["title"] or ""
        body = "\n".join([t.get("notes") or "", t.get("assignee_result") or "",
                          *(f"{a['label']} {a['target']}" for a in fs)])
        if rx is not None:
            if not (rx.search(title) or rx.search(body)):
                continue
            in_title, find = bool(rx.search(title)), rx
        else:
            hay = (title + "\n" + body).lower()
            if not all(w in hay for w in ws):
                continue
            missing = [w for w in ws if w not in title.lower()]
            in_title, find = not missing, (missing[0] if missing else None)
            phrase = " ".join(ws)
            if len(ws) > 1 and not in_title and phrase in _flat(hay):
                in_title, find = None, phrase   # the words together: between the title and scattered words
        res = _flat(t.get("assignee_result") or "")
        hit = {"id": t["id"], "title": title, "status": "archived" if t.get("archived") else t["status"],
               "when": _when(t)[:10], "folder": folder(t),
               "result": res[:RESULT_HEAD] + ("…" if len(res) > RESULT_HEAD else ""),
               "files": [{"label": a["label"], "path": a["target"]} for a in fs]}
        if find is not None:
            src = next((s for s in (t.get("assignee_result") or "", t.get("notes") or "",
                                    "\n".join(f"{a['label']} {a['target']}" for a in fs))
                        if (find.search(s) if isinstance(find, re.Pattern) else find in s.lower())), "")
            if src:
                hit["snippet"] = snippet(src, find)
        found.append((0 if in_title else 1 if in_title is None else 2, hit))
    found.sort(key=lambda r: r[1]["when"], reverse=True)
    found.sort(key=lambda r: r[0])   # stable: newest first within each rank
    return {"query": q, "results": [h for _, h in found[:limit]], "more": len(found) > limit}


def text(r: dict) -> str:
    """The CLI's lines: one block per hit."""
    out = []
    for h in r["results"]:
        out.append(f"{h['id']}  [{h['status']}{' ' + h['when'] if h['when'] else ''}]  {h['title'][:100]}")
        if h["folder"]:
            out.append(f"    folder: {h['folder']}")
        for f in h["files"][:5]:
            out.append(f"    file: {f['path']}  ({f['label']})")
        if h["result"]:
            out.append(f"    result: {h['result']}")
        if h.get("snippet") and h["snippet"] not in h["result"]:
            out.append(f"    match: {h['snippet']}")
    if r["more"]:
        out.append("... more: raise -n, or add words")
    return "\n".join(out) or f"nothing matches {r['query']!r}"
