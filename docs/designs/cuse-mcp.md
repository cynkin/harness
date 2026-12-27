# cuse-mcp: all of cuse's tools as an MCP server (9 Dec 2026)

The owner's choices, 9 Dec: the gate stays on, in full auto. Every tool is its own MCP
tool. Four debug extras come with it: a gate dry-run, the model's-eye view, session logs, and
starting and watching a run. It ships in the package and is documented for users.

## The rule that shapes everything

**One cuse, seen from outside exactly as a run sees it.** Each tool call goes through the
same `approve.decide` → `tool.run` path that `cuse.mcp_device.Device.call` already uses. It has
the same gate, the same session log and the same refusal text. So a bug Claude finds through
cuse-mcp is a bug a run would hit, and the server adds no second path to drift.

## Where things stand

- `cuse/mcp_device.py`: `Device` (a session, `Gate`, `approve.decide`, one worker thread with
  COM set up), `build()` (one MCP tool per cuse tool, `_signature` from the JSON schema),
  `ElicitApprover`, `main()`. It serves `--toolsets app,screen` by default, and any registered
  toolset when given in `--toolsets`.
- `cuse/mcp_settings.py`: the same server with `--toolsets settings`.
- `cuse/tools/registry.py`: `load()`, `tools_for()`, `schemas()`, `stub_schemas()`,
  `lazy_wanted()`, `failed` (modules that could not load, and why).
- `cuse/loop.py` ~line 500: how a run picks the tools and schemas it sends (profile, lazy
  loading, stubs).
- `cuse/session.py` `Session.load / events / entries`; `cuse/tui/commands.recent` lists
  sessions; `cuse/export.timeline_text` renders one.
- `cuse/gate.py` line ~3293: full auto is `allow` only when `runjob.started_in_run_job()` is
  false, so a server that a run started never gets the automatic yes.

## Part 1: `cuse/mcp_server.py`: every tool

- `python -m cuse.mcp_server [--mode plan|ask|edits|goal] [--goal TEXT] [--toolsets A,B]
  [--images] [--no-elicit] [--manifest FILE] [--no-runs]`, and `cuse mcp serve` with the same
  flags (in `cli.mcp_command`).
