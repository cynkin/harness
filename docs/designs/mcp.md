# MCP client (15 Nov 2026)

Item 2 of `internal notes`. Tools from local MCP servers appear beside the harness's own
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
private = false                    # true: what it answers is your private data (see "The gate")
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
- `structuredContent` goes into `ToolResult.structured`, for `run_code` programs only (`run-code.md`, section 2). It is
  apart from `data`, whose keys (`url`, `taint`, `refused`, `cost`, ...) cuse itself reads, so a server cannot set them;
  it is not logged (the text is, and the server decides whether both say the same), and sign-in tokens are taken out
  of it, keys included. An answer that is only data becomes the text too, as JSON.
- The result is data from outside: it is marked the way `web_fetch` marks page text (same
  wrapper, same rule in the system prompt), so an instruction inside it is not obeyed.
- `facts` is `{"server": name, "tool": tool}` so rules in `policy.toml` can name them
  (`mcp_notes_*`).

## The gate

- Effect `external` already asks in `ask` mode (`gate.py`, the `external` branches). A server
  entry may lower one tool to `read`; that is the person's own setting.
- `private = true` (25 Dec): what the server answers, resources and errors included, is labelled `private` as well as `outside`
  (`Run.sources_of`). So sending it off the PC asks, as for a private file, and it is still never typed into a secret field or
  followed to an address. A program that has read only this server may go on calling its `read` tools without a question: its
  own text tells it nothing new. Its other tools ask. Any other value than true or false keeps the server off. A project file
  cannot change the entry of a server from the home file. For a mail box, notes, a recorder of the PC.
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

## As built (16 Nov 2026)

Where the code differs from the text above:

- Marking results as data: `web.py` has no wrapper of its own; the loop wraps every non-core
  tool's result with `prompts.wrap` (`<data>…</data>`), so MCP results are marked there, not in
  `cuse/mcp.py`.
- `schema_fault` needed no change: it checks only `required`, and unknown keys only when
  `additionalProperties` is `false`.
- Plan mode: MCP tools are still offered; the gate refuses any tool whose effect is not `read`
  ("plan mode: only tools that read may run"). A test confirms it for an MCP tool.
- Sub-agents: `delegate` cannot name `mcp` in its toolsets (`agents.TOOLSETS`), so at depth 1 a
  run gets the MCP tools when the configured toolsets include `mcp`.
- `command = "python"` (or `python.exe`, `python3`) runs the harness's own Python, so a server
  written with the installed `mcp` package works from any shell.
- A bad entry (no command, an unknown effect, a bad timeout) is not raised: the server is reported
  as not started with the reason. A name clash is raised (`mcp.MCPConfigError`).
- A tool skipped for its schema is listed in `mcp.status()[server]["skipped"]`, not in the log.
- A server whose entry changed is stopped and started again at the next run.
- Server process ids are taken while spawns are serialised (the initialisations still run in
  parallel); `stop()` kills each and its children by id.

## Remote servers, OAuth and trust (24 Nov 2026, internal notes 7)

- `url` gives a remote server. `transport = "http"` (streamable HTTP) or `"sse"` (the older
  transport); left out, HTTP first and SSE when HTTP fails for a reason other than the sign-in
  (a 401 never falls back). Other keys: `auth = "oauth"`, `client_id`, `scope`. A token, a
  refresh token or a client secret written in the entry is a bad entry.
- Trust before any request: an entry with `url` is reached only when the person trusted it to
  the character (`trust.toml`, kind `mcp-remote:<name>`, folder = the home folder), or when it
  came in a plugin whose servers the person trusted (`Config.mcp_plugin`, set only by
  `plugins.apply`). Otherwise `start()` makes no request and the status says
  "off: ... `cuse mcp login <name>` shows it and asks". A changed entry is off again.
- `cuse mcp trust <name>` shows the entry and asks; `cuse mcp login <name>` does the same when
  needed, then OAuth 2.1: discovery (401 `resource_metadata`, RFC 9728, RFC 8414, fallbacks),
  dynamic client registration unless `client_id` is set, PKCE S256, a state check, the browser
  opened only by this command, the answer taken on 127.0.0.1. Endpoints must be https (or http on
  this PC); redirects are not followed. `cuse mcp logout <name>` forgets the tokens.
- Tokens: `vault.py` keeps them DPAPI-encrypted in `mcp-oauth.dat`, under the server's name and
  its exact URL (never sent to another address; the signer adds them only to requests to the
  server's own origin). Refreshed when expired and once after a 401. The gate lists
  `mcp-oauth.dat` with the files no run may read, write or move.
- Results of a remote server carry `data.url` and `data.remote`, so the loop files them as
  outside text (wrapped `<data>`, provenance "outside" at that address); any echo of the token in
  a result, an error, a tool's description or schema, a prompt or a resource list is replaced by "[a sign-in token, removed]",
  also escaped, in base64 or hex, in other letter case, or split over texts.
- Tests: `tests/harness/test_mcp_http.py` (fake servers on 127.0.0.1 only).
