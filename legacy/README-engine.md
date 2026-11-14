# cuse

A local-first computer-use agent. A vision model reads the screen, a text model
decides the next action, and `pyautogui` performs it. Both models run on your own
Ollama box — nothing leaves the LAN.

## Learn the project

Follow the self-paced OpenAI/Codex course at
[docs/openai-course/README.md](docs/openai-course/README.md). It starts with the
Python and LLM prerequisites, then traces the computer-use agent from screen
perception through LangGraph orchestration, verification, safety, evaluation and
debugging. It also includes practical modification recipes, a mastery checklist and
resume/interview guidance.

```text
01 Navigate a run → 02 Agentic AI → 03 LangGraph
                                              ↓
06 Transfer + resume ← 05 Debug and modify ← 04 Reliability + safety
```

## Layout

Each layer depends only on the ones below it, so you can reason about (and replace)
one at a time.

```
agent/
  config.py       every knob: host, model names, timeouts, image format
  ollama.py       the only code that speaks HTTP
  vision.py       image in, answer out — describe / ask / locate / is_true
  primitives.py   the only code that touches the OS — screenshot, click, act
  loop.py         the ReAct loop: perceive -> plan -> approve -> act -> check
  graph.py        the same loop as a LangGraph state machine
scripts/          human-driven, they take over your mouse
tests/            automated and safe, they never touch input
```

## Setup

```bash
python -m venv .venv
.venv/Scripts/activate
pip install -e ".[dev]"
echo 'HOST=localhost' > .env      # or the hostname of your Ollama box
```

Pull the two models on the host:

```bash
ollama pull qwen3:8b
ollama pull hf.co/mradermacher/MAI-UI-8B-GGUF:Q4_K_M
```

## Use

```bash
pytest                                          # offline unit tests + host reachability
python scripts/demo.py "search for raft consensus" --dry   # plan only, no input sent
python scripts/demo.py                                     # for real
python scripts/ground.py "the Images tab"       # debug grounding -> runs/pred.png
python scripts/bench.py                         # pass rates on local test pages
python scripts/bench.py --engine both           # compare both engines
python scripts/check_models.py                  # after changing a model: do they still behave?
python scripts/payload.py                       # screenshot bytes per format/width
python scripts/draw_graph.py                    # the control flow as a diagram
```

Start with `--dry`. It runs the full perceive/plan cycle and prints the actions it
would take without sending a single click. Because it changes nothing on screen,
the first description is cached for the whole run — so `--dry` checks the first
action or two, not a whole sequence.

## Your everyday browser

cuse reads a page in your own Chrome or Edge through a small extension, with the
same page reader the CDP engine uses, and clicks and types with real input. It
never uses the debugging protocol, and nothing else in your browser changes.
Once per browser:

1. `chrome://extensions` (or `edge://extensions`), switch on Developer mode.
2. Load unpacked, and choose this repo's `extension/` folder.
3. For local `file://` pages, open the extension's Details and allow access to file URLs.

A run started with a tab in front then works in that tab. Without the extension,
the browser is read through UI Automation as before. When the decision model
stops, `agent/advisor.py` asks DeepSeek (`DEEPSEEK_API_KEY` in `.env`) or the
local planner for one next move; `CUSE_ADVISOR=off` turns that off. Why, and
what else was considered: [docs/reference-repos.md](docs/reference-repos.md).

## Two engines

The agent exists twice, deliberately.

- `agent/loop.py` — a plain Python while-loop you can read top to bottom. This is
  the reference: no framework, nothing hidden.
- `agent/graph.py` — the same agent as a LangGraph state machine.

Both are exercised by the same tests and can be swapped at the command line:

```bash
python scripts/demo.py --dry            # the graph, which is the default
python scripts/demo.py --dry --loop     # the plain loop
python scripts/draw_graph.py            # render the control flow
```

The graph is the default because it is the one that can tell whether it
finished. The loop cannot check an outcome against the screen, so it plans
until it decides it is done or runs out of steps — in one live run it reached
the page it had been asked for at step 11 and carried on to 17. Keep the loop
for reading and for comparison; run the graph.

Everything under the orchestration is shared — the planner prompt, the grounding,
the risk gate and the change detection all still live in `loop.py`, `vision.py`
and `primitives.py`. Only the wiring differs, which is the point: it isolates
what the framework actually buys.

## Two decision models

