# Steering mid-run (7 Dec 2026)

From `internal notes` §5, gap 9 (pi: a message typed while the agent works enters after
the current tool, and the rest of that reply's calls are skipped; a follow-up waits for the
end). Read as a reference only.

## What there was

More than the comparison said: a line typed while a run goes (terminal, app, phone, Telegram)
already goes into the run's inbox and reaches the model at its next step (`Run.read_inbox`,
`PERSON_NOTE`), without stopping the run. Two things were missing:

1. A note waited behind every remaining call of the current reply. A reply of ten clicks went
   on with all ten after the person typed "stop, wrong window".
2. No way to line up the next request while one runs.

## What this adds

- **A note stops the rest of the reply's actions.** Before each group of calls after the first,
  `Run.act` looks (without taking it) whether the inbox holds a note of the person's. If it
  does, the remaining calls that act are skipped with `prompts.STEERED` ("the person sent a
  note ... read it, then call this again only if it still fits"); calls that only read still
  run, as with the existing skip after a failed action. The note itself is read at the next
  step, as before, so a reply's results stay together in the history. Another agent's message
  and the browser pane's note are not the person's and steer nothing. `[limits] run.steer`
  (1; 0 turns it off).
- **`/queue <request>`** in the terminal while a run goes: the request is sent when this one
  ends, in order; `/queue` alone lists them. With no run going it says to send it as a message.

## Done when

- Tests (`tests/harness/test_steering.py`): with a note arriving during the first of three
  actions, the other two are skipped with the steering text, a read between them runs, and the
  note reaches the model; another agent's message skips nothing; `run.steer = 0` skips nothing;
  `/queue` holds requests only while a run goes.
- Live: a terminal run told to make several files, steered by a note mid-reply.

## 2. A note waits for the plan step; "send now" (owner, 7 Dec)

- `[limits] run.note_wait` (switch, **on**): once the run has a plan, a note from the person is
  held (a `note_held` event) until the plan step ends, which is when the model's `update_plan`
  succeeds. A finish called while a note is held is turned back once (`NOTE_BEFORE_FINISH`), so
  the note is read before the run ends. `run.note_wait_steps` (20; 0 = no limit) delivers a
  note that has waited that many steps anyway. Before the first plan, or with the switch
  off, every note is read at the next step, as in section 1.
- **Send now** delivers the note at once, using the skip-the-rest behaviour of section 1: the
  reply's remaining actions are skipped (reads still run) and the note is read at the next model
  call. I chose this over waiting for the next tool boundary because "send now" means the
  person wants the agent to stop what it planned. If they wanted it to finish the current
  action first, the default wait already does that.
  - App: the "Note sent" toast has a **Send now** button (`POST /api/sessions/{sid}/message`
    `{"now": true}`, with or without `text`).
  - Terminal: `/now <note>` sends a note now; a bare `/now` sends the notes that are waiting.
  - Inbox items: `{"text", "now": true}` and `{"release": true}`.
- Another agent's messages and pane notes never wait.
- Tests: `tests/harness/test_steering.py` (7).
