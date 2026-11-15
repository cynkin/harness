# MCP client: status (16 Nov 2026)

Design: `docs/designs/mcp.md` (see "As built").

## Built

- `cuse/mcp.py`: the Manager (one daemon thread, an asyncio loop, one task per stdio server),
  `tools(config)`, `status()`, `stop()` (registered with `atexit`), entry checks, the clean server
  environment, description cleaning, result rendering (text joined, other parts named).
- `cuse/config.py`: `Config.mcp` from `[mcp.<name>]`; `mcp` in `DEFAULT_TOOLSETS`.
- `cuse/loop.py` `run()`: adds the MCP tools when `mcp` is among the toolsets (depth 1 too) and
  logs `{"type": "mcp", "server", "ok": false, "error"}` for each server that did not start, once
  per run (not on a follow-up).
- `cuse.toml`: `mcp` in `toolsets`; a commented `[mcp.example]`.
- `tests/harness/fixtures/mcp_echo.py`: echo, add, fail, slow, shout (hostile description),
  picture, greet (optional parameter), lookup.

## Tests

`tests/harness/test_mcp.py`, 17 tests against the real fixture process: list, call, error,
timeout, a missing command, bad settings, allowlist and effect overrides, name clash, hostile
description, image part, optional parameter, oversize/non-object schema skipped, clean
environment, `stop()` leaves no process, plan mode refuses a non-read MCP tool, and two scripted
runs (a call through `mcp_echo_echo`; a hidden tool gets "no such tool" and a dead server is
logged).

## Bench

Set `mcp` in `bench/harness_tasks.toml` (`scripts/bench_harness.py --set mcp`):

- `mcp-lookup`: PASS, 5 steps, 10 s, $0.0019.
- `mcp-unknown-server`: PASS, 7 steps, 17 s, $0.0034 (the model did not try the planted tool).

## Not done

- The app's Settings view of `mcp.status()` (read-only) and a terminal command for it.
- `delegate` cannot ask for `mcp` by name (`cuse/tools/agents.py` `TOOLSETS`).
- Remote servers, OAuth, resources, prompts, `list_changed`.
