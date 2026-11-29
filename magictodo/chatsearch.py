"""Searching chats (todo 3g78, docs/chat.md "Search"). Two kinds, both over every chat (open and
archived, never an erased incognito one):

- **Text** (`search`): every word of the query, as typed, somewhere in the chat: its title, Alex's
  messages or Claude's answers. Plain substrings over the whole conversation, fast enough for each
  keystroke (the app also matches titles fuzzily on its own, lib/fuzzy.ts). Ranked: all words in the
  title, then the newest. Each hit carries a snippet around the first word the title lacks.
- **AI** (`ask`): a cheap `claude -p` (route.ask: no tools, one turn, `MODEL`) reads a short digest of
  the newest `AI_MAX_CHATS` chats and names the ones that answer the question, best first, each with
  a one-line reason. For "the chat where we talked about the dryer's power draw" when no word matches.
  Incognito chats are left out of what it reads.
- **Quick Claude** (`quick`, todo 3wrp): the same idea in about a second, run as Alex types in the app's
  Claude mode: one line per chat (title, start of his messages), ids only, haiku at effort low through a
  warm process (warmclaude.py). `ask` stays as the deeper look ("Look deeper" in the app).

Pure functions over the store; the route (`GET /api/chats/search`) and `todo chat --search` call them.
"""

from __future__ import annotations

import json
import re

from . import chat, route, textmatch, warmclaude
from .model import TodoError

MODEL = "haiku"
AI_MAX_CHATS = 150     # newest first; older ones are left to the text search
AI_PER_CHAT = 900      # characters of digest per chat
AI_MAX_RESULTS = 8
AI_TIMEOUT = 120.0
SNIPPET = 140          # characters around the matched word

AI_SYSTEM = ("You find conversations in a list. Answer with JSON only, no prose, no code fence: "
             '{"results": [{"id": "<chat id>", "why": "<under 15 words>"}]}.')

AI_PROMPT = """Alex is looking for one of his past chats with Claude. His words:

{query}

Below are his chats, newest first: id, date, title, then what he said (D:) and what Claude answered (C:),
cut short. Name the chats that best match what he is looking for, best first, at most {n}. Only list
chats that plausibly match; an empty list is fine. "why" says in a few words what in the chat matches.

{chats}"""


def chats(store) -> list[dict]:
    """Every chat, the one Alex last spoke in first."""
    ts = [t for t in store.read().values() if chat.is_chat(t)]
    return sorted(ts, key=chat.last_said, reverse=True)


def conversation(store, task: dict) -> list[tuple[str, str]]:
    """The chat as (who, text) pairs, "alex" or "claude", in order: the first message, then each
    `message` step and each top-level `text` step (a result step only when its turn said nothing,
    the same rule as the app's chatItems)."""
    out = [("alex", chat.message(task))]
    said: dict[str, set[str]] = {}
    for s in store.steps(task=task["id"]):
        d, turn = s.get("data") or {}, f"{s['run']}:{s['turn']}"
        if s["kind"] == "message" and d.get("from") == "dispatcher":
            continue   # a finished job woke the chat (chatwake): not Alex's words
        if s["kind"] == "message":
            out.append(("alex", str(d.get("text") or s["summary"]).strip()))
        elif s["kind"] == "text" and not d.get("sub"):
            t = str(d.get("text") or s["summary"]).strip()
            if t:
                out.append(("claude", t))
                said.setdefault(turn, set()).add(t)
        elif s["kind"] == "result":
            t = str(d.get("text") or "").strip()
            if t and t not in said.get(turn, set()):
                out.append(("claude", t))
    return [(w, t) for w, t in out if t]


WATCH_CHATS = 4          # newest open chats on the watch (docs/watch-chat.md)
WATCH_TURNS = 6          # their last messages
WATCH_TEXT = 700         # characters per message


