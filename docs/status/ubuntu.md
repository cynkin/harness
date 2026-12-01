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

## Gate (1 Dec, `docs/designs/linux.md` section 2)

Built. Fable was out of credits, so an Opus subagent reviewed it on the owner's word (1 Dec):
three must-fix findings (wiping from a root was only asked; copies of `/etc` secrets in a project
were refused; the Linux system words matched plain mentions, also on Windows), all fixed with tests.
What it does is in the design's "As built (1 Dec)". After the fixes: `test_gate_linux.py` 201
passed and 16 skipped on Windows, 217 of 217 under WSL; the WSL gate suites fail the same 23
Windows-written tests as before.

- Windows: the full suite passes (`pytest -x`, exit 0); gate suites 528 passed, 9 skipped.
- `tests/harness/test_gate_linux.py`: 172 pass on Windows (pure path logic and the command
  patterns, the 9 real-path tests skip); **181 of 181 pass under WSL**.
- The existing gate suites under WSL (`test_gate`, `test_gaps_gate`, `test_sandbox_gate`): 23
  failed, 336 passed. The same suites on the commit before (a temporary worktree): 24 failed. No
  failure is new; the one fixed is `Remove-Item -Recurse '~/Documents/*'`, now refused on Linux.
  The 23 are tests written for Windows (backslash paths, PowerShell, `C:\`, `$env:TEMP`); phase 1
  of the design marks them `windows_only`.

### The WSL machine (1 Dec)

The old distro `Ubuntu` keeps its disk on `E:\WSL\ext4.vhdx`, which is gone; it is left registered.
A new one, **`cuse-ubuntu`**: Ubuntu 24.04, Python 3.12.3, disk in `D:\WSL\cuse-ubuntu`, default
user `cuse` (no password, not in sudo), systemd on, a venv `~/cuse-venv` with
`pip install -e /mnt/d/PROJECTS/cuse[dev]`. To run the tests:

```
wsl -d cuse-ubuntu --cd /mnt/d/PROJECTS/cuse -- ~/cuse-venv/bin/python -m pytest tests/harness/test_gate_linux.py -q
```

## OCR and the installer (1 Dec, `docs/designs/linux.md` section 5d)

- `agent/native/ocr.py` tries Windows OCR, RapidOCR, then Tesseract; `CUSE_OCR` forces one or
  `off`. Extras `cuse[ocr]` (RapidOCR, onnxruntime) and `cuse[tesseract]` (pytesseract).
- `tests/harness/test_ocr_engines.py`: 9 of 9 under WSL; on Windows the real-engine tests skip.
- `scripts/install-linux.sh` (pacman or apt, clone to `~/cuse`, venv, `~/.local/bin/cuse`, checks).
  Tried in `cuse-ubuntu` with `--no-system --dest ~/cuse-test`: fresh install and a second run (the
  update path) both pass, engine rapidocr, 226 tests passed, `cuse --help` ok.
- Untested: the pacman branch (needs the owner's Arch), the apt branch with sudo, a live run with a
  key. Not built: `[screen] ocr` in cuse.toml, the engine in `cuse doctor`.
