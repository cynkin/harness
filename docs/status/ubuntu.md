# Ubuntu (W3, 16 Nov 2026)

Tested under WSL Ubuntu 24.04 (Python 3.12.3), a venv at `~/cuse-w3` with
`pip install -e /mnt/e/PROJECTS/cuse`; nothing system-wide. No real Ubuntu machine.

## Built (the eight changes of `docs/status/terminal.md`, "Ubuntu")

1. `agent/browser.py` imports `surface` inside `start()`; `agent/surface.py` imports `winreg`
   inside `browser_exe` and sets up `user32` only on win32.
2. `cuse/tools/registry.py`: a tool module that fails to import is skipped; `registry.failed`
   keeps `{module: reason}`. `cuse/doctor.py` `missing_tools()` reports them (in `--security`).
3. `agent/web/tab.py`: `user32` only on win32.
4. `cuse/config.py` `home()`: off Windows `$XDG_CONFIG_HOME/cuse` or `~/.config/cuse`.
5. `cuse/app/store.py`: off Windows no keys are read (`get_key` is None); a write says to use the
   environment or `.env`.
6. `agent/shell.py`, `cuse/tools/shell.py`: off Windows the only shell is bash (`which bash`),
   the `shell` enum is `["bash"]`, empty means bash; own session, stopped by `killpg` on its PID.
7. `tests/conftest.py`: `agent.primitives`, `vision`, `ocr`, `surface` are optional off Windows
   (on Windows a failure still raises).
8. `.env`: read from the home. A git checkout with `cuse.toml` is its own home on Linux too, so an
   editable install from `/mnt/e` reads the repo's `.env`; an installed copy reads
   `~/.config/cuse/.env`.

Also `agent/web/hidden.py` `seed_profile` returns False off Windows.

## Tests

- Windows: `python -m pytest -q`: 1304 passed, 7 skipped (unchanged behaviour).
- `tests/harness/test_tui_portable.py`: new `test_tools_load_without_windows_modules` (loop, every
  tool module, `tools_for(all)` with `winreg`, `uiautomation`, `pyautogui`, `ctypes.windll`
  blocked; `app` absent, the others present). Passes on Windows and under WSL.
- WSL, `pytest tests/harness`: 878 passed, 43 skipped, 75 failed, 1 collection error. All the
  failures are tests written for Windows: PowerShell commands (`test_shell_tool.py`), Windows
  paths in the gate (`test_gate.py`, `test_gaps_gate.py`), DPAPI (`test_app_store.py`,
  `test_app_server.py` key tests), UI Automation (`test_app_tools.py`). The collection error:
  `agent/clipboard.py:13` uses `ctypes.windll` at module level (`test_system_tools.py`).

## Live (WSL, deepseek-flash, `--plain --toolsets files,shell`, `~/w3-scratch`)

"write the output of uname -a to sys.txt": DONE, check yes, 4 steps, 12,659 tokens, $0.0016.
sys.txt holds the `uname -a` line (verified). 214 s wall time, most of it waiting on the model
(the API answered slowly from WSL). No browser run (none installed; not attempted).

## Open

- The system prompt says "on their Windows PC" under Linux (`cuse/prompts.py`).
- `agent/clipboard.py` module-level `windll`; Windows-only tests not marked to skip off Windows.
- Plain `cuse doctor` (`cuse/tui/commands.py` `doctor_rows`) does not yet show
  `registry.failed`; only `--security` does.
- On Linux `cuse.tools.app` imports fine and is unavailable (`available()` false), so it is not
  in `registry.failed` there.
