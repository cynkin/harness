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
