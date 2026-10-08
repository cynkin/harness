# The read-only investigator (8 Oct)

The owner's request: when he is debugging, describing the bug to another model
("Agent Y") is the hard part. cuse should collect the evidence itself, hand it
to Agent Y, collect whatever Agent Y asks for next, and repeat until Agent Y
can say what is wrong, with him in the loop only when a person is needed.
It observes and reports; it never fixes.

```
python scripts/investigate.py "what you did, what you expected, what happened" [--path FOLDER] [--window WORDS]
```

## The loop

1. He reproduces the bug and leaves it on screen.
2. The first sweep (`investigate._plan_first`): the system, the windows (front
   to back, flagged NOT RESPONDING or dialog), a picture of the whole screen
   (kept for him, its text not sent), every terminal's last lines, the
   frontmost app window (or `--window`) and every dialog, error-titled or hung
   window, read through UI Automation (OCR when the tree is empty, as in
   Electron apps) and pictured; the Application and System event logs' errors
   of the last 30 minutes; the busiest processes; with `--path`, the files
   changed there in the last hour.
3. Agent Y (`agent_y.py`) reads it and answers one JSON object: `need_more`
   with requests by tool name, `need_user` with what he must do first (the
   requests are collected after he presses Enter, so "reproduce it, then a
   screenshot" works), `diagnosed` with the cause and the fix, or `stuck`.
4. The investigator collects exactly those requests and hands them back.
   Steps 3 and 4 repeat, up to `CUSE_INVESTIGATE_ROUNDS` (8); then Agent Y is
   told to diagnose with what it has.

Agent Y is DeepSeek for now (`CUSE_AGENT_Y_MODEL`, default the advisor's
model). It reads text only: a screenshot reaches it as the OCR text in it. It
reasons first; a reply with no status (its reasoning used up the length) is
asked again without reasoning.

## Read-only, by construction

- **No commands at all.** Not an allow-list of "safe" commands: there is no
  tool that runs anything. Every piece of evidence comes from a Python
  function that reads (`collect.TOOLS`): `windows`, `screenshot`,
  `window_text`, `terminals`, `processes`, `process`, `network`, `system`,
  `event_log` (wevtapi), `read_file`, `list_dir`, `recent_files`,
  `find_text`, `browser_console` (the browser's own debugging port: console,
  uncaught errors, failed requests with status codes, optionally watched while
  he reproduces), `clipboard`, `environment`. A request for anything else
  gets "no such tool; this investigator only reads".
- **No input.** No clicks, keys, focus changes or window messages: the
  windows are read, never brought forward.
- **One folder written:** `runs/investigations/<time>/` (`CUSE_INVESTIGATIONS`).
  `workspace.py` is the only module that writes, and it refuses a path that
  resolves outside its root.
- `tests/test_investigate.py` checks the source of every module for anything
  that runs a program, sends input, kills or changes a process, or deletes,
  moves or writes a file outside the workspace.

## What goes to Agent Y, a hosted model

- Secrets are cut first (`redact.py`): `.env` values, `key=`/`token=`/
  `password=` values, token shapes (`sk-`, `ghp_`, JWTs, `Bearer ...`),
  passwords in URLs; then the profile's details (`profile.mask`).
- Files that are only secrets are never read: SSH and PGP keys, certificates,
  browsers' `Login Data`/`Cookies`, credential stores, `profile.json`.
- Other apps stay out of the first sweep: one app window, not all of them; the
  whole-screen picture is kept, not read. Agent Y can still ask for any window
  by name, and what it reads is then sent. A window it names is in the request
  log, so he can see what was read.
- A piece of evidence is cut to 8000 characters (start and end kept).

## The workspace

```
runs/investigations/20261008-225827/
  report.md            the diagnosis, the fix, every round and what was asked
  evidence/initial/    evidence.md, evidence.json, the pictures
  evidence/round_01/   what Agent Y asked for in round 1, collected
  requests/round_01.json
  responses/round_01.json
  conversation.json    the whole exchange, as sent
```

## Measured (8 Oct)

`tests/fixtures/investigate/export_bug.ps1`: an exporter whose settings point
at a folder that does not exist; its error box shows only "Error 0x80070003".
Diagnosed in 3 rounds, 16 s, confidence 0.92: Agent Y asked for the log (from
the first sweep's recent files), then `settings.json` and the folder listing,
and named the missing `exports\2026-10` folder. An earlier run, on a fixture
whose settings had a stray `\x82` byte in the path by mistake, found that byte.

## The live channel (8 Oct)

`agent/investigate/server.py` is the same investigator as an MCP server
(stdio), so any agent that speaks MCP is Agent Y and asks for evidence itself:
no relay, no copy and paste. Its tools are `collect.TOOLS` (each marked
read-only), plus `start_investigation` (the first sweep), `ask_person` (a box
on his screen: OK when done, Cancel when he cannot, closed after 10 minutes)
and `finish_investigation` (report.md). Every call is saved in the workspace
(`requests/live_NNN.json`, `evidence/live_NNN/`). Screenshots come back as
pictures (longest side 1568 px), so an Agent Y that sees reads them itself.

- `python scripts/investigate.py --agent claude "..."`: Claude Code as Agent
  Y, `claude -p` with this server as its only tools (`--tools ""`, no shell,
  no edits; `--strict-mcp-config`). The exporter fixture: diagnosed in 32 s,
  about 90% sure, the missing `exports\2026-10` folder; nothing changed.
- `python scripts/investigate.py --mcp-config` prints the config, and the
  `claude mcp add` command, to add it to his own Claude Code or Claude
  Desktop: then he talks to Claude about the bug, and Claude asks the PC.

The config is built from the Python running the script and this checkout, so
nothing in it is fixed to one machine.

## Not yet

- `ask_person` answered by a person (the box and its timeout are checked; an
  OK or a Cancel from him is not yet).
- `browser_console` is not checked live (it needs the browser's debugging box
  ticked; connecting may raise Chrome's "Allow remote debugging?", which he
  answers, never cuse).
- Agent Y sees no images. A vision model (MAI-UI on wdesktop, or a hosted
  one) could describe a screenshot when OCR's text is not enough.
