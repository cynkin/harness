# File and web savings (W4, 16 Nov)

Built: read dedupe (O8), multi-edit (F15), `move_file`, `web_fetch` with a question (O14),
`browser_fill_form` (O13). Design: `docs/designs/parity.md`, "Built 16 Nov".

## Tested

`tests/harness/test_savings.py` (14 tests): dedupe and its re-sends (other range, changed file,
after a compaction); multi-edit order and all-or-nothing; `move_file` inside the folder; its
gate verdict equals a write's outside the folder, and taking a file in is asked; the harness's
settings refused both ways; an overwritten destination is backed up; every `new` of a
multi-edit is checked; `web_fetch` sends the page wrapped as data and saves it; no question is
unchanged; a form fill with a password refused by the tool before typing anything and by the
gate (hard deny, same as `browser_fill`), a card number refused, plain fields allowed.
Whole harness suite: 999 passed, 5 skipped.

## Live (deepseek-flash, headless, one pass each)

| Task | Before (16 Nov 05:37) | After | Note |
|---|---|---|---|
| web-country | 4 steps, 25.4k tokens, $0.0011 | 5 steps, 35.6k, $0.0029 | took the browser and shell route; `web_fetch` with a question not used |
| web-login | 4 steps, 25.0k tokens, $0.0011 | 4 steps, 26.8k, $0.0012 | used `browser_fill_form` twice |

Both passed. No saving shown on these two: they were already 4 steps, and the model did not pick
the question form of `web_fetch`. Bad-password counter 0 before and after.

## Not done

- Done in W5: the helper's tokens from `web_fetch` with a question are added to the run's usage (was: needs
  `loop.py`).