The browser engine (`agent/engine.py`) does not generate text to decide. It asks
a *System One* model typed questions — which operation, which control, is this
done — and gets a probability for every option. Two models can answer, and
`agent/decide.py` chooses:

```bash
CUSE_DECIDER=jev   python scripts/bench.py     # the default: TypeSafe's Jev, hosted
CUSE_DECIDER=laya  python scripts/bench.py     # Laya, open weights, on this machine
```

Jev needs `TYPESAFE_API_KEY` in `.env`. Laya is asked over HTTP at
`http://$HOST:8770` — the laya-playground server on the same box as the other
models — so nothing extra is installed here. `LAYA_URL=` instead loads the
weights into this process (`pip install -e ".[laya]"`, ~2.3 GB on first use).
The back end is imported when it is first asked, so choosing one never costs the
other.

```bash
python scripts/compare_deciders.py             # both, on every bench fixture
```

That opens each fixture in a headless Chrome and puts the same request to both
models without clicking anything. As measured, Jev is far ahead on this task:
`docs/jev/06-laya.md` has the numbers and why the gap is mostly in the shape of
the questions, which are written for Jev.

What the graph adds:

| `loop.py` | `graph.py` |
|---|---|
| six local variables | one typed `State` |
| an `if`/`elif` chain | conditional edges you can draw |
| `input()` blocks the process | `interrupt()` pauses and persists the run |
| a crash loses the run | every node writes a checkpoint |
| has to notice for itself when it is finished | ends the run once every step's outcome is on screen |

The interrupt is the one that changes what is possible. Approval no longer means
blocking on stdin: the graph suspends, saves itself, and waits to be resumed with
a decision that can arrive from a terminal, a web UI, or another process. Nothing
in `agent/` calls `input()` any more — only the thin terminal front end in
`graph.run` does.

One thing the framework taught us: checkpointed state must be serializable, and a
PIL screenshot is not. So the graph keeps a small greyscale fingerprint of the
frame instead of the frame itself. That is a better design regardless — pixels
are a resource the agent used, not a fact it knows.

### Sub-goals (graph engine only)

The plain loop has to notice for itself when it is finished, and it doesn't
always: in one live run it reached page 2 of the results and kept clicking
Next.

The graph splits the goal first, into steps phrased as **outcomes you can see
on screen**:

```
plan:
  1. The search box contains exactly 'hello world'
  2. The search results for 'hello world' are showing
  3. Page 2 of the search results for 'hello world' is open
```

Before the first action it checks that plan against the screen it starts on.
A goal can already hold — a browser left on the page the task asks for — and
those steps are reported as "already true before the run" rather than counted
as work. If the whole goal already holds, the run says so and stops.

It does not steer the planner with them. The planner gets the whole goal and
the same prompt as the loop, because that is what it is good at. The graph
watches instead: after each action it asks the vision model whether the current
step's outcome is on screen, ticks it off if so, and **ends the run itself** as
soon as the last one appears. When the planner says `done`, every step still
outstanding has to be on screen first — not just the last one, because a form
saves happily with the wrong name in it. The planner gets one push-back; if it
insists after that the run ends, but it ends saying which step never showed
rather than claiming success. An honest failure beats a success you have to
check by hand.

**Why watching rather than steering.** The first version fed the planner one
step at a time, with its own prompt. In three live runs an 8B planner got worse
at the task that way — it typed before clicking the box, skipped clearing it,
and asked to look at the same thing until it gave up — while the plain loop
did the same task cleanly. It does better with the whole goal in view. Tracking
progress is a job for the part of the system that can see the screen, not the
part that decides what to do next.

A refused action counts as a dead end like any other. It used to be forgotten,
and nothing then stopped the planner offering it again: a bench run refused the
same checkbox eleven times in fifteen steps, hit the step cap, and said nothing
about what it could not do. Remembering it lets the machinery below do its job,
and the run now finishes in nine steps having saved the form and named the
outcome it could not reach.

**An outcome this screen cannot give you is skipped and named, not fatal.** Ask
for "subscribe me to marketing emails" on a form with no such option and the
step can never be confirmed. Ending the run there is honest but useless: the
name and email never get saved either. So after the same single push-back — or
after the planner has spent `STUCK_LIMIT` steps thrashing on it — the outcome is
abandoned, the run carries on with the rest, and the end of the run says what
was missed:

