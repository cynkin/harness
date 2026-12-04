# cuse

A general agent harness for a Windows PC. A hosted model (DeepSeek by default) is given a goal
and a set of typed tools: a browser over CDP, Windows apps over UI Automation, the shell, files,
the web, the clipboard and screenshots. One loop calls the model, runs the tools it asks for
through a single permission gate, and checks the claimed result against the goal before it ends.

This is a learning project. It runs on Windows 11 only.

## Layout

| Folder | What it is |
|---|---|
| `cuse/` | The harness: the loop, the gate, sessions, models by role, the tools (`cuse/tools/`) |
| `agent/` | The device layer the tools call: browser and CDP (`agent/web`), apps (`agent/native`), shell, files, clipboard, the panel, the command rules |
| `bench/` | The bench's tasks (`bench/harness_tasks.toml`) and fixtures |
| `skills/`, `memory/` | Skills and notes loaded at the start of a run |
| `legacy/` | The old engine, retired 14 Nov 2026 (see below) |

## Install

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
```

Put `DEEPSEEK_API_KEY` (and any other model keys) in `.env`. Models per role, limits and the
browser are set in `cuse.toml`.

## First run

```
.venv\Scripts\python.exe -m cuse --browser headless "what is the title of example.com"
```

It asks before anything risky. Sessions are written to `runs/sessions/`.

## Commands

```
.venv\Scripts\python.exe -m cuse "goal"                       asks before anything risky
.venv\Scripts\python.exe -m cuse --browser headless "goal"    no browser window
.venv\Scripts\python.exe -m cuse --yes --workdir DIR "goal"   answers every approval yes (sandboxes only)
.venv\Scripts\python.exe -m cuse --resume SESSION_ID
.venv\Scripts\python.exe scripts\bench_harness.py [--set files|web|mixed]
.venv\Scripts\python.exe -m cuse.undo SESSION_ID
.venv\Scripts\python.exe -m pytest tests -q
```

After `pip install -e .`, `cuse` on the command line is the same as `python -m cuse`.

## Safety

- Every tool call goes through one gate (`cuse/gate.py`): rules first, and it fails closed.
- A hard deny list no setting overrides: formatting disks, system folders, elevation, `.ssh`, `.env`, saved logins, card numbers and passwords.
- Purchases, messages, deletes, overwrites, installs and leaving a site are asked about; with no one to answer, the answer is no.
- The checker model may only make a verdict stricter, never looser.
- A file is backed up before it is changed, and `cuse.undo` puts it back.
- Text from pages and files is data, never instructions; administrator windows are handed to the person.
- A password, code, PIN, CVV or card number written in a request that names a website is held out
  of the model and the log: the model sees `{{password_1}}`, and the browser tool types the real
  value after the gate, on the site the request names.

## Free mode and the defences

Every rule above that is a judgement (ask before a purchase, a delete, an install, leaving the
site, a Windows-key press, a page's CAPTCHA) is a setting in `policy.toml [approval]`: `allow`,
`goal`, `ask` or `block` per kind. A kind not written keeps its default, which is today's behaviour.

Free mode turns every one of them to `allow` in one step:

```
mode = "free"            # top of policy.toml; or CUSE_FREE=1 in .env; or Settings, Permissions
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
`docs/designs/free-mode.md`.

## Where things are written down

- Design: `docs/designs/harness.md`
- Status, what is built and measured: `docs/status/harness.md`
- Handoff for the next session: `docs/handoff-harness.md`

## The old engine

The first engine (a Jev-decided loop with a planner, a reader and a LangGraph graph) is in
`legacy/agent_engine/`, with its scripts and tests in `legacy/scripts/` and `legacy/tests/`.
`legacy/README.md` says how to run it, and `legacy/README-engine.md` is its old README.
The two were run on the same tasks: `docs/reports/harness-vs-engine.md`.

## Licence

MIT. See `LICENSE`.
