# Verification: status (17 Nov 2026)

Design: `docs/designs/verification.md` (its "As built" section says what was built and the
departures). Not committed yet.

## Built

- Acceptance list (`cuse/acceptance.py`): one helper call before the first step, stored in
  `<session>/acceptance.json` with a hash of every do-not-change file, shown to the driver; a
  follow-up adds its own turn.
- Code checks at finish, no model: a do-not-change file changed or deleted, a named output
  missing, an output that does not parse as csv, json, a number or text.
- Reviewer (`cuse/review.py`): request, list, written files and answer only; read-only tools by
  an explicit list; `run_check` in the shell sandbox only when `[sandbox] shell = "on"`; ten
  replies; per-line met, not_met or cannot_tell with evidence; its log in `<session>/review/<n>/`.
- `Run.finish`: code checks, then the reviewer when the run wrote, ran a command or the answer
  holds a number; else the old cheap check. Two failed rounds end `doubted`. The old check's
  third refusal also ends `doubted` now (it used to end `done`).
- Status `doubted` in the app (session list, Needs attention filter, end card with the lines),
  the terminal, and the bench (a failure, since it is not the expected status). The settings page
  says whether the reviewer runs on the driver's model.

## The owner's settings today

`[sandbox] shell` is off, so the reviewer has no command at all: it recomputes by reading
(`read_file`, `search_text`, ...). The checker chain is `jev, deepseek-flash`, so the reviewer
runs on deepseek-flash, the same model as the driver; the settings page says so.

## Tests

- `tests/harness/test_acceptance.py` (9) and `tests/harness/test_review.py` (10): the first
  message holds nothing of the transcript; a planted wrong number is caught by a scripted reviewer
  that recomputes from the source; two failed rounds end `doubted`; a changed do-not-change file
  and an unparsable output refuse the finish with no model call; a reading answer keeps the cheap
  check; an unreachable reviewer falls back to it; the reviewer cannot write; its tool list reads
  only and has `run_check` only with the sandbox on.
- `test_loop.py`: the cheap check's third refusal now expects `doubted`.
- Whole suite: 1492 passed, 6 skipped (7 min), before the bench runs.
- Live, outside the suite: `run_check` in the real sandbox recomputed a column sum with python,
  wrote a script under its temp folder and ran it, and was denied writing the working folder.

## Bench (deepseek-flash, one pass each)

| Set | Before | After | Median s before | Median s after |
|---|---|---|---|---|
| files | 8/8 (16 Nov) | 8/8 | 18 (14 Nov) | 33 |
| mixed | 8/8 (16 Nov) | 8/8 | 30 (14 Nov) | 66 |
| hard | 12/12 (14 Nov, the local task ran) | 11/12 (local task skipped, one `doubted`) | 30 (14 Nov) | 91 |
| custom (held out, score only) | 5/10 | 6/10 | | 25 |

The "before" medians are from 14 Nov, before three days of other changes, so part of the rise is
not the review's. What the review itself costs, from the sessions: the acceptance call about
1.7 s; the review 6 to 52 s on files (median 17 s), 10 to 57 s on mixed (median about 35 s), up to
9 reviewer replies. Every review on files and mixed passed in its first round.

## Findings (reported, not tuned)

1. **Slower by far more than a third** on every designer set: the reviewer's replies on
   deepseek-flash with its default thinking take 3 to 7 s each and it uses 3 to 9 of them.
2. **A pass turned into a doubt: `hard-form-retry`.** The request was a web form; after the
   submit, the values typed (email, birth date) are shown nowhere the reviewer can read, so it
   said cannot_tell, and the driver was sent back. On the second round the page was the empty
   form again and the reviewer could confirm nothing: `doubted`. Sending "cannot tell" back to the
   driver after an action that is done once (a submitted form) invites it to act again; this
   needs the designer's decision (for example: "cannot tell" on what only the action's moment
   showed is not sent back, or the reviewer is given the run's own record of what was submitted).
3. **custom 6/10:** the four failures still ended `done`. The traces were not read, so whether
   the reviewer ran on them and agreed, or did not run, is not known.

## Not checked

- The app screens (status ring, end card, settings note) were not opened in the app.
- The reviewer with the sandbox on was not run in a whole live run (only `run_check` alone).
- A follow-up's list and review, and stop-and-resume with a review, only in the bench's
  stop-resume task (it passed) and not in a test of their own.
- The helper's acceptance call is in the run's cost but not in its token tally.

## 17 Nov, second pass (Opus)

- Reviewer replies cut from 10 to 5; reviewer effort defaults to low.
- A review whose only failing lines are cannot_tell (nothing found wrong) now accepts the finish as `unverified` instead of sending the driver back, which invited a done-once action (a form submit) to be repeated.
- Bench: files 8/8, median 25 s (was 33 s after review, 18 s before it); hard 11/11 run plus 1 skipped (no Ollama), median 49 s (was 91 s), hard-form-retry done again.
- Not rerun: mixed, custom.