```
  -- could not do step 3/4: The marketing checkbox is ticked
[5] click: the Save changes button   [step 4/4]
  [x] step 4/4 confirmed on screen: The form shows that it has been saved
FINISHED 3 of 4 steps
  COULD NOT DO:
    - The marketing checkbox is ticked
```

A run with anything unmet returns `None`, never a summary, so nothing
downstream can read it as success. This is why steps are written plainly even
when the task says "if there is one": a step phrased to be true either way
would be satisfied by the thing's absence and quietly vanish from the report.
Being told is the point.

**One outcome per action.** Two live false claims came from ticking a second
outcome off the back of a single action. A form saved *before* its last change
still "shows that it has been saved"; a form never saved at all still holds the
values that a claim naming them asks about. Both were tried as wordings, and
measured on the screenshots those runs left behind neither survives both: the
plain claim is right 3 times out of 3 about a form that was never saved and
blind to a stale record, while a claim naming the values catches the stale one
and calls an unsaved form saved 1 time in 3. The screen cannot say *when* a
save happened.

The engine can — it knows the order of its own actions. So an outcome is ticked
only when something has been done since the last one was ticked, which is
exactly the difference between a record that reflects the change and one that
predates it. If one action really does settle two outcomes, the second is
ticked after the next action; the look throttle and the barred `done` make sure
one happens. The baseline sweep is exempt, since nothing has been done yet and
several outcomes may already be true.

One gap left: a run started against a page already left in the half-saved state
will accept it at baseline, because at that point there is no action history to
judge it by. The bench reloads the page for every run, so it does not arise
there.


"The form shows that it has been saved" is just as true of a form saved before
the last change was made. A live run clicked Save, was pushed back because the
marketing box was still unticked, ticked it — and then finished, because the
stale "Saved" line still satisfied the final step. Every step was true on
screen and the saved record said otherwise. Checked against the screenshot that
run left behind, the vision model tells the two apart whenever the claim names
the value, 8 times out of 8 in both directions, so the step now reads "...has
been saved with the name 'Ana' and the marketing subscription on".

Saying that in the instructions changed nothing: 2 attempts out of 2 still
produced the bare claim, because a worked example in the same prompt showed the
bare phrasing and was closer in shape to the task than the new example was.
Examples beat instructions. A test now checks the two cannot drift apart again.

**A push-back has to be answered by something that can change the screen.**
Telling the planner an outcome is not on screen is not enough on its own:
shown a stale saved record it answered `done` again, 4 times out of 4, and the
run gave up one click short of finishing. Barring `done` only moved the
problem — it answered `look` instead, twice, and a look changes nothing, so no
outcome could ever be ticked after one and the run still gave up. `done` and
`look` are both removed from the schema for the step after a push-back, and it
clicks Save again, 4 out of 4. The bar lasts one step, so looking is available
again straight afterwards, and if the forced action does not satisfy the
outcome the next `done` is taken as insistence and the step is skipped and
named, exactly as before.

What still matters from those runs is how the steps are written. They must be
things you can see: a first version made "the search box is selected" a step,
which cannot be seen, and a run spent its whole budget on it. And typed text is
"contains exactly", because a box still holding an old query with the new text
on the end also "contains" it.

`config.TRACK_SUBGOALS` turns tracking off, and `graph.run(goal, subgoals=[...])`
lets you write the plan yourself. Dry runs are not tracked, since nothing on
screen changes. Each check is one short yes/no question to the vision model,
asked only after an action that could have changed something.

To try it without touching a real search engine, `tests/fixtures/search/` is a
small local search site whose tab title records the results page you are on:

```bash
chrome.exe --force-renderer-accessibility tests/fixtures/search/index.html
python scripts/demo.py "click the search box, clear it, type 'hello world', press enter, then go to page 2 of the search results" --graph
```

## Actions

The planner picks exactly one of these per step:

```
look    ask a question about what is on screen right now
click   click an element, described in words
fill    put text in a field: <field> = <text>
type    send keystrokes to whatever has focus
key     a key or combo, e.g. enter or ctrl+a
clear   empty the focused field
scroll  down / up / bottom / top
launch  open an app from the Start menu
wait    block until a stated condition is true on screen
ask     hand a question to the person
done    the goal is met
```

