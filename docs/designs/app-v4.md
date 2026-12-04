# App v4: "One black page" (3 Dec 2026)

The fourth pass at the desktop app. The owner rejected three earlier passes ("Whose turn",
"Calm desk", "Desk and ledger"). The aim this time is the standard of an Apple product: every
state designed, nothing unfinished, motion that feels physical. That is a standard, not a look.
Nothing here copies macOS, Claude Code or DeepSeek's harness.

Only `cuse/app/ui/**` changes, plus one Tauri window for the floating approval (section 7) and
one settings key for the saved layout (section 6). The gate, the API and the event stream are
untouched apart from that key.

## The rule that shapes everything

**Monochrome, and colour means state.** The page is true black. Text is white and greys. The
only colours in the app are amber (needs you) and red (stopped, failed). If something is
coloured, the person must act or must know something went wrong. Nothing is coloured for
decoration, not even the primary button (white).

## Why the earlier passes failed (so this one does not repeat them)

- The look was decided in a document and first judged after it was built. This time a static
  reference page is approved by the owner before any app code changes (build order, job 1).
- Nothing enforced the tokens. `app.css` has about 605 raw colour values and 12 themes, so each
  pass sat on top of the last. This time raw values outside `tokens.css` are refused by a hook
  (`.claude/hooks/ui_token_lint.py`) and the themes go.
- The inspector was arranged by where the data comes from (Details, Context, Technical, Raw
  events, Files, Plan, Branch). The owner uses two of them, and wants to arrange them himself.

## Where things stand

- Frame and nav: `views/nav.js`, `views/task.js` (header, tabs, composer dock), `views/home.js`.
- Panels: `views/technical.js`, `views/files.js`, `views/activity.js`, the context meter in
  `views/task.js` (`ctx-meter`, line ~790).
- A docking engine already exists: `ui/panes.js` (right and bottom docks, columns, tab groups,
  splitters, saved layout in browser storage, `MIN_MAIN = 360`). v4 extends it; it is not
  rewritten.
- The browser pane (`views/pane.js`, `docs/designs/browser-pane.md`) is a `position: fixed`
  overlay outside the docks, with its own inline CSS and raw colours.
- Styles: `app.css` (2,521 lines), `theme.js` (12 theme names).
- Mock data for every state: `ui/dev/mock_server.py` (finished, long, running, approval,
  question, failed runs; `PROCS` and `MOCK_TASKS` for background work).

## 1. Identity: tokens

All values live in one new file, `cuse/app/ui/tokens.css`. Every other file uses `var(--…)`.

### Colour (dark is the identity; light is a full peer, designed, not inverted)

| Token | Dark | Light | Use |
|---|---|---|---|
| `--bg` | `#000000` | `#ffffff` | page, sidebar |
| `--surface-1` | `#0b0b0b` | `#f7f7f7` | step groups, code |
| `--surface-2` | `#141414` | `#ffffff` | composer, modules, capsule |
| `--surface-3` | `#1c1c1c` | `#ffffff` | sheets, approval card |
| `--line` | `#1f1f1f` | `#ececec` | hairlines |
| `--line-strong` | `#2e2e2e` | `#d6d6d6` | focus edges, dividers that matter |
| `--text` | `#f2f2f2` | `#0a0a0a` | body |
| `--text-2` | `#a3a3a3` | `#5c5c5c` | secondary |
| `--text-3` | `#7a7a7a` | `#737373` | meta only (12 px and up; AA on bg) |
| `--primary` / `--on-primary` | `#ffffff` / `#000000` | `#0a0a0a` / `#ffffff` | the one main button |
| `--needs` | `#f0b04f` | `#9a5b00` | needs you (dot, rule, approval) |
| `--bad` | `#ff6b6b` | `#c0362c` | stopped, failed, refused |
| `--scrim` | `rgba(0,0,0,.55)` | `rgba(0,0,0,.25)` | dimming behind the approval |

