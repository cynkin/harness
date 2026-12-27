# The island (25 Dec 2026)

The owner: "when the agent executes the task, an app island must be visible at the top of the screen. When I click Alt + X,
the app island expands into a text input box, where I can type. The delay between all of this process must be as low as
possible, giving a real time experience. All tasks will be started from either the app or the CLI." And: every task shows the
island; the real mouse is only for non-headless tasks; the person chooses headless or non-headless.

## The rule that shapes everything

The island never waits for cuse. It is its own program, already on screen, and owns Alt+X: it opens its box and takes keys on its
own, and tells cuse at the same moment. cuse never waits for the island either: with no island, a task runs as before.

## Where things stand

- `agent/presence.py` `Handover`: Alt+X toggles who has the PC; off by default (`[desktop] handover`); holds real input only,
  between actions. `hands()` reads GetLastInputInfo, so a nudged mouse counts. `primitives.person_input_at()` has hooks that
  count only the person's own presses and wheel.
- `docs/designs/steering.md`: a note sent `{"text", "now": true}` skips the reply's remaining actions.
- `Run.hold()` (`cuse/loop.py`): the app's Pause, at the top of a step and before a reply's tools. `_wait` drops a model call,
  but only for a stop, looking every 0.1 s.
- `cuse/tools/shell.py`: `_follow` waits for a command in the foreground; `Background` is one that runs on by itself.
- The floating approval belongs to the Tauri shell: a CLI task has no such window.

## Flow

1. A task starts, from the app, the CLI or a schedule: the island is there, top centre of the screen, until the last task ends.
2. Alt+X: the box is open with the caret in it, and every task is interrupted.
3. Enter sends the text to the task named in the box and hands the PC back. Empty: hands it back only.
4. Esc closes the box; the person keeps the PC. Alt+X opens it again.
5. The person clicks, types or scrolls while cuse is using the real mouse or keyboard: cuse is interrupted, the island says so
   and does not take the keyboard. Moving the mouse alone does nothing.

States: working, paused (box closed), box open, reading the change, needs you (an approval or question is open elsewhere), done,
failed. One island for all tasks; Tab in the box picks the task when there are several.

## The keys (26 Dec)

Alt+X above is the key as cuse ships; the person picks another in Settings, Workspace, Desktop, by pressing it.

- `[desktop] handover_key` ("alt+x") interrupts cuse and hands the PC back, on the island and without it. Settings tells the
  running app at once (`presence.rekey`, `island.use_key`); a pause stays as it is. The island gets `{"t": "key", "mods", "vk",
  "name"}` before the tasks, and again at each change; until then, or from an older cuse, it is Alt+X. With several cuses the last
  one to say a key wins. A cuse in a terminal reads a new key at its next start.
