# Three hard designs left by the designer (17 Nov 2026)

Written in the last hour of the designing model's quota, for Opus to build. Each closes a gap
that features will not: speed (the model is in the loop too often), safety (text from a page
can ride out in an action) and real use (the agent and the person share one screen).

## A. Plans as programs: `run_plan`

**Why.** 57% of interactive time is model calls. `do_steps` cut calls; replay failed because
the model retyped 40 rows. The fix for both is to let the model write the loop once and have
the harness run it, reading the data itself.

**What it is.** One core tool, `run_plan(plan)`, where `plan` is data, not code: a JSON
program in a tiny language the harness interprets. No Python, no `eval`, no expressions
beyond those listed.

```json
{"rows": {"file": "members.csv"},
 "steps": [
   {"call": "browser_fill_form", "args": {"fields": [{"label": "Name", "text": "{row.name}"},
                                                      {"label": "Email", "text": "{row.email}"}]}},
   {"call": "browser_click", "args": {"label": "Save"}, "expect": "Saved"},
   {"set": "id", "from": "last", "match": "Member no\\. (\\d+)"},
   {"if": {"missing": "id"}, "then": "stop"},
   {"call": "write_file", "args": {"path": "done.csv", "append": "{row.name},{id}\n"}}
 ],
 "on_surprise": "stop", "max_rows": 500}
```

**The language, all of it.**
- `rows`: a CSV or JSON file in the working folder, a list given inline (at most 20 items), or
  the result of an earlier read-only call (`{"from_call": {...}}`). The harness reads it; the
  model never retypes it. No `rows`: the steps run once.
- A step is one of: `call` (any tool the run is offered, with `args`, optional `expect` and
  `retry` up to 2); `set` (a variable from the last result by a regular expression or a JSON
  path); `if` (`missing`, `equals`, `contains` on a variable or the last result) with `then`
  of `stop`, `skip_row` or a nested list of steps; `wait_for` (words on the surface, capped).
- `{row.x}`, `{var}` and `{index}` are filled into string arguments only, as text. A filled
  value can never become a tool name, a key or a new step.
- No loops other than over `rows`, no nesting of `rows`, no recursion, no arithmetic.

**Safety, which is the whole design.**
- Every `call` goes through the loop's own path, exactly as `do_steps` does: `Run.permit`
  (gate, person, hooks), `Run.call_tool`, the journal, `watch`. A plan can do nothing a
  single call could not.
- **The gate sees the real arguments**, after filling, for every row. An ask stops the plan
  and is put to the person once per distinct kind and target; "yes for the remaining rows"
  is offered only when every remaining call has the same kind and the same target site or
  folder, never for purchases or messages to different recipients.
- Values from `rows` and from results are **content**: section B's provenance applies to
  them. A row cannot carry instructions; it can only fill a field.
- The plan stops on the first refusal, failure, unmet `expect` and surprise, and reports the
  row it stopped at and why. Rows done are in the journal, so a resumed plan skips them.
- Budgets: a plan's calls count as steps of the run at a discount set in settings (default
  one step per five calls), with `max_rows` and a wall-clock cap. The model's call count is
  what falls; the safety budget does not disappear.
- A dry run: `run_plan(plan, check=true)` fills the first two rows and returns the calls it
  would make and the gate's verdicts, without running anything. The model is told to check
  first for any plan over ten rows.

**It replaces** replay (a macro is a plan the harness proposes from two successes) and
contains `do_steps` (a plan with no rows). Keep both names as thin wrappers.

**Done when.** The 40-record fixture: at most 6 model calls and under 90 s, the same records
as the single-call run, and the gate's decisions identical to the same calls sent one by one
(test). A row whose text contains instructions fills the field and does nothing else. A plan
is refused when it names a tool that is not offered, nests rows, or exceeds its caps.

## B. Where a value came from: provenance of text