Charts in the Cost module use a six-step grey ramp `--ramp-1..6` (from `--text` down to
`--line-strong`), never hues.

### Type

- `Segoe UI Variable Text` for everything; `Segoe UI Variable Display` for the large title.
- `Cascadia Mono` for the prompt glyph, step lines, commands, paths, numbers in modules.
- Scale (px / line height): 12/16 meta, 13/20 secondary and mono, 15/24 body, 17/24 module
  numbers, 22/28 section, 28/34 large title. Weights 400 and 600 only.
- Bahnschrift is removed. Numbers use `font-variant-numeric: tabular-nums`.

### Space and shape

- 4 px grid. Reading column max 720 px, min 560 px. Composer bottom gap 16 px.
- Radius: 6 px chips, 10 px composer and cards, 12 px sheets, 999 px capsule.
- Depth by surface step and hairline, never by heavy shadow. One shadow token,
  `--shadow-float`, for the capsule card and the floating overlay only.

### Motion (springs, as on iPhone and Mac)

- Springs are written as CSS `linear()` easings generated from stiffness and damping, so they
  run in WebView2 with no library. Three tokens with their durations:
  `--spring-snappy` (stiffness 400, damping 30, ~250 ms): hovers, chips, small moves.
  `--spring-smooth` (stiffness 260, damping 30, ~400 ms): panes, composer, title collapse.
  `--spring-bouncy` (stiffness 300, damping 20, ~500 ms, slight overshoot): the capsule only.
  A 20-line script, `ui/dev/springs.py`, prints the `linear()` points; its output is pasted
  into `tokens.css`.
- Every state change uses CSS transitions or the Web Animations API, never `@keyframes`, so a
  click mid-animation redirects it from where it is (interruptible). Keyframes are allowed
  only for loops (the breathing dot).
- Animate `transform` and `opacity` only. Layout moves use FLIP.
- `prefers-reduced-motion` and the app's own switch: springs become 120 ms fades.

## 2. Layout

```
+----------------+-------------------------------------------------------------+
| cuse      ⌘K   |  Ethernet or Wi-Fi?    ( ▣ ● Typing in Edge · step 4 )   ▦  |
|                |-------------------------------------------------------------|
| + New task     |                                     |                       |
|                |   / Choose for me based on my ...   |  Cost and context     |
| work           |                                     |  16.5k / 256k         |
| ● Choose for … |   › 8 steps · checked adapters      |  ███▇▆▅▃▁             |
| ○ Install DSH  |                                     |-----------------------|
|                |   Use Wi-Fi. This machine has no    |  Changes      2       |
| DSH            |   wired adapter, only ...           |  notes.md     new     |
| ○ On this PC   |                                     |                       |
|                |   16.5k tokens · ₹0.40 · 1m 7s      |                       |
|                |  ┌───────────────────────────────┐  |                       |
| ⚙ Owner       |  │ / Ask a follow-up   ask first ↑│  |                       |
+----------------+--┴───────────────────────────────┴--+-----------------------+
  sidebar 260        conversation (560–720)              workspace modules
```

- **Bar (44 px):** collapsed title at the left of the content area, the capsule in the centre,
  one Layout button (`▦`) at the right. The eight panel icons are gone.
- **Sidebar (260 px, collapses with Ctrl+B):** New task (Ctrl+N) and search (Ctrl+K) at the
  top; tasks grouped by workspace; Plugins, Scheduled, Settings and the profile in the footer.
  A task row is one line: a status dot (white breathing = running, amber = needs you, red =
  failed, none = done), the title, the date in `--text-3`. No "Failed · It hit an error" line.
- **Conversation:** one centred column. Modules dock around it (section 6).
- **New task is an empty conversation.** The composer sits centred in the empty page. On send it
  glides to its resting place (FLIP, `--spring-smooth`) and the run begins in the same view.
  `views/home.js` folds into `views/task.js`.

## 3. The capsule (the signature)

