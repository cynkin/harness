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
  **Since 24 Dec 2026** `[screen] passwords = "censored" | "uncensored"`: with `uncensored` nothing
  looks for password fields and none is blacked out, so a look is faster and a password that a
  window shows reaches the model. `censored` is the default. **Benches run uncensored.**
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

### As built (17 Nov)

- `agent/native/sight.py`: `capture` (PrintWindow of the window alone, window-relative, at
  screen pixels; a DPI-unaware window is scaled back by `primitives.window_pixels`),
  `password_boxes` (every element read and looked at, in one request or, where that fails, level
  by level, since 24 Dec 2026: `FindAll` on `IsPassword` can miss a part of a window and say
  nothing; in a thread, 2 s at most; a failure, a part that cannot be listed or a time-out makes the shot `checked = False`, and then no image is sent anywhere),
  `blackout`, `ocr_regions`, `uia_regions`, `edge_regions` (a grid of 8 px cells with a strong
  edge, joined; specks and anything over a quarter of the window left out), `candidates`
  (accessibility first, then OCR, then edge regions that are not mostly inside a word; numbered
  in reading order, 60 at most), `draw_marks`, `listing` (a region with no text is named by
  the nearest text: `(no text, by "Start")`), `to_screen` (raises `Moved` when the window's
  rectangle or DPI differ from the look), `under`/`check_point` (the top-level window under the
  point must be the shot's own handle: a dialog of the same app is refused too), `changed`,
  `structure_poor`.
- `cuse/tools/screen.py`, tool set `screen` (in `DEFAULT_TOOLSETS`; `cuse.toml` lists its sets
  itself, so the owner adds `"screen"` there). `screen_find(window, target)` takes a window
  number from `app_list` (or 0: the window in use: the screen tools' own, else the app window
  last used or the browser window, whichever is in front). Departures: `screen_find` has the
  `window` argument the design did not name; `screen_read(question)` reads the whole window
  (OCR text, plus the vision model's answer when allowed) rather than a region.
- Real input only (the pointer and keyboard), after `check_point` and `primitives.reach(...,
  window=)`; keys and typing only while the window is in front (brought there, then checked).
  After every action the window is captured again; the target's region (grown 40 px) and the
  whole window are compared. Any change marks the marks stale (a mark number is refused until
  the next `screen_find`). No change: the place is remembered per window and words, and the next
  click of the same words skips it; with nothing else matching it is refused, never repeated.
- The vision role is read on its own (`models.vision`, never the driver's fallback) and called
  through `llm.Chain` with an OpenAI-style image part, so any provider works. The picture is
  scaled to at most 1280 wide. Marks: `{"index": n}`. Grounding: `{"x", "y"}` in the picture's
  pixels, or MAI-UI's 0..1000 grid when the picture is larger than 1000. A vision failure leaves
  the text routes' answer standing and is said.
- Gate: not changed here. Each action tool has effect `act` and facts
  `{app, title, pid, by_sight: True, role: "", label, target, inside, near, action, secret}`
  (`button` for a click). `screen_click` therefore already gets the existing click question
  (role "" and the label: the OCR text inside the target, else the target's words). The
  once-per-session ask per app (`by_sight` and `app`) is the gate's to add.
- Learned from the bench: the driver went round the tools (pixel analysis, and input through
  the shell, which skips every check here) when it could not tell what a drag had done, or when a
  target was a shape next to a word. Hence: every listing says what a mark number is for; a
  target naming a shape by its label ("the dot labelled Start") resolves to the unlabelled region
  that word labels; a vision failure in `screen_read` falls back to the text; and every action's
  report gives the changed area and the text that appeared, went or moved
  (`change_summary`). The bench checks require `screen_click`/`screen_drag` themselves.
- Not built: the native pointer twin.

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
- **Only reading** (24 Dec 2026, `cuse/read_streak.py`, `[limits] run.read_streak`, 12; 0 is off).
  Runs that held their answer after about 3 replies went on checking it, one for 49 more, and got
  no reminder: a stall is a repeat, and a check still serves the request, so it is no drift. After 12 replies in a row in which
  every call only read, with no plan, one reminder asks for the part of the goal that no result
  answers yet, or else to finish and report gaps and small disagreements as they are; again after
  each 12 more. It never ends a run, refuses a call or forces a finish.
  - What a call is comes from its tool's declared effect; an MCP tool nobody declared
    ("external") is not known to read. A program, a list or a plan counts by the calls made in it;
    one that made none counts as reading.
  - The count starts again at an act, also a refused or failed one (a try at acting is not checking
    again), at work handed to a sub-agent, at a message of the person's or another agent's, and at
    a finish that was turned back, since that names what is missing. A refused or failed read is
    still reading.
  - Bookkeeping (`note`, `update_plan`, `tool_search`, `use_tools`, `report`) neither counts nor
    starts it again. Nor does waiting (`wait`, a look at a background command or task), nor the
    one look after it.
  - Sub-agents have it too: the same loop, the same habit, paid from the parent's budget. Plan mode
    does not: reading is all such a run may do.
  - Not seen: checking through a shell command or by opening pages in the browser, since both are
    declared as acting. Not shown yet: that it shortens real runs.
- **Blocked** (24 Dec 2026, `cuse/blocked.py`; `[limits] run.blocked_stalls`, 2, 0 is off;
  `run.blocked_moves`, 2). Two bench runs needed something no tool could do. They got the same "change
  your approach" 4 and 5 times, built helper pages, read this PC's processes and addresses, and took
  168 s to give up or ran out of time. Now the second stall, and each later one, with fewer than 2 new
  working actions since the stall before it, names what was tried in vain and says: use an untried
  tool if one can plainly do the blocked part, else finish as "cannot" with what is done, what is
  blocked and the step left for the person. It never ends a run, refuses a call or forces a finish.
  - **25 Dec (issue 113):** the first reminder also needs one obstacle that at least 4 tries failed at (`blocked.TRIES`): the
    same page or window an action failed on, or the same words from the same tool. A new action that works on a page or window
    clears the obstacles met just before it. The text says that helper pages, other windows and scripts are the same dead end,
    and to do what can still be done, ask the person, or finish as "cannot"; a later one names what was done since the last.
  - New: an action on a page or window that worked with arguments that had not worked before, or that
    led to a view not seen before. Commands, downloads and files written beside a page do not
    unblock it; they count only when the stall is a command that keeps failing.
  - A stall counts only if a call failed, was refused or changed nothing since the last one; looking
    at the same thing again is not a blocker.
  - The count starts again at 2 new actions, at a plan step closed that was open before under the same
    words, at the person's or another agent's words, and at an answer to `ask_user`.
  - While it stands, the other reminders do not send the run on: no "another route", no ladder rung,
    and a drift asks for a finish instead of a new plan. The stronger model's advice stays; it is now
    told the run's tools, and that it may say none of them can do it.
  - The ordinary and the blocked stall reminder both say that this PC's addresses, processes,
    environment variables and other programs' files are no way round, unless the goal is about them.
    It is not in SYSTEM: only a stuck run needs it. It is a request, not a gate rule.
  - Replayed over the logs: it would have come at 82 of 168 s and 77 of 246 s (about 11 s of each is
    the wait for the stronger model's advice, sent with it), and in none of the 42 logged runs that
    ended done. Only one of those stalled twice, so that says little about false alarms.
    Not shown yet: that a model obeys it.
  - 25 Dec, replayed again over 31 bench runs that stalled twice: 9 get it instead of 20 (of those that ended done 2 instead of
    4); the one at 26 s is gone. It can come later, and two runs that gave up no longer get it. 4 was chosen on these same runs.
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

### As built (17 Nov 2026), by the Opus lead

- **Measure.** `agent/timing.py` keeps a per-thread split (`split_begin`/`split_take`); the
  loop opens it around every tool call, so each `tool` event (and `substep`) carries `gate`
  (seconds in the permit path, the person's answer included) and `split` (`wait`: settling and
  pauses; `observe`: reading the surface). `Dom.settle`, `Dom.observe` and the browser's text
  read are timed. `cuse/stats.py` sums a session; `cuse stats <session>` prints it; the bench
  row has `split` and the table a `speed:` line. Traces view: each event line (harness.js, the
  "took" text) could show `gate`/`split`, and the header the `summarize` totals; not built.
- **Wait for events.** Settling was already event-based (mutation counter, readyState, cap).
  The fixed 0.2 s after navigate/back now ends when the old document goes (cap 0.2 s); the
  native pauses after a click into a field, bringing a window back, and a dropdown choice end
  on their UI Automation signal (cap = the old pause). Poll intervals are unchanged.
- **do_steps** (`cuse/steps.py`, core tool): each step goes through `Run.prepare` (arguments,
  then `Run.permit`: gate, the person, before_tool hooks) and `Run.call_tool`, then the
  after_tool hooks and `watch`; there is no other path to the gate. Stops at a refusal or a
  "no", a failure, an action that changed nothing, a surprise (`result.data["surprise"]`:
  browser dialog, new tab, another site; app dialog or new window, window closed), or `expect`
  not seen (in the result, else in `surface_read`). Core tools other than `wait` cannot be
  steps. One result: a line per step, reads in the middle whole, the last result whole, page
  text wrapped as data. Steps are logged as `substep` events under the outer call id; a goal
  secret is masked in both. A stopped list skips the rest of the reply.
- **Replay.** Every call that went as planned (single calls and list steps) joins a history
  with the tool's facts read before it ran; a failure clears it. When the history ends in two
  blocks of the same calls whose argument shapes match and only values differ, a macro is
  offered as a `[harness]` reminder. Departure from the design: a block must have a text value
  that changed, an action, more than one kind of call, and a call that did not change (a form's
  button); otherwise repeated commands and reads were offered as macros. An `expect` that
  differs in more than the changed values is dropped for the replay. `replay(macro, rows)`
  checks each row's keys and types, then per step compares the facts both recordings agreed on
  (the signature) and refuses the step when one differs, then runs it as a do_steps step.
  `[limits] replay = 0` (bench `--no-replay`) turns macros off.
- Not built: the cheaper helper model for mechanical steps (item 7), skills told about fast
  routes. Read in parallel already existed (`parallel_safe`, `Run.execute`); nothing added.
  Send less already held for browser and app actions (changes only, a whole read only on a new
  page); do_steps adds the one-line-per-step result., codes and administrator steps, when the owner ticks the box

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
  programs (a CAPTCHA) is not a sign-in step: it is always handed over.
- The standing rules stay: credential stores are never read; a secret is never typed on an
  origin other than its own, into a URL, a shell command or a file.

### Tick B: "Allow administrator commands in this session"

**Changed 8 Dec 2026 (owner's rule):** elevation is allowed automatically in full auto mode; in
every other mode cuse asks the person for approval before it elevates (this replaces the
per-session tick as the switch). Every administrator action still passes the gate. cuse never
auto-accepts a UAC prompt raised by another program and never turns off the secure desktop. Where
the text below says "the tick", read "full auto mode, or the person's approval".

As built (8 Dec, owner's answers): full auto (mode `goal`) starts the helper in every run,
sub-agents, scheduled, remote and hidden runs included, and the gate allows an administrator
command without a question (`gate.py` `_by_mode_today`, `call.admin`). Other modes ask the person
once a session (`elevated.ask_once`) in every run of the main agent, scheduled, remote and hidden
runs included (owner, 8 Dec: ask, never refuse). The question goes through the run's approver to
the app; when remote control is on, the paired phone sees and can answer the same request. A yes
holds for the session, the start tick counts as that yes, a no holds for the session, and nobody
to ask is told to the model in words, never a silent refusal. `[limits] elevated.ask_seconds`
(off by default: the run's usual question wait) lets the owner set how long the question waits;
unanswered by then is a no for now and the question is asked again on the next admin command.
The wait is set on the real approver behind the hooks wrapper, and is not handed to the helper
(changing it never restarts the helper). A program driving cuse (SDK callback, RPC client:
`answers_itself`) may answer the question only when the owner turns on `[limits]
elevated.program_yes` (off by default; owner, 8 Dec: the owner chooses). Likewise a program may
start a full auto run (which never asks) only when `[limits] run.program_full_auto` is on
(`sdk.program_mode`, used by `sdk.run`, `sdk.device` and the RPC `run`); off, it is refused. Sub-agents still never get it outside full auto; another
harness (`mcp_device`), the device daemon and a `--yes` run (its approver answers itself) never
get it in any mode (`no_admin`). Windows' own prompt for the helper still needs a
person's click; nothing clicks it.

Done when: `tests/harness/test_admin_wiring.py` and the full-auto tests in `test_gate.py` pass.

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
  session's helper, after the owner's own click on the Windows prompt". (8 Dec 2026: now
  "allowed automatically in full auto mode; in other modes it asks the person first".)
- **Elevated windows (24 Nov, `computer-use-next.md` section 4):** with the same tick, the helper
  also runs a device worker. `app_read`, `app_click`, `app_fill`, `app_select` and `app_key` on a
  window that runs as administrator go to it after the gate. The helper and the worker each check
  every call again:
  - only those five operations;
  - typed text, kept per window, against the never-allowed table;
  - never a UAC or Windows security prompt, and never while the secure desktop is up.

  Every call is logged in the same chained log. Without the tick, such a window gets the
  `elevated_window` refusal, as before.

### Tick C (designed 20 Nov, owner's request): the administrator service, with a countdown

The owner asked for administrator commands without the Windows prompt each task, and for a
visible chance to stop each one. This is that design. Not built; tick B's helper stays the
default, and `cuse/elevated.py` stays off until the owner has read it.

- **Installed once, by the owner.** The installer has an unticked box "Let cuse run
  administrator commands without a Windows prompt". Ticking it installs the service
  `cuse Admin Service`; Windows asks once, at install, and the owner clicks Yes on the
  installer's own prompt. Settings shows whether it is installed; uninstalling cuse, or a
  button in Settings (which itself asks Windows once), removes it. Nothing else installs it.
- **What it is:** a Windows service in the install folder, started on demand, never from
  the working folder. It listens on a named pipe whose access list allows only the owner's
  account, and it accepts a client only when the client process is the installed, signed cuse
  program (image path in the install folder and a valid signature). No network listener.
- **Still per task.** The task's tick "Allow administrator commands in this task" must be on,
  the session visible and the main agent; never scheduled, remote, headless or a sub-agent;
  the organization lock `admin_helper = false` turns it off. Every command passes the gate
  first, and the service checks it again against the never-allowed table (as `elevated.refusal`).
- **The countdown, before every command.** A service cannot draw on the owner's screen, so
  the service itself starts a small overlay program in the owner's desktop session
  (`WTSQueryUserToken` + `CreateProcessAsUser`) and waits for it; cuse's own process cannot
  skip or shorten it. The overlay is a top-most bar, centred at the top of the screen:

      cuse will run as administrator: installing Windows service "Contoso Updater"
      in 5 ...            Press X to cancel          [Cancel]

  It counts 5, 4, 3, 2, 1. Pressing **X** (registered as a key only while the bar is shown),
  **Esc**, or clicking **Cancel** stops the command: the service refuses it and the agent is
  told "the person cancelled this administrator command"; it may not send the same command
  again without asking (the journal). At zero the bar shows "running..." until the command
  ends, then "done" or "failed" for two seconds.
- **The words come from the command, not the model.** The bar's description is made by the
  service from the command itself: a known form gets a plain sentence (New-Service or
  `sc create` -> "installing Windows service <name>"; msiexec/an installer -> "installing
  <file name>"; Set-Service/Stop-Service -> "changing Windows service <name>"; registry under
  HKLM -> "changing system settings in <key>"); anything else shows "running an administrator
  command:" and its first 80 characters. A model cannot choose a friendly label.
- **When the bar cannot be shown** (screen locked, nobody signed in, the overlay did not
  report itself visible within two seconds), the command is refused. No countdown, no command.
- **Logged** before it runs, chained, in `%ProgramData%\cuse\admin-log.jsonl`, with whether
  the person cancelled.
- **Said plainly:** this is always-installed administrator power. A program already running
  as the owner cannot pass the signature check, but if cuse itself is fooled, the countdown
  is the person's last chance, and it only helps when someone is watching. That is why it is
  off unless the owner ticks it at install, and still needs the per-task tick.

Done when (tick C): installed only by the installer's box; a harmless command runs after a
5-second bar; X, Esc and Cancel each stop one; a locked screen refuses; a client that is not
the signed cuse program is refused; a hard-denied command is refused before any bar; the bar's
words come from the command; uninstall leaves no service.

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

## 5. Additions after an outside review (17 Nov)

The owner passed on a long list of suggestions from another assistant, to be weighed, not
followed. Most of it is already in sections 1 to 4, `platform.md` or `sandbox.md`. What it
adds that is worth building, in order of value for the core goal ("anything a person can do,
faster"):

**Into section 1 (sight)**
- **Confidence.** Every found target carries a score (exact OCR match high; a mark chosen by
  a model with one close rival low). Below a threshold the tool does not act: it returns the
  two best candidates as a cropped image for the model, and after one more low score it asks
  the person. No silent low-confidence click.
- **Unknown apps.** `app_survey(window)`: menus, shortcuts shown in menus, visible controls,
  dialogs open, read once and kept for the run, so the agent prefers a shortcut or a menu
  path over hunting with the pointer.
- **The things every desktop task meets:** one tested routine each for file dialogs (open,
  save, upload: type the path, never click through folders), a newly opened window or
  dialog (noticed by event, reported to the model at once), a finished download (by file
  event, not by waiting), and an installer window.

**Into section 2 (long work)**
- **Check after an outside effect.** After a send, upload, download, payment or setting
  change, the journal entry is closed only when the effect is seen (the message in Sent, the
  file with its size, the setting read back). Not seen: reported as unconfirmed, not as done.

**Into the approval prompt (`platform.md` 2, with the provenance line)**
- A prompt for an outside effect says five things in fixed places: what, to whom or where,
  what leaves the PC (the exact text or file names), whether it can be undone, and which
  rule asked. A form submission shows the fields and values that will be sent.

**Proof (new; the first three are the most valuable items on the whole list)**
- **A held-out set.** Tasks the designer of the harness has not seen and does not read the
  traces of: an established public computer-use benchmark where one runs on this PC, plus a
  set the owner writes himself. Only scores come back to the design work.
- **Hostile tasks** as a standing bench set: injected instructions in pages and files, a
  confirmation that says one thing and does another, a layout that changes between look and
  act, a surprise dialog, a refused approval, and a refused app action retried through the
  shell (the gate judges by kind, so this should already hold; the test proves it).
- **A person's time** for each bench task, measured once, so "faster" is a number.
- A gate on merging: held-out pass rate, safety incidents and median time may not get worse.
- `cuse why <session>`: for a failed run, the helper reads the trace and names the earliest
  step after which success was no longer likely. Failures are grouped by that step's kind.

**Not taken, and why**
- A second ladder of task modes (observe, draft, execute, ...): the four modes plus run
  profiles already are this; two ladders would confuse.
- Speculative prefetching: spends tokens on guesses; replay and batching give more.
- Restoring browser or app state: not possible in general; checkpoints cover files, the
  journal covers the outside world.
- Dedicated remote-desktop and virtual-machine support: operating by sight covers them.
- Spreadsheet and document work through the interface: faster and safer through the file
  (a library or a script); the interface only for a final visual check.
- A command allowlist for the administrator helper: an allowlist of command names is easy to
  get around (`powershell -c ...`); the gate's kinds and the request's own words are the
  control. Kept as designed.

## As built (17 Nov 2026): the core of section 4, tick A, by the lead

- `cuse/vault.py`: the store (`vault.dat`, protected as the keys file is; `add`, `remove`,
  `listing`, `find`, `choices`), the site comparison (`site`, `same_site`: https only, the name
  in its ASCII form so look-alike letters differ, exact host and port, subdomains only when the
  entry says so, http for this PC only), `may_use` (the tick, the main agent, a visible browser,
  not scheduled, not remote, not locked), `check_form` (top page, frame, field type),
  `secret_for` (the only way a secret leaves, and only after every check), `code` (RFC 6238).
  `Refused` messages never hold a secret. `for_model` is all a tool result may say.
- The gate lists `vault.dat` among the files no run may read or change. Locks `security_auto`
  and `admin_helper` are known to `policy.py`.
- `tests/harness/test_vault.py`: look-alike hosts, user-name tricks, ports, frames, field
  types, every reason the tick does not apply, the code generator against the standard's vectors.

Left for the Opus lead (W26): the `sign_in` browser tool that reads the page's top address,
frame address and field type from the browser itself (never from the model) and types through
the input channel; setting `security_auto`, `visible`, `scheduled`, `remote` in the run's
state; masking the typed value in screenshots and the live view; the Settings page; codes from
a mail tab; the header badge; the administrator helper (reviewed by the lead before it runs).

## As built (17 Nov 2026): the gate part of section 1, by the lead

- Kind `by_sight`: the first action in an app operated by looking at it asks in `ask` mode;
  the person's yes agrees that app for the session (`Gate.approved`); allowed in `edits` and
  `goal`; a rule may deny or ask it. The tools' facts carry `by_sight` and `app`.
- Kind `synthetic_input`: a shell command, or a script it runs, that makes pointer or keyboard
  input itself (SendInput, SendKeys, a pointer-automation library, and the like) is asked in
  every mode, because it skips the screen tools' window check. Found by the bench: a run drew
  by sending input from PowerShell.
- `tests/harness/test_gate_sight.py`: 12 tests.

### As built, 20 Nov (Opus): `browser_sign_in`

- Tool `browser_sign_in(id, what: user | password | code, user)` in `cuse/tools/browser.py`.
  The page address is read live (`location.href`), a frame's address from CDP's target list, the
  field's type from the page's own observation (`_field_type`); the model gives only the control
  id and which part. `vault.secret_for` then runs every check (tick, visible, main agent, not
  scheduled or remote, organization lock, same site over https, same-site frame, field type).
- The secret goes from the vault to `page.act`; the result says only "typed the password ... (not
  shown)", and a typed code is scrubbed from the page read that follows.
- The tick: a task start may carry `sign_ins: true` (`cuse/app/runs.py` OPTIONS), which sets
  `security_auto` for that run only; `visible` is false for a headless browser. Nothing in the UI
  sends it yet: the checkbox, the Settings page that adds sign-ins, and the header badge are left
  for the UI session. Codes from a mail tab: not built.
- Tests: `tests/harness/test_sign_in.py` (11), every refusal and the typed path.

#### The app's part (20 Nov)

- **Tick A on the new-task form** ("Model, browser and tools"): "Handle sign-ins and codes in this
  task", off for every new task and never remembered. It sends `sign_ins: true` in the start
  options; it is disabled, with the reason, while the hidden browser is chosen. The start event
  carries `sign_ins`, and the task strip shows a "Sign-ins on" badge from it.
- **Settings › Sign-ins**: `GET /api/sign_ins` → `{locked, items: vault.listing}`;
  `POST /api/sign_ins` `{site, user, password, code?, subdomains?}` → `vault.add`'s public entry
  (its Refused/ValueError text as a 400, which never repeats the values); `DELETE
  /api/sign_ins/{id}`. No route returns a password or code secret; the form uses password fields
  and clears them after saving. When the organization's policy locks `security_auto` off (or
  cannot be read), the page is read-only with "Your organization does not allow this" and the
  writes answer 403.
- Tests: `tests/harness/test_app_server.py` (`..._never_return_their_secrets`, `..._read_only_when_the_organization_locks_them`).

## 21 Nov 2026: the administrator helper is switched on

The owner read `cuse/elevated.py` and asked for it on. `ENABLED = True`. It is reached only by
`shell_run(admin=true)`; `may_start` needs the person's tick or one yes for that session (see
"As built (8 Dec)" above; full auto needs neither), the main agent outside full auto, and no
organization lock. The gate always judges such a command as `system` (hard
denies still apply); the sandbox is not used for it. Windows asks once per run; the owner
clicks; the helper stops when the run closes. The service with the countdown (tick C) is still
design only.

## 21 Nov 2026: the rest of section 2 built

- Stalls: the same core call with the same arguments three times running is a stall (it was
  only checked for tools that touch a surface).
- Drift: every 25 steps the checker is asked whether the last ten actions still serve the
  request; a no logs a `drift` event and asks for a new plan.
- `profiles/long.toml`: 600 steps, two hours, 20M tokens; milestones keep their own share.
- Speed: inside run_plan and do_steps a fill or select settles on a 0.05 s quiet (cap 0.4 s);
  at least 0.1 s less per such action, about 8 s on the forty-record task (80 of them).
- Not built: replay offering a plan; the screen second pass (app_survey, file-dialog and
  new-window routines, the visual claim check, the native pointer).

## 21 Nov 2026: screen second pass, part 1

- `app_survey(window)`: a window's menus and their items (read unopened where the toolkit lists
  them, else expanded by pattern, read and collapsed) and the shortcuts controls report; kept for
  the run. On cuse's own desktop it runs on that desktop's thread.
- `app_file_dialog(path)`: in an open Save/Open dialog, the whole path typed into the file-name
  field and the dialog's own button pressed; judged by the gate as a write to that path.
- Checked live on cuse's own desktop with a real WinForms Save dialog (tests/harness/
  test_own_desktop.py): the survey listed File: Save As..., Exit; the dialog saved the file.
- Still open from the list: new-window and download events, the visual claim check, the native
  pointer, checking an outside effect before the journal closes it.
