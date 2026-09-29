# The cuse panel: a window that is always on screen

28 Sept 2026. The owner's ask: instead of following a run in the terminal,
switching to the terminal to answer it, and hearing a beep when it needs him, one
window always on screen with the run's log, what it is doing now, its budgets,
and his yes for consequential actions; and one place to say which actions are
consequential and which are safe.

## The problem the design has to solve

cuse drives the person's own screen. Any window cuse puts up competes for
space with the very app it is working in, can be read by it as "the window in
front", can be photographed into a vision model's screenshot, and can sit on
top of the control it is about to click. So the panel is designed around four
constraints before any looks:

1. **Small by default.** A 360x64 capsule in the bottom-right corner. It grows
   only when the person opens it, or when the run needs them.
2. **Never in the agent's way.**
   - Windows leaves it out of every screen capture (`SetWindowDisplayAffinity`,
     `WDA_EXCLUDEFROMCAPTURE`), so MAI-UI and OCR never see it.
   - `surface.front()` and the list of open apps skip it by its title, so a
     run never works in it or switches to it.
   - Before a real click, `primitives.reach` moves it to the other side of the
     screen if the point is under it (`panel.avoid`).
3. **Never steals the keyboard.** A question does not take the focus: the
   panel grows and glows, and the person clicks it when ready. Their click
   activates it; when they answer, focus goes back to the window they were in.
4. **Optional and failure-proof.** No pywebview, `--no-panel`, a closed panel,
   or a bench (`UNATTENDED`): every question goes to the terminal as before.

## How it is built (the teachable part)

```
 demo.py (the run)                              python -m agent.panel (its own process)
 ─────────────────                              ──────────────────────────────────────
 engine_graph / planner / shell                 server.py  127.0.0.1, random token
   │  stdout tee ── log lines ──┐                  │  POST /events   events in
   │  panel.now / stats / plan ─┼── HTTP ────────► │  GET  /stream   SSE out to the page
   │  interrupt ─► panel.ask ───┘                  │  POST /ask  GET /answer (long-poll)
   │                ▲                              │  POST /reply    the person's answer
   │                └──── answer ◄──────────────── │  GET/POST /policy  approvals
   │  stop_asked() ◄── "stop" in every reply ◄──── │  POST /stop
 policy.toml ◄──────────────── edited by ───────── window.py  pywebview (WebView2), topmost
```

- **The seam is the interrupt.** LangGraph already pauses the run on a
  question (`interrupt()` in `engine_graph`) and resumes it with an answer; the
  terminal was only the thing that answered. The panel answers the same
  requests (`approval`, `choice`, `question`, `handover`, plus `secret` for a
  password), so the engine's decisions do not change at all.
- **The panel is its own process** and outlives a run: it hosts the server, and
  runs connect to it (`runs/panel.json` holds its port and token). A run that
  finds no panel starts one. Between runs it shows the last run's result.
- **Events, not polling the engine.** The run pushes small JSON events from a
  background thread, so a slow or closed panel never slows a run. The page
  receives them over Server-Sent Events.
- **The log is the terminal's own lines** (stdout teed), so nothing printed is
  lost and no second logging path can drift. Structured events add what a line
  cannot: the current action, the plan's steps, the budgets.
