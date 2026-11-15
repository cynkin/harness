# Parity items built 16 Nov

What was built for F1, O11, O4, O12, F8, O18 and the follow-up planning fault; the same text is in
`docs/designs/parity.md`, "Built 16 Nov".

**F1, project instructions.** `cuse/instructions.py` (`load(root, workdir)`) reads `<home>/CUSE.md`
under "Your standing instructions from the person", then the first of `CUSE.md`, `AGENTS.md`,
`CLAUDE.md` in the working folder under "Notes found in the working folder ..." wrapped in the
`<data>` marker; each capped at 8000 characters with a note. `loop.run` puts them first in the
first message's extra, before memory and skills, only on a new run (not resume or follow-up);
sub-agents get them through `family["extra"]`.

**O11, cap on the driver's reply.** `limits.step_tokens` (default 4000, `cuse/config.py`) goes
as `max_tokens` on every step call in `Run.ask`. A reply whose tool arguments fail to parse and
whose completion reached the cap gets the `prompts.REPLY_CUT` reminder: it was cut, write large
content in smaller pieces.

**O4, old results cleared early.** `context.early()` (stage 0) reuses stage 1's stubs with
`old_only=True`, so nothing in the newest 12 messages changes. `Run.compact` runs it once the
prompt passes half of `Run.context_limit()`, and again only after the prompt has grown by a
sixth of the limit since; logged as a `compaction` event with `stage: 0`. The full text stays in
the saved file the stub names.

**O12, context percent.** The 80% budget warning from `Run.budget()` adds "context N% full"
when the context is over 60% (`Run.context_full()`).

**F8, `/compact [what to keep]` and `/context`.** `loop.context_report(session, config)` gives
tokens by system prompt, tool list, goal and first message, history and tool results, with the
total and the limit; `loop.compact_now(session, config, keep)` runs stage 1 and 2 on a stopped
session, `keep` added to the summary instruction (`prompts.SUMMARY_KEEP`). The terminal commands
are in `cuse/tui/commands.py`; both wait while a run goes. Not yet in the app.

**O18, cache hit in `/cost`.** `/cost` shows the conversation's cache-hit percent and the last
run's (from the session's last `end` event). The `/model` cache warning is not done.

**Follow-up planning fault.** `prompts.follow_up_message` now says plainly that a new plan is
needed (update_plan first, exactly one step in_progress), and shows the previous plan with every
step marked done. The plan-first rule is unchanged.

## Tests

- `tests/harness/test_instructions.py`: 6 (F1)
- `tests/harness/test_step_cap.py`: 4 (O11)
- `tests/harness/test_early_stubs.py`: 5 (O4, O12)
- `tests/harness/test_context_commands.py`: 6 (F8, O18)
- `tests/harness/test_follow_up.py`: 1 new, 2 updated (the follow-up message)
- `tests/harness/test_loop.py`: 1 updated (runs in a temp folder so the repo's CLAUDE.md stays out)
- Whole `tests/harness`: 934 passed, 5 skipped (the known browser-tab test left out).

## Live

`python -m cuse --plain --toolsets files "write hello to a.txt"` in a folder whose `CUSE.md` said
"Always also write the word DONE to done.txt": done, checked yes, 7 steps, 9 s; it wrote both
a.txt and done.txt, planning the done.txt step from the first update_plan.

## Not done

- `/context` and `/compact` in the desktop app; the `/model` cache-restart warning (O18).