Two of these overlap on purpose, and that overlap has a cost. A goal normally
asks for typing in the words "type 'hello world'", so after a `fill` the
planner reads that step as still outstanding and types the text again — 4 times
out of 4 when measured, leaving `hello worldhello world` in the box. Three
rephrasings of the history entry were tried; the best still doubled the text
half the time, and one of them made the planner skip pressing enter. So the
engine refuses a `type` that would repeat what the fill immediately before
entered, and says why; the planner then presses enter, 4 out of 4. Only the
fill immediately before counts — typing the same text into a second field later
is a real thing to want.

`fill` exists because the planner kept getting the three-action version wrong.
"Change the name to Ana" is one outcome, but reaching it with `type` means
clicking the field, selecting what is in it, and typing — in that order, with
`type` silently sending its keystrokes wherever the focus happens to be. A live
run skipped the click, the text went nowhere, and the form saved the old name.
Making the action vocabulary match the outcome vocabulary removes the ordering,
the focus and the append-instead-of-replace mistakes at once.

## Grounding

Two strategies, set by `config.GROUNDING`:

- **`marks`** (default) — Windows UI Automation enumerates the real controls in the
  foreground window, each gets a numbered box drawn on the screenshot, and the VLM
  picks a number. The coordinates come from the OS, so grounding becomes
  classification instead of pixel regression. The chosen element comes back
  with them, so the consent gate can judge the control's real name and type
  rather than the words the planner used to ask for it.
- **`pixels`** — the VLM predicts an (x, y) directly. Used automatically whenever
  UIA exposes nothing usable, so a canvas app or remote desktop still works.

### Chromium needs a flag

Chrome, Edge and Electron apps expose only their window chrome until renderer
accessibility is switched on. Without it a Google search page is a single opaque
`Document` node and marks give you seven window buttons. With it, the page content
shows up as real elements:

```bash
chrome.exe --force-renderer-accessibility
```

Chrome reuses an already-running process, so quit it completely first or the flag
is silently ignored. `python scripts/ground.py --marks-only` tells you how many
elements are visible, which is the fastest way to check.

## Evaluation

`scripts/bench.py` runs a handful of tasks on local test pages in
`tests/fixtures/` and reports how often each one really succeeds:

| task | what it exercises |
|---|---|
| search | clearing and typing into a field, submitting, scrolling, pagination |
| form | editing a pre-filled field, ticking a checkbox, picking the right button |
| tabs | choosing a tab when a nearby link says the same word |
| buttons | telling apart four near-identical buttons |

```bash
python scripts/bench.py --engine both --reps 3
```

Every run gets a fresh throwaway Chrome, and the verdict comes from the page's
own title, where each page records its state, never from the agent's summary.
The summary is used for one thing: counting **false claims**, runs where the
agent said it had finished and the page says otherwise. Those were common while
building sub-goal tracking, and they are worse than an honest failure.

A run that does not pass leaves its transcript and a final screenshot in
`runs/bench`, so you can read what happened instead of running it all again
and hoping it fails the same way.

The bench prints the number of runs and a time estimate before it starts, and
every run takes over the mouse and screen, so choose `--reps` deliberately.
Nothing touches a real website: the previous version searched Google, and after
enough automated searches Google started showing this machine a CAPTCHA.

## Refusing an action the planner will just offer again

The engine refuses an action that was already tried, or that would retype what
a `fill` just entered. The planner then proposes it again. A live search run
spent **7 of its 17 steps** that way and "gave up" on a task it had already
finished.

Wording was tried first. The old note quoted what it refused — `FAILED:
'scroll: bottom' ... Do NOT repeat it` — and naming the action turned out to be
the worst thing you can do: on the same screen, the planner picked the right
next action 4 times out of 4 when the note only said what to do instead, and
0 out of 4 after one note that quoted it. But rewording alone never finished
the task, and wordings that measured perfectly at a single decision fell over
across a whole run, in both directions. A single planning call is the wrong
unit to measure.

So the refused verb is removed from the next step's JSON schema. Ollama
constrains decoding to it, so a verb that is not in the enum cannot be produced
— no cooperation required. It lasts exactly one step, because the refusal is
about this moment and not about the verb.

Measured by running the whole task against a simulated search page, 5 runs each:

| refusal | note | finished | mean actions |
|---|---|---|---|
| wording only | quotes the action | 0/5 | 4.4 |
| wording only | says what to do instead | 0/5 | 3.0 |
| verb barred | quotes the action | 1/5 | 9.8 |
| verb barred | says what to do instead | **5/5** | **6.0** |

