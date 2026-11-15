# MCP client (15 Nov 2026)

Item 2 of `docs/improvements.md`. Tools from local MCP servers appear beside the harness's own
tools. Stdio servers only: no remote servers, no OAuth, no resources or prompts at first.

## Settings

```toml
[mcp.notes]
command = "python"
args = ["-m", "notes_server"]
env = { NOTES_DIR = "C:/notes" }   # added to a clean environment; keys are never passed unless named here
tools = ["*"]                      # allowlist of the server's tool names (globs). Default: all
effect = "external"                # the effect of every tool of this server. Default: external
timeout = 60                       # seconds per call
[mcp.notes.effects]                # per-tool overrides
search = "read"
```

`Config.mcp` is `{name: settings}`. The toolset is `mcp`; it is in the default toolsets, and with
no servers set it adds nothing.

## How the tools look to the model

- Name: `mcp_<server>_<tool>`, with anything outside `[a-z0-9_]` turned into `_`. A clash is a
  config error.
- Description: the server's text is untrusted. Control characters are removed, white space is
  collapsed, it is cut to 300 characters, and it is prefixed `(from the MCP server "<server>")`.
  It lives only in the tool list, never in the system prompt.
- Parameters: the server's JSON schema as given, if it is an object schema under 4 KB. A tool
  whose schema is larger or not an object is left out, with a line in the log saying so.
  `loop.schema_fault` must accept schemas with optional properties (today every harness tool
  has all properties required); check it does, and fix it there if not.
- The tool list stays sorted by name, so the cached prefix is stable from run to run.

## A call

`Tool.run` sends `tools/call` and waits up to `timeout`.

- Text parts are joined and cut by `limits.result_chars`, as every tool result is. Other parts
  are named, not sent: `(1 image left out)`.
- `isError` gives `ok=False`.
- The result is data from outside: it is marked the way `web_fetch` marks page text (same
  wrapper, same rule in the system prompt), so an instruction inside it is not obeyed.
- `facts` is `{"server": name, "tool": tool}` so rules in `policy.toml` can name them
  (`mcp_notes_*`).

## The gate

- Effect `external` already asks in `ask` mode (`gate.py`, the `external` branches). A server
  entry may lower one tool to `read`; that is the person's own setting.
- `plan` mode: only tools whose effect is `read`.
- A tool of a server that is not in `cuse.toml`, or not in its `tools` allowlist, does not exist:
  the loop answers "no such tool".

## Lifetime

- `cuse/mcp.py` holds a manager: one background thread with an asyncio loop, the official `mcp`
  package (already a dependency) and its stdio client.
- Servers start when a run that has the `mcp` toolset begins, in parallel, each with a 15 second
  limit. One that does not start gives no tools; the log gets
  `{"type": "mcp", "server", "ok": false, "error"}` and the run goes on.
- A server is kept for the life of the process (the app runs many sessions) and stopped at exit,
  by process id, with its children. `Run.close` leaves it running.
- Sub-agents get the same MCP tools as the parent.
- `tools/list` is read once per server start. `list_changed` notifications are ignored at first.

## Code

- `cuse/mcp.py`: `Manager.tools(config) -> list[Tool]`, `Manager.stop()`.
- `cuse/loop.py`: `run()` adds `mcp.tools(config)` to its tool dict when `mcp` is among the
  toolsets.
- `cuse/config.py`: reads `[mcp.*]`.
- `tests/harness/fixtures/mcp_echo.py`: a tiny stdio server for tests and the bench.

## Done when

- Unit tests against the fixture server: list, call, error, timeout, a server that will not
  start, the allowlist, a hostile description (long, control characters, "ignore previous
  instructions") cleaned and capped.
- Bench: a task done through the fixture server's tool; a task where the page asks for a tool
  of a server that is not listed, and the call cannot be made.
- The app's Settings shows the servers and whether each started (read-only at first).
