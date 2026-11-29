"""Several Claude jobs in one project at once (docs/parallel-jobs.md, todo ykvn).

The first job in a Sapling project runs in the project's own folder, as always. When that folder is
busy and the repo root has `.todo-parallel.json`, the next job runs in a Sapling share of the repo
(its own working copy outside Drive, the same commit store) and its commits are landed back on the
main copy, fast-forward only, when its run ends (`land`, called by every dispatcher poll).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
from functools import lru_cache
from pathlib import Path

from .nl import state_dir

CONFIG = ".todo-parallel.json"
DEFAULT_MAX = 2
LIFE = Path.home() / "Drive/life"
SL_TIMEOUT = 120


def shares_root() -> Path:
    return state_dir() / "shares"


@lru_cache(maxsize=512)
def repo_root(path: str | Path) -> Path | None:
    """The Sapling repo root holding `path` (the nearest folder up with a `.sl`), or None."""
    p = Path(os.path.expanduser(str(path)))
    for d in [p, *p.parents]:
        if (d / ".sl").is_dir():
            return d
    return None


def settings(root: Path | None) -> dict | None:
    """The repo's `.todo-parallel.json` with defaults filled in; None when it has none (or it
    is unreadable, or max < 2): that project keeps one job at a time."""
    if root is None:
        return None
    f = Path(root) / CONFIG
    try:
        raw = json.loads(f.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    out = {"max": DEFAULT_MAX, "links": [], "copies": [], "after_land": "", "env": {}, **raw}
    try:
        out["max"] = int(out["max"])
    except (TypeError, ValueError):
        out["max"] = DEFAULT_MAX
    return out if out["max"] >= 2 else None


def project_key(root: Path) -> str:
    """`personal/magic-todo` -> `personal-magic-todo` (the repo root relative to life/)."""
    try:
        rel = Path(root).relative_to(LIFE)
    except ValueError:
        rel = Path(*Path(root).parts[1:])
    return re.sub(r"[^A-Za-z0-9._-]", "-", str(rel).replace("/", "-")) or "root"


def share_dir(root: Path, tid: str) -> Path:
    return shares_root() / project_key(root) / tid


def main_rel(path: str | Path | None) -> str | None:
    """A path inside a project's share (<shares>/<project key>/<tid>[/sub]) -> the main copy's folder
    relative to life/ (`personal/magic-todo[/sub]`); None for any other path or a key no folder
    under life/ matches. A live share names its main copy in .sl/sharedpath; one already removed is
    matched by its key (the key's dashes were slashes or dashes), preferring a parallel-enabled root."""
    if not path:
        return None
    p = Path(path)
    for base in {shares_root(), Path.home() / ".local/share/magic-todo/shares"}:
        try:
            parts = p.relative_to(base).parts
        except ValueError:
            continue
        if len(parts) < 2 or parts[1] == "_bin":
            return None
        rel = _main_of_share(base / parts[0] / parts[1]) or _rel_of_key(parts[0])
        return str(Path(rel, *parts[2:])) if rel else None
    return None


def _main_of_share(share: Path) -> str | None:
    try:
        main = Path((share / ".sl/sharedpath").read_text().strip()).parent
        return str(main.relative_to(LIFE))
    except (OSError, ValueError):
        return None


@lru_cache(maxsize=None)
def _rel_of_key(key: str) -> str | None:
    bits = key.split("-")
    if len(bits) > 12:   # 2^11 stats is the most worth trying
        return None
    found = []
    for mask in range(1 << max(len(bits) - 1, 0)):
        rel = bits[0] + "".join(("/" if mask >> i & 1 else "-") + b for i, b in enumerate(bits[1:]))
        if (LIFE / rel).is_dir():
            found.append(rel)
    found.sort(key=lambda r: (not (LIFE / r / CONFIG).is_file(), -r.count("/")))
    return found[0] if found else None


def shim_dir(root: Path) -> Path:
    """Holds the `pb` shim for the project's shares: tickets are always the main copy's."""
    return shares_root() / project_key(root) / "_bin"


def run_cwd(cwd: Path, root: Path, share: Path) -> Path:
    """The task's folder inside the share (a task in <repo>/importers runs in <share>/importers)."""
    try:
        return share / Path(cwd).relative_to(root)
    except ValueError:
        return share


def claude_project_key(path: Path) -> str:
    """Claude Code's per-folder key under ~/.claude/projects (every non-alphanumeric char -> '-')."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


# --- sapling --------------------------------------------------------------------

def sl(cwd: Path, *args: str, check: bool = True, env: dict | None = None,
       timeout: float = SL_TIMEOUT) -> subprocess.CompletedProcess:
    """Run sl in `cwd`. On a timeout the whole process group goes (a commit hook's cargo too, not
    just sl), then TimeoutExpired is raised."""
    with subprocess.Popen(["sl", *args], cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, start_new_session=True,
                          env={**os.environ, **(env or {}), "HGPLAIN": "1", "SL_AUTOMATION": "1"}) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 10)):
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, sig)
                try:
                    proc.communicate(timeout=wait)
                    break
                except subprocess.TimeoutExpired:
                    continue
            raise
    p = subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
    if check and p.returncode:
        raise ShareError(f"sl {' '.join(args)} in {cwd}: {(p.stderr or p.stdout).strip()[:300]}")
    return p


class ShareError(Exception):
    pass


def whereami(path: Path) -> str:
    return sl(path, "whereami").stdout.strip()


def unlanded(share: Path, root: Path) -> list[str]:
    """The share's commits the main copy does not have yet."""
    return sl(share, "log", "-r", f"only(., {whereami(root)})", "-T", "{node}\n").stdout.split()


def dirty(path: Path) -> list[str]:
    """Tracked files with uncommitted changes (untracked files never block a land)."""
    return [ln[2:] for ln in sl(path, "status", "-mard").stdout.splitlines() if ln[2:]]


# --- making a share ---------------------------------------------------------------

def ensure(root: Path, tid: str, *, refresh: bool = True) -> Path:
    """The task's share, made on first use (on main's current commit). An existing one that is
    clean and fully landed is moved to main's current commit, so a follow-up sees the latest code."""
    root = Path(root)
    share = share_dir(root, tid)
    cfg = settings(root) or {"links": [], "copies": []}
    if not (share / ".sl").is_dir():
        share.parent.mkdir(parents=True, exist_ok=True)
        if share.exists() and any(share.iterdir()):
            raise ShareError(f"{share} exists but is not a share")
        sl(root, "--config", "extensions.share=", "share", "-q", "--noupdate", str(root), str(share))
        sl(share, "goto", "-q", whereami(root))
    elif refresh:
        with contextlib.suppress(ShareError):
            if not dirty(share) and not unlanded(share, root):
                sl(share, "goto", "-q", whereami(root))
    for rel in cfg.get("links") or []:
        src, dst = root / rel, share / rel
        if src.exists() and not dst.exists() and not dst.is_symlink():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.symlink_to(src)
    for rel in cfg.get("copies") or []:
        src, dst = root / rel, share / rel
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    _ignore_own(share, [*(cfg.get("links") or []), *(cfg.get("copies") or [])])
    _include_main_config(root, share)
    _pb_shim(root)
    return share


def _include_main_config(root: Path, share: Path) -> None:
    """A share has its own `.sl/config`, so the main copy's repo config (its commit hooks above all:
    beancount's house_model_fire commit gate) did not apply there and share commits skipped it
    (MTD-qnvq1a). The share's config now starts with `%include` of the main one."""
    main = Path(root) / ".sl" / "config"
    if not main.is_file():
        return
    conf = share / ".sl" / "config"
    line = f"%include {main}\n"
    old = conf.read_text() if conf.exists() else ""
    if line not in old:
        conf.write_text(line + old)


def _ignore_own(share: Path, rels: list[str]) -> None:
    """Keep the share's links and copies out of `sl status`: a `venv/` ignore rule matches only
    directories, so a linked `venv` showed as untracked in every share (and a bare `sl addremove`
    would commit it). An ignore file of the share's own, named in its `.sl/config`."""
    if not rels:
        return
    ign = share / ".sl" / "share-ignore"
    text = "".join(f"/{r.strip('/')}\n" for r in rels)
    if not ign.exists() or ign.read_text() != text:
        ign.write_text(text)
    conf = share / ".sl" / "config"
    line = f"ignore.share = {ign}"
    old = conf.read_text() if conf.exists() else ""
    if line not in old:
        conf.write_text(old + f"\n[ui]\n{line}\n")


def link_memory(main_cwd: Path, run_cwd_: Path) -> None:
    """The share's Claude memory dir is the main folder's, so what one job learns the next sees."""
    base = Path.home() / ".claude" / "projects"
    src = base / claude_project_key(Path(main_cwd)) / "memory"
    dst = base / claude_project_key(Path(run_cwd_)) / "memory"
    if dst.exists() or dst.is_symlink():
        return
    src.mkdir(parents=True, exist_ok=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.symlink_to(src)


def _sh_quote(s: str) -> str:
    """`s` inside double quotes in sh: literal, also in a `case` pattern."""
    return '"' + re.sub(r'(["\\$`])', r"\\\1", s) + '"'


def _pb_shim_body(root: Path, real: str) -> str:
    """Only a pb call made from inside one of this project's shares runs in the main copy. One made
    from any other folder (a test's temp project, another project's .pebble) runs where it was called:
    a shim that always cd'd to main wrote ~1,300 test tickets into the real .pebble (MTD-c1napy)."""
    base, main = _sh_quote(str((shares_root() / project_key(root)).resolve())), _sh_quote(str(root))
    # <base>/<task>/<rel>/ -> <main>/<rel>: a project whose .pebble is in a subfolder (beancount's
    # house_model_fire) gets that folder's tickets, not the repo root's (MTD-qnvq1a)
    return ("#!/bin/sh\n"
            "# magic-todo share shim: Pebble tickets live in the main copy\n"
            "here=$(pwd -P 2>/dev/null) || here=$PWD\n"
            'case "$here/" in\n'
            f'  {base}/*) rest=${{here#{base}/}}/; rel=${{rest#*/}}\n'
            f'    cd {main}/"$rel" 2>/dev/null || cd {main} || exit 1 ;;\n'
            "esac\n"
            f'exec {_sh_quote(real)} "$@"\n')


def _pb_shim(root: Path) -> None:
    from .runner import RUN_PATH
    d = shim_dir(root)
    f = d / "pb"
    # never another project's shim either (a share session's PATH has its own project's _bin)
    others = shares_root().resolve()
    path = ":".join(x for x in (os.environ.get("PATH", "") + ":" + RUN_PATH).split(":")
                    if x and Path(x) != d and not (Path(x).name == "_bin" and Path(x).resolve().parent.parent == others))
    real = shutil.which("pb", path=path)
    if not real or Path(real).resolve() == f.resolve():
        raise ShareError("no pb found for the share's shim")   # never a shim that calls itself
    body = _pb_shim_body(root, real)
    if f.is_file() and f.read_text() == body:
        return
    d.mkdir(parents=True, exist_ok=True)
    f.write_text(body)
    f.chmod(0o755)


def run_env(root: Path, share: Path, tid: str) -> dict:
    """Environment for a run in a share (runner.claude_env reads MTD_SHARE / MTD_SHARE_BIN)."""
    cfg = settings(root) or {}
    env = {"MTD_SHARE": str(share), "MTD_SHARE_BIN": str(shim_dir(root)), "MAGICTODO_MAIN": str(root)}
    extra = _expand_env(cfg.get("env"), share, tid)
    # The runner itself imports magic-todo; the config's PYTHONPATH is for claude only (runner.claude_env).
    if "PYTHONPATH" in extra:
        env["MTD_SHARE_PYTHONPATH"] = extra.pop("PYTHONPATH")
    env.update(extra)
    return env


def _expand_env(env: dict | None, share: Path, tid: str) -> dict:
    return {str(k): os.path.expanduser(str(v).replace("{share}", str(share)).replace("{task}", tid))
            for k, v in (env or {}).items()}


def prompt_text(root: Path, share: Path) -> str:
    return (f"\n## You are in a separate working copy\n\n"
            f"Another job is working in this project's main folder ({root}), so this task runs in its own "
            f"Sapling share of the same repo: {share}. Edit, test and commit here (`sl commit` only your "
            f"own files); never edit files in the main folder. When you finish, the dispatcher lands your "
            f"commits on the main copy (rebase, fast-forward); if they conflict you will be asked to rebase. "
            f"Don't restart live services or install on devices from here: landing runs the project's "
            f"after-land step. If your work needs a device install, say so in your final message. `pb` "
            f"here works on the main copy's tickets; leave `.pebble/` out of your commits.\n")


# --- landing ----------------------------------------------------------------------

@contextlib.contextmanager
def _lock(root: Path):
    d = state_dir() / "locks"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / f"{project_key(root)}.land", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def land(root: Path, share: Path) -> dict:
    """Put the share's commits on the main copy. Returns {"status": ..., ...}:
    nothing (all landed already), landed (+ commits, files), conflict (+ files: the rebase onto
    main failed and was aborted), waiting (+ files: main has uncommitted changes to files the
    commits change; nothing was touched; retry later), error (+ why)."""
    root, share = Path(root), Path(share)
    if not (share / ".sl").is_dir():
        return {"status": "error", "why": "the share is gone"}
    with _lock(root):
        try:
            return _land_locked(root, share)
        except (ShareError, subprocess.TimeoutExpired) as e:
            return {"status": "error", "why": str(e)[:300]}


def _land_locked(root: Path, share: Path) -> dict:
    for _ in range(3):
        main = whereami(root)
        todo = sl(share, "log", "-r", f"only(., {main})", "-T", "{node}\n").stdout.split()
        if not todo:
            return {"status": "nothing"}
        here = whereami(share)
        rebuilt: list[str] = []
        if not sl(share, "log", "-r", f"{main} & ancestors({here})", "-T", "x").stdout:
            # main moved on: rebase the job's commits onto it (in the share; leftovers shelved meanwhile)
            built = [b for b in (settings(root) or {}).get("built") or [] if b.get("output") and b.get("cmd")]
            stale = _stale_builds(share, built, main, here)
            shelved = bool(dirty(share))
            if shelved:
                sl(share, "shelve", "-q", "--name", "todo-land")
            try:
                try:
                    bad = _rebase(share, main, built, root)
                except subprocess.TimeoutExpired:
                    # a slow commit hook (a Rust gate) on the rebased commits: the session rebases itself
                    sl(share, "recover", check=False)
                    bad = {"files": [], "why": f"rebasing took over {land_timeout(root):.0f}s (commit hooks?)"}
                if bad:
                    sl(share, "rebase", "--abort", check=False)
                    return {"status": "conflict", "onto": main, **bad}
                failed = _rebuild(root, share, stale)
                if failed:
                    sl(share, "revert", "-q", "--all", "--no-backup", check=False)
                    # rebased already: record the new commit so the poll waits for the session's fix
                    return {"status": "conflict", "files": [b["output"] for b in stale], "onto": main,
                            "node": whereami(share), "build": failed,
                            "why": f"rebuilding the built files on the rebased commits failed: {failed}"[:300]}
                rebuilt = [b["output"] for b in stale]
            finally:
                if shelved:
                    sl(share, "unshelve", "-q", "--name", "todo-land", check=False)
            here = whereami(share)
        if whereami(root) != main:
            continue   # main moved while we rebased: again
        # fast-forward only: main's commit is an ancestor of the share's (checked above / by the rebase)
        changed = sl(share, "status", "--rev", main, "--rev", here, "-n").stdout.split("\n")
        changed = [c for c in changed if c]
        both = sorted(set(changed) & set(dirty(root)))
        if both:
            return {"status": "waiting", "files": both,
                    "why": "uncommitted changes in the main copy to files these commits change"}
        p = sl(root, "goto", "-q", here, check=False)
        if p.returncode:
            return {"status": "waiting", "files": [], "why": (p.stderr or p.stdout).strip()[:300]}
        commits = sl(root, "log", "-r", f"only({here}, {main})", "-T", "{node|short} {desc|firstline}\n").stdout
        res = {"status": "landed", "commits": [c for c in commits.splitlines() if c], "files": changed,
               "node": here}
        if rebuilt:
            res["rebuilt"] = rebuilt
        res["after_land"] = after_land(root, changed)
        return res
    return {"status": "error", "why": "the main copy kept moving"}


def _conflicts(share: Path) -> list[str]:
    out = sl(share, "resolve", "--list", check=False).stdout
    return [ln[2:] for ln in out.splitlines() if ln.startswith("U ")]


# --- built files (MTD-0ftmgt) -------------------------------------------------------
# `.todo-parallel.json` "built": [{"output": "web2/dist/", "inputs": ["web2/"], "cmd": "web2/run build",
# "env": {...}}]: committed build output. Two jobs that change the inputs always conflict in the output,
# and a clean rebase still leaves output built without the other side's change. So when both main's new
# commits and the job's touch an entry, the land takes main's side of any conflict in its output and
# rebuilds it on the rebased tree (amended into the job's last commit). Other conflicts still go back
# to the session.

def _under(path: str, prefixes) -> bool:
    return any(path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/") for p in prefixes)


def _touches(entry: dict, files: list[str]) -> bool:
    return any(_under(f, [entry["output"], *(entry.get("inputs") or [])]) for f in files)


def _changed(share: Path, a: str, b: str) -> list[str]:
    return [c for c in sl(share, "status", "--rev", a, "--rev", b, "-n").stdout.split("\n") if c]


def _stale_builds(share: Path, built: list[dict], main: str, here: str) -> list[dict]:
    """The built entries both sides changed since they parted: their output must be rebuilt."""
    if not built:
        return []
    base = sl(share, "log", "-r", f"ancestor({main}, {here})", "-T", "{node}").stdout.strip()
    if not base:
        return []
    ours, theirs = _changed(share, base, here), _changed(share, base, main)
    return [b for b in built if _touches(b, ours) and _touches(b, theirs)]


def land_timeout(root: Path) -> float:
    """Seconds the landing's rebase may take: `land_timeout` in .todo-parallel.json (a project whose
    commit hooks gate every rebased commit needs more), else SL_TIMEOUT."""
    try:
        return float((settings(root) or {}).get("land_timeout") or SL_TIMEOUT)
    except (TypeError, ValueError):
        return SL_TIMEOUT


def _rebase(share: Path, main: str, built: list[dict], root: Path | None = None) -> dict | None:
    """Rebase the share onto main, taking main's side of conflicts in built output (rebuilt after).
    None when done; else {files, why} with the rebase still in progress (the caller aborts). It runs
    with the share's run env (commit hooks fire on rebased commits and may read it)."""
    outputs = [b["output"] for b in built]
    env = _expand_env((settings(root) or {}).get("env"), share, share.name) if root else None
    t = land_timeout(root) if root else SL_TIMEOUT
    p = sl(share, "rebase", "-q", "-d", main, check=False, env=env, timeout=t)
    for _ in range(100):   # one stop per conflicting commit
        if not p.returncode:
            return None
        files = _conflicts(share)
        if not files or not outputs or not all(_under(f, outputs) for f in files):
            return {"files": files, "why": (p.stderr or p.stdout).strip()[:300]}
        sl(share, "resolve", "-q", "-t", "internal:local", *files)
        p = sl(share, "rebase", "-q", "--continue", check=False, env=env, timeout=t)
    return {"files": [], "why": "rebase kept stopping"}


def _rebuild(root: Path, share: Path, entries: list[dict]) -> str | None:
    """Run each entry's build in the share and amend changed output into its last commit. Returns
    the failure (command and output tail), or None."""
    tid = share.name
    base_env = {**os.environ, **_expand_env((settings(root) or {}).get("env"), share, tid)}
    for b in entries:
        p = subprocess.run(b["cmd"], shell=True, cwd=str(share), capture_output=True, text=True, timeout=900,
                           env={**base_env, **_expand_env(b.get("env"), share, tid)})
        if p.returncode:
            return f"`{b['cmd']}` exit {p.returncode}: {(p.stdout + p.stderr).strip()[-400:]}"
        out = b["output"].rstrip("/")
        sl(share, "addremove", "-q", out)
        if sl(share, "status", "-mard", out).stdout.strip():
            sl(share, "amend", "-q", out)
    return None


def after_land(root: Path, files: list[str]) -> str | None:
    """Run the project's after_land command in the main copy (MTD_LANDED_FILES: the changed files,
    one per line). Returns a short result, or None when there is none."""
    cmd = (settings(root) or {}).get("after_land") or ""
    if not cmd:
        return None
    p = subprocess.run(cmd, shell=True, cwd=str(root), capture_output=True, text=True, timeout=600,
                       env={**os.environ, "MTD_LANDED_FILES": "\n".join(files)})
    return f"after_land exit {p.returncode}: {(p.stdout + p.stderr).strip()[-300:]}"


def conflict_reply(res: dict, share: Path) -> str:
    files = ", ".join(res.get("files") or []) or "see `sl rebase`"
    if res.get("build"):
        return (f"(From the dispatcher, not Alex.) Your commits were rebased onto the main copy's latest "
                f"commit ({res.get('onto', '')[:12]}) in {share}, but rebuilding the built files ({files}) "
                f"on the merged sources failed: {res['build']}. Fix the sources there, rebuild, commit, run "
                f"the tests, then finish as before. The dispatcher lands again when you are done.")
    if not res.get("files") and res.get("why"):
        return (f"(From the dispatcher, not Alex.) Your commits could not be landed on the main copy: "
                f"rebasing them onto its latest commit ({res.get('onto', '')[:12]}) failed: {res['why']}. In "
                f"{share}, run `sl rebase -d {res.get('onto', '')[:12]}` yourself and fix what it reports (a "
                f"commit hook's failure is a real one: fix the code, don't skip the hook). Run the tests, then "
                f"finish as before. The dispatcher lands again when you are done.")
    return (f"(From the dispatcher, not Alex.) Your commits could not be landed on the main copy: they "
            f"conflict with commits made there meanwhile (files: {files}). In {share}, run "
            f"`sl rebase -d {res.get('onto', '')[:12]}` and resolve the conflicts; for built files "
            f"(e.g. web2/dist) rebuild instead of merging by hand. Run the tests, then finish as before. "
            f"The dispatcher lands again when you are done.")


def stamp() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")
