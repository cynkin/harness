# Report: hosted-roles

commit: the client and settings commit (master fast-forwarded and pushed: yes). The
measurements commit the design asks for is **owed**: see below.
tests: `tests/test_hosted.py`, 8 tests (the design's 1–7, with 7 split into two); 729 passed,
with no key in the environment and the `anthropic` package not installed.

## What was built

- `agent/hosted.py`: `generate(prompt, schema=None, num_predict=400, temperature=0.2, label=None)`,
  with no `image` parameter. It uses the official SDK (`anthropic.Anthropic().messages.create`),
  imported at call time. Structured outputs go through `output_config.format`
  (`json_schema`), with `output_config.effort = "low"` except on Haiku 4.5, which
  rejects effort. Seconds are recorded under `hosted: <label>`, and dollars feed a new
  timing line `hosted calls: N, ~$X.XX`, priced from `config.HOSTED_PRICES`.
- `config.DECOMPOSE_MODEL`, `REFLECT_MODEL`, `DIFFER_MODEL`, all `"local"` by default;
  `config.HOSTED_MODEL = "claude-opus-5"`.
- `loop._text(setting, ...)`: the one place that picks the client.
  `decompose`, `reflect_from_prompt` and `might_differ` call it, their prompts unchanged.
  A hosted failure prints `(hosted <label> failed: <class>; using the local model)` and
  asks the local model once.
- `check_models.py --decompose-model/--reflect-model/--differ-model local|hosted` and
  `--hosted-model`; `replay.py --reflect-model`.
- `pyproject.toml` extra `hosted = ["anthropic"]`; README and `docs/security.md` say
  what a hosted call sends.

## Measurements: owed, and why

None of the design's tables 1–4 could be run. There is no `ANTHROPIC_API_KEY` in `.env`,
and the `anthropic` package is not in the venv (the venv is shared with the owner's
uncommitted JEV work, so nothing was installed into it). Every measurement also spends
API money, which needs the owner's yes. The commands, once there is a key:

    pip install -e .[hosted]
    python scripts/check_models.py --only decompose --decompose-model hosted                  # table 1 (+ the open goals)
    python scripts/check_models.py --only decompose --decompose-model hosted --hosted-model claude-sonnet-5
    python scripts/check_models.py --only replan --decompose-model hosted                     # issue 35's cases
    python scripts/check_models.py --only reflection --only injection --reflect-model hosted  # table 2
    python scripts/replay.py runs/trajectories/wizard-graph-0-1789578849.jsonl --at 10 --reflect-model hosted
    python scripts/replay.py runs/trajectories/desktop-form-graph-0-1789583329.jsonl --at 5 --reflect-model hosted

The local numbers to compare against are in `docs/reports/unseen-tasks.md` (open goals
0/3 each) and open issue 35 (replan 0/3 each). The defaults stay local until those
tables exist and the design's rule is met.

## Deviations from the design

- The design's test 5 greps for `hosted.generate(` in exactly the three role functions.
  They share one helper instead (`loop._text`), so the test asserts `_text` is the only
  caller and that the three roles are the only callers of `_text`. The same line holds,
  with the fallback written once.
- `temperature` is accepted and not sent: Opus 5 and Sonnet 5 reject sampling
  parameters. `max_tokens` is `max(num_predict * 8, 4000)` because adaptive thinking
  (on by default on Opus 5) counts against it; only the tokens used are billed.
- The server-side refusal fallback beta is not used. A refusal raises `Failed`, and the
  local model answers instead, which is this project's own fallback.

## Open questions

- Whether `effort: "low"` is enough for the decomposer's open goals is exactly what
  table 1 measures. If Opus 5 at low fails where it should not, try `medium` before
  Sonnet or Haiku.