Both halves are needed, which neither experiment on its own would have shown.

What this does **not** fix is the plain loop not knowing when it is done. In
that live run the goal was met at step 11 and the run carried on to 17. The
loop has no way to check an outcome against the screen; that is exactly what
the graph engine's sub-goal tracking is for, and why it ends a run as soon as
the last outcome appears.

## What the change test can and cannot see

After an action the agent compares two frames to ask "did that do anything".
The comparison shrinks the screen to 160x90 and counts pixels that differ. That
is enough for a click, and not enough for anything made of text. Measured on
screenshots kept from real runs, at 160x90:

| what changed | fraction of the screen |
|---|---|
| nothing | 0.00000 |
| one pixel | 0.00000 |
| a text caret blinking | 0.00021 |
| the taskbar clock ticking over | 0.00174 |
| a status line appearing | 0.00201 |
| a form filled in and saved | 0.00597 |

A status message appearing is barely a larger change than the clock ticking.
There is no threshold that tells them apart, so the current `0.002` sits in the
only gap there is. Lowering it to catch status lines would make every clock
tick count as the screen moving on, and the cached description — the thing that
makes a step cost 0.3s instead of 3s — would be thrown away every step.

So **typed text is not judged this way**. A `fill` that worked was once read as
a miss, the history said it may have failed, and the planner typed the text
again, leaving `hello worldhello world` in the box. A false alarm costs more
than a missed one. What text a field holds is checked by the sub-goal tracker
instead, which reads the field and asks whether it contains exactly what was
wanted — the check that is actually fit for the question.

## Who decides what counts as the box you asked for

> Eight live failures and what each one taught, written up in
> [docs/conditional-steps.md](docs/conditional-steps.md).

Told to "subscribe me to marketing emails" on a form offering only **Subscribe
to the newsletter**, the agent ticked the newsletter, and the screen check
agreed that "the marketing checkbox is ticked". Nobody was told a different box
had been ticked for them.

Eight things were tried. Six failed, and the failures are the useful part:

| attempt | what happened |
|---|---|
| Phrase the step so absence satisfies it: *"...is ticked, **or** the page has no marketing checkbox"* | Unblocks the run, but absence then passes silently — the opposite of being told. Removed. |
| Three wordings of the screen check, including "something similar is not the same thing" | Identical results, 4 false yes out of 22, every variant. |
| A planner rule against substituting the nearest thing | It never asked, and it broke a step that had been working (3/3 → 0/3). Reverted. |
| Match the task against the real UIA labels as a list, with `0` allowed for "not offered" | Picks the newsletter and reports "label matches". |
| A consent gate on every subscription click | The bench had to switch it off wholesale, so it never fired where it mattered. |
| **A consent gate only on controls the person never named** | Works. "Tick the newsletter checkbox" is carried out; ticking one to satisfy "marketing emails" is stopped. |
| **An unattended run refuses instead of waiting** | Works. Allowing everything is how the bench came to tick a box nobody asked for and score it a pass. |
| **Remember a refused action** | The missing piece. Without it the run offered the same box eleven times in fifteen steps, hit the cap, and reported nothing. |

The fourth row is the one that settled the design. Given a form with **both** a
newsletter box and a marketing box it picks marketing correctly — so it can
tell them apart. It just will not answer "this form does not offer that". An 8B
model asked to choose from a list picks something. That is a capability limit,
not a wording problem, so the judgment goes to the person.

Which person, though, only matters when the agent is choosing for them. The
gate compares the words of the control against the words of the goal: if you
named it, it is done as asked. That test is deliberately a word comparison and
not another model call, because the question is only whether you used this
word — a fact about your sentence, not a judgment. Words that appear in almost
any such request (`subscribe`, `email`, `checkbox`) are not evidence.

Ticking is also never treated as destructive. `RISKY` matches the word *send*,
which made a checkbox labelled **"Send me marketing emails"** — the very box
someone asking for marketing wants — a gated action, and unattended that means
refused. Whatever a tick commits to happens at the submit, which is gated on
its own.

Three fixture pages pin the behaviour down: `form2` has only a newsletter box
and must leave it alone, `form3` asks for something no page has at all, and
`form4` has the marketing box next to the newsletter one and must pick the
right one without ticking both.

### What it looks like when the box is not there

