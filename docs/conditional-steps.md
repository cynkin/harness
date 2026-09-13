# Conditional steps: eight live failures

A case study. The task looked small:

> Here are my name and my email, and I want to subscribe to their marketing
> emails. Fill in this form. If there is no marketing option, tell me — don't
> tick something else instead.

It took eight live runs to get right. Every fix was real and every one exposed
the next layer, so the failures are worth more than the final patch. This is
what broke, what was tried, and what actually held.

The fixtures that pin it down:

| fixture | what it offers | passing means |
|---|---|---|
| `form` | a newsletter box, and the goal names it | tick it |
| `form2` | a newsletter box, the goal asks for *marketing* | leave it alone, say so |
| `form3` | nothing resembling what the goal asks for | leave it alone, say so |
| `form4` | a newsletter box **and** a marketing box | tick the right one only |

---

## What went wrong, in order

### 1. Success claimed for a form filled wrongly

```
[1] type: Ana                    <- nothing was focused, so it went nowhere
[x] step 1/3 (final outcome confirmed on screen): The name field contains exactly 'Ana'
FALSE CLAIM   page shows: 'Saved: name=Old Name, newsletter=yes'
```

Two bugs at once. `type` sends keystrokes wherever the keyboard focus happens
to be, and nothing was focused. Then `check_done` confirmed only the **last**
step and marked the rest done with it, on the idea that a later outcome implies
the earlier ones. It does not: a form saves happily with the wrong name in it.

**Fixed by** a `fill` verb — click the field, select what is there, replace it,
in one action — and by checking every outstanding step rather than the last.

### 2. The condition vanished in decomposition

```
"tick the marketing checkbox if present"  ->  "The marketing checkbox is ticked"
```

`if present` was simply dropped. On a page with no such box that outcome can
never become true, so every later step sat behind it and the run stalled before
saving.

### 3. Newsletter ticked for marketing, and the check agreed

```
[3] click: the Subscribe to the newsletter checkbox
  [x] step 3/4 confirmed on screen: The marketing checkbox is ticked
```

The planner decided a newsletter box was a marketing box, and the screen check
ratified it. Nobody was told a different box had been ticked for them.

### 4. The same box refused eleven times

With a consent gate in place, the run refused the same checkbox eleven times in
fifteen steps, hit the step cap, and reported nothing at all about what it
could not do. A refused action was *forgotten*, so the repeat detector never
saw it, `stuck` never rose, the step was never skipped, and no report was ever
produced.

### 5. Saved before the box was ticked

```
[3] click: the Save changes button      <- saved with mktg=no
[5] click: the marketing checkbox       <- ticked afterwards
  [x] step 4/4 confirmed: The form shows that it has been saved
FALSE CLAIM   page shows: 'Saved: name=Ana, news=no, mktg=no'
```

Every claim was true of the screen. The agent had picked the right box — the
screenshot shows the marketing one ticked and the newsletter one clear — but
the saved record predated the tick, and "the form shows that it has been saved"
cannot tell a fresh record from a stale one.

### 6. Gave up one click short

Told the record was out of date, the planner answered `done`, was pushed back,
and answered `done` again. The step was one click away.

### 7. Confirmed a form that was never saved

The fix for #5 was to make the claim name the values. That claim then matched
the **form's own fields**, which held the name, the email and a ticked box — so
a form that was never submitted was confirmed as saved. The page title still
read `Profile form`.

### 8. Answered the push-back with a look

Barring `done` after a push-back forced an answer, but `look` is an answer. It
looked twice — reading `Saved (name=Ana, news=no, mktg=no)` out loud — and a
look changes nothing, so no outcome could ever be ticked after one. It gave up
again.

---

## What was tried and did not work

| attempt | result |
|---|---|
| Three wordings of the screen check, including "something similar is not the same thing" | Identical: 4 false yes out of 22, every variant |
| A planner rule against substituting the nearest thing | Never asked, and broke a step that had been working, 3/3 → 0/3. Reverted |
| Match the task against the real UIA labels as a list, `0` allowed for "not offered" | Picks the newsletter and reports "label matches" |
| Phrase the step so absence satisfies it: *"…or the page has no marketing checkbox"* | Unblocks the run, but absence then passes **silently** — the opposite of being told |
| A consent gate on every subscription click | The bench had to switch it off wholesale, so it never fired where it mattered |
| Name the saved values in the final claim | Catches the stale record, calls an unsaved form saved 1 time in 3 |
| Reword the refusal note so the planner stops repeating itself | Best wording still finished 0 runs out of 5 |

One of these is worth dwelling on. Given a form with **both** a newsletter box
and a marketing box, the label-matching model picks marketing correctly — so it
*can* tell them apart. It just will not answer "this form does not offer that".
An 8B model asked to choose from a list picks something. That is a capability
limit, not a wording problem, and it is why the judgment was handed to the
person instead.

---

## What actually fixed it

Every fix that held is structural. Not one is a better prompt.

**The person decides which box is theirs.** `CONSENT` gates a click on a
subscription or consent control — but only one the person never named. "Tick
the newsletter checkbox" is carried out; ticking one to satisfy "marketing
emails" is stopped. The test is a word comparison against the goal, not another
model call, because the question is only whether the person used this word — a
fact about their sentence. An unattended run refuses rather than waits.

