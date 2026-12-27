# cuse as an MCP server (cuse-mcp)

`cuse mcp serve` (or `python -m cuse.mcp_server`) serves all of cuse's tools to an MCP client,
such as Claude Code or another harness. It also serves `cuse_*` tools that look inside cuse.
Use it to give another agent cuse's browser, apps, screen, files, shell and web tools, or to
debug cuse from outside.

Every call goes through cuse's own permission gate, exactly as a run's call would. A refusal
says why, in the gate's own words.

## Add it to Claude Code

In a project's `.mcp.json` (this repository has one):

```json
{
  "mcpServers": {
    "cuse": {
      "type": "stdio",
      "command": "C:\\path\\to\\cuse\\.venv\\Scripts\\python.exe",
      "args": ["-m", "cuse.mcp_server", "--mode", "goal", "--yes-asks", "--workdir", "%TEMP%\\cuse-mcp"]
    }
  }
}
```

Or for every project: `claude mcp add cuse -- C:\path\to\python.exe -m cuse.mcp_server`.
Other clients take the same command and arguments over stdio.

## Options

| Option | What it does |
|---|---|
| `--mode plan\|ask\|edits\|goal` | The gate's mode. **Default `goal` (full auto)**: what a run in full auto may do, this server may do. Use `--mode ask` to be asked more. |
| `--yes-asks` | What the gate still asks in that mode becomes a yes. A defence kind still goes to you: a secret, a `.env` file, a password being sent, a send a page asked for. A question from your organization's policy also goes to you. |
| `--workdir FOLDER` | The working folder (made if missing). The shell's sandbox refuses a folder that holds cuse's home, so do not use the cuse checkout itself. |
| `--toolsets all\|a,b` | Which tools are served (default: all). |
| `--goal TEXT` | Your request. The gate judges "the task asked for it" by this text. |
| `--images` | Screenshots come back as images too. |
| `--no-elicit` | A question from the gate is a refusal, never a prompt. |
| `--manifest FILE` | A capability manifest: a ceiling for the whole server. |
| `--no-runs` | No `cuse_run_*` tools. |

**What is never allowed, whatever the options:** the gate's hard denies (credential stores,
deleting system folders, and the rest), administrator rights, and stopping a process the server
did not start. A server that a cuse run started is never full auto, and `--yes-asks` never
answers for it.

Without `--yes-asks`, a question goes to you in the client (MCP elicitation). A client that
cannot ask gets a refusal.

## The tools

- **cuse's own tools**, one MCP tool each, named as a run's model sees them (`read_file`,
  `shell_run`, `browser_open`, `app_read`, `web_fetch`...). Tools that mean something only
  inside a run's loop (`finish`, `ask_user`, `update_plan`, `use_tools`, `tool_search`, `wait`,
  `note`) are not served. cuse's schemas require every parameter. Here a parameter you leave
  out gets its empty value (0, "", false), as a model would send. Tools of MCP servers
  connected to cuse are served too.
- `cuse_gate_check(tool, args)`: the gate's verdict for a call, without running it. It gives
  the kind, the reason, the policy rule and the facts.
- `cuse_tool_view(names?, toolsets?)`: every tool, whether it can run here and whether it is
  served. With `names`, the exact descriptions and schemas a run's model gets. With
  `toolsets`, the list a run would start with, and its size in tokens.
- `cuse_status()`: the version, home, mode, tool modules that failed to load, connected MCP
  servers, `[limits]` values that differ from their defaults, and the runs started from here.
- `cuse_sessions(limit)`, `cuse_session(id, start, count, kinds)`, `cuse_timeline(id)`: run
  logs, in pages, with long fields cut (`[limits] mcp_server.event_chars`).
- `cuse_replay(id, seq)`: a logged tool call run again through the gate, with the old result
  and the new one side by side.
- `cuse_run_start(goal, mode?, toolsets?, driver?, workdir?, steps?)`, `cuse_run_events(run,
  after_seq)`, `cuse_run_stop(run)`: start a real cuse run and follow it. Its mode is never
  above the server's. No person sits at its terminal, so what it asks below full auto is
  refused, and `--yes-asks` does not carry over to it. At most `[limits] mcp_server.runs` at
  once (default 2). A `driver` must be one of the person's configured models (any role's chain
  in the home `cuse.toml`) or listed in its `[driver] allowed` (`"provider:model"`,
  `"provider:*"`, `"*"`); any other is refused with what is allowed. No driver: the run's own.
- `cuse_reset()`: closes the browser, windows and terminals the server opened, and starts a
  fresh session.

State carries across calls: a page stays open between `browser_*` calls until `cuse_reset`.
The server's own calls are logged as a session (source `mcp_server`), which `cuse sessions`
lists.