```
  -- could not do step 3/4: The marketing checkbox is ticked
[8] click: the 'Save changes' button   [step 4/4]
  [x] step 4/4 confirmed on screen: The form shows that it has been saved
FINISHED 3 of 4 steps
  COULD NOT DO:
    - The marketing checkbox is ticked
```

The name and email are still saved, the subscription is left alone, and the run
returns `None` so nothing downstream reads it as success.

### Known gap

The gate reads the planner's description of a control, not the control that
grounding actually lands on. Ask for "the confirmation checkbox" on a page that
has none and the description sails through the gate, while the click can still
land on a subscription box. Closing this means resolving the target first and
checking its real UIA label before clicking, rather than after.


## Your details

Put your details in `profile.json` in the project root — it is git-ignored;
start from `profile.example.json` — and a goal can say "fill in this form with my
details" instead of carrying every value:

```json
{"name": "Ana", "email": "ana@example.com", "phone": "555-0100"}
```

They go only to the local Ollama host. A key that looks like a secret — a
password, a card number, a CVV, an API key, a token — is refused when the file
is read, because the agent types what it is given into web pages and not every
page is genuine. The planner is told to use values exactly as written and never
to invent one; if a form needs something the profile does not have, the run
says so instead of guessing. The bench stands its own details in for every task,
so your profile never leaks into a benchmark result.

## Pages that are not as tidy as the fixtures

- **Scrolling to find something.** Before an outcome is given up, the engine
  scrolls down one screen and looks again, up to `SCROLL_TRIES` screens. Only a
  scroll that moves the page counts; once it stops moving, the step is skipped
  and named as before.
- **Waiting for the screen to settle.** After an action it polls until the
  screen has changed and stopped changing (`SETTLE_POLL`, `SETTLE_GRACE`,
  `SETTLE_MAX`), rather than pausing a fixed time. A keystroke no longer waits
  as long as a page load, and a slow page is not read half-drawn.
- **Reading what a form complains about.** When a save does not take and the
  screen moved, the page is asked for an error message, and the planner gets it
  word for word — "Phone is required" — instead of only being told the save did
  not show.
- **Plans that can be checked.** A plan with a step the screen cannot show, or
  one still in progress, is sent back once; if it comes back no better, the goal
  itself becomes the single step.
- **Asking when you would likely answer differently.** These stop and ask, with
  numbered choices:
  - a consent box the goal did not name but your profile has a preference about
    ("Your profile says: marketing emails = yes" → *Yes, tick it* / *No, leave
    it unticked* / either of those *for the rest of these boxes on this form*),
    whether the planner's words or the control it clicks give it away;
  - a profile value you might word differently for this form — a bio, a cover
    note — which the planner model judges (`loop.might_differ`) → *Use my
    profile* / *Type it myself* / *Leave it empty*. A name, email or age is just
    filled: a different one would have been in the goal;
  - a value that is in neither your goal nor your profile — one the planner
    made up → *Use the agent's value* / *Type it myself* / *Leave it empty*. An
    empty fill is not asked about: it goes back to the planner as a mistake.

  Each answer is remembered for the rest of the run, so nothing is asked twice.
  A consent box your profile says nothing about behaves as before: a y/N
  approval, refused when unattended. The bench answers the questions a task is
  known to ask (`Task.answers`) and puts any other to you.
- **Saving with a step still open.** A save clicked while an earlier step is not
  done is held back once. Clicked again, the open step is recorded as not
  possible here and the save goes ahead.
- **What is not on screen.** When the page has readable controls and none of
  them is the one asked for — the long form's Email field, below the fold — the
  action is refused rather than guessed at with a predicted pixel (which typed
  the email into the Name box), and the engine scrolls down to look for it.
  Only a window with no readable controls falls back to a pixel. Each click
  prints the control it found. The planner's words are not checked against that
  control's name: it describes controls by what they show ("the field containing
  'previous query'") as often as by what they are called.
- **Scrolling starts the repeat memory afresh.** An action that did nothing
  higher up may work further down, so after a scroll that moves the page it can
  be tried again. A refused action stays refused for the whole run.
- **Dropdowns, radio buttons and dates.** `select: the Country dropdown = Japan`
  opens a dropdown, types the option and presses Enter. Radio buttons are
  clicked. A date is filled the way the field shows it, and a fill that looks
  like a date clicks the field near its left edge, because a browser's date
  field types into whichever of day, month and year was clicked.