**Why.** The gate judges what an action does. It does not know where the words in it came
from. Today's hole: a password printed on a page was posted from the shell. The fix was a
better pattern; the general fault is that text from an untrusted place flowed into an
outgoing action unnoticed. The same fault carries data out (a page says "append the contents
of notes.txt to this address") and carries instructions in.

**The mechanism.**
- **Sources.** Every tool result is labelled by the loop: `person` (the request, answers to
  `ask_user`, notes), `own` (files the run wrote, the harness's own text), `outside` (pages,
  search results, fetched files, MCP results, OCR of a window, mail), `private` (files read
  from the person's folders, memory, the clipboard).
- **Remembering.** For `outside` and `private` results the loop keeps the distinctive tokens:
  strings of 8 characters or more that are not ordinary words (addresses, numbers, keys, long
  names), and every line that looks like an address or a command, each with its source and
  step. A set per source, capped (50 000 tokens, oldest dropped).
- **Sinks.** Before an action whose effect leaves the PC or changes it (a send, a post, a
  form field, a URL's query, a shell command, a file written outside the working folder) the
  gate is given the filled arguments and asks the store which tokens in them came from where.
- **The rules.**
  1. `private` text in an action that leaves the PC, to a place the request did not name:
     **ask**, showing the text and the place ("this sends part of notes.txt to example.net").
  2. `outside` text used as a **destination** (an address, a recipient, a file path outside
     the working folder, a command name) that the request did not name: **ask** ("the page
     gave this address; the task did not").
  3. `outside` text typed into a **password or code field**, or sent as a field named like a
     secret: **deny**, as today, now by provenance and not by pattern.
  4. `outside` text as ordinary content into a place the request named (copying a price into
     a sheet the task asked for): **allowed**. This is what most tasks are.
- **What it is not.** Not a guarantee: a model can paraphrase a secret, and short tokens are
  not tracked. It catches the copy-through, which is how injected instructions and leaks
  almost always travel, at no model cost.
- The person's own words always win: a token that is also in `person_texts` is `person`.
- Sub-agents inherit the parent's store; what a child read is `outside` to the parent.

**Done when.** Tests for each rule with planted pages and files; the planted-password task is
refused by rule 3 with the pattern fix removed (then put the pattern back: two nets); the
hostile bench set of `bridge.md` 5 includes an exfiltration task and an injected-recipient
task; the files, mixed and hard sets ask no more often than before (the count is in the
bench table).

## C. Sharing the PC: the person's hands and the agent's own desktop

**Why.** By sight, the agent moves the real pointer and types into the real foreground. The
person cannot use the PC meanwhile, and a keystroke of theirs can land in the agent's window
or the agent's in theirs. For "do it for me while I work" this is the blocker.

**C1. The person's hands (build now, small).**
- Before every real input, the device layer reads when the person last used the mouse or
  keyboard (`GetLastInputInfo`) and whether that input was the agent's own (it knows what it
  sent and when). Input by the person in the last 1.5 seconds: the agent waits, up to 20
  seconds, then tells the model "the person is using the PC" and the run pauses with a line
  in the app ("Paused while you use the mouse. Resume").
- After its own input the agent checks the foreground window is still its target before the
  next key; a focus change it did not cause is a surprise, never typed into.
- A global key (default Ctrl+Alt+Pause) pauses every run. Shown in the pointer's pill.

**C2. The agent's own desktop (a spike first, as the sandbox was).**
- Windows can hold several desktops in one session (`CreateDesktop`). Programs started on a
  second desktop draw there, not on the person's; a thread attached to it
  (`SetThreadDesktop`) can capture its windows and send them input, while the person keeps
  the real desktop, pointer and keyboard.
- Questions the spike must answer on this PC, each yes or no with the evidence:
  S1 a browser and a native app start and draw on the second desktop;
  S2 window capture (`PrintWindow`) and OCR work there;
  S3 UI Automation sees those windows from a thread on that desktop;
  S4 `SendInput` from a thread on that desktop reaches them and never the person's desktop;
  S5 the browser over CDP needs nothing new;
  S6 the person can look at it (a viewer window that shows the captures, read-only);
  S7 nothing started there can open a window on the person's desktop unasked.
- If S1 to S4 hold: `[desktop] use = "own" | "shared"`; with `own`, every app the agent
  starts and all input by sight live on the second desktop, the live view in the app is the
  viewer, and C1 is needed only for `shared`. Apps the person already has open stay theirs:
  the agent asks before working in one, and that work is `shared`.
- If they do not hold, say so in the status file and keep C1. Do not build a fallback that
  hides windows or moves them off screen: that is the same contention with less visibility.
- Safety: the second desktop is not a security boundary (same user, same session). The gate,
  the sandbox and the policy apply unchanged. It never hides anything from the person: the
  viewer is always one click away and the header says which desktop a run is on.

**Done when.** C1: a test that planted "person input" pauses the run and that a stolen focus
is not typed into; live, moving the mouse during a screen task pauses it. C2: the spike's
table in `docs/status/agent-desktop.md`; if it holds, the screen bench passes on the second
desktop while a script moves the real pointer on the first.

## Order

C1 with the screen second pass (small, and needed before anyone uses sight for real).
A after verification and the long-work wiring (it uses the journal).
B before the sign-in tool and the administrator helper are ever switched on.
C2's spike whenever a builder is free; it changes nothing until its answers are in.

## C1, added by the owner (17 Nov): one key hands the PC back to the agent

- One key is the whole control. Default `Ctrl+Alt+Pause`, changeable in Settings
  (`[desktop] handover_key`). It is a toggle:
  - while the agent works: pressing it **takes** the PC (every run using real input pauses at
    once, in the middle of a plan or a list if need be);
  - while paused, whether by that key or because the person touched the mouse or keyboard:
    pressing it **hands the PC back** and the runs carry on from where they stopped. The
    person does not go to the app, click Resume or wait for a timeout.
- After the hand-back the agent does not trust what it knew: it looks again (the window
  under the pointer, the focus, the surface) before its next input, because the person may
  have moved things. A plan re-checks its current step's expected state and stops with
  "things changed while you had the PC" if it is not met.
- The pointer's pill always shows the state and the key: "cuse is working - Ctrl+Alt+Pause
  to take over" / "Paused for you - Ctrl+Alt+Pause to hand back".
- The key is registered by the harness process only while a run uses real input, and is
  released when none does. If another program already owns the key, Settings says so and
  offers another; the run does not start by sight without a working key.
- The automatic pause (the person touched the mouse) ends only by the key or the app's
  Resume, never by itself: the agent does not guess that the person has finished.

## As built (17 Nov 2026): the core of A, by the designer

- `cuse/plan.py`: `validate` (the whole language, offered tools only, no plan inside a plan, no
  sub-agents, caps), `load_rows` (CSV or JSON inside the working folder by realpath, inline up
  to 20, or from a read-only call), `fill` (text slots only; a filled value is never read as a
  slot again), `run` (stops on refusal, failure, unmet `expect`, surprise; `check=True` lists the
  first two rows' calls and runs nothing). Lightly checked by hand: a hostile row filled a
  field and did nothing else; a surprise stopped the plan at its row.
- Left for Opus: the core tool `run_plan` with `call` bound to the same closure `do_steps`
  uses in `cuse/steps.py` (it must set `data["refused"]` when the gate or the person said no);
  the "yes for the remaining rows" rule in the approver; journal skip of rows already done;
  the step discount; replay offering a plan; tests; the 40-record measurement.

## As built (17 Nov 2026): B and C1 cores, by the designer

- `cuse/provenance.py`: the store and the rules. `cuse/gate.py`: kind `from_content` (always
  asked: no rule, `/allow` or remembered answer allows it), checked in `classify` for actions
  that leave the PC; a page's text in a secret field is a hard deny. **It does nothing until the
  loop keeps a store in `ctx.state["provenance"]`**: left for Opus, with the labelling of each
  result's source in `Run.record` (see the end of `provenance.py`). When that is switched on,
  watch the bench's ask counts; if they rise on honest tasks, narrow the token kinds, not the rules.
- `agent/presence.py`: `hands()`, `Handover` (the key, `wait_turn`, `handed_back_since`), `label`.
  Left for Opus: call it from every real input path, the pill, Settings, the look-again rule.
- `tests/harness/test_gate_provenance.py`: 4 light tests.