One element in the bar's centre that shows whose turn it is and morphs between states. Width
follows its content with `--spring-bouncy`. Clicking it scrolls the conversation to the
current step.

| State | Capsule |
|---|---|
| no run | hidden; the bar shows the title only |
| running | 28×18 live thumbnail of the screen (from `live-view.md`; a tool glyph when there is none), breathing white dot, "Typing in Edge", `· step 4` in `--text-2`; `· 2 in background` when the Background module has live rows (click opens it) |
| needs you | morphs into the approval card (below) |
| paused for you | grey dot, "Paused for you", the hand-back key |
| done | shrinks to "Done · 1m 7s", then fades out after 2.5 s |
| stopped / failed | red dot, "Stopped"; stays until the next run |

**Approval card.** The capsule grows downward into a 480 px card (`--surface-3`,
`--shadow-float`), and the conversation dims to `--scrim`. It shows an amber dot, one line in
plain words of what the agent wants to do, the exact target in mono (command, path or URL), and
the answers `Allow once` `Allow for this run` `No`, on keys 1, 2 and 3 as today. When answered,
it shrinks back into the capsule.

## 4. The conversation

- **Your turns** are prompt lines, not bubbles: the prompt glyph, then your text at 15/24. The
  glyph is a setting: `/` (default), `❯`, `>`, `$`, or none.
- **The large title** is the goal's first line at 28/34. Past 40 px of scroll it collapses into
  the bar (`--spring-smooth`).
- **Step groups** are one mono line: `› 8 steps · checked network adapters · 1m 7s`. Opened,
  each step is one mono row: `$ Get-NetAdapter` and a short result at the right. Gate decisions
  become a small tag on that row (`allowed once`), not a paragraph.
- **The answer** is plain text, 15/24, in the column. Markdown as today.
- **Done:** after the answer, one quiet mono line in `--text-3`: `16.5k tokens · ₹0.40 · 1m 7s`.
- **Failed:** one plain sentence first ("Cuse stopped because of a bug in its own code."), with
  `Retry` and `Copy error`. Directly below it, the real error in a mono block (`--surface-1`,
  first 3 lines, expand for the rest). The exception string is never the headline.
- **Composer:** floating, `--surface-2`, 10 px radius, a 1 px `--line` edge (no glow). The
  glyph at the left, placeholder "Ask a follow-up" ("Describe the outcome you want" when the
  page is empty), then the mode chip (`ask first`), a short model name (`flash`, never
  `deepseek:deepseek-flash`) and a white send button with an arrow. Enter sends. The send
  button is never a blank circle.

## 5. Density

Balanced: 15 px body, 13 px mono step lines with 4 px between rows, 24 px between turns.

## 6. Workspace modules (replaces the inspector)

The owner uses two panels (Context, Files) and wants to know three things: what it changed,
what it cost, what is running in the background. He wants to arrange the panels himself.

### Modules