- `[desktop] browser_takeover` ("ctrl+alt+pause") takes over the run's browser in the app and hands it back (`internal notes`).
- Both: Ctrl, Alt or Win with a letter, a digit, F1 to F12, Pause, Scroll Lock or Esc. Settings refuses Shift alone with a letter
  or digit, what every program needs (`presence.NEEDED`), one key for both, and Alt+S for the first (the box's Stop command).
- Tests: `test_takeover_settings.py`, `test_key_field.py`, `test_takeover_key.py`, `test_island_key.py` (the built island).

## 1. Interrupt (`cuse/interrupt.py`, `cuse/loop.py`, `cuse/tools/shell.py`, `agent/`)

- `Interrupt`: `hit()` interrupts and holds the task, `resume()` lets it go on, `held` says which, `hits` counts them.
  In `ctx.state["interrupt"]`, one per task, shared with its sub-agents. It is not a stop: the task never ends because of it.
- A model call under way is dropped at once (an event, not a 0.1 s look) and is not counted as a retry or an error. After the
  resume the model is asked again, with the change in its history.
- A reply already received: its remaining actions are skipped (`prompts.STEERED`), as with a note sent now.
- Real input: checked between typed pieces, strokes of a drag, wheel notches and queued calls. What is held down is let go.
- A foreground shell command is never killed. Its call returns that it runs on in the background, with its id for
  `shell_output`; its output so far is kept.
- A `run_code` program is ended: at its next call, or within 50 ms when it calls nothing. The model is told that the person
  took the PC (issue 147).
- Held time is not run time, as with Pause.
- While the person has the PC nothing is read, posted or pressed in any window either (`stop.refuse`), not only real input.
- A finish that was being checked does not end the task: the change is read first.
- A sub-agent the run waits for ends early with what it has when a change came, so that the run reads it; one in the
  background goes on.

## 2. Hand-back

- The change goes into the inbox before the resume, always as `now`. It is the first thing the next model call reads.
- Real input after a hand-back is refused until the task has looked again (`presence.handed_back_since`).

## 3. The island (`island/`, C#, .NET 10; `cuse/island.py`)

- C# because this PC has the .NET SDK and no Rust or Visual C++. One process for the person's session, started by the first
  cuse that needs it, gone 5 s after the last one leaves.
- A named pipe, one JSON object a line. cuse to island: `{"t":"task","id","title","state","now"}`, `{"t":"gone","id"}`.
  Island to cuse: `{"t":"interrupt"}` (may repeat), `{"t":"change","id","text"}`, `{"t":"resume"}`, `{"t":"stop_command","id"}`.
  cuse refuses with `{"t":"refused","id","why"}`: `ended` (that task is over) or `unseen` (no real press); id "" for a hand-back.
- A change that was not taken stays 120 s, with the island and Alt+X, so its words are never lost.
- On by default since 26 Dec, once issue 144 was fixed: `[island] use = "off"` in the home file turns it off; a project file cannot.
- `cuse/island.py` starts it, keeps the pipe on a thread of its own, and never raises into a task or holds one up.
- Never activated until Alt+X. The window that was in front gets the keyboard back when the box closes.
- Alt+X owned by another program: the island says so and its box opens by a click on it.
- The look is `docs/designs/island-ui.md`.

## 4. Headless or not

- Chosen for one task: New task > Task options > Where it works, or `--headless` / `--no-headless` (`Config.choose_headless`). Not
  chosen, everything is as `[browser] use` and the other settings say, as before.
- Headless: a headless browser, apps in the background, and no real key, click or move from any tool (`primitives.check_headless`,
  asked for each input by the task that sends it). Only Alt+X interrupts it.
- Not headless: visible windows on the person's own screen. In apps the real pointer clicks and the real keyboard presses keys and
  types up to 200 characters; longer text is put in at once. A click that cannot be made goes the usual way. The window stays
  in front and the pointer where it is.
- Not built: the real pointer in the browser. Pages are driven over CDP, with cuse's own drawn pointer.

## Safety

- The gate refuses a run that starts the island's program, changes the folder it is started from, or sets what loads code into a
  .NET program (`gate._island_shell`, issue 144). The island is a cuse window (`agent/native/own.py`): the agent never clicks, types into or
  reads it, and it is left out of screen captures.
- A change counts as the person's words only when cuse's own hooks saw a real (not injected) key press while that island's window
  was in front, and the pipe's other end is the island program cuse started or checked. Otherwise it is dropped and said.
- One press vouches once, for 0.3 s, and only for the message that follows it. An empty hand-back needs one too, except where
  cuse has no hooks to see any.
- Nothing typed in the box is logged before Enter.

## Not doing

Linux, the phone, voice, moving the island, showing the log in it.

## Build order

1. Sections 1 and 2 (Python). 2. Section 3, the program and its pipe. 3. The look. 4. Section 4. 5. The installers.

## Done when

- Interrupt during a model call: dropped within 50 ms, the task goes on after the resume and reads the change first.
- Interrupt during a reply's first action: the rest are skipped. During typing or a drag: it stops part-way and lets go.
- Interrupt during a shell command: the command lives on, its later output can be read.
- An empty hand-back adds no note. A nudged mouse interrupts nothing. Input from a program never counts as the person's.
- Two tasks in two processes (app and CLI) share one island; the change reaches the one named.
- The island killed mid-task, or never starting: the task finishes.
- Measured on this PC: Alt+X to box taking keys at most 50 ms, to input stopped at most 50 ms; Enter to request sent at most
  100 ms. The screen bench is no slower with the island on.