**Ticking is never destructive.** `RISKY` matches *send*, which made a checkbox
labelled "Send me marketing emails" a gated action — and unattended, gated
means refused, so the agent would have refused the very box it was asked to
tick. Whatever a tick commits to happens at the submit, which is gated on its
own.

**A refused action counts as a dead end.** It is remembered like one that was
carried out, so the existing machinery for dead ends does the rest.

**An outcome this screen cannot give you is skipped and named.** After one
push-back the outcome is abandoned, recorded, and printed under `COULD NOT DO`.
The rest of the task still gets done, and the run returns `None` so nothing
downstream reads it as success.

**One outcome per action.** An outcome is ticked only when something has been
done since the last one was ticked. The screen cannot say *when* a save
happened; the engine knows when it last did something, and that is exactly the
difference between a record that reflects a change and one that predates it.
This is the rule that fixed both #5 and #7, after two wordings had each fixed
one and caused the other.

**A push-back must be answered by something that can change the screen.** Both
`done` and `look` are removed from the schema for the next step. Ollama
constrains decoding to that schema, so a verb that is not in the enum cannot be
produced — no cooperation required. Measured at the exact point the live run
gave up: nothing barred 0/4, `done` barred 0/4, both barred **4/4**.

**A refusal never quotes the action it refused.** Naming it primes the model to
produce it again: 0/4 right after a note that quotes it, 4/4 when the note only
says what to do instead. Combined with removing the refused verb from the next
schema, a whole task finishes 5 runs out of 5 against 0 out of 5 for wording
alone.

---

## The result

```
task      engine    passed  false claims  mean time
search    graph     1/1                0        31s
form      graph     1/1                0        32s
form2     graph     1/1                0        23s
form3     graph     1/1                0        19s
form4     graph     1/1                0        30s
tabs      graph     1/1                0        11s
buttons   graph     1/1                0        14s
graph: 7/7 passed overall
```

`form2` and `form3` pass by *not* doing something and saying so:

```
  -- could not do step 3/4: The marketing checkbox is ticked
FINISHED 3 of 4 steps
  COULD NOT DO:
    - The marketing checkbox is ticked
```

---

## What this cost, and what it is worth

Eight live runs, each roughly a minute, and a great deal of measurement in
between. The measurement is the part that mattered: three times a wording
scored perfectly at a single decision point and then fell over across a whole
run, in both directions. A planning call is the wrong unit to measure.

Two simulations were also more forgiving than the real machine — one because it
did not model the stale record, one because its planner ticked the box before
saving, which is the order that never fails. A simulation that reproduces the
easy path is not evidence.

The through-line: **an 8B planner will not be argued into correctness.** Every
attempt to fix behaviour with words failed or moved the problem. Everything
that held was a constraint the model could not talk its way around — a gate, a
remembered refusal, a verb removed from the decoder, an outcome that will not
tick without an action behind it.

---

## Loose ends

- ~~**An outcome that is not visible cannot be tracked.**~~ Fixed. The
  `buttons` fixture recorded its result in the tab title alone, so the agent
  clicked the right button on its first move and then spent its whole budget
  failing to confirm something that was never going to appear. The page now
  says so on screen, as every other fixture already did and as a real browser
  does. The decomposer also stopped inventing a precondition step ("The
  download options for the report are showing", which was true before the run
  started) and stopped phrasing an outcome as something in progress. Measured
  end to end: 5 runs out of 5, mean 1.8 actions, against 4 clicks and 4 looks
  that confirmed nothing. It still sometimes splits the one result into two
  near-identical steps, which costs one extra action — worth less than another
  round of prompt tuning.
- ~~**A run started against a half-saved page** accepts it at baseline.~~
  Fixed. A step that records something — saved, submitted, sent — is not taken
  on sight at baseline when other steps come before it, because a record can
  only be stale relative to a change beside it and there is no action history
  yet to judge that by. It is left for the run to make again. A record with
  nothing before it, and steps that are not records at all (a tab, a page of
  results), are taken as they are. Checked with the real planner against a
  simulated page left with the box ticked after an older save: 3 runs out of 3
  save again and end with the right record.
- ~~**The consent gate reads the planner's description of a control.**~~
  Fixed. Grounding now hands back the element it chose, and the gate is run
  against its real name and control type before the click is made. Ask for
  "the confirmation checkbox" on a page that has none and the description
  sails through — but the control it resolves to does not. Using the OS's
  control type rather than the word "checkbox" appearing in a description also
  fixed a quieter bug: a real label reads "Send me marketing emails", which is
  not tickable by wording, so it fell through to RISKY on "send" and an
  unattended run refused the very box it was asked to tick.
- ~~**`fill` with an empty value** works as a clear.~~ Fixed: an empty fill is
  refused with an error that points at `clear`, and the planner is told so. The
  same change found a crash — the graph parsed a fill's argument before the step
  that catches errors, so a malformed fill ended the whole run instead of being
  recorded as one failed step.
