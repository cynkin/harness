# Limit by cost or tokens

`[limits] limit_by = "tokens" | "cost" | "both"` and `[limits] cost` (USD, above 0).

- Default `tokens`: the run stops at `[limits] tokens` as before.
- `cost` with a cost cap: the token budget is not checked; the run stops when its spend (its own
  model calls and its children's, priced by `llm.cost`) reaches `cost`. The 80% warning names
  "cost".
- `both` with a cost cap: tokens and cost are both checked; the run stops at whichever is hit
  first (the Settings page sets this when both fields are filled). `cost` or `both` without a cap above 0 falls back to tokens. Unpriced models cost 0, so a run on
  them is capped only by steps and seconds.
- Settings API: `GET /api/settings` always returns `limits.limit_by` and `limits.cost`; `PUT`
  validates them. A home profile may set both; a project file cannot (it may only narrow).

## Done when

`tests/harness/test_cost_limit.py` and the settings round trip pass.
