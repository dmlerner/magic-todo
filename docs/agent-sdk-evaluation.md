# Claude Agent SDK (Python) under runner.py: evaluation

MTD-s99pew, 2026-11-19 (todo 6zd9). A spike, not a migration: nothing in `magictodo/` changed.

**Verdict: don't migrate now.** The SDK can run our sessions; the spike showed that. But it would
delete about 40 lines of subprocess and JSON plumbing. In exchange it adds about 180 MB to the venv
in Drive, an async layer, and at least four ways to break things quietly. Our real logic (the
`Recorder`, `metrics.Usage`, the STATUS contract, quota and refusal detection) stays either way. Most
of it reads raw stream-json events, and the SDK's typed messages drop parts of those events.
Revisit only when we want something the SDK gives and the CLI doesn't: see "When to revisit".

## What was checked

`claude-agent-sdk` 0.2.185 (bundles Claude Code 2.1.328, the same version as `claude` here). It was
installed in a throwaway venv in /tmp and run against this repo on Haiku. The runs cost about $0.02.

| Run | Result | Cost |
|---|---|---|
| A: `claude -p ... --output-format stream-json` (what `claude_cmd` builds) | `Magic to-do\n\nSTATUS: done` | $0.0046 |
| B: SDK `query()`, `system_prompt` preset `claude_code`, the same env, model and effort | same text, same message types (init, assistant, rate_limit_event, result, hook events) | $0.0045 |
| C: SDK `resume=<B's session>` (what `ask_status` does) | `STATUS: done` | $0.0071 (session total, like the CLI) |
| D: SDK with `system_prompt` left at its default | still read CLAUDE.md, but ran **without Claude Code's system prompt** | $0.0064 |

## Piece by piece

- **`claude_cmd`**: every flag has a typed field: `permission_mode`, `resume`, `fork_session`,
  `model`, `effort`. `--thinking-display` becomes `thinking={"type": "adaptive", "display": ...}`,
  which also pins the thinking type. The CLI flag doesn't. The config's `extra_args` list
  (`--disallowedTools`, `--max-budget-usd` for jobs) would have to become `disallowed_tools`,
  `max_budget_usd` or the SDK's `extra_args` dict, so every job config is touched. Saves about
  15 lines.
- **`stream_claude`**: the `Popen` loop, `json.loads` per line and `p.wait()` go (about 25 lines).
  An async `query()` wrapped in `asyncio.run` replaces them. Kept: the `logs/<stem>.jsonl` raw
  stream that `metrics.load_logs` backfills from and `rotate.py` gzips, the stderr log that
  `outcome` greps for "Background tasks still running", and `quota_until`'s stderr fallback. The
  SDK hands stderr to a callback, so we'd write the file ourselves.
- **`Recorder.feed` / `metrics.Usage.feed`**: these are not deleted, only rewritten. They read raw
  dicts: `message.id`, `message.usage`, `parent_tool_use_id`, `system/compact_boundary`
  `compact_metadata`, `task_started` `task_type`, `rate_limit_info`, `permission_denials`. The SDK's
  `AssistantMessage` keeps most of these. `SystemMessage.data` keeps the raw system payload. But the
  parser **skips unknown message types**, and **raises `MessageParseError`** when a known type
  lacks a field it requires. So a new CLI field or event we'd want would never reach us, and the
  raw `.jsonl` log could no longer be written verbatim. Keeping it means reading the SDK's internal
  transport (`_internal`) or re-serialising the dataclasses. Either way the parsing we meant to
  delete comes back.
- **`ask_status`**: works unchanged in shape (run C): `resume=session_id` plus the status prompt.
  `merge_turns` and `run_usd` are still needed, because on resume `total_cost_usd` is still the
  session's running total.
- **STATUS-line contract**: unaffected. `ResultMessage.result` is the same text (runs A and B), so
  `parse_result`, `outcome`, `review_done` and `record_artifacts` stay as they are.
- **systemd unit model**: unaffected. The runner stays `python -m magictodo.runner` in a transient
  unit. `systemctl stop` still kills the cgroup, SDK child included.
- **OAuth token env**: `claude_env()` passes straight through as `options.env`, which is merged
  over `os.environ` (SDK drops `CLAUDECODE`). `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` is honoured:
  the SDK reads the same variable to bound its own wait.
- **Metrics (`record_call`)**: reads `--model`, `--resume` and `-p` out of the argv list. It would
  have to take them from the options object instead. That's small, but a change.

## Risks (each found in the SDK source or the spike)

1. **The system prompt goes empty by default.** With `system_prompt=None` the SDK passes
   `--system-prompt ""` (run D). Every session would lose Claude Code's own instructions unless we
   always pass `{"type": "preset", "preset": "claude_code"}`.
2. **Its own pinned CLI.** The SDK uses its bundled binary *before* `claude` on PATH. Alex's
   `claude` updates itself, so runs would quietly lag behind the version his interactive sessions
   use. Fix: always pass `cli_path=claude_bin()`.
3. **Size in Drive.** The wheel is about 180 MB (the bundled CLI) plus mcp, pydantic, starlette,
   uvicorn and more. Our venv lives in the Drive folder (234 MB now), so Insync would sync all of
   it, and it would be dead weight if we pass `cli_path`.
4. **The entrypoint changes.** The SDK sets `CLAUDE_CODE_ENTRYPOINT=sdk-py`, so transcripts say
   `sdk-py`, not `sdk-cli`. The claude-quota-breakdown skill groups by entrypoint and labels
   `sdk-cli` as "claude -p", so its report would split.
5. **Input mode.** The prompt is sent as stream-json on stdin, not `-p`. The SDK manages when stdin
   closes around background subagents (`wait_for_result_and_end_input`), which is a different code
   path from the `-p` behaviour `claude_env()` tunes (its background-wait comment).
6. **Async in a sync runner.** `runner.run`, `run_reply` and `review_done` are synchronous. Each
   call becomes `asyncio.run(...)`. A store write that raises inside the async loop now unwinds
   differently from the current `try` around `rec.feed`.

## When to revisit

Move to the SDK (or the CLI's equivalent control protocol) when we want one of these:

- **Live tool approval from the phone**: `can_use_tool` / `PreToolUse` hooks would let a
  refused or risky tool call wait for Alex's tap instead of failing. Today `REFUSAL_RE`
  only notices refusals after the fact.
- **A soft Stop**: `ClaudeSDKClient.interrupt()` ends the current turn and keeps the
  session, where today's Stop is `systemctl stop`.
- **Several prompts into one live session** (chat follow-ups without a fresh `--resume`).

Then do it in one place, behind `stream_claude`'s current return shape. Keep `cli_path=claude_bin()`
and the `claude_code` preset, and keep writing the raw `.jsonl` (from `SystemMessage.data` and the
dataclasses). `route.py`, `nl.py` and `voice.py` use plain `claude -p --output-format json` and gain
nothing.
