# Hooks (15 Nov 2026)

Item 1 of `internal notes`. The person's own commands, run by the harness at fixed points
of a run. A hook can stop a tool call, stop a finish, or hand the model a note. It can never
grant anything: the gate has already decided before a hook is asked.

## Settings

In `cuse.toml`, any number of entries:

```toml
[[hooks]]
on = "before_tool"        # run_start | before_tool | after_tool | finish | run_end
match = "shell_run"       # a tool-name glob (fnmatch). Tool events only. Left out: every tool
run = "python hooks/check.py"
timeout = 10              # seconds; default 10, at most 120
```

`Config.hooks` is the list as read, in file order. A bad entry (unknown `on`, no `run`, an
unknown key, a timeout that is not a positive number) is a config error reported at run start,
not skipped silently: the run ends at once with status `error` and the reason as its answer,
before the model is called. A timeout over 120 is cut to 120. `match` is ignored for events
that are not about a tool.

## What a hook gets and says

The command runs through the system shell with the home folder (`config.root`) as its working
folder, no window, and one JSON object on stdin:

```json
{"event": "before_tool", "session": "<id>", "goal": "...", "workdir": "...", "depth": 0,
 "tool": "shell_run", "args": {...},
 "result": {"ok": true, "changed": null, "text": "first 4000 chars"},
 "answer": "the finish answer"}
```

`tool` and `args` are present for tool events, `result` for `after_tool`, `answer` for `finish`
and `run_end` (with `status`). In a follow-up (`docs/designs/terminal.md`) `goal` stays the
conversation's first request and `request` holds the latest one.

| Exit | Meaning |
|---|---|
| 0 | Go on. If stdout is not empty, its first 1000 characters reach the model as a note. |
| 2 | Block. `before_tool`: the call is not made; the model reads stderr as the reason. `finish`: the run does not end; the model reads stderr as what is missing. For the other events 2 is treated as an error. |
| other, or timeout | An error. It is logged and the run goes on (a broken hook must not break runs). |

## Where in the loop

- `run_start`: in `Run.begin`, once for a new session and once for each follow-up; not on
  resume.
- `before_tool`: in `Run.permit`, after the gate and the approver said yes, for every tool the
  `match` takes in (core tools too: left out, `match` means every tool). A block returns the
  same refusal shape a "no" from the person does (`ok: false`, "do not retry"), so stall
  detection counts it.
- `after_tool`: in `Run.record`, after the result is logged, only for a call that ran (not one
  refused, skipped or malformed) and never for `finish`. Its note is a reminder.
- `finish`: in `Run.finish`, after the verifier agreed (or when a finish is accepted as
  "doubted" after the verifier's refusals ran out). Not for `status: "cannot"`. A block is
  logged as a `verify` event with `ok: false`, `hook: true` and the hook's reason, the model is
  told the reason, and the run carries on. A hook's block does not count as a verifier refusal.
- `run_end`: in `Run.end`, before the `end` event. Cannot block.

Added 7 Dec 2026 (compare-four, "event hooks on more lifecycle events"); none can block, a
hook's note is ignored:
- `model_reply`: after every model call of the run's driver, with `model`, `prompt`, `cached`,
  `completion`, `seconds` and `calls` (tool calls in the reply).
- `question`: when the run asks the person (`ask_user`), with `text`, before the wait.
- `stall`: when the loop finds a stall, with `text` (the fact it tells the model).
- `note`: when a note from the person reaches the run from its inbox, with `text`.
- `route` (`agents-next.md` 4): before each driver call that offers tools, with `step`,
  `reason` (`first` | `next`; a step after a failed tool call is a `retry` and keeps the last
  model without asking), `previous` (role), `last` (up to three step lines), `prompt` (last
  prompt tokens) and `images`. The answer `{"model": "driver"|"helper"|"strong"}` picks the role
  for that call; the first hook's answer wins; anything else, or a role with no model in
  cuse.toml, is the driver. `model` from any other event is an error. A change of role is
  logged as a `route` event. No route hook: nothing is asked.

Hooks run for sub-agents too (`depth` 1 in the payload). Hooks of one event run in file order;
the first block wins and the rest are not run.

## The log

Every hook that ran: `{"type": "hook", "on", "run", "tool", "code", "seconds", "blocked", "note"}`,
plus `reason` (stderr) when it blocked and `error` when it failed (`code` is null on a timeout or
when it could not start).
A note reaches the model as a `reminder` event of kind `hook`. Hook output is the person's own
text, so it is not wrapped as untrusted.

## Code

- `cuse/hooks.py`: `load(config) -> list[Hook]` (raises `HookError`),
  `fire(event, ctx, hooks=None, **payload) -> HookResult` (`blocked: bool`, `reason: str`,
  `notes: list[str]`); `hooks` left out are read from `ctx.config`. No model, no network. A hook
  that runs too long is stopped with its children, by process id.
- `cuse/config.py`: reads `[[hooks]]`.
- `cuse/loop.py`: the five call sites above.

## Safety

- A run must not be able to write its own hooks. The gate hard-denies any write, move or delete
  of `cuse.toml`, `policy.toml`, `keys.dat` and every file a hook's `run` names, by any tool,
  including through the shell (path and command text). See `docs/designs/gaps.md`, item 9.
- Hooks are never read from the working folder or from anything a page or file supplied.
- The app shows hooks read-only at first (Settings, Permissions); editing them is by file.

## The bench

A task sets its hooks in `[[task.hooks]]`, the same shape as `[[hooks]]`; the scripts are in
`bench/hooks/`. Tasks `hooks-no-shell` and `hooks-finish-report`, set `hooks`.
`scripts/bench_harness.py` must copy `task.hooks` into `cfg.hooks` (and not use the person's own).

## Done when

- Unit tests: each exit code at each event; timeout; glob match; order; a bad entry.
- Bench: a task where a `before_tool` hook blocks `shell_run` and the agent finishes another way;
  a task where a `finish` hook blocks once (a file is missing), the agent fixes it, and the
  second finish passes.
- A hook that crashes does not change the outcome of an otherwise passing task.

## Claude Code's event names (24 Nov 2026, internal notes 7)

- `prompt_submit`, `stop` and `pre_compact` are read as `prompt`, `finish` and `before_compact`:
  the same event, the same behaviour (a `stop` hook blocks a finish as a `finish` hook does).
  `before_tool` and `after_tool` are the same words in both.
- `session_start` (payload `source`: `startup`, `follow_up` or `resume`) comes before
  `run_start` of a new run or a follow-up, and on a resume. `session_end` (payload `status`,
  `answer`) comes after `run_end`. Both are the main agent's only (depth 0) and cannot block.
  Existing events are unchanged. Tests: `tests/harness/test_hook_events.py`.
