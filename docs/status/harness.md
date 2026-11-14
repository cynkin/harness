# The harness: status

The redesign of 13 Nov 2026. Design: `docs/designs/harness.md`. Branch `harness`.
The old engine (`agent/engine.py`, `agent/planner.py`) is untouched and still runs.

## Run it

```
.venv\Scripts\python.exe -m cuse "goal"                       asks before anything risky
.venv\Scripts\python.exe -m cuse --browser headless "goal"    no browser window
.venv\Scripts\python.exe -m cuse --yes --workdir DIR "goal"   answers every approval yes (sandboxes only)
.venv\Scripts\python.exe -m cuse --resume SESSION_ID
.venv\Scripts\python.exe scripts\bench_harness.py [--set files|web|mixed]
.venv\Scripts\python.exe -m cuse.undo SESSION_ID
```

Settings are in `cuse.toml` (models per role, limits, browser). Sessions are in `runs/sessions/`.

## Built

- One tool-calling loop (`cuse/loop.py`): plan first, stall detection, budgets, resume, stop.
- Append-only session log; the prompt is derived from it; compaction in two stages.
- Models by role with fallback chains: DeepSeek, Ollama (native endpoint), Jev as the checker.
- 26 tools: plan, finish, ask, note; browser (10); shell (2); files (6); web (3); clipboard,
  screenshot, look.
- One gate: hard denies, rules, kinds, modes, the checker may only raise; backups and undo.
- `finish` is checked against the goal before a run ends.
- A bench with 24 tasks whose checks are code.

## Measured (14 Nov, deepseek-flash, headless)

| Set | Passed | Median steps | Median seconds | Cache hit | Cost per pass of the set |
|---|---|---|---|---|---|
| files | 16/16 | 7 | 18 | 95% | $0.02 |
| web | 16/16 | 9 | 26 | 94% | $0.03 |
| mixed | 16/16 | 9 | 30 | 95% | $0.05 |

The bench is too easy to compare with the old engine's 54% on real planned goals: it has no
sign-in walls, no shopping sites and no native apps.

## Not built

- Native-app tools (`app_*`) over `agent/native`.
- Sub-agents (`delegate`), memory, skills the agent writes.
- The panel as the approver and live view.
- The person's own Chrome (`everyday`): a tab the person opens during a run could be closed at
  the end of it. Do not use until fixed.
- MCP tools, scheduled runs, session search.

## Untested

- Visible-browser runs on real sites (shopping, booking, mail).
- The local fallback (`qwen3:14b`) as the driver for a whole run.
- Runs long enough to compact (over 60,000 tokens of context).
- The terminal approver with a person answering.

## Fixed after the first bench (14 Nov)

- The agent stays in its working folder: a write outside it asks (`outside_workdir`), and reading
  keys, browser profiles and `.env` files elsewhere asks (`private_read`).
- A password the browser refused to type can no longer go out through the shell without a
  question (`credentials`). Refusals of "never" rules no longer say "find another way".
- No prompt for a read-only `curl`, or for overwriting a file the run itself made.
- The verifier is shown the proof (the files the goal names, the results holding the answer's
  values). On ten recorded cases it went from 5 right answers refused to none, and from one wrong
  answer accepted to none. A refusal needs Jev and the chat model to agree, and gives the reason.
- Throwaway browser profiles are seeded, so they no longer cost a failed Windows sign-in.

## Known issues

- The gate reads shell syntax. A write or a password sent from inside Python code
  (`python -c`, `requests.post`), or to a path held in a `$variable`, is not seen. The real answer
  is an OS-level sandbox for the shell.
- About a third of steps are still `update_plan` sent alone, despite the prompt asking for it in
  the same reply as the next action.
- The note that a backup was made does not reach the model (`loop.permit` drops it).
- `--yes` answers every approval; it is for sandboxes, not for real accounts.
- Undo does not remove files a change newly created.
- `scripts/bench.py` `open_page` still starts an unseeded browser profile on every run.
