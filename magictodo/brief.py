"""The brief: Claude's text as a gist and kinds of parts, so the app opens what Alex acts on and
folds the rest (docs/design-skimmable-output.md 2.1, todo cyfk).

A part starts at a heading: a `#` line, a bold line on its own (`**What changed**`), or a bold
lead-in at the start of a paragraph that ends in a colon (`**Still missing:** the clips …`). Its
kind comes from the heading's words:

    you      what Alex must decide or do      drawn open, first
    next     what happens by itself, what waits  drawn open
    changed  what changed                       drawn open (the app shows 3 lines, then "N more")
    more     anything else                      folded, its heading showing

The text before the first heading gives the gist (its first one or two sentences, the rule of
web2/src/lib/headline.ts) and the rest of it is a `more` part called "Details". Nothing is stored:
the brief is computed where it is shown. web2/src/lib/brief.ts is the same parser; both run
tests/cases/brief.json.
"""

from __future__ import annotations

import re

KINDS = ("you", "next", "changed", "more")

# What the dispatcher asks every task's final message for (magictodo/dispatch.py "How to finish").
SHAPE = """\
Shape the rest so it can be skimmed: the app shows the first line and these parts open, each a bold
lead-in, left out when empty: `**For you:**` what Alex must decide or do; `**Next:**` what will
happen by itself and when; `**Changed:**` what changed (commits, files, settings), one bullet each.
Anything else (how you checked, decisions you made, details) goes after them, each under its own short
bold heading; the app folds those, so put nothing he must act on there.
"""

_YOU = re.compile(r"^(for you|needs? you|you need|you should|you must|you can|your (call|turn|move|decision|answer)"
                  r"|to decide|decide|decisions? (for|needed)|open questions?|questions?( for you)?|ask alex"
                  r"|action( needed| items?| required)?|what i need|over to you|please"
                  r"|what you('d)? (can|need to|should|have to|must) do)\b")
_NEXT = re.compile(r"^(next|what happens next|what'?s next|still (missing|open|to do|waiting)|waiting|follow[- ]?ups?"
                   r"|queued|will happen|later|left to do|left open|remaining|not (yet )?(done|finished|covered)"
                   r"|what'?s left|what is left|scheduled|what happens on its own|on its own)\b")
_CHANGED = re.compile(r"^(changed|what changed|changes|what i (did|changed|fixed|built)|done|committed|commits?"
                      r"|files changed|fix(ed)?|built|shipped|landed|what'?s gone)\b")

_HASH = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_BOLD_LINE = re.compile(r"^\s{0,3}(?:\*\*|__)(.+?)(?:\*\*|__)\s*:?\s*$")
_LEAD_IN = re.compile(r"^\s{0,3}(?:\*\*|__)([^*_]{1,60}?)(?::(?:\*\*|__)|(?:\*\*|__):)\s+(\S.*)$")
_DROP = re.compile(r"^\W{0,4}(ARTIFACT|STATUS):", re.I)

# headline.ts: a Markdown block other than a plain paragraph; where one sentence ends.
_BLOCK = re.compile(r"^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||>|```|~~~|---\s*$|\*\*\*\s*$)")
_SENTENCE_END = re.compile(r"([.!?][\"'”’)\]*_]*)\s+(?=[A-Z0-9\"“'‘(\[*_`$])")
MAX = 280


def kind_of(title: str) -> str:
    t = re.sub(r"[*_`]", "", title).strip().lower()
    for kind, rx in (("you", _YOU), ("next", _NEXT), ("changed", _CHANGED)):
        if rx.match(t):
            return kind
    return "more"


def _heading(line: str, at_para_start: bool) -> tuple[str, str] | None:
    """(title, text on the same line) when `line` starts a part."""
    if m := _HASH.match(line):
        return m.group(1).strip(), ""
    if m := _BOLD_LINE.match(line):
        title = m.group(1).strip().rstrip(":").strip()
        if title and len(title) <= 80 and "**" not in title and "__" not in title:
            return title, ""
    if at_para_start and (m := _LEAD_IN.match(line)):
        return m.group(1).strip(), m.group(2).strip()
    return None


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.sub("\\1\0", text).split("\0") if s.strip()]


def split_gist(md: str) -> tuple[str, str]:
    """headline.ts splitResult: (the first one or two sentences, everything else)."""
    lines = md.strip().split("\n")
    if not md.strip() or _BLOCK.match(lines[0]):
        return "", md.strip()
    para: list[str] = []
    i = 0
    while i < len(lines) and lines[i].strip() and not _BLOCK.match(lines[i]):
        para.append(lines[i].strip())
        i += 1
    s = sentences(" ".join(para))
    n = min(2, len(s))
    if n == 2 and len(s[0]) + len(s[1]) > MAX:
        n = 1
    tail = " ".join(s[n:])
    rest = "\n\n".join(x for x in (tail, "\n".join(lines[i:]).strip()) if x.strip())
    return " ".join(s[:n]), rest


def brief(text: str) -> dict:
    """{"gist": str, "parts": [{"kind", "title", "text"}]}, parts in the order they are drawn:
    you, next, changed, then the rest as written."""
    lines = [ln for ln in (text or "").replace("\r\n", "\n").split("\n") if not _DROP.match(ln)]
    pre: list[str] = []
    raw: list[dict] = []
    cur = pre
    in_code = False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        h = None if in_code else _heading(ln, i == 0 or not lines[i - 1].strip())
        if h:
            raw.append({"title": h[0], "lines": [h[1]] if h[1] else []})
            cur = raw[-1]["lines"]
        else:
            cur.append(ln)
    parts = [{"kind": kind_of(p["title"]), "title": p["title"], "text": "\n".join(p["lines"]).strip()} for p in raw]
    preamble = "\n".join(pre).strip()
    if not preamble and parts and parts[0]["kind"] == "more":   # a title heading on top: its text is the opening
        preamble = parts[0]["text"]
        parts[0]["text"] = ""
    gist, rest = split_gist(preamble)
    if rest:
        parts.insert(0, {"kind": "more", "title": "Details", "text": rest})
    parts = [p for p in parts if p["text"]]
    parts.sort(key=lambda p: KINDS.index(p["kind"]))   # stable: written order within a kind
    return {"gist": gist, "parts": parts}


def render(b: dict, everything: bool = False) -> str:
    """`todo brief`: the gist, the open parts in full, each folded part as one heading line."""
    out = [b["gist"]] if b["gist"] else []
    folded = []
    for p in b["parts"]:
        if p["kind"] == "more" and not everything:
            folded.append(f"▸ {p['title']} ({len(p['text'].splitlines())} lines)")
            continue
        out.append(f"\n{p['title']}:\n{p['text']}")
    if folded:
        out.append("\n" + "\n".join(folded) + "\n(--all shows the folded parts)")
    return "\n".join(out).strip()
