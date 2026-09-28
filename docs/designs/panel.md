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
- **A token guards every endpoint.** Any web page in the person's browser can
  send a request to 127.0.0.1; without the token, a page cuse visits could
  answer "yes" to its own purchase.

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

## Out of scope

Pause and resume, a history of past runs, a light theme, answering from a
phone. Terminal typing (`commands.needs_yes`, the Windows Terminal route)
keeps its own always-ask rules.
