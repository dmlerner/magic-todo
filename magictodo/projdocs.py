"""A project's Markdown docs, read-only (MTD-aztc61, docs/design-declutter.md section 6): the app's
"open a doc" path and the links between docs in its one Markdown viewer.

    GET /api/pebble/{project}/docs              the project's docs: top-level *.md, then docs/**/*.md
    GET /api/pebble/{project}/doc?path=REL      one Markdown file under the project's folder
    todo doc PROJECT [PATH]                     the same from the shell

`project` is a Pebble project key (the folder's name, as GET /api/pebble shows it). Path checks: the
path is relative, has no hidden or `..` part, ends .md or .markdown, resolves (symlinks followed)
inside the project's folder, is a file and is at most MAX_BYTES. Any .md under the folder can be read
(so a doc's `../README.md` link works); the list shows only the top level and docs/.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path, PurePosixPath

from .model import NotFound, TodoError

MAX_BYTES = 2_000_000
MD = re.compile(r"\.(md|markdown)$", re.I)
SKIP_DIRS = {"node_modules", "_archive", "venv", "dist", "build"}
MAX_LISTED = 500


def project_root(idx, key: str) -> Path:
    """A Pebble project key (or its rel path under life/) -> its folder. NotFound if no project has it."""
    view = idx.view(kick=False)
    for p in view["projects"]:
        if key in (p["key"], p["rel"]):
            return Path(p["path"])
    raise NotFound(f"no project {key!r} (see `todo ticket list` for the keys)")


def _title(path: Path) -> str | None:
    """The doc's first `# ` heading, from its first 40 lines."""
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(40), f):
                m = re.match(r"#\s+(.+?)\s*#*\s*$", line)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return None


def _entry(root: Path, path: Path) -> dict:
    st = path.stat()
    return {"path": path.relative_to(root).as_posix(), "title": _title(path), "size": st.st_size,
            "mtime": dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc).isoformat(timespec="seconds")}


def list_docs(root: Path) -> list[dict]:
    """Top-level *.md (README first), then docs/**/*.md in path order. Hidden folders and SKIP_DIRS skipped."""
    top = sorted((p for p in root.glob("*") if p.is_file() and MD.search(p.name) and not p.name.startswith(".")),
                 key=lambda p: (p.name.upper() != "README.MD", p.name.lower()))
    deep: list[Path] = []
    docs = root / "docs"
    if docs.is_dir():
        for p in sorted(docs.rglob("*")):
            parts = p.relative_to(docs).parts
            if any(x.startswith(".") or x in SKIP_DIRS for x in parts) or not p.is_file() or not MD.search(p.name):
                continue
            deep.append(p)
            if len(deep) >= MAX_LISTED:
                break
    return [_entry(root, p) for p in top + deep]


def check(root: Path, rel: str) -> Path:
    """The file `rel` names under `root`, or TodoError / NotFound saying why it can't be read."""
    if not rel or not isinstance(rel, str):
        raise TodoError("send path, e.g. docs/plan.md")
    rel = rel.replace("\\", "/")
    pp = PurePosixPath(rel)
    if pp.is_absolute() or rel.startswith("~"):
        raise TodoError("path must be relative to the project's folder")
    if any(x in ("..", "") or x.startswith(".") for x in pp.parts):
        raise TodoError("path may not have .. or hidden parts")
    if not MD.search(pp.name):
        raise TodoError("only Markdown files (.md, .markdown) can be read")
    base = root.resolve()
    full = (base / pp).resolve()
    if base != full and base not in full.parents:
        raise TodoError("path leaves the project's folder")
    if not full.is_file():
        raise NotFound(f"no file {rel} in {root.name}")
    if full.stat().st_size > MAX_BYTES:
        raise TodoError(f"{rel} is over {MAX_BYTES // 1_000_000} MB")
    return full


def read_doc(root: Path, rel: str) -> dict:
    full = check(root, rel)
    return {**_entry(root.resolve(), full), "path": PurePosixPath(rel.replace("\\", "/")).as_posix(),
            "text": full.read_text(encoding="utf-8", errors="replace")}


def docs(idx, key: str) -> dict:
    root = project_root(idx, key)
    return {"project": key, "folder": str(root), "docs": list_docs(root)}


def doc(idx, key: str, rel: str) -> dict:
    root = project_root(idx, key)
    return {"project": key, "folder": str(root), **read_doc(root, rel)}


def register(app) -> None:
    """The two read-only routes; the Pebble index is app.state.pebble (pebble.register)."""

    @app.get("/api/pebble/{project}/docs")
    def get_docs(project: str):
        """The project's Markdown docs: top-level *.md, then docs/**/*.md (path, title, size, mtime)."""
        return docs(app.state.pebble, project)

    @app.get("/api/pebble/{project}/doc")
    def get_doc(project: str, path: str = ""):
        """One Markdown file under the project's folder (?path=docs/x.md): {path, title, text, size, mtime}."""
        return doc(app.state.pebble, project, path)