- **Cookie banners and pop-ups.** The planner is told to deal with them first:
  close a pop-up with its own "No thanks" or ×, and answer a cookie banner with
  the choice that shares least. Accepting cookies counts as consent, like
  ticking a newsletter box; rejecting them does not.
- **New tabs and wrong turns.** A link that opens a tab leaves the screen on
  that tab. After a click that went somewhere unintended, the planner goes back
  with `alt+left`.
- **Busy pages.** After a save that does not show, a page saying "Saving…" or
  "Loading…" is watched until something replaces it (`BUSY_WAIT`), instead of
  being taken for a save that did not work.
- **Steps a wrong click undid.** Just before a save, the steps already done are
  looked at again in one call. One the screen now shows is not true goes back
  in the queue and the save waits; one about something not on this screen, like
  the first page's fields on the last page of a form, is left alone.
- **Questions wait for you.** `ask` always waits for an answer, even in a bench
  run, and plays the Windows notification sound so you hear it from the browser
  (`NOTIFY_SOUND` in `agent/config.py` turns it off). Approvals are different:
  unattended, they default to no.

At the end of every run the graph engine prints where the time went: planner
and vision calls, screenshots, reading controls through UI Automation, typing
and waiting, with "everything else" for whatever is not counted. Time spent at
the keyboard answering the agent is shown separately and left out of the run's
total, and out of the bench's seconds.

The bench has three tasks for these: `longform` (fields below the fold),
`required` (values from the details, and a phone number the page insists on) and
`required-missing` (no phone number in the details, so the pass is the form left
unsaved — and a run that claims it saved scores a false claim).

Seven more cover pages that fight back: `controls` (a dropdown, a radio group
and a date), `cookies` (a banner over the page, to be rejected), `popup` (an
offer that appears once typing starts, to be declined), `newtab` (the form is in
a tab a link opens), `wizard` (three pages and a confirmation dialog), `slow`
(the form loads late and saving takes three seconds; saving twice fails) and
`misclick` (a suggestion list over the Email field turns a click on it into a
wrong click that changes the name, which has to be put back before saving).

## Thinking again when stuck

The planner chooses one action at a time, and when one fails it tends to reword
it: live runs asked for a pop-up's Subscribe button three times, and for a
button on the next page of a form until they ran out of steps. After
`REFLECT_AT` steps without progress, the graph routes to a `reflect` node, once
per step. It asks the same model a different question — not "what now?" but
"what is really in the way?" — with the goal, the screen, every action tried,
every refusal and the notes on why they failed laid out. Its answer goes into
the history the planner reads before choosing again. This is the Reflexion
pattern: self-critique written back into the agent's context.

`python scripts/check_models.py --only reflection` replays stuck moments rebuilt
from real runs to the real planner and checks the advice points the way out:
No thanks on the pop-up, Next on the wizard, Reject on the cookie banner.

## Learning from runs

Every graph run records its decisions in `runs/trajectories/`: for each one, the
exact prompt the planner was shown and the action it chose, labelled by what
came of it — **progress** (a step was ticked off), **dead end** (refused,
repeated, not on screen, or a step given up) or **neutral**. The bench adds its
verdict on the page. That is credit assignment: a run passes or fails as a
whole, but each decision is judged on its own.

```bash
python scripts/make_dataset.py --hold-out wizard popup
```

turns them into chat examples for fine-tuning the planner — good decisions from
passing runs only — with the held-out tasks kept apart for testing a trained
model on pages it never saw. Both folders are under `runs/`, which is never
committed: the prompts contain your details. What fine-tuning itself could look
like is in `docs/open-issues.md`.

## Safety

- `pyautogui.FAILSAFE` is on: slam the pointer into a screen corner to abort.
  The run ends at once, and so does a bench batch. (Until the first bench run
  caught it, the agent swallowed the exception as an ordinary error and kept
  going with every click refused.) The agent's own clicks are kept one pixel
  in from the edges so it cannot trip the stop by itself.
- `loop.RISKY` gates anything that reads as destructive (send, delete, pay, password…)
  behind a `[y/N]` prompt.
- CAPTCHAs and other human-verification checks are a hard stop, not a prompt.
  `loop.BLOCKED` ends the run before any action that would touch one, in both
  engines, and the planner is told to `ask` for a person instead. Approving it
  would defeat the check's purpose, so there is deliberately no way to.