- **The default mode is `goal` (full auto), the owner's choice.** It is read from the flags
  the person writes in their own client config (settings-mcp.md: a client's `--mode` is the
  person's setting). Hard denies stay hard. A server that a run started is never full auto
  (the gate's existing runjob check).
- **Toolsets:** by default every registered toolset, plus `mcp`-sourced tools (other servers
  connected to cuse). `--toolsets` narrows the set. Leaving out `core`'s loop-only tools
  (`finish`, `ask_user`, `update_plan`, `use_tools`, `tool_search`, `wait`, `note`) is the only
  filtering: they mean nothing outside a run's loop. A module that failed to load is listed by
  `cuse_status`, never hidden.
- It reuses `mcp_device.Device` and `build()`. `Device` takes the toolsets it is given, and
  `EXTRA_TOOLS` comes along when `screen`/`app` is in. The session `source` is `"mcp_server"`.
  It has one worker thread, as now: one pointer, one keyboard, one browser.
- State carries across calls: a browser tab, a terminal or a started task stays open until
  `cuse_reset` or the server ends (`Device.close`).

## Part 2: the debug extras (named `cuse_*`, so they never clash with a tool)

1. **`cuse_gate_check(tool, args)`**: `Gate.check` on the call without running it. It returns
   the verdict (allow / ask / deny), the kind, the reason and the facts, as JSON. Effect: read.
2. **`cuse_tool_view(names?, profile?, driver?)`**: what a run's model would get. It shows
   each tool's name, description, parameters, toolset, effect and whether it is available
   (`Tool.available()` and why not). With `profile`/`driver` it also shows the run's choice:
   the tools sent in full, the tools sent as stubs, and the schema size in tokens
   (`registry.lazy_wanted`, `schema_tokens`).
3. **`cuse_status()`**: the version, the root, the mode, `registry.failed`, connected MCP
   servers, the `[limits]` values that differ from their defaults, and this server's session
   id.
4. **`cuse_sessions(limit=20)`**: recent sessions (id, status, goal). **`cuse_session(id,
   start?, count?, kinds?)`**: that session's events, in pages, trimmed to
   `[limits] mcp_server.event_chars` per field. **`cuse_timeline(id)`**: the export timeline.
5. **`cuse_replay(id, seq)`**: runs again the tool call logged at event `seq`, through this
   server's gate (never the old verdict). It returns the old result and the new one side by
   side.
6. **`cuse_run_start(goal, mode?, toolsets?, driver?, workdir?, steps?)`** starts
   `python -m cuse --plain --no-banner --json ... goal` as a child process. It records the pid
   and returns a run id and the session id once the run logs it. **`cuse_run_events(run,
   after_seq?)`** returns the new events, and the outcome once the run has ended.
   **`cuse_run_stop(run)`** stops it by the pid this server started (never by name).
   - The run's mode can never be above the server's (plan < ask < edits < goal). A run in a
     mode below goal has no person at its terminal: what it asks is refused, and the event
     says so.
   - `--no-runs` takes these three tools out.
   - At most `[limits] mcp_server.runs` (default 2) at once. Runs still going when the server
     ends are stopped.
7. **`cuse_reset()`**: closes this server's browser, windows and terminals, and starts a fresh
   session.

## Safety

- Every cuse tool call goes through cuse's gate, unchanged. In full auto, ask-kinds pass and
  deny-kinds stay denied. In other modes, an ask goes to the client by elicitation, and a
  client that cannot ask gets a refusal.
- In full auto, the server can do what a full-auto run can. That is the owner's choice for
  this server. It is written in the docs where users read it, with how to set `--mode ask`.
- The server never elevates (`no_admin`, as in mcp_device), never asks for the owner's
  browser profile without `seed_profile` (the browser tools already handle this), and never
  stops a process it did not start.
- `cuse_replay` and `cuse_gate_check` take only a session id under `<root>/runs/sessions`
  (the name pattern is checked, so `..` is refused).
- No gate rule, `policy.toml` default or tier-1 file changes. `mcp_device.py` and the new
  file are not tier-1, so no gate-change review is needed. A second Opus read of the run
  starter is still worth doing.

## Not doing

- No HTTP transport. It is stdio only, like the other two servers.
- No way to change the gate or the policy from the server: settings go through
  `cuse.mcp_settings` / the `settings` toolset as before.
- No new tool behaviour. A tool bug found this way is fixed in the tool.

## Build order

1. `cuse/mcp_device.py`: `Device(source=...)`, and toolsets of `"all"` resolve to every
   registered set minus the loop-only tools. `build()` gets a server name and instructions as
   arguments (Sonnet coder).
2. `cuse/mcp_server.py` with the extras, `cli.mcp_command` "serve", and limits keys
   `mcp_server.event_chars` (default 2000) and `mcp_server.runs` (default 2) (session lead).
3. `tests/test_mcp_server.py`, `docs/mcp-server.md` (user doc), `.mcp.json` in the repo
   (`cuse` server, `--mode goal`), INDEX, status, handoff.

## Done when

- `tests/test_mcp_server.py` passes. It checks that every available registered tool except
  the loop-only ones is listed. A denied call (a credential file read) is refused with the
  gate's text. `cuse_gate_check` gives the same verdict as the call. `cuse_session` pages and
  refuses `..`. `cuse_run_start` in a higher mode than the server's is refused. Run stop is by
  pid only.
- The full suite has no new failures.
- Live: Claude Code connects through `.mcp.json`, lists the tools, then reads a file, runs
  `shell_run`, opens a browser page, reads a session, and starts a short run with
  `cuse_run_start` and follows it to its outcome.
- `docs/mcp-server.md` tells a user how to add it to Claude Code and to other clients, and
  what full auto means here.

## As built (9 Dec 2026)

- `cuse/mcp_server.py` (`Server`, `YesAsks`, `build`, `main`); `cuse mcp serve` in `cli.mcp_command`;
  `mcp_device.Device(source=...)`, `mcp_device.build(name=, instructions=, lenient=)`;
  `registry.all_tools()`; `[limits] mcp_server.event_chars` and `mcp_server.runs`.
- **Full auto does not answer every ask** (found live). The gate still asks some kinds in goal
  mode, such as `outside_read` when the task did not name the file. The owner chose (9 Dec)
  **`--yes-asks`**: such an ask is a yes on this server only, by the rule of `[run] unattended =
  "allow"`. It is never a yes for `policy.DEFENCE_KINDS`, for an organization's question, or in
  a server a run started. Those go to the client by elicitation, or are a no.
- **`--workdir`** (found live): the shell's sandbox refuses a working folder that holds cuse's
  home, so the server cannot work in the cuse checkout itself. The repo's `.mcp.json` uses
  `%TEMP%\cuse-mcp` (the owner, 9 Dec).
- **Lenient parameters**: cuse's schemas require every property. On this server each one is
  optional, and a left-out one gets its empty value (`mcp_device._zeros`).
  `cuse_tool_view(names=...)` shows the exact strict schema.
- `cuse_tool_view` takes `toolsets` rather than a profile or driver. It says that a profile
  with `max_tools` always starts lazy.
- The user doc is `docs/mcp-server.md`.
- Live (9 Dec): through a real stdio client, with the exact `.mcp.json` spawn, 124 tools were
  listed in 1.4 s. `read_file` worked in the repo with `--yes-asks`, and on `~/.ssh` it was
  hard-denied. `shell_run` ran sandboxed in the work folder, `web_fetch` returned a page, and
  `cuse_status`, `cuse_sessions`, `cuse_session`, `cuse_gate_check` and `cuse_tool_view` all
  returned data. `cuse_run_start` started the child and reported its refusal cleanly. **A run
  could not be followed to its end**: open issue 69 (the run job cannot be joined on this PC)
  refuses every run started from a normal shell.
