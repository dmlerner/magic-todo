"""One-turn `claude -p` calls with no startup wait (todo 3wrp, docs/chat.md "Search").

`route.ask` starts a fresh `claude -p` per call: about 1.2 s of that is the CLI starting before the model
sees anything. Here a spare process is started ahead, already running and waiting on stdin
(`--input-format stream-json`); `ask` hands it the prompt, reads its one result and starts the next spare.
Measured 2026-11-19 on haiku at effort low: about 0.7-1 s against 2.1 s cold.

Same sandbox as route.ask: no tools, one turn, an empty folder, no settings or MCP, plan quota
(runner.claude_env drops ANTHROPIC_API_KEY). One spare per (model, system, effort); a spare nobody
used for SPARE_TTL seconds is stopped. Spares are children of the server: when it exits, their stdin
closes and they exit too. Each call gets a metrics row like route.ask's. Tests replace `ask`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import time

from . import metrics
from .runner import claude_bin, claude_env

SPARE_TTL = 20 * 60


class _Spare:
    def __init__(self, cmd: list[str]):
        self.dir = tempfile.mkdtemp(prefix="todo-warm-")
        self.born = time.monotonic()
        self.p = subprocess.Popen(cmd, cwd=self.dir, env=claude_env(), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def fresh(self) -> bool:
        return self.p.poll() is None and time.monotonic() - self.born < SPARE_TTL

    def stop(self) -> None:
        if self.p.poll() is None:
            self.p.kill()
        try:
            self.p.communicate(timeout=5)
        except Exception:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


_spares: dict[tuple, _Spare] = {}
_lock = threading.Lock()
_reaper: threading.Timer | None = None


def _cmd(model: str, system: str, effort: str | None) -> list[str]:
    cmd = [claude_bin(), "-p", "--model", model, "--input-format", "stream-json", "--output-format", "stream-json",
           "--verbose", "--system-prompt", system, "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--disable-slash-commands", "--max-turns", "1"]
    return cmd + (["--effort", effort] if effort else [])


def _reap() -> None:
    """Stop spares past their TTL (runs on a timer while any are kept)."""
    global _reaper
    with _lock:
        old = [k for k, s in _spares.items() if not s.fresh()]
        dead = [_spares.pop(k) for k in old]
        _reaper = None
        if _spares:
            _reaper = threading.Timer(60, _reap)
            _reaper.daemon = True
            _reaper.start()
    for s in dead:
        s.stop()


def _keep(key: tuple) -> None:
    """Start the next spare for `key` (call without the lock)."""
    global _reaper
    try:
        s = _Spare(_cmd(*key))
    except OSError:
        return
    with _lock:
        old, _spares[key] = _spares.get(key), s
        if _reaper is None:
            _reaper = threading.Timer(60, _reap)
            _reaper.daemon = True
            _reaper.start()
    if old:
        old.stop()


def warm(model: str, system: str, effort: str | None = None) -> None:
    """Have a spare ready for these settings (starts one only if there isn't a live one)."""
    key = (model, system, effort)
    with _lock:
        s = _spares.get(key)
        if s and s.fresh():
            return
    _keep(key)


def _take(key: tuple) -> _Spare:
    with _lock:
        s = _spares.pop(key, None)
    if s and s.fresh():
        return s
    if s:
        s.stop()
    return _Spare(_cmd(*key))   # none ready: this call pays the start-up


def _finish(s: _Spare, kind: str, res: dict, started: str, error: str | None, row: dict) -> None:
    """After the answer: let the process exit (kill it if it lingers), then write the metrics row."""
    try:
        _out, err = s.p.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        s.p.kill()
        _out, err = s.p.communicate()
    except (OSError, ValueError):
        err = ""
    shutil.rmtree(s.dir, ignore_errors=True)
    if error and not res and err:
        error = f"{error}: {err.strip()[-300:]}"
    metrics.record_call(kind, metrics.from_result(res), started=started, rc=s.p.returncode, ok=not error,
                        error=error, **row)


def ask(prompt: str, model: str, kind: str, *, system: str, effort: str | None = None,
        timeout: float = 60.0, task: str | None = None) -> dict:
    """Like route.ask: {"text", "cost"}; RuntimeError on failure. Leaves a spare ready for the next call."""
    key = (model, system, effort)
    started, used = metrics.now(), metrics.used7d()
    row = {"task": task, "model": model, "prompt": prompt, "used_start": used}
    try:
        s = _take(key)
    except OSError as e:
        raise RuntimeError(f"could not run claude: {e}") from None
    threading.Thread(target=_keep, args=(key,), daemon=True).start()
    msg = {"type": "user", "message": {"role": "user", "content": prompt}}
    # Read up to the result event and answer then: the process takes a while longer to exit, so it is
    # waited for (and the metrics row written) in the background.
    timer = threading.Timer(timeout, s.p.kill)
    timer.daemon = True
    timer.start()
    t0, res = time.monotonic(), {}
    try:
        s.p.stdin.write(json.dumps(msg) + "\n")
        s.p.stdin.close()
        for line in s.p.stdout:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "result":
                res = e
                break
    except OSError:
        pass
    timer.cancel()
    timed_out = not res and time.monotonic() - t0 >= timeout - 0.5
    text = str(res.get("result") or "").strip()
    error = None
    if res.get("is_error") or not text:
        error = (f"timed out after {timeout}s" if timed_out else None) or res.get("subtype") or text[:300] or "no result"
    threading.Thread(target=_finish, args=(s, kind, res, started, error, row), daemon=True).start()
    if error:
        raise RuntimeError(error)
    return {"text": text, "cost": res.get("total_cost_usd")}