| Module | Shows |
|---|---|
| Cost and context | used / limit in 17 px tabular, a stacked bar by category in the grey ramp (always visible), cache line, largest results with "Drop from context" on hover |
| Changes | files the run wrote or changed: name, `new` / `+12 −3`; Undo per row on hover; Undo all; click opens the diff in a sheet |
| Background | every process the main agent started that the conversation does not show: sub-agents, long shell commands, scheduled tasks. A status dot, the name in mono, the elapsed time, Stop on hover |
| Log | the raw events, mono, filterable (the builder's depth) |
| Screen | the run's browser, live, with take-over (section 6a) |

Each module has a 32 px header (its name in 12 px `--text-2`; the header is the drag handle)
and a designed empty state in one sentence ("Nothing changed yet." / "Nothing running in the
background.").

### Arranging (a free workspace, with guardrails)

- Drag a module by its header to dock it left, right or below the conversation, into another
  module's group as a tab, or to split a group. Drop targets appear as outlines while dragging.
- Resizing snaps to an 8 px grid. A module is never narrower than 280 px. The conversation is
  never narrower than 560 px: if a drop would break that, the drop target is refused and shown
  greyed.
- The Layout button (`▦`) and Ctrl+K list the modules with show/hide, and "Reset layout".
  Ctrl+1…5 toggle modules.
- **The layout persists** across runs and restarts, saved on the server as `ui.layout` in
  settings (`PUT /api/settings`), not in browser storage.
- **Built on `ui/panes.js`:** add a left dock, raise `MIN_MAIN` to 560, snap to 8 px, show the
  refused drop target, and move the saved layout from `load/save` to `ui.layout`.
- **Default layout:** one right column, 340 px: Cost and context above, Changes below,
  Background as a tab beside Changes.

## 6a. The Screen module (the browser pane, redesigned)

The browser pane stops being a floating overlay and becomes the Screen module: dockable like
the others, and tied to the capsule. Its server side (`cuse/app/pane.py`, the routes, the
rules in `browser-pane.md`) does not change.

- **One stream, three sizes.** The same frame stream feeds the capsule's 28×18 thumbnail, the
  Screen module, and the stage (below). No second screencast.
- **It arrives by itself.** When a run opens the hidden or isolated browser and `available` turns
  true, the Screen module slides into its place in the saved layout (`--spring-smooth`), unless
  the person has hidden it. In the default layout it is the first tab of the right column.
- **Thumbnail to pane to stage.** Clicking the capsule's thumbnail grows it into the Screen
  module (FLIP from the thumbnail's rectangle). Double-clicking the module's header, or Ctrl+.,
  puts the screen on the **stage**: the screen takes the centre and the conversation narrows to
  a 360 px column at the left. Esc or the same key returns. Each move is the same element
  growing, never a cut.
- **The frame.** The picture keeps its aspect ratio, letterboxed in `--surface-1`, with 10 px
  corners. Above it, one 28 px line: the page's address in 12 px mono `--text-2` (drawn as
  text, never as HTML) and the Take over button at the right. No fake browser chrome.
- **The agent's hand.** The agent's pointer from `live-view.md` is drawn on the frame as a white
  dot; a click shows a ring that spreads and fades (`--spring-snappy`). Typing shows a small
  caret at the field.
- **Take over is the person's turn, so it is amber.** Pressing Take over draws a 2 px
  `--needs` ring inside the frame, and the capsule changes to "You have the browser" with Hand
  back. The run pauses as today. Ctrl+Alt+Pause hands back as well, so a key press in the page
  is never mistaken for hand-back.

| State | The module shows |
|---|---|
| no browser yet | one sentence: "The browser appears here when the run opens one." |
| connecting | the frame's outline, with the address line already in place (no jump when frames arrive) |
| live | frames at 5–8 a second, the agent's pointer, Take over |
| taken | the amber ring, every click and key going to the tab, Hand back |
| run ended | the last frame at 40 % with "The run ended", stays until the next run |
| off in Settings | "The browser view is off." and a link to the switch |

Everyday Chrome and the separate visible browser still never appear here (`browser-pane.md`).

## 7. Floating approval (when cuse is not in front)

When an approval or question arrives and the cuse window is not focused, a small always-on-top
Tauri window (360×120, bottom right of the screen the window is on) shows the same card. It
appears within 300 ms with `--spring-bouncy`. Answering there answers the request; clicking
its body brings cuse to the front. It closes when the request is answered anywhere.

*Built 4 Dec (job 7).* How it works:
- The shell (`desktop/src-tauri/src/main.rs`) makes the window hidden at start, so showing it
  costs no WebView start: label `approval`, title "cuse approval", `overlay.html` from the same
  server, always on top, out of the taskbar, `WS_EX_NOACTIVATE` (it never takes the focus, so a
  key typed elsewhere never lands in it; it has no keyboard answers: keys work in the main
  window) and content-protected (left out of screen captures, the agent's screenshots included).
- The page (`ui/overlay.js`) follows `/api/stream` itself and emits `cuse-overlay-want` true while
  any run has an open request. The shell shows the window (bottom right of the work area of the
  monitor the main window is on, 16 px in, `SWP_NOACTIVATE`) while that is true **and the main
  window is not focused**, and hides it otherwise: it also hides when cuse comes to the front and
  shows again if cuse loses the focus with a request still open. A click on the body emits
  `cuse-overlay-front`. Its only IPC is `capabilities/approval.json` (emit events).
- The card: amber dot, the card's title, the exact target in one mono line, Allow once / Allow
  for this run / No (no Always). A question shows its first line and up to three short options as
  buttons, else "Answer in cuse"; "Don't answer" either way. More than one request: "+n".
- `?preview=approval|question|choices` draws a sample with no server (screens in
  `docs/screens/app-v4-job7/`). The development window (pywebview) has no overlay.

## Safety

- The overlay answers only through `POST /api/requests/{rid}`, exactly as the card does today.
  No new answer path.
- The overlay and every cuse window are never targets for the agent's own input: the agent
  must not be able to click its own approval. If `agent/native` does not already refuse cuse's
  own windows, it must, and this job is tier 1 (Fable), reviewed before commit.
- With no one to answer, the answer stays no, as today.

**Self-input refusal, as built (job 7).** The design above named only the target refusal; the
rest was designed in job 7. Four layers, each enough for some routes, none relied on alone:
1. **The device layer refuses cuse's windows** (`agent/native/own.py`). A cuse window is one whose
   top-level window (or its owner) belongs to the server process, a process it claimed (the shell,
   `--parent-pid`, kept in `CUSE_OWN_PIDS` for the helpers it starts), the cuse panel, or a
   WebView2 process one of those started; or whose title is exactly cuse's (a belt). Refused
   before anything is sent: every pyautogui press at a point on one (or where the pointer is), keys
   and typing and raw moves while one is in front (`type_text`, `send_scan_chord`, `move_relative`,
   pyautogui keys), `primitives.reach`, posted clicks and UI Automation at a point
   (`native/posted.py`), any `native.Window` for one, the app tools' `_guard`; and they are left out
   of `Desktop.top_windows` (app_list, the screen tools). A bare move is let through (it presses
   nothing).
2. **The overlay is out of screen capture** and never activated, so the agent cannot see it to aim
   at, and keys cannot reach it.
3. **The server takes a window's answer only after the person's own press**
   (`cuse/app/answer_guard.py`, the real app only: `__main__.guard_answers`). Low-level hooks record
   each button and key press, whether Windows marked it injected, and its window. `POST
   /api/requests/{rid}` from a window is refused (409, the request stays open) unless, among the
   presses on a cuse window in the last 3 s, the latest is not injected, and the agent's own input
   is not being sent at that moment (`own.busy()`). So a script the agent runs that sends keys or
   clicks (injected), posts messages or drives UI Automation (no press at all) cannot answer. Hooks
   that fail to start refuse every window answer (fail closed: no answer is no). Phone and
   Telegram answers do not pass here (their own proof). Cost: input from assistive programs that
   inject it (on-screen keyboard, voice control) is refused too; such a person answers from the
   phone.
4. **The page answers only a press on that button** (`ui/ui/gesture.js`, the overlay and the run's
   approval card): a trusted `pointerdown` on the button in the last 1.5 s, or a trusted key (1–4,
   Enter, Space) outside a text field. A UI Automation Invoke arrives as a bare click and does
   nothing.
Not covered: the terminal interface's approvals (out of scope here), and the agent learning the
server's token (it lives only in memory and in the shell's pipe).
- Undo in Changes uses the existing `POST /api/sessions/{id}/undo`; it asks before undoing more
  than one change.

## Not doing

- The terminal interface (next, after this ships).
- More than one theme in each mode. The 10 other themes are deleted (`theme.js`, their CSS).
- Accent colours, gradients, glow, glass or blur as decoration.
- New API endpoints. The only server change is the `ui.layout` settings key.
- Mobile and the phone app.

## Build order

1. **Reference page (Fable or Opus, with the owner).** `cuse/app/ui/dev/reference.html`: a
   static page in the final design showing the frame, the capsule in every state, a done run, a
   failed run and the default modules, filled with mock data. Iterate with screenshots
   (`ui-check` skill) until the owner approves. **No other job starts before this approval.**
   *Built and approved by the owner on 4 Dec; screens in `docs/screens/app-v4-reference/`.
   Its token block is the source for job 2.*
2. **Tokens and the theme cut (Sonnet).** `tokens.css`, `springs.py`, `theme.js` down to light
   and dark, Bahnschrift removed.
3. **Frame (Opus).** Bar, sidebar, capsule states, new task as an empty conversation.
   *Built 4 Dec (`views/capsule.js`, `nav.js`, `task.js`, `home.js`); screens app beside
   reference in `docs/screens/app-v4-job3/`. The large title is the goal's first line (there is
   no short-name field). Back/forward, Harness and Help left the bar (keys and palette keep them).*
4. **Conversation and composer (Sonnet).** *Built 4 Dec (`views/steps.js`, `task.js`, `home.js`;
   screens in `docs/screens/app-v4-job4/`).* Prompt lines, step groups, done and failed endings,
   composer, glyph setting.
5. **Workspace engine (Opus).** Docking, tabs, splits, snapping, limits, `ui.layout` persistence.
   *Built 4 Dec (`ui/panes.js`, `ui/layout_store.js`; screens in `docs/screens/app-v4-job5/`).
   Side docks fold away (left first) when the window cannot fit them. Server side of `ui.layout`
   (`store.py`) pending; until then the layout stays in browser storage.*
6. **Modules (Sonnet, one job each).** Cost and context, Changes, Background, Log. *The four
   built 4 Dec in `views/modules.js` (screens in `docs/screens/app-v4-job6/`); Details, outputs,
   Compact and the all-tasks process list moved to Ctrl+K. Gaps: diffs only for edit_file and
   new write_file, scheduled tasks not linked to runs.* The Screen
   module is its own job (Opus): it moves `views/pane.js` into the docks, shares the frame stream
   with the capsule, and adds the stage and the FLIP moves. No change to `cuse/app/pane.py`.
7. **Floating approval (Fable).** The Tauri window and the self-input refusal (Safety).
   *Built 4 Dec: Python, page and tests run; the shell passes `cargo check` but was not built
   or run as an app. Test: `tests/harness/test_floating_approval.py`.*
8. **Clean-up (Haiku, then Sonnet).** Delete dead CSS and views; `ui_token_lint.py --all`
   reports zero raw values outside `tokens.css`.

## Done when

- The owner has approved `reference.html`, and the built app matches it state by state.
- `python .claude/hooks/ui_token_lint.py --all` reports 0 raw colours, easings or durations
  outside `tokens.css`.
- `ui-check` screenshots exist for these states in dark and light, and the owner has seen them:
  empty, running, needs you, paused, done, failed, a 600-step run, two modules docked, and the
  Screen module live, taken and on the stage.
- At a 1280×800 window with two modules docked, the conversation is at least 560 px wide.
- A hidden-browser run shows the Screen module by itself, the capsule thumbnail and the module
  share one frame stream (one `pane/frames` request), and thumbnail, module and stage move
  into each other without a cut. Take over shows the amber ring; Hand back removes it.
- The capsule morph shows no task over 16 ms in the WebView2 performance panel.
- The layout survives a restart. Reset layout restores the default.
- With cuse in the background, an approval shows the overlay within 300 ms, and the agent's own
  input cannot answer it (a test in `tests/`).
- Every action can be reached with the keyboard; reduced motion turns springs into fades.
- `python -m pytest -q` passes.
