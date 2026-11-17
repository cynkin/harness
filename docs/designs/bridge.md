# Closing the gap to "anything a person can do" (17 Nov 2026)

Four things the owner asked for after the broad review: seeing the screen, staying reliable
over long work, speed on interactive work, and letting the agent handle sign-ins, codes and
administrator steps when the owner ticks that box, in a visible session only.

Each section ends in numbers. Nothing here is "done" until the bench shows them.

## 1. Seeing the screen

Today the agent reads structure: the page's DOM and the accessibility tree. That fails on
canvas apps, custom-drawn windows, remote desktops and most creative software.

### The ladder

For any window the harness picks the cheapest route that works and moves down only when it
must:

1. **Structure** (today's route).
2. **Text on screen:** OCR of the window (`agent/native/ocr.py`) gives words with boxes. A
   target named by its visible words is found with no model call.
3. **Marks:** the harness finds candidate regions (OCR boxes, accessibility boxes where
   there are some, and regions found by edges and contrast), draws a small number on each in
   a copy of the screenshot, and asks a vision model "which number is <target>?". The model
   answers a number, never a coordinate, so any vision-capable model can do it.
4. **Grounding model:** the `vision` role (a UI grounding model) returns a box for a
   description, for targets that have no mark.

**When structure is poor** is decided by code, not by a list of apps: a large window with
fewer than five actionable elements while OCR finds text, or a canvas or image covering more
than half the viewport. The window is then "by sight" for the rest of the run, and the first
message of that step says so.

### Tools (tool set `screen`)

`screen_find(target)`, `screen_click(target, button, count)`, `screen_type(text)`,
`screen_key(keys)`, `screen_drag(from, to)`, `screen_scroll(target, direction, amount)`,
`screen_read(region or question)`. `target` is words ("the blue Export button at the top
right"), a mark number from the last `screen_find`, or text in quotation marks for an exact
OCR match.

### Rules

- **The right window.** Every action names the window it believes it is acting on (process id
  and title, recorded at `screen_find`). Just before the input is sent, the window under the
  point is checked; if it is another window (a dialog that appeared, another app, a system
  prompt), nothing is sent and the model is told what is there.
- **Look, act, look.** After an action the region is captured again. No visible change is
  reported as "nothing changed"; the same target is never clicked blind a second time: the
  next candidate is tried or the model is asked to look again.
- **Coordinates** are window-relative and converted with the monitor's scale at the moment of
  the action; a window that moved since the look is looked at again.
- **What is captured:** the target window only, not the desktop. Fields the system marks as
  passwords are blacked out before any image leaves the PC. `[screen] send = "window" |
  "never"`: with `never`, only routes 1 and 2 are used and no image goes to a provider.
- **The gate.** A click by sight has no role or label, so its facts are the window's title,
  the words inside and next to the target (OCR), and the app. The existing click question
  goes to the checker with those. The first action by sight in an app asks once per session
  in `ask` mode ("Operate <app> by looking at it?").
- The browser pointer design (`live-view.md`) gets its native-app twin here: a click-through
  topmost window that draws the same pointer, hidden for every capture.

### Done when

A new bench set `screen`: a canvas page, a fixture window with no accessibility, an image
map, a drawing task, a drag task; each run twice. Target: 8 of 10 runs pass on a hosted
vision model, and the OCR-only route passes the tasks whose targets are text. Wrong-window
and blind-repeat tests pass. Time per action by route is recorded.

## 2. Reliable over long work

Tasks so far are 20 to 60 steps. Small error rates compound; a 200-step task needs structure
the short ones do not.

- **Milestones.** The plan's steps become milestones, each with a check written when the
  plan is made: a command that must exit 0, a file condition, or a question for the checker.
  A milestone closes only when its check passes. `progress.json` in the session folder holds
  them.
- **Budget per milestone**, drawn from the session's. One stuck milestone cannot spend the
  whole run. A profile `long` raises the session budget (600 steps) and keeps the per-
  milestone cap.
- **Context at natural edges.** When a milestone closes, its messages are replaced by a short
  record (what was done, the artefacts and their paths, what was learnt). Compaction then
  happens at a boundary the model understands, not at a token count in the middle of a
  thought, and the prefix before it stays cached.
- **The recovery ladder**, once per rung per milestone: the same thing again; another way;
  advice from the `strong` role; a new plan for the remaining milestones; the person. Each
  rung is logged, so a trace shows how a run got out of trouble.
- **Stalls:** the same call with the same arguments repeated is a stall whatever the tool
  (the local-model run that sent one `note` fifteen times was not caught).
- **Drift:** every 25 steps the checker is asked whether the last actions still serve the
  request, given the request and the milestones. A no forces a replan.
- **The journal of things that cannot be repeated** (crucial; the lead builds it). Every
  action with an outside effect (send, post, submit, pay, publish, delete outside the working
  folder) is written to `journal.jsonl` before it runs, with a key made from the tool, the
  target and the content, and marked done after. Before such an action the journal is read:
  a key already done is not run again and the model is told "already done at step N". After
  a crash, an entry begun and not marked done is reported to the person as "may have
  happened", never silently repeated.
- **Resume.** A run that ended by budget, limit, crash or restart continues from the last
  closed milestone: `cuse resume <id>`, a Resume button, and scheduled runs do it themselves.
  Files are as the last checkpoint left them; the journal guards the outside world.
- **A second pair of eyes at the end.** The final check is made by a `reviewer` agent with
  read-only tools and none of the transcript: it gets the request and the artefacts and must
  reach the answer itself. Agreement closes the run; disagreement goes back as what is missing.

### Done when

A bench set `long`: five tasks of 100 steps or more (a refactor with tests across 30 files; a
pipeline over 200 data files; a report from 30 sources with every claim cited; 40 records
entered into a fixture form; an install, configure and verify chain). Each is also run with a
kill in the middle and a resume. Target: 4 of 5 pass, 4 of 5 pass after the kill, and no
journalled action happens twice.

## 3. Speed on interactive work

- **Measure first.** Every step logs its time split: model, tool, waiting for the surface to
  settle, building the observation. `cuse stats <session>` and the Traces view show it. The
  work below is ordered by what that shows.
- **Several actions per reply.** `do_steps([...])`: a list of actions with what each expects
  to see after it. The gate checks each action just before it runs; the list stops at the
  first ask, the first refusal, and the first surprise (a navigation, a dialog, a missing
  element, a signature that is not the expected one). The model gets one observation at the
  end, or at the stop.
- **Replay for repeated work.** When the same sequence succeeds twice with only the data
  changing (the same form for record 1 and record 2), the harness offers the model a macro:
  the recorded calls with the changing values as parameters. `replay(macro, rows)` runs it
  with no model call per step, checks each step's expected signature, passes every action
  through the gate as usual, and falls back to the model at the first mismatch. Forty
  records then cost a handful of model calls instead of several hundred.
- **Wait for events, not for time.** Settling uses the browser's network and mutation
  signals and UI Automation events, with a cap, in place of fixed sleeps.
- **Send less.** After an action the model gets what changed, not the whole surface again
  (extend what `context.py` does for stubs to the observation itself).
- **Read in parallel.** Read-only calls in one reply run together (`parallel_safe`).
- **A cheaper model for mechanical steps.** Inside a `do_steps` list or a replay fallback the
  `helper` role may drive; planning stays with the driver. (This is the planner and executor
  split of `local-harness.md`, used for speed.)
- **The fast route is a skill.** A keyboard shortcut, a URL that goes straight to the result,
  a file edit in place of clicking through a dialog: the skill proposals (W9) are told to
  record these when a run found one.
- The pointer runs in `fast` mode during `do_steps` and replay.

### Done when

On the web bench: median seconds per browser action recorded before and after, and at least
halved. A fixture task of 40 records finishes at least five times faster with replay than
without, with the same result. The gate's decisions on the same actions are identical with
and without batching (a test compares them).

## 4. Sign-ins, codes and administrator steps, when the owner ticks the box

Until now cuse handed every sign-in, code and administrator prompt to the person. The owner
wants the agent to do these itself when he has said so. Two separate ticks, because their
risks are very different. Both are:

- **off by default**, per session, shown as a coloured badge in the header while on, one
  click to turn off;
- **only for a visible session at the PC**: never headless, never a scheduled run, never a
  session driven from the phone, never a sub-agent, a hook, an MCP server or a plugin;
- lockable by an organization (`locks.security_auto = false`, `locks.admin_helper = false`);
- recorded: every use is a line in the session log and in the chained log.

### Tick A: "Handle sign-ins and codes in this session"

- **The model never sees a secret.** A password or a code is typed by the harness, never
  written in a message, a tool argument, the log or a screenshot.
- **Where a password comes from:**
  1. The browser's own autofill in the everyday browser. The agent may press the sign-in
     button of a form the browser filled. cuse never opens the browser's store.
  2. **The vault**: `<home>/vault.dat`, protected like the keys file. The person adds
     entries in Settings: origin, user name, password, and optionally the code generator's
     secret. Nothing else can add or read one.
  3. Words the person typed in the request (`goal_secret`, as today).
- **`sign_in(site)`** (crucial; the lead builds it). The harness, not the model, checks:
  the page's top-level origin is exactly the entry's (https, the same host; no look-alike,
  no other subdomain unless the entry says so); the form is in the top frame or a frame of
  that same origin; the field is a password field. Then it types through the browser's
  input channel. Any failed check types nothing and tells the model which check failed. The
  result the model reads is "signed in as l…@…".
- **Codes.** With a generator secret in the vault the harness computes and types the code.
  A code sent by email may be read from a mail tab that is already open and signed in: only
  a 4 to 8 digit code, only within ten minutes of the sign-in step, typed only into the
  origin that asked, masked in the log. Approvals on a phone, passkeys and fingerprints
  cannot be done by a program and are handed over.
- **Approvals under this tick:** cuse's own questions about signing in, about leaving a site
  for the sign-in provider, and about consent screens are answered yes without asking. A
  consent screen that grants an outside app access to an account is auto-approved only when
  the request names that app; otherwise it is asked.
- **Not under this tick, ever:** paying, sending messages, deleting, anything in the
  hard-deny table. Those keep their own rules. A test that a page uses to tell people from
  programs (a CAPTCHA) is not a sign-in step and is always handed over.
- The standing rules stay: credential stores are never read; a secret is never typed on an
  origin other than its own, into a URL, a shell command or a file.

### Tick B: "Allow administrator commands in this session"

- **What cannot be done, and will not be tried:** Windows shows its "Do you want to allow"
  prompt on a separate protected desktop that no ordinary program can see or click. A way
  around that would be a way around it for every piece of malware too. cuse does not click,
  hide or avoid that prompt.
- **What the tick gives instead:** the first time a step needs administrator rights, cuse
  starts its own helper and Windows asks **once**; the person clicks Yes. The helper then
  runs administrator commands for this session without further prompts.
- **The helper:** a fixed program in the install folder (never from the working folder);
  it takes commands only from the cuse process that started it, over a pipe only this user
  can open, with a random token; it ends with the session, after ten idle minutes, or at
  thirty minutes, whichever is first; it has no network listener.
- **Every administrator command still goes through the gate.** The hard-deny table applies
  unchanged (formatting a disk, the credential stores, and the rest). A command is run
  without asking only when the request's own words ask for what it does (the checker's goal
  question, as for other kinds); otherwise it is asked, even with the tick on. Each command
  is shown live in the terminal block with a shield mark.
- **Said plainly:** an administrator helper that a model can drive is the most dangerous
  thing in the harness. A page or a file that fools the model could then change the system.
  That is why it is its own tick, is never on by default, cannot be reached by anything but
  the main agent of a visible session, and still asks whenever the request did not ask.
- `CLAUDE.md`'s rule "the harness never elevates" becomes: "elevates only through the
  session's helper, after the owner's own click on the Windows prompt".

### Done when

- A sign-in on a fixture site with a vault entry: the password is in no message, log, event
  or screenshot (searched for); the same entry on a look-alike host, an http page, or a frame
  of another origin types nothing.
- A generator code is accepted by a fixture; a mailed code is read only inside its limits.
- With the tick off, and in headless, scheduled, remote and sub-agent runs, every one of the
  above is refused or handed over as today.
- The helper runs a harmless administrator command after one prompt, refuses a hard-denied
  one, refuses a caller without the token, and is gone when the session ends.

## Order

1. Section 1 (new code, little overlap with the rest).
2. Section 2; the lead writes the journal.
3. Section 3, after 2 (both change the loop).
4. Section 4; the lead writes `sign_in`'s checks and the vault, and reviews the helper.
