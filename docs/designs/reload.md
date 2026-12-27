# /reload: take in harness changes without restarting (7 Dec 2026)

This comes from compare-four ("Ask pi to change the harness, then `/reload`") and from the
owner's list.

## The extension API

cuse's extension API is its plugins: skills, agents, commands, profiles, hooks, MCP servers and
tools, each trusted part by part (`cuse/plugins.py`). Two pieces sit next to it:

- Project and home `[[hooks]]`, which now cover 17 events, including `route` (which picks the
  model for each call), `model_reply`, `question`, `stall` and `note`.
- Commands (`cuse/commands.py`).

Plugins never run Python inside cuse. Their tools run as sandboxed MCP servers. cuse can write
a plugin, a hook, a command or a skill itself (`test_plugin_create.py`). The missing piece was
taking such a change in without a restart.

## What this adds

- `/reload` in the terminal:
  - It reads cuse.toml (home and project) again.
  - A setting the person changed in this session (it differs from what was last read from disk)
    is kept; every other setting takes its new value.
  - MCP servers are stopped by process id, and the failed list is cleared, so the next request
    starts them again from the new settings.
  - It reports what changed and how many hooks, commands and skills the next request has.
- `POST /api/reload` in the app. The app already reads its settings at each run, so this only
  restarts MCP servers and reports the counts.
- A run that is going keeps what it started with. Hooks, skills, commands and plugins are read
  from disk at each request, so the next request uses them.

## Done when

- `tests/harness/test_reload.py` passes. It covers:
  - disk changes are taken and the session's own changes are kept;
  - MCP servers are stopped and their failures cleared;
  - the command and its listing.
