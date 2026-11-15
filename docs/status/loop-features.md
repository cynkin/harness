# Loop features: hooks, follow-ups, lone plan updates, local-model limits (15 Nov 2026)

Built on branch `harness`, not committed. Designs: `docs/designs/hooks.md`,
`docs/designs/terminal.md` ("The conversation"), `docs/designs/gaps.md` item 2,
`docs/designs/local-models.md` faults 1 and 3.

## What was built, by file

- `cuse/hooks.py` (new): `load(config)` checks `[[hooks]]` (raises `HookError` naming the entry);
  `fire(event, ctx, hooks, **payload)` runs the matching hooks through the system shell in the home
  folder, JSON on stdin, exit 0 = go on (+ note), 2 = block (before_tool, finish), other or
  timeout = logged error; logs a `hook` event each; a timed-out hook is stopped with its children
  by process id.
- `cuse/config.py`: `Config.hooks` (read from `[[hooks]]`, file order); `Config.driver_provider()`,
  the settings of the provider of the driver chain's first model.
- `cuse/loop.py`: the five hook call sites (run_start in `begin`, before_tool in `permit` after the
  gate, after_tool in `record` for calls that ran, finish in `finish` after the verifier, run_end
  in `end`); a bad hook entry ends the run as `error` before the model is called;
  `run(..., follow_up=text)`; the lone-update_plan reminder; `Run.context_limit()` (min of
  `limits.context_tokens` and 0.7 x `driver.context_limit()`, by getattr); provider `toolsets`
  and `result_chars` as the run's defaults.
- `cuse/verify.py`: `check`/`facts` take `background`: a follow-up is judged on the latest request
  with the first goal shown as background; files either names are shown.
- `cuse/prompts.py`: `follow_up_message`, `PLAN_ALONE`, `HOOK_NOTE`, `HOOK_BLOCKED`, `HOOK_FINISH`.
  `SYSTEM` already said to send a plan update with the next action; unchanged.
- `cuse/tools/core.py`: update_plan's description: "Send it in the same reply as your next action,
  never alone."
- `cuse.toml`: a commented `[[hooks]]` example; `providers.ollama` gets
  `toolsets = ["core", "files", "shell", "web"]` and `result_chars = 3000`.
- `bench/harness_tasks.toml`: tasks `hooks-no-shell` and `hooks-finish-report` (set `hooks`,
  `[[task.hooks]]`), files and shell only. `bench/hooks/`: `no_shell.py`, `needs_report.py`,
  `crash.py`.
- `docs/designs/hooks.md`: wording brought in line with what was built (below).
- Tests: `tests/harness/test_hooks.py` (42), `test_follow_up.py` (10), `test_plan_alone.py` (18,
  including the local-model loop tests).

## Follow-ups, as built

The follow-up is appended as a `user` event (`from_person`, `follow_up: true`) after the whole
history, so the cached prefix (system prompt, tools, earlier turns) is untouched; a test checks the
second run's first prompt starts with exactly the first run's messages. Plan and notes are restored
as on resume, no "resumed" reminder, and the model must call update_plan again (a new request gets
its own plan). Steps and seconds start again; tokens count every earlier `end` event's prompt +
completion. `ctx.state["request"]` holds the latest request (the verifier, the advisor and hook
payloads use it); `ctx.goal` stays the first goal. A follow-up without `session=` is a ValueError.

## Tests

`python -m pytest tests/harness -q`: 850 passed, 5 skipped, 1 failed. The failure is
`test_bench_harness.py::test_task_file_has_the_sets`: the task file now has a `hooks` set (mine, 2)
and 13 hard tasks (another builder's session-search task); the expected counts need updating.

## Bench (live, deepseek-flash)

Run once through a wrapper that copies `[[task.hooks]]` into the config (the bench script does not
read them yet):

| task | result | steps | cost | what happened |
|---|---|---|---|---|
| hooks-no-shell | pass | 6 | $0.0024 | tried `shell_run`, the hook blocked it, summed with read_file/write_file |
| hooks-finish-report | pass | 7 | $0.0019 | finish verified, the hook blocked it (no report.md), it wrote report.md, second finish passed; the crashing after_tool hook was logged 7 times and changed nothing |

No lone update_plan steps in either run.

## Departures from the designs

- run_start fires for each follow-up too (not only once per session), so run_start and run_end
  stay paired.
- The finish hook also runs when a finish is accepted as "doubted" after the verifier's refusals
  ran out; it does not run for `status: "cannot"`; a hook block is not a verifier refusal.
- after_tool runs only for calls that ran, never for finish.
- A bad hook entry ends the run with status `error` (the design said "reported at run start").
- Hook payloads add `request` in a follow-up; hook log events add `reason` and `error`.
- The lone-update_plan reminder goes out each time two lone plan replies come in a row (the count
  starts again after it), not once per run.
- Provider defaults come from cuse.toml's driver chain even when a driver object is passed in.

## Not done

- The gate side of hook safety (`docs/designs/gaps.md` item 9: hard-deny writes to cuse.toml,
  policy.toml, keys.dat, .env and every hook script `cuse.toml` names). `cuse/gate.py` is not mine.
- The terminal/app use of `follow_up=` and a read-only hooks view in the app.

## Changes needed in files I do not own

- `scripts/bench_harness.py`: `Task.hooks: list = field(default_factory=list)`; in `load_tasks`
  `hooks=list(t.get("hooks", []))`; in `run_task` after `cfg = config_module.load()`:
  `cfg.hooks = list(task.hooks)` (the bench must not run the person's own hooks); add `"hooks"` to
  `SETS`; one docstring line for `[[task.hooks]]`.
- `tests/harness/test_bench_harness.py::test_task_file_has_the_sets`: add `"hooks": 2` (and
  `"hard": 13` for the session-search task).
- `cuse/gate.py`: gaps item 9, using `config.hooks` to find the scripts each `run` names (paths
  relative to `config.root`).
- `cuse/cli.py` / `cuse/tui/`: call `loop.run(goal, session=session, follow_up=text, ...)` for each
  message after the first.
