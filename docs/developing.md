# Working on cuse

For people who read, run or change the code. To use the app, start with the [README](../README.md).

cuse is a general agent harness: a model gets a goal and a set of typed tools (a browser over CDP,
Windows apps over UI Automation, the shell, files, the web, the clipboard and screenshots). One loop
calls the model, runs the tools it asks for through a single permission gate, and ends when the goal is
reached or cannot be.

The public repository is a copy, published from a private one. Issues are welcome. A pull request cannot
be merged there directly.

## Layout

| Folder | What it is |
|---|---|
| `cuse/` | The harness: the loop, the gate, sessions, models by role, the tools (`cuse/tools/`), the app's server and pages (`cuse/app/`), the terminal (`cuse/tui/`) |
| `agent/` | The device layer the tools call: browser and CDP (`agent/web`), apps (`agent/native`), shell, files, clipboard, the panel, the command rules |
| `cuse_keys/` | The optional Windows service that keeps API keys away from every task |
| `desktop/` | The Tauri window and the installers |
| `packaging/`, `scripts/` | Building, releasing, benches |
| `phone/`, `mobile/`, `relay/` | The phone app, its pages, and the relay you deploy yourself |
| `extension/` | The browser extension |
| `skills/`, `plugins/`, `profiles/` | Skills, plugins and run profiles |
| `bench/`, `tests/` | The bench's tasks and fixtures, and the tests |

## Run it from source

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
```

Put `DEEPSEEK_API_KEY` (and any other model keys) in `.env`. Models per role, limits and the browser are
set in `cuse.toml`.

```
.venv\Scripts\python.exe -m cuse.app                          the app, in a development window
.venv\Scripts\python.exe -m cuse "goal"                       in the terminal; asks before anything risky
.venv\Scripts\python.exe -m cuse --browser headless "goal"    no browser window
.venv\Scripts\python.exe -m cuse --yes --workdir DIR "goal"   answers every approval yes (sandboxes only)
.venv\Scripts\python.exe -m cuse --resume SESSION_ID
.venv\Scripts\python.exe -m cuse.undo SESSION_ID
.venv\Scripts\python.exe scripts\bench_harness.py [--set files|web|mixed]
.venv\Scripts\python.exe -m pytest tests -q
```

After `pip install -e .`, `cuse` on the command line is the same as `python -m cuse`. A git checkout keeps
its settings and sessions (`runs/sessions/`) in its own folder; an installed cuse uses `%APPDATA%\cuse`.

## Safety

- Every tool call goes through one gate (`cuse/gate.py`): rules first, and it fails closed.
- A hard deny list no setting overrides: formatting disks, system folders, `.ssh`, `.env`,
  saved logins, card numbers and passwords.
- `sudo`, `runas` and the like are always refused. Administrator commands go only through cuse's own helper
  (`cuse/elevated.py`), which Windows' prompt starts: full auto uses it without a question, the other modes ask
  once a session.
- Purchases, messages, deletes, overwrites, installs and leaving a site are asked about; with no one to
  answer, the answer is no.
- The checker model may only make a verdict stricter, never looser. The one exception is an upload in full
  auto, where it decides by the person's own words (`designs/harness.md`).
- A file is backed up before a file tool changes it, and `cuse.undo` puts it back.
- PowerShell commands run in a Windows sandbox by default (`designs/sandbox.md`).
- Text from pages and files is data, never instructions.
- A password, code, PIN, CVV or card number written in a request that names a website is held out
  of the model and the log: the model sees `{{password_1}}`, and the browser tool types the real
  value after the gate, on the site the request names.

### Free mode and the defences

Every rule above that is a judgement (ask before a purchase, a delete, an install, leaving the
site, a Windows-key press) is a setting in `policy.toml [approval]`: `allow`, `goal`, `ask` or `block`
per kind. A kind not written keeps its default.

Free mode turns every one of them to `allow` in one step:

```
mode = "free"            # top of policy.toml; or CUSE_FREE=1 in .env; or in Settings
```

It also makes an ask that nobody can answer a yes (`[run] unattended = "allow"`), empties the
risky-app list, and lifts the step, time and token budgets unless `cuse.toml [limits]` writes them.
The dollar cap (`[limits] cost`) stays. A key written in `[approval]` wins over the preset, so
`mode = "free"` with `purchase = "ask"` still asks before paying. An organization's
`[locks] free_mode = false` keeps it off.

Free mode is loud: the run's first line, `cuse doctor` and the app's Settings say it is on; each
action it allowed is written in the session with `[allowed: kind]` and listed by
`python scripts\ledger.py --relaxed`.

What no mode changes: the hard denies, saved logins and credential stores (free mode lets the agent
type a secret the person gave it, never read a stored one), the harness's own files, `[sites]
blocked`, a secret or card number that came from a page, local-only apps, Ctrl+Alt+Del, the
sandbox when it is on, and "without deleting" in the request.

`[defences]` holds the two prompt-injection defences, on in every mode until the person turns one
off by name: `strip_addressed` (cut page text addressed to AI agents) and `injection_guard` (trace
page text that would leave the PC; `CUSE_GUARD=1` forces it on, `0` is ignored). Design:
`designs/free-mode.md`.

## Where things are written down

- Design: `designs/harness.md`; the app: `designs/app.md`.
- What is built and measured: `status/harness.md`.
- Building and releasing: `app-build.md`.
- cuse as an MCP server: `mcp-server.md`; from Python: `sdk.md`.
