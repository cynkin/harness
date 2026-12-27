# A goal that keeps going: rounds (7 Dec 2026)

From `internal notes` §5, gap 3 (DSH `packages/goal`: one lasting goal per session,
`goal-round-driver` continuing it when a turn ends without it met). Read as a reference only.

## What cuse has

A run ends one way when it succeeds (`finish`, checked) and several ways when it does not:
`out_of_budget` (steps, seconds, tokens or cost), `gave_up` (three replies without a tool call,
or the model said it cannot), `doubted` (the finish check refused the last finish), `stopped`
(the person or a hook), `error`. `cuse --resume ID` carries on a stopped session by hand, with
`prompts.RESUMED` and the last milestone. Nothing carries on by itself.

## The rule

- `[limits] goal.rounds` (catalogue, `RUN` group), default **0 = off**: today's behaviour. With
  N > 1, a top-level run (depth 0, not a follow-up) gets up to N rounds toward the same goal.
  The terminal's `--rounds N` sets it for one run.
- After a round ends, another starts, on the same session (`Session.load`, the resume path),
  only when **all** hold:
  - the status is `out_of_budget` for `steps`, `seconds` or `tokens`, or `gave_up` from silence,
    or `doubted`. Never after `done`, `stopped` (the person's or a hook's word), `error`, `plan`,
    a `gave_up` the model chose (it said it cannot: often something only the person can give),
    or `out_of_budget` for `cost`.
  - money is left: **the dollar cap is shared by all rounds.** Each round runs with
    `[limits] cost` = the cap minus what earlier rounds spent; at or below zero, no round.
  - rounds are left, and the person has not paused or stopped the run.
- Each new round gets one harness line after `RESUMED`: `GOAL_ROUND`, naming the round, the
  cap and how the last round ended, and saying to carry on from the plan and milestones (which
  the resume path already shows) rather than start again.
- **Lasting:** `<session>/goal.json` holds `{goal, rounds, round, status}`, written before each
  round and set to the final status after the last. `cuse --resume ID` on a session whose
  `goal.json` says `active` carries on with the rounds left. After a crash or a restart nothing
  starts on its own (as DSH: a goal is never revived without the person); the person's
  `--resume` is the yes.
- The outcome returned is the last round's, with `rounds` (how many ran) and the cost of all
  rounds together in `usage`.

## Not in this step

- A `/goal` command in the terminal and a rounds control in the app's New task (the catalogue
  entry already shows in Settings > Limits).
- Rounds for sub-agents and follow-ups.

## Done when

- Tests (`tests/harness/test_goal_rounds.py`, scripted models): a run out of steps gets a second
  round on the same session and finishes there; `done`, `stopped`, a chosen `gave_up` and a
  cost cap end at once; the rounds share one dollar cap (the second round's cap is the rest);
  `goal.rounds = 0` is today's behaviour; `goal.json` is written and `--resume` of an active one
  carries on with the rounds left.
- Live: one real run with `steps` set low enough that round 1 runs out, and `--rounds 3`,
  finishes the goal in a later round.

## As built (7 Dec)

- `cuse/rounds.py` (`planned`, `again`, `pursue`, `goal.json`); `loop.run(rounds=None)` hands a
  top-level request to `pursue` when `planned` says so; each round is `loop.run(..., rounds=0)`.
- `run()` copies `state`, so the reason a round ended comes back through a shared box,
  `state["round_box"]`, filled by `Run.round_end` (silence, or the budget's name).
- A `Session` the terminal or the app made before the first run (no `system` or `end` event
  yet) counts as new, not as a resume.
- `--rounds N` in `cuse/cli.py`. `prompts.GOAL_ROUND` follows `RESUMED` in each later round.
- `goal.json` is written before each round on a known session (round 1 of a new run only after
  it, since the session id is known then) and after each round.
- Tests: `tests/harness/test_goal_rounds.py`, 8. Live (7 Dec, deepseek-flash, `--steps 3
  --rounds 4`, five files one per step): rounds 1-3 ended out of steps, round 4 finished done,
  $0.0077 in all; each later round got "Round k of 4 ... The last round ended: out_of_budget (steps)".