- **Two tokens guard the endpoints.** Any web page in the person's browser can
  send a request to 127.0.0.1, and the command-line agent can read
  `runs/panel.json`. So the run's token (in that file) can post events and
  questions and wait for answers, but only the page's token (given to the
  window alone, never written down) can answer, press Stop or edit the policy.
  A run giving up on a question (a browser's auto-yes) gets no answer from it,
  only its own time-out default.

## Can the agent see or use the panel? No, on purpose (28 Sept)

The panel is where the person says yes. If the agent could read it, a page's
text or a model's slip could steer it to its own Allow button, and the one
check that is the person's would be the agent's. So:

| Way in | Closed by |
|---|---|
| a screenshot (MAI-UI, OCR) | WDA_EXCLUDEFROMCAPTURE on the panel and the lit edges |
| the window in front, the open apps | `surface.front()` and `_top_windows()` skip "cuse panel" and "cuse edge" |
| a real click on it | `primitives.reach` moves it first (`panel.avoid`); the edges are click-through |
| the keyboard | it never takes the focus unasked, and gives it back after an answer |
| the shell agent over HTTP | the run's token cannot answer; the page's is never on disk |

The cost: the vision model never sees what the panel covers from the person,
so a real click under it moves it first rather than trusting the picture.

## Lit screen edges (28 Sept)

Like Claude's computer use, the screen's four edges glow while cuse works
(mint by default) and pulse while it waits for the person (amber). Four thin
layered windows in the panel's process (`agent/panel/edge.py`), per-pixel
alpha, click-through, left out of captures, driven by the same events: a run
starts or goes on (working), a question or a notice (waiting), the end (off).

Every monitor gets its four, sized in real pixels at its own scaling (22 px at
100%), and the monitors are read again each second, so a docked laptop, a new
monitor or a changed scaling is lit edge to edge within a second.

Motion: a brighter, paler, thicker band runs clockwise round each screen,
continuous across the corners (a whole number of bands fits the perimeter, so
there is no seam). It is cheap by construction: each strip's bitmap is the
edge plus one band's length more, drawn once per colour; a frame only asks
`UpdateLayeredWindow` to show the bitmap from a new offset (`pptSrc`). Nothing
is computed per pixel per frame: about 1% of one core at 30 frames a second on
a 3200x2000 screen. While waiting the band slows and the whole edge pulses.
"Even glow" keeps the older breathing edge.

## Display settings (28 Sept)

The Display tab: text size (the whole panel zooms, and its window with it),
console width and height, fixed in a chosen corner or draggable by its top
bar, the edges on or off and their two colours. Kept in the panel's own
storage (`runs/panel-webview`): they are the viewer's, not a run's.

## Approvals: what is risky, in one place

`policy.toml` gets an `[approval]` table: one line per kind of consequential
action, each set to one of four modes. The panel's **Approvals** tab edits the
same lines (the file stays the one source).

| mode | meaning |
|---|---|
| `allow` | go ahead unasked |
| `goal`  | go ahead when the goal says it in its own words ("send the email"); ask otherwise |
| `ask`   | always ask |
| `block` | never; the control is not even offered |

| kind | covers | default |
|---|---|---|
| `purchase` | buy, pay, purchase, checkout, place order | ask |
| `message` | send, submit, post, publish, confirm | goal |
| `delete` | delete, remove, overwrite, format; shell deletes and overwrites | ask |
| `account` | passwords, 2FA, sign out, reset, revoke, deactivate, disable | ask |
| `risky_apps` | opening an app on `[apps] ask_before_opening` | ask |
| `apps` | opening any other app | allow |
| `system` | shell: as administrator, scheduled tasks, closing programs | ask |
| `files` | shell: move, rename, copy, new files, start a program | goal |

"Sometimes I want launching apps to be not risky": `risky_apps = "allow"`, or
the panel's switch. The approval card also has "don't ask again for …", which
sets that kind to `allow` for the rest of the run and in the file.

The words stay editable (`[approval_words]`, per kind). What never becomes a
choice stays in code: no card number or one-time code is typed, no CAPTCHA is
worked, a local-only app is never sent anywhere, and the person's real folders
stay append-only for the command-line agent.

## Visual design

**Direction:** an instrument, not a dashboard. It sits over someone else's
app, so it is dark (it must read as "not the page" over white web pages), quiet
while things go well, and loud only in colour and motion when it needs the
person, which replaces the beep.

**Hierarchy**, what the eye should find in this order:

1. *State*: one orb and one word: Working, Needs you, Done, Stopped, Idle.
2. *Now*: the plan's step, and the action in large type: `CLICK "Search"`.
3. *Budgets*: steps, time, tokens as three thin meters with tabular numbers.
4. *History*: plan and activity log, in tabs, below the fold of the capsule.

**Sizes:** the capsule (state, the action as a ticker, a steps ring, the
clock) and the console, 384 wide (goal, Now card, budgets, tabs: Activity,
Plan, Approvals). A question opens the console with a decision sheet over the
tabs, and closes it again after the answer if it was a capsule before.

**Colour:** graphite surfaces (#0E1014, #151820, #1B1F29) with hairline
borders; one accent per state: mint #5EE6C0 working, amber #FFB547 needs you,
green #7BD88F done, coral #FF6B61 stopped or refused. The decision sheet is
tinted by risk, not by category: coral for purchase, delete, account and
system, amber for the rest. Colour is never the only signal; every state has
a word and an icon.

**Type:** Windows' own faces, offline and crisp with ClearType: Segoe UI
Variable for text (Display at 15px+), Cascadia Mono for the log and every
number (tabular). Labels are 10.5px caps with tracking.

**Motion** (all off under `prefers-reduced-motion`):

- The orb: a rotating arc while working; an amber ring pulsing outward while it
  needs you; a check that pops once when done.
- The Now line is a ticker: the old action slides up and out, the new one in.
- Log lines enter 6px below with a fade; the log sticks to the bottom unless
  the person scrolled up ("↓ latest" then appears).
- Meters ease to their new width; they turn amber at 75% and coral at 90%.
- The decision sheet springs up; the panel's edge breathes amber until
  answered; a browser's auto-yes shows its countdown as a draining ring.
- Plan steps draw their check mark when done.

**Interaction:** drag by the header; `Y`/`N`, `1`-`9`, `Enter` and `Esc` when
it has focus; Stop always one click away (it ends the run at its next input,
the same check as the corner stop).

## Where it acts, taking over, and steering (29 Sept)

**The corners.** Before each input the run sends the control's box on screen
(`engine.box_on_screen`: a web page's by where its viewport sits, a desktop
app's by UI Automation). The panel closes four corner brackets in on it, from
10 px out to 3 px out in 0.18 s, holds them 1.1 s and fades them: browser-use's
interaction highlight, which does the same inside the page. Here they are
windows like the edges (click-through, out of captures), so they work over any
app, and on web pages over CDP, where no pointer moves and nothing else shows
where a click went. A bright mint L over a dark halo reads on a white page and
a dark app alike. Four bitmaps drawn once per size; a frame moves them.

**Take over.** browser-use's pause and resume, with the person as the reason:
the hand button in the capsule (`H`). The run checks before every read and
every input, so nothing more is typed or clicked; it waits, not counting the
time, until Hand back, then reads the screen as new (what failed before is
tried again). The capsule turns violet, "Paused · You have control", with one
thing to press. The panel is felt within half a second (its events go at
least twice a second).

**Steering.** browser-use's add_new_task: a note joins the task and the agent
goes on. A box under the log. The run folds the note in at its next move: the
text model writes the goal again (a plan: its steps still to do), and Jev
decides from there. The note is the person's words; it never picks a move.

## Out of scope

A history of past runs, a light theme, answering from a
phone. Terminal typing (`commands.needs_yes`, the Windows Terminal route)
keeps its own always-ask rules.