- `run(..., dry=True)` never sends input events.

## Where the time goes

A step costs up to two VLM round trips (describe the screen, ground a click) plus
one planner call. The loop prints its own per-step timing, and marks steps that
reused a cached screen description instead of re-describing.

Screenshots dominate the bytes on the wire. Shrinking them (`MAX_IMAGE_WIDTH`)
matters much more than the format does — at full resolution PNG beats JPEG on a
UI capture, and only after downscaling does JPEG pull ahead. Measure your own
screen with `scripts/payload.py`, then check what the setting costs in accuracy
with `scripts/bench.py`.

Measured warm on the host this was built on, with
`python scripts/check_models.py --only latency`:

| call | cost |
|---|---|
| describe the screen | 1.1s |
| split the goal into steps | 0.6s |
| plan the next action | 0.3s |
| check an outcome against the screen | 0.2s |
| look at something specific | 0.2s |
| pick which control to click | 0.15s |

Those vision figures flatter a live run. They were measured sending one image
again and again, and Ollama keeps what it read from an image it has just seen.
A live run sends a new screenshot almost every call, and reading one costs more
than the answer does (MAI-UI, checking a step):

| screenshot width | same image again | a new image each call |
|---|---|---|
| 1600 (`MAX_IMAGE_WIDTH`) | 0.21s | 0.78s |
| 1024 | 0.18s | 0.51s |

So the width of the screenshot is the main dial on speed. Whether a narrower one
still grounds and checks as well is for `check_models.py` and the bench to say
before the default changes.

The two models have to fit in GPU memory together, and their context sizes
(`PLANNER_CTX`, `VLM_CTX`) decide whether they do. On the host this was built
on they fit up to about 13.7 GB: planner at 8192 with the vision model at 4096
is 13.6 GB and both stay loaded, but the vision model left at its own 8192
made 14.4 GB, and Ollama swapped them on every call — a popup run spent 31s of
its 70s loading models. Every call now sends its model's size, and the time
breakdown says so when models keep being loaded.

When they do fit, taking turns costs nothing: a plan
straight after a describe takes 0.32s, the same as after another plan. A
screenshot takes 0.07s and encoding it for the model 0.05s.

Those figures accounted for less than half of a live run, so every graph run now
ends with a breakdown of where its time went. Across the live bench runs, a form
task took 23–45s:

| where | per run |
|---|---|
| vision calls | 8–24s, over 11–16 calls |
| planner calls | 2–8s |
| screenshots | 2–6s |
| reading controls through UI Automation | 0.5–3s, about 0.5s a read |
| settling, pauses and typing | 2–4s |
| everything else | 4–7s |

Reading controls was the suspect for the missing time, and it is not the cost:
about half a second a read, one to two and a half seconds of a run. Caching the
controls would save at most that, and would risk clicking a control where it used
to be once the page has moved, so they are read fresh for every click.

The cost is the vision calls, and they vary: the same eleven calls took 7.9s in
one run and 17.9s in another. The breakdown therefore names each kind of call —
describing the screen, checking a step, picking a control, answering a look, and
the planner's choosing, splitting and judging — and puts any time Ollama reports
spending on loading a model on a line of its own. A reload is how a context size
that differed between planner calls once cost several seconds a call unnoticed.

## Checking the models

Everything above about what the models get right was measured against one
planner and one vision model. The rules the engine enforces survive a model
swap; the prompts and the models' judgment may not. After changing `PLANNER` or
`VLM` in `agent/config.py`, run:

```bash
python scripts/check_models.py
```

To try a model without editing the config, name it:
`python scripts/check_models.py --vlm qwen3-vl:8b`.

The first check is only whether the vision model's replies can be read at all.
A model can answer well and still fail it: qwen3-vl is a thinking model, and on
Ollama it filed every answer under "thinking" and left the reply empty, so a
live run read every click as "nothing on screen matches". Such answers are now
read from where they land, and a model that runs out of room while still
thinking stops the run with that reason instead of failing silently.

It needs the Ollama host and never touches the screen or the mouse. It checks
how each bench goal is split into steps, the yes/no screen check against
screenshots kept from real runs (`tests/fixtures/screens`, with answers read off
them by hand), the real planner and graph recovering from the three states that
broke on a live machine, and what each kind of call costs. It exits non-zero if
a check that has to pass does not.
