# The terminal interface: status (16 Nov 2026)

Design: `docs/designs/terminal.md`. Pictures: `docs/status/terminal/banner.svg`, `run.svg` (and
`.txt` copies). `run.txt` is the live conversation as drawn; `run.svg` is the same session
replayed from its log (a replay shows the answered approval as one line, not the panel).

## Built, file by file

- `cuse/cli.py`: the old parser and `show()` untouched; `drawn()` chooses drawing or plain; new
  flags `--plain --no-banner --theme --verbose`; subcommands `cuse sessions | search | doctor`.
- `cuse/summary.py`: port of `cuse/app/ui/summary.js` (every tool), plus `ongoing()` and
  `imperative()` forms for the live line and the approval panel.
- `cuse/tui/theme.py`: amber (default), ink, mono; marks with ASCII fallback.
- `cuse/tui/banner.py`: block-letter wordmark with a two-step shade, then a panel: model, mode,
  folder, session at the left; tools by tool set, MCP servers, skills at the right. One line under
  80 columns; stops growing at 112.
- `cuse/tui/render.py`: session log events to rich (steps, plan, model text, approvals, denials,
  hooks, MCP, check, end line with the answer as markdown); also the live line's text.
- `cuse/tui/approver.py`: `TuiApprover` (panel, keys 1-4 / y s a n, timeout = no, stop = no) and
  the agent's `ask_user`; `YesApprover` for `--yes`.
- `cuse/tui/app.py`: the conversation: the run on a thread, the input line live during it
  (notes to the inbox, keys, Esc/Ctrl+C stop, Ctrl+C twice leaves), follow-ups through
  `loop.run(follow_up=...)`.
- `cuse/tui/commands.py`: every command of the design, `/` and `@` completion.
- `pyproject.toml`: `rich`, `prompt_toolkit` (installed into `.venv`).

## Works

- Commands: `/help /new /clear /sessions /resume [n|id] /search /model /mode /tools /plan /undo
  /changes /memory /skills /mcp /hooks /cost /verbose /theme /doctor /exit` (`/quit`).
- Keys: Enter, Alt+Enter and a trailing `\` for a new line, up arrow and Ctrl+R history, `/` and
  `@` completion, 1-4 for an approval without Enter, a typed line as a note during a run, Esc or
  Ctrl+C to stop, Ctrl+C twice or Ctrl+D to leave.
- `--plain`, `--json`, `--quiet`, `NO_COLOR` and non-terminal output print exactly the old text
  (tested against output recorded from the old `show()` before the change). The bench calls
  `loop.run` directly, not the CLI, so it is unaffected either way.

## Not done or not seen

- Not watched in a real Windows Terminal window by the builder: the live runs went through the
  real loop and the real drawing code with prompt_toolkit's pipe input and a recording console.
  The parts only a real console exercises (`patch_stdout` under the spinner line, resize,
  colours in conhost) need one look by the owner: `.venv\Scripts\python -m cuse`.
- `/mcp` shows a server as started only after a run logged its `mcp` event.
- No command to turn the banner off for good; `--no-banner`, or `"banner": false` in
  `runs/terminal/settings.json`.

## Tests

`python -m pytest tests/harness -q`: 911 passed, 5 skipped, 1 failed. The failure is in
`tests/harness/test_browser_tools.py` (`FakePage` has no `opened`: another builder's change to
`cuse/tools/browser.py` in progress), not in the terminal's files. The terminal's own tests: 30
(`test_tui_render.py` 11, `test_tui_app.py` 6, `test_cli_plain.py` 7, `test_summary.py` 5,
`test_tui_portable.py` 1); the same 30 pass under WSL Ubuntu.

## Live runs (16 Nov, deepseek-flash, `files,shell`, a scratch folder; 3 runs, $0.0043 total)

One conversation: (1) replace notes.txt: the overwrite approval panel appeared and key 1
answered it, backed up as change 1, done and checked, 5 steps, 7 s. (2) A follow-up in the same
session, write files.txt: done and checked, 7 steps. (3) A follow-up counting lines with a shell
command, stopped with Esc after its first command: `– Stopped`, session kept.
Seen in run 2: the model's first `update_plan` of a follow-up was refused ("exactly one step
must be in_progress"), then a `list_dir` was refused ("make a plan first"); it recovered on the
next reply. That is the loop's and the prompt's matter, not the terminal's.

## Ubuntu (WSL Ubuntu 24.04, Python 3.12, a venv in a scratch folder)

- Works: `python3 -m cuse --help`, `cuse doctor`, `cuse sessions`, the banner, the terminal's 30
  tests (with `--noconftest`).
- Broken: **no tools at all**. `registry.tools_for` raises `ModuleNotFoundError: winreg`, so the
  banner shows 0 tools and a run cannot start. `cuse doctor` says it cannot look for Chrome.

Changes needed in files the terminal does not own:

1. `agent/surface.py:25-26`: `import winreg` and `from ctypes import wintypes` at module level
   (and `.native.window`, which needs uiautomation). Import them inside the functions that use
   them (line 306), or have `agent/browser.py` import `surface` lazily. This is what breaks
   `cuse/tools/browser.py` and so every tool.
2. `cuse/tools/registry.py` `load()`: a tool module that fails on a missing third-party module
   re-raises and takes every tool down. Skip that module (its tools are simply not offered) and
   keep the reason for `cuse doctor`.
3. `agent/web/tab.py:23,34`: module-level `from ctypes import wintypes` and
   `user32 = ctypes.windll.user32`; `windll` does not exist on Linux. Guard with
   `sys.platform == "win32"`.
4. `cuse/config.py:23` `home()`: falls back to `%APPDATA%` or `~/AppData/Roaming`; on other
   systems use `$XDG_CONFIG_HOME/cuse` or `~/.config/cuse`, as the design says.
5. `cuse/app/store.py:21,108`: DPAPI; `get_key` must return None off Windows (today the caller
   `llm._stored_key` catches the error, so it fails softly, but the module should not assume it).
6. `cuse/tools/shell.py:24,79-87` with `agent/shell.py` `bash_exe()`: the shells are PowerShell
   and Git for Windows' bash; on Linux use `/bin/bash` (and default to it). `agent/shell.py:47`
   uses `windll` inside a function (fine once guarded).
7. `tests/conftest.py:97`: imports `agent.primitives`, which imports `pyautogui` at module level,
   so the whole suite cannot load on a machine without it or without a display.
8. Keys: `.env` is read from the home folder, so under `CUSE_HOME` the repo's `.env` is not seen
   (expected; say so in the Ubuntu install notes).
