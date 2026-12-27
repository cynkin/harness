# One budget for a reply's results (7 Dec 2026)

From `internal notes` §5, gap 2 ("spill large tool output to session files, with a token
budget"; DSH `packages/spill/spill-policy`).

## What cuse has already

`Run.record` (`cuse/loop.py`) cuts any one result longer than `[limits] result_chars` (40,000
characters; a profile or provider may set less): two thirds of the cap from the head, a quarter
from the tail, the whole text saved in the session's `out/` folder, and a line naming the file
and saying to page it with `read_file`. A `read_file` of a saved file is never cut again. That is
DSH's spill, per result.

## What is missing

The cap is per result. One reply may hold many calls that run together (`[limits] parallel`):
five `web_fetch` or `read_file` calls of 40,000 characters each put 200,000 characters into one
turn, and all of it is re-sent on every later turn until compaction. DSH's spill shares one
budget across what a call returns; cuse needs the same across what a reply returns.

## The rule

- `[limits] context.turn_chars` (catalogue, `CONTEXT` group), default **120,000** characters: the
  most one reply's results may add, together. Three full results fit, so a reply of one to
  three calls behaves exactly as today.
- In `act()`, the budget is set at the start of each reply. In `record()`, a result's cap is
  `min(result_chars, max(floor, left))`, where `floor` is `[limits] context.turn_floor`
  (default 4,000) so a late result is never cut to nothing; `left` then drops by the length the
  result kept. The cut, the saved file and the line are the same as today's.
- Not counted and not cut by the turn budget: a `read_file` of a saved file (already bounded
  by its own paging). Harness messages are short, so they count but are never cut.
- `0` turns the turn budget off.

## Why characters, not tokens

`result_chars` is characters already, and a second unit would make two caps that disagree. A
token estimate is only a better cut for scripts that are not Latin; that is left for later.

## Done when

- A reply of five calls each returning 40,000 characters keeps the first three whole and cuts
  the last two to the 4,000 floor (each about 3,900 with its cut line), each saved with its file:
  at most 120,000 + 2 × 4,000 in total, against 200,000 before. A reply of one to three such calls is unchanged. `context.turn_chars = 0`: unchanged.
- Tests in `tests/harness/test_turn_budget.py`; the full suite has no new failures.
- A live run of the bench's `web` set passes as before.
