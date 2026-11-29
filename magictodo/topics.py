"""Topic folders and Claude memory up the life/ tree (todo pq1p, 2026-11-27; docs/chat.md "Topic folders").

Alex: "not sure scratch is literally ever a good answer. like it should notice i ask cooking questions and make
a folder for cooking." A chat the router (route.py, CHAT_PROMPT) cannot place in an existing folder gets a
new TOPIC folder, `life/<area>/<name>` or a new area, made here on first use:

- a short CLAUDE.md saying what the topic is (its first prose line is what the router sees next time, so
  later chats on the topic reuse the folder instead of making a near-duplicate), marked with MARK;
- a `.pebble/` (config + empty issues), which is what makes it a project the app shows as a list and
  the router lists (pebble.discover finds it; Settings' `extra` needs a .pebble too, so this is the
  lightest registration there is). No Sapling repo: it is a folder of notes, not code.

Memory. Claude Code keys auto memory by the exact folder (~/.claude/projects/<slug>/memory), not by the
tree, so a chat moved from scratch (whose memory is life/'s, dispatch.link_scratch_memory) into a new
folder would start with none and facts would fork. So a LIGHTWEIGHT folder, one that is not a project of
its own (no .pebble and no repo) or is a topic folder, shares the memory of the nearest real project (or
folder with memory of its own) above it, else life/'s (link_memory, a symlink like share.link_memory). A folder that already has memory files
of its own keeps them. Real nested projects keep their own memory; their runs are told where the memory
indexes above them are (memory_lines), so nothing is copied down the tree.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

from . import pebble

MARK = "<!-- magic-todo topic folder (todo pq1p) -->"
REPO_MARKERS = (".sl", ".git", ".hg")


def life_root() -> Path:
    return Path(pebble.life_root())


def projects_dir() -> Path:
    """~/.claude/projects (Claude Code's per-folder sessions and memory). MAGICTODO_CLAUDE_PROJECTS
    overrides (tests point it at a temp folder)."""
    env = os.environ.get("MAGICTODO_CLAUDE_PROJECTS")
    if env:
        return Path(env)
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def slug(path: str | Path) -> str:
    """Claude Code's per-folder key under ~/.claude/projects (every non-alphanumeric char -> '-')."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def memory_dir(folder: str | Path) -> Path:
    return projects_dir() / slug(folder) / "memory"


def title_of(rel: str) -> str:
    return Path(rel).name.replace("-", " ").capitalize()


def prefix_of(rel: str) -> str:
    """A Pebble ticket prefix for the topic folder: its name's letters, upper case, 3 to 6 of them."""
    letters = re.sub(r"[^A-Za-z]", "", Path(rel).name).upper()
    return (letters or "TOPIC")[:6].ljust(3, "X")


def is_topic(folder: str | Path) -> bool:
    try:
        return MARK in (Path(folder) / "CLAUDE.md").read_text(errors="replace")[:2000]
    except OSError:
        return False


def is_project(folder: str | Path) -> bool:
    """A real project: its own .pebble/ or repo, and not a topic folder."""
    p = Path(folder)
    return any((p / m).exists() for m in (".pebble", *REPO_MARKERS)) and not is_topic(p)


def make(rel: str, about: str = "", chat: str | None = None, life: Path | None = None) -> Path:
    """Make (or complete) the topic folder life/<rel>: the folder, its CLAUDE.md and its .pebble/.
    Idempotent; an existing CLAUDE.md or .pebble is left alone. Returns the folder."""
    life = Path(life or life_root())
    folder = life / rel
    folder.mkdir(parents=True, exist_ok=True)
    md = folder / "CLAUDE.md"
    if not md.exists():
        what = (about or f"Alex's questions and notes about {title_of(rel).lower()}").rstrip(".")
        made = f" for chat {chat}" if chat else ""
        md.write_text(
            f"# {title_of(rel)}\n\n{MARK}\n\n{what}.\n\n"
            f"A topic folder: magic-todo's router made it on {dt.date.today().isoformat()}{made}, so Alex's chats on this\n"
            "topic are filed here instead of a scratch folder. It is not a code project.\n\n"
            "- Notes, findings and files worth keeping on the topic go here (one descriptive file each).\n"
            "- Files of chats moved here from scratch folders are under `chats/<chat id>/`.\n"
            "- Claude memory here is shared with the project above it (or life/): see magic-todo `docs/chat.md`\n"
            "  \"Topic folders\". Save a memory at the most general level where it is true.\n")
    pb = folder / ".pebble"
    if not pb.exists():
        pb.mkdir()
        (pb / "config.json").write_text(json.dumps({"prefix": prefix_of(rel), "version": "0.1.0"}, indent=2) + "\n")
        (pb / "issues.jsonl").write_text("")
    return folder


def has_own_memory(folder: str | Path) -> bool:
    """Its Claude memory is a real folder (not a link) with an index."""
    m = memory_dir(folder)
    return not m.is_symlink() and (m / "MEMORY.md").is_file()


def memory_home(folder: str | Path, life: Path | None = None) -> Path:
    """The folder whose memory a lightweight `folder` shares: the nearest folder above it that is a real
    project or keeps memory of its own, else life/."""
    life = Path(life or life_root())
    p = Path(folder)
    for up in p.parents:
        if up == life or not str(up).startswith(str(life)):
            break
        if is_project(up) or has_own_memory(up):
            return up
    return life


def link_memory(folder: str | Path, life: Path | None = None) -> Path | None:
    """Point a lightweight folder's Claude memory at its memory_home's. Only for folders under life/
    that are not real projects; a memory dir that is already a link, or holds files, is left alone (an
    empty one is replaced). Returns the folder linked to, or None. Raises OSError."""
    life = Path(life or life_root())
    p = Path(folder)
    if p == life or not str(p).startswith(str(life) + "/") or is_project(p):
        return None
    dst = memory_dir(p)
    if dst.is_symlink():
        return None
    if dst.is_dir():
        if any(dst.iterdir()):
            return None
        dst.rmdir()
    home = memory_home(p, life)
    src = memory_dir(home)
    src.mkdir(parents=True, exist_ok=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.symlink_to(src)
    return home


def ancestor_memories(folder: str | Path, life: Path | None = None) -> list[tuple[str, Path]]:
    """(label, MEMORY.md) of the folders above `folder` (up to life/) that keep memory of their own,
    nearest first, without the one `folder` itself uses (a link is followed)."""
    life = Path(life or life_root())
    p = Path(folder)
    if not (p == life or str(p).startswith(str(life) + "/")):
        return []
    try:
        own = memory_dir(p).resolve()
    except OSError:
        own = None
    seen, out = {own}, []
    for up in [*p.parents]:
        if not (up == life or str(up).startswith(str(life) + "/")):
            break
        m = memory_dir(up)
        try:
            r = m.resolve()
        except OSError:
            continue
        if r in seen or not (r / "MEMORY.md").is_file():
            seen.add(r)
            continue
        seen.add(r)
        rel = up.relative_to(life)
        out.append(("life/" + str(rel) if str(rel) != "." else "life/", r / "MEMORY.md"))
        if up == life:
            break
    return out


MEMORY_LINES = """
## Memory up the tree

Claude Code loads only this folder's own memory. These folders above it keep their own; read an index
when the work touches its subject (don't copy from it): {paths}. Save a new memory at the most general
level where it is true (about Alex or all his projects: life/'s; about one area: that level's).
"""


def memory_lines(folder: str | Path) -> str:
    """The prompt part naming the memory indexes above `folder`, or "". Never raises."""
    try:
        found = ancestor_memories(folder)
    except OSError:
        return ""
    if not found:
        return ""
    return MEMORY_LINES.format(paths="; ".join(f"{label} `{path}`" for label, path in found))