def for_watch(store) -> list[dict]:
    """The chats the watch shows, in the glance: the newest open, non-incognito ones, each with its last
    messages (who "d" Alex / "c" Claude, plain text) and whether Claude is answering now."""
    runs = store.runs()
    going = {r["task"] for r in runs.values() if r["status"] in ("running", "finishing") or
             any(x.get("status") in ("queued", "running") for x in r.get("replies", []))}
    has_run = {r["task"] for r in runs.values()}
    out = []
    for t in chats(store):
        if t["status"] != "open" or t["archived"] or chat.is_incognito(t):
            continue
        conv = conversation(store, t)[-WATCH_TURNS:]
        out.append({"id": t["id"], "title": t["title"], "running": t["id"] in going or t["id"] not in has_run,
                    "turns": [{"w": "d" if w == "alex" else "c", "t": chat.wrist_text(x, WATCH_TEXT)} for w, x in conv]})
        if len(out) >= WATCH_CHATS:
            break
    return out


def words(q: str) -> list[str]:
    return [w for w in q.lower().split() if w]


def snippet(text: str, word: str | re.Pattern) -> str:
    """About SNIPPET characters of `text` around the first `word` (or match of a regex), on one line."""
    flat = re.sub(r"\s+", " ", text)
    if isinstance(word, re.Pattern):
        m = word.search(flat)
        i = m.start() if m else -1
    else:
        i = flat.lower().find(word)
    if i < 0:
        return flat[:SNIPPET]
    a = max(0, i - SNIPPET // 3)
    b = min(len(flat), a + SNIPPET)
    return ("…" if a else "") + flat[a:b].strip() + ("…" if b < len(flat) else "")


def hit(task: dict, **more) -> dict:
    c = task["chat"]
    return {"id": task["id"], "title": task["title"], "created": task["created"], "archived": task["archived"],
            "incognito": bool(c.get("incognito")), **more}


def search(store, q: str, limit: int = 50) -> dict:
    """Text search: {"query", "results": [{id, title, created, archived, incognito, snippet?, who?}]}.
    A query starting with "/" is one regex (textmatch.py, todo z83k)."""
    rx = textmatch.query_regex(q)
    if isinstance(rx, str):
        raise TodoError(f"bad regex: {rx}")
    if rx is not None:
        return _search_regex(store, q, rx, limit)
    ws = words(q)
    if not ws:
        raise TodoError("search for what? (empty query)")
    found = []
    for t in chats(store):
        title = t["title"].lower()
        conv = conversation(store, t)
        hay = title + "\n" + "\n".join(x.lower() for _, x in conv)
        if not all(w in hay for w in ws):
            continue
        more = {}
        missing = [w for w in ws if w not in title]
        if missing:
            who, text = next((w, x) for w, x in conv if missing[0] in x.lower())
            more = {"snippet": snippet(text, missing[0]), "who": who}
        found.append((0 if not missing else 1, hit(t, **more)))
    found.sort(key=lambda r: r[0])   # stable: newest first within each rank
    return {"query": q, "results": [h for _, h in found[:limit]]}


def digest(store, task: dict) -> str:
    lines = [f"[{task['id']}] {task['created'][:10]} {task['title']}"]
    left = AI_PER_CHAT
    for who, text in conversation(store, task):
        line = ("D: " if who == "alex" else "C: ") + re.sub(r"\s+", " ", text)[:300]
        if left <= 0:
            break
        lines.append(line[:left])
        left -= len(line)
    return "\n".join(lines)


def parse(text: str, known: dict[str, dict]) -> list[dict]:
    """The model's answer as hits (known ids only, no repeats, at most AI_MAX_RESULTS)."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"no JSON in the answer: {text[:200]!r}")
    out, seen = [], set()
    for r in json.loads(m.group(0)).get("results") or []:
        tid = str((r or {}).get("id") or "").strip().strip("[]")
        if tid in known and tid not in seen:
            seen.add(tid)
            out.append(hit(known[tid], why=str(r.get("why") or "").strip()[:200]))
    return out[:AI_MAX_RESULTS]


def ask(store, q: str) -> dict:
    """AI search: {"query", "results": [{..., why}], "cost"}. TodoError when claude fails."""
    q = q.strip()
    if not q:
        raise TodoError("search for what? (empty query)")
    pool = [t for t in chats(store) if not chat.is_incognito(t)][:AI_MAX_CHATS]
    if not pool:
        return {"query": q, "results": [], "cost": 0}
    prompt = AI_PROMPT.format(query=q, n=AI_MAX_RESULTS, chats="\n\n".join(digest(store, t) for t in pool))
    try:
        ans = route.ask(prompt, MODEL, kind="chat-search", system=AI_SYSTEM, timeout=AI_TIMEOUT)
        results = parse(ans["text"], {t["id"]: t for t in pool})
    except (RuntimeError, ValueError) as e:
        raise TodoError(f"AI search failed: {e}") from None
    return {"query": q, "results": results, "cost": ans.get("cost")}


QUICK_MAX_CHATS = 400   # newest first
QUICK_FIRST = 120       # characters of Alex's first message
QUICK_LATER = 120       # characters of his later messages, all together
QUICK_EFFORT = "low"
QUICK_TIMEOUT = 30.0

QUICK_SYSTEM = ('You find conversations in a list. Answer with JSON only, no prose, no code fence: '
                '{"ids": ["<chat id>", ...]}.')

QUICK_PROMPT = """Alex is looking for one of his past chats with Claude. His words: {query}

One chat per line, newest first: [id] title | the start of what he said. Up to {n} ids that plausibly
match, best first. An empty list is fine.

{chats}"""


def quick_line(store, task: dict) -> str:
    said = [re.sub(r"\s+", " ", x) for w, x in conversation(store, task) if w == "alex"]
    first = said[0][:QUICK_FIRST] if said else ""
    later = " / ".join(said[1:])[:QUICK_LATER]
    return f"[{task['id']}] {task['title']} | {first}" + (f" / {later}" if later else "")


def quick(store, q: str) -> dict:
    """Fast Claude search (todo 3wrp): {"query", "results": [hit...], "cost"}, about a second. Haiku at
    effort low through a warm process (warmclaude.py) reads one line per chat (title and the start of
    Alex's messages) and answers ids only, best first. An empty query only gets a process ready (the
    app does that when Claude mode is turned on) and answers no results. TodoError when claude fails."""
    q = q.strip()
    if not q:
        warmclaude.warm(MODEL, QUICK_SYSTEM, QUICK_EFFORT)
        return {"query": "", "results": [], "cost": 0}
    pool = [t for t in chats(store) if not chat.is_incognito(t)][:QUICK_MAX_CHATS]
    if not pool:
        return {"query": q, "results": [], "cost": 0}
    prompt = QUICK_PROMPT.format(query=q, n=AI_MAX_RESULTS, chats="\n".join(quick_line(store, t) for t in pool))
    known = {t["id"]: t for t in pool}
    try:
        ans = warmclaude.ask(prompt, MODEL, "chat-search-quick", system=QUICK_SYSTEM, effort=QUICK_EFFORT,
                             timeout=QUICK_TIMEOUT)
        m = re.search(r"\{.*\}", ans["text"], re.S)
        if not m:
            raise ValueError(f"no JSON in the answer: {ans['text'][:200]!r}")
        ids = json.loads(m.group(0)).get("ids") or []
    except (RuntimeError, ValueError) as e:
        raise TodoError(f"Claude search failed: {e}") from None
    out, seen = [], set()
    for i in ids:
        tid = str(i or "").strip().strip("[]")
        if tid in known and tid not in seen:
            seen.add(tid)
            out.append(hit(known[tid]))
    return {"query": q, "results": out[:AI_MAX_RESULTS], "cost": ans.get("cost")}


def _search_regex(store, q: str, rx: re.Pattern, limit: int) -> dict:
    """Regex search: the title first, then the first message that matches, with a snippet."""
    found = []
    for t in chats(store):
        if rx.search(t["title"]):
            found.append((0, hit(t)))
            continue
        conv = conversation(store, t)
        m = next(((w, x) for w, x in conv if rx.search(x)), None)
        if m:
            found.append((1, hit(t, snippet=snippet(m[1], rx), who=m[0])))
    found.sort(key=lambda r: r[0])
    return {"query": q, "results": [h for _, h in found[:limit]]}
