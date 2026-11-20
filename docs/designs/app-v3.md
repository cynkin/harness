# App v3: "Desk and ledger" (17 Nov)

The third pass at the desktop app's frontend, rebuilt from the component hierarchy up. The two
earlier passes ("Whose turn", `app-visual.md`; "Calm desk", `app-redesign.md`, tag `ui-calm-desk`)
kept one layout: a runs list, one vertical log, a result card at its foot, a composer bar. The
owner rejected both because the structure never changed. v3 changes the structure.

Only `cuse/app/ui/**` changes. The API, the event stream, the server and every rule are untouched.

## Component map

| Kept as primitives (behaviour unchanged) | Where |
|---|---|
| `api.js` (calls, token, stream with backoff), `store.js` (state, `set/on/touch`, `run()`, `MODES`) | as before |
| `term.js` (SGR parse, prompt, stored output) and `termBlock` (live/stored command block, Stop command) | `views/run.js` |
| Approval card, question card, `answer()`, first-seen timing, button locking | `views/run.js` |
| `planOf`, `refreshContext`, `meterInfo`, `stopCurrent`, `exportRun`, checkpoint, rewind, remove | `views/run.js` |
| Event intake in `app.js` (`onMessage`, `loadRun`, gap refetch, catch-up after reconnect) | `app.js` |
| Approval digit keys in `app.js` (`onKey`) | `app.js`, word for word |
| Sheets (preview, confirm, diagnostics, first run), Settings, Harness | `sheets.js`, `settings.js`, `harness.js` |

| Replaced | By |
|---|---|
| `views/sessions.js` (one list, filter chips, search box) | `views/nav.js`: app rail + task column with sections and two-line previews |
| `views/run.js` transcript/rail, band, end card, plan line, composer | `views/task.js` (header, attention, tabs, Overview, composer dock), `views/activity.js`, `views/technical.js`, `views/files.js` |
| `views/inspector.js` (right panel with six tabs) | Technical and Files tabs inside the workspace |
| New-task sheet and starting page | `views/home.js`: a dedicated New task screen |
| Palette in `sheets.js` | `views/palette.js`: tasks first, server search with snippets, filters, commands |
| Status bar (`#telemetry`) | Connection in the rail; tokens and cost in Technical |

## Layout

```
HOME / NEW TASK
+--+---------------+------------------------------------------------------+
|cu| Search  Ctrl K|                                                      |
|  |               |   New task                                           |
|+ | NEEDS YOU   2 |   +------------------------------------------------+ |
|o | > Download... |   | Describe the outcome you want...               | |
|  |   Permission: |   |                                                | |
|# | RUNNING     1 |   |                                                | |
|  |   Compare ... |   +------------------------------------------------+ |
|g |   Step 2 of 4 |   Mode [Ask before risky]  Effort [default]  Model   |
|  | TODAY         |   Folder C:\...\work  [Browse]   More settings v     |
|s |   Find the ...|                               [ Start task  Ctrl+Enter]|
|  |   Verified ...|   Ideas:  Research...  Organise files...  Work in app|
|* | YESTERDAY ... |   Waiting on you: Download the latest Python...      |
+--+---------------+------------------------------------------------------+

RUNNING, WITH AN APPROVAL (attention sits above the tabs on every tab)
+--+---------------+------------------------------------------------------+
|  |               | o WAITING FOR YOU  13 min  3 steps     [Pause] [...] |
|  |               | Download the latest Python installer for Windows    |
|  |               | +==================================================+ |
|  |               | | ALLOW THIS ACTION?                               | |
|  |               | | Download python-3.14.1-amd64.exe (27 MB) ...     | |
|  |               | | why...           shell_run  Show the exact action| |
|  |               | | [1 Allow once][2 Allow for run][3 Always][4 Don't]| |
|  |               | | No answer in 5 min counts as don't allow.        | |
|  |               | +==================================================+ |
|  |               | Overview  Activity  Technical  Files                 |
|  |               | NOW                          | PROGRESS  1 of 2     |
|  |               | Step 2 of 2: Download the... | [x] Find the latest  |
|  |               | Last: Fetched python.org 2s  | [>] Download the ... |
|  |               | "The latest release is..."   | AT A GLANCE          |
|  |               +------------------------------------------------------+
|  |               | Note to the agent  [...............] [Stop][Send note]|
+--+---------------+------------------------------------------------------+

DONE, VERIFIED                       DONE, NOT VERIFIED / DOUBTED
| OUTCOME                    |       | OUTCOME                            |
| (check) Done and verified  |       | (!) Doubted: the check disagreed   |
| Travel has 11 books...     |       | Not confirmed: the sheet holds 11  |
|                            |       | rows, not 12 / the March invoice...|
| [Continue] [Files 2] [Again]|      | The answer said: The totals sheet..|
                                     | What you can do:                   |
                                     | [Ask it to fix this] [Review files]|
                                     | [Review activity] [Run again]      |
FAILED
| (x) Failed                                                             |
| It stopped on an error: The model provider kept answering 503...       |
| [Run again] [Continue with a note] [See the technical log]             |

The dock under a finished task: "Continue this task" (multi-line, effort, Continue). A new task is
never started from there: New task is its own screen.
```

## Three levels of disclosure

1. **Overview** (default tab): outcome or "Now", what needs the person, next actions, Progress
   (plan steps: done, current, to come), "At a glance" (time, steps, cost, mode, folder, files).
2. **Activity**: what the agent did, in plain words, grouped by turn: your requests and notes,
   its messages, its actions as sentences, approvals answered, checkpoints (Rewind), pauses.
   Each action has "Inspect", which opens it in Technical.
3. **Technical**: Steps (raw tool calls: arguments, results, terminals, timings, Open trace, harness
   notes), Commands (every command as one terminal), Context (fill, cache, Drop, Compact),
   Usage (per-turn tokens, reasoning, cache, cost; budget meters; run details).

Files is a fourth tab when there is anything to show: outputs (preview, show folder) and changes
(Undo, Undo all). Alt+1..4 switch tabs; Ctrl+I opens Technical.

## Safety carried over

Approval and question cards live in the attention area above the tabs, so they show on every tab,
full width, before any result or log. The key guard in `app.js` is unchanged (no repeat, not in
fields/editable/terminal, not in the first 0.8 s after first sight, timing kept across redraws);
the buttons lock after one answer and unlock if sending fails; Don't allow is a full-size button;
the "No answer in N counts as don't allow" line stays. Cards are now keyed by request id, so a
redraw keeps a locked card locked. A new request scrolls the workspace to the top. Doubted and
not verified get a coloured verdict line, a plain explanation and next actions, in the Overview
and in the task's preview line in the nav.

## Token, type and spacing system

- Colour tokens keep their names (`--bg`, `--bg-side`, `--bg-raised`, `--text`, `--text-2`,
  `--accent`, `--warn`, `--bad`, `--ok`...), so the colour themes still apply. New palette: paper
  `#f4f2ed` and ink `#1c1b18` in light; graphite `#131417` and bone `#ecebe6` in dark. One accent,
  cobalt (`#2f47c9` / `#93a4ff`), spent on the working state and the primary action only; amber
  for the person's turn; green for verified; red for failed.
- Type: Bahnschrift for display (titles, verdicts, section names, numbers); Segoe UI Variable Text
  14 px body; Cascadia Mono for technical text only. Scale 12 / 13 / 14 / 16 / 20 / 26 / 34.
- Space on a 4 px grid: 4, 8, 12, 16, 24, 32, 48. Sections are separated by space and a display
  heading, not boxes; only the approval card and the composer are bordered surfaces.

## Done when

The layouts above are built; every function of the old UI is reachable; the approval guard and
locking are unchanged; tests pass; screenshots in `docs/status/shots/v3-*.png`.

## As built (17 Nov)

Files (all under `cuse/app/ui/`):
- `index.html`: rail + task column + main; the top bar is a thin drag strip (title only for
  Settings/Harness, window controls in the dev window); the status bar is gone.
- `app.js`: boots the new views; `openNewTask(goal)` opens the New task screen; `openTab`;
  Ctrl+I toggles Technical, Ctrl+F/Ctrl+K open the palette, Alt+1..4 switch tabs, Ctrl+L focuses
  the composer. Event intake, catch-up and the approval digit guard are unchanged.
- `store.js`: `tab`, `techTab` replace `inspectorTab`; `panels.right` dropped.
- `views/run.js`: rewritten as primitives (verdict and preview words, run actions, menus, the
  command block, approval and question cards, context figures).
- New: `views/nav.js`, `views/palette.js`, `views/home.js`, `views/task.js`,
  `views/activity.js`, `views/technical.js`, `views/files.js`.
- Deleted: `views/sessions.js`, `views/inspector.js`. `views/sheets.js` lost the new-task sheet
  and the palette and now exports `sheet`, `select`, `pickFolder`.
- `app.css`: new tokens and v3 rules; the base, sheets, settings, harness, colour themes and
  terminal rules were carried over; the "Whose turn" and "Calm desk" layers were removed.
- Tests: `test_app_catchup.py` and `test_live_shell_ui.py` point at the new files (same
  assertions: modes from one list, project_settings rendered, snippets as text nodes, no HTML
  insertion, the commands view exists, the stop route is used).

Checked in the mock (`docs/status/shots/v3-*.png`): new task (dark), approval (dark 1440), running
(dark 1440), done verified (dark), doubted with next actions (dark), technical steps (dark), search
palette, failed (light 1440), approval at 1100x700 (light); also checked 900x600, Settings, Files,
Usage, a digit key answering an approval, and the approval card leaving when the run moves on.

## Self-evaluation

Compared with `redesign-*.png` (Calm desk):
- **Has the layout changed?** Yes. Three columns of different kinds (an app rail, a task column,
  a workspace) instead of a list and a log. No top band, no bottom result card, no status bar.
- **Is the workspace organised differently?** Yes. A header with name and state, an attention
  area, then four tabs. The default view is an outcome or "Now" beside Progress and At a glance,
  not a timeline. The log only exists in Activity (plain words) and Technical (raw).
- **Is the sidebar structurally different?** Yes. Grouped by what needs doing (Needs you,
  Running, Pinned) before history by day; each task has a second line saying what it is doing or
  how it ended; hover actions (pin, run again, remove); search moved to a palette with snippets
  and filters.
- **Is the result easier to understand?** Yes. A large verdict word in its colour, a plain
  explanation, the reasons a check disagreed as a list, the answer labelled "not confirmed" when
  it is, and a row of next actions (Ask it to fix this, Ask it to verify, Resume, Change the
  limits...).
- **Is technical information less overwhelming?** Yes. Tokens, cache, cost, context, raw
  arguments and terminals are all in Technical, split into Steps, Commands, Context and Usage;
  the Overview shows time, steps and cost only.
- **Is continuation more intuitive?** Yes. New task is its own screen with its settings; under a
  task the dock says "Continue this task" (or "Note to the agent" while it runs), the doubted
  and unverified outcomes fill it with a fitting request.

Left, and why:
- The row preview of a task not opened yet in this window shows its status, steps and time, not
  its answer: the session list API has no answer field, and the API may not change.
- A finished run's plan can still show a step "in progress" (the agent's last plan); shown as is.
- The colour themes other than light and dark keep their old palettes on the new layout; not
  re-tuned.
- Screenshots are the browser pane's 800 px captures saved as PNG.
- Not checked: the Tauri shell, the frameless dev window's controls, display scaling, high
  contrast, a screen reader pass.

## Micro UI and navigation (18 Nov)

**Primitives** (`cuse/app/ui/ui/`, no library, system fonts, offline):
- `pop.js`: placement for every floating layer. Flips to the side with room, shifts inside an 8 px
  margin, caps height and scrolls when neither side fits. Also type-ahead and key chips.
- `select.js`: `createSelect(label, [value, label, consequence], value, {prefix, cls})`. A drop-in
  for `<select>`: `.value`, `change`, `.disabled`, `.hidden`. Button + listbox +
  aria-activedescendant. Up/Down/Home/End, letters (type-ahead, also on the closed control),
  Enter/Space pick, Esc/Tab close. Each option says what it does in a second line (effort, mode,
  browser, provider URL, run status). The chosen option has a 3 px cobalt bar.
  It is used for the effort pickers (dock, New task, Settings), mode, model, browser, provider, and
  the harness period, compare and trace pickers. No native select is left.
- `menu.js`: `createMenu(label, items)`. Items are `[label, fn, cls, {kbd, hint}]` or `'-'` for a
  rule. Roving focus, type-ahead, Home/End, Esc returns focus, Tab closes. Shortcuts show as key
  chips. `run.js` `menuButton` now delegates to it.
- `drawer.js`: `openDrawer({title, kicker, body, side, width})`. It slides from the edge it relates
  to, with a 2 px ink edge and a light shade so the task stays readable. It traps focus, and Esc, X
  or a press outside closes it. Focus goes back to the opener. One drawer at a time. It is used for
  the file preview. While a drawer is open the app is inert and app keys do nothing.
- `tooltip.js`: one delegated tooltip for every `title`. The title moves to `data-tip`, and the
  tooltip draws ink on paper. A shortcut in the text ("(Ctrl+N)") or in `aria-keyshortcuts` shows
  as key chips. It appears after 450 ms on hover, at once on keyboard focus, and hides on Esc,
  press, scroll or leave. It is wired with `aria-describedby` while visible.
- `segmented.js`: radiogroup with one tab stop and arrow keys (first-run model kind).
- `shortcuts.js`: the shortcuts sheet (`?`, palette, task "..." menu).
- CSS only: switches (`input.switch`, role=switch) for Reduce motion and Memory. The context meter
  is an instrument: a CTX label, a scale with quarter ticks, amber and red marks at 70 and 90 %, and
  the reading in figures. Toasts are a slip with a kind rule, a dismiss button, and a timer that
  stops while hovered. A dashed ring marks an unfinished plan step.

**Navigation model.**
- View history: every change of view, task, tab, settings section or harness tab is a place.
  Alt+Left/Alt+Right and the mouse back/forward buttons walk it. Removed tasks are skipped.
- Per task memory (`store.memo`): the tab and scroll a task was left on. A task opens where it was
  left, unless something waits on the person; then it opens at the top.
- Where am I: a breadcrumb in the top bar (now always 34 px): `Needs you / Running / Tasks`, goal,
  tab; or `Settings / section`, `Harness / tab`. Outside a task, a "< Task" link leads back.
- Next task that needs you: Ctrl+J and an amber "N tasks need you" button in the top bar, also in
  the palette. It only moves. Focus lands on the task title, never on a button of the card.
- Focus after a jump (history, Ctrl+J, palette, harness "open run", New task screen's task links):
  the heading of what is now shown.
- Shortcuts are discoverable through the `?` sheet, tooltips with keys, and the palette.
- Safety: no new key answers an approval. A focused custom select, an open menu or a drawer counts
  as "typing", so digits do nothing there. The digit guards themselves are unchanged.

**Bugs fixed.**
- A finished task showed its last plan step as "in progress". It is now "Not finished" (dashed).
  Found in the overview of ended tasks; a JS walk over every mock task confirmed it.
- `clip()` added a mojibake "â€¦" instead of "…" (folder names in At a glance). Found reading
  `dom.js`.
- The task header was rebuilt every second while a run was live. Focus on Pause/Stop/"..." was lost
  and an open menu was orphaned. Now only the facts text updates when nothing else changed. Found
  reading `task.js` (1 s interval).
- Settings rebuilt its nav on every section click, so keyboard focus dropped to `<body>`. Focus now
  returns to the section link. Found by keyboard walk.
- The old `...` menu was absolutely positioned and clipped at the right edge and at the bottom of
  narrow windows. The new layer flips and shifts.
- In a browser the top bar was 6 px, so nothing said where you were. It is now a breadcrumb bar.

**Left.** Screenshots are crops from the browser pane, which captures only part of an emulated
viewport. Not checked: a screen reader pass, the Tauri window, mouse back buttons on real hardware
(the mock has no mouse with side buttons), the other colour themes with the new primitives.

## Arrangement and polish (18 Nov)

**Where things are (for a mouse user).**
- **Rail:** New, Search, Tasks; then Help, Harness and Settings at the bottom. Every rail button
  has a word under its icon.
  - Tasks always leads back to the tasks. From Settings or Harness it returns with the list open.
  - Help (`ui/shortcuts.js` `openHelp`) opens "Where things are": one row per thing a first-time
    user looks for (cost, files, folder, re-run, checkpoints and rewind, models, permissions,
    limits, theme, bench). Each row says where it lives and is a link there. The keyboard
    shortcuts sit beside it.
- **Task column:** it belongs to task views only. Settings and Harness show their own section
  list in its place. Both have "Back to tasks" at the top with a left chevron.
- **Task header:** a labelled "More" menu (checkpoint, folder, export, remove, help) replaces the
  bare "...".
- **At a glance:** Cost links to Usage, Model is shown, and Mode links to Permissions.
- **Breadcrumb:** in the title bar. It no longer carries its own back button; the pages have one.

**Window chrome.** Both shells keep the native Windows frame today: Tauri's
`decorations(true)`, and window.py's normal pywebview window. So `index.html` now has one title
bar across the window: the brand, the breadcrumb, the "needs you" jump, and window controls.
- The controls are 46 x 40, with 10 px glyphs at 1 px. Hover tints; Close turns #c42b1c.
  Maximize swaps to Restore. Double-click on the bar maximizes.
- The controls show when the UI can act on the window: pywebview's js_api, Tauri's global window
  API, or `?chrome=1`. `?chrome=preview` draws the window on a desk in a browser, with Windows 11
  corners, for checking normal and maximised states.
- `app-region: drag` is set only in a real desktop window. In a browser it swallowed clicks.
- **What the shells would need** (not changed here, Python and Rust are out of scope):
  - Tauri: `.decorations(false)`, `withGlobalTauri: true` (or an IPC for minimize, maximize,
    close), the window permissions for start-dragging, and `&chrome=1` on the URL.
  - window.py: a js_api with minimize, toggle_maximize and close. Its frameless mode lacks edge
    hit-testing (see its docstring), so it should stay framed.

**First load.** The page ships a still shell in final positions: the title bar, rail blocks, a
column skeleton and a task skeleton. `theme.js` sets the theme before first paint. The first task
is loaded before it is shown. Then `html.booting` is removed and the content fades in once.
The mock gained `/dev/latency?s=` and `--latency` to watch this.

**Visual differentiation.**
- One kind glyph (`run.js` `kindGlyph`): a small square whose shape and colour say Needs you,
  Running, Paused, Verified, Not verified, Doubted or Ended. It is used in the task column and the
  palette.
- Palette:
  - Results are grouped Needs you, Running, then Recent, with rule-headed groups.
  - Titles are semibold. The second line starts with the coloured state word and drops the
    duplicate ("Done · Verified" before).
  - Hairline separators sit between results, and the active row has a cobalt bar.
  - Commands have an icon tile and key chips.
- Task column: a selected row has an accent ring and a bolder goal, and finished rows have a green
  bar.

**Icons.** New set (`icons.js`) on a 20-unit grid with round caps and joins. The stroke is
non-scaling: 1.5 px at every size, and 2 px only inside small filled glyphs. Icons come in three
sizes: 14 (small buttons, row actions), 16 (buttons, menus) and 20 (rail). There are spacing
tokens `--s1..--s6`.

**Leftovers fixed.**
- On short windows (under 780 px high) the Continue box stays one line until focused, so the tab
  content has room.
- The question card's "Don't answer" is a full outlined button.

**Friction list from a mouse-only walk, fixed:**
1. The palette rows all looked alike, and the state was said twice.
2. Settings and Harness showed the task list.
3. Rail Tasks did nothing useful from Settings or Harness.
4. Help and shortcuts were reachable by key only.
5. Harness had "Back" at the bottom with a right chevron, while Settings had it at the top
   pointing left.
6. "Back" appeared twice in Settings (crumb and page).
7. "WAITING FOR YOU" wrapped onto two lines in the header.
8. The header facts overflowed.
9. The Help sheet had two scrollbars.
10. The bare "..." gave no hint of its contents.
11. Cost, model and mode were plain text with no way to the detail.
12. Finished tasks had no colour mark in the list.
13. A scrollbar showed in the one-line Continue box.
14. The title bar dragged in a browser and ate clicks on the rail.
15. The first load jumped from blank to skeleton to content.
16. Icons had stroke widths from 1.5 to 2.4 and sizes from 11 to 22.

**Left.**
- The real frameless window is not built (it needs the shell changes above).
- A selected row's hover actions overlap its time.
- Not checked: themes other than light and dark, and a screen reader.

## Less, and a new way around (18 Nov)

**The places a person goes:** start a task; the tasks (what needs me, what is running, the
past); one task; Settings; Harness.

**Alternatives considered:**
- *Keep rail + column + breadcrumb + tabs + history.* There were five overlapping ways to move,
  and the rail, the column title and the breadcrumb all said "Tasks". Rejected.
- *A home that is the task list, with each task as a full page and a Back button.* Every switch
  between tasks costs two clicks, and the most frequent move is task to task. Rejected.
- *One scrolling task page with an outline instead of tabs.* Steps and Technical are long and
  heavy (thousands of rows); folding them into one page buries the result and costs rendering.
  Rejected.
- *A single top switcher with Settings as an overlay.* Chosen, together with the master-detail
  task column and the task page as the default view of a task.

**The system:**
- **The title bar is the navigation.** Back and Forward arrows. A two-place switch, **Tasks |
  Harness**. Search. An amber "N need you" jump. **New task**. Help. Settings. A connection dot.
  - Mouse first: every place is one click from anywhere.
  - Keys: Alt+Left/Right, Ctrl+K, Ctrl+J, Ctrl+N, Ctrl+Shift+H, Ctrl+, and `?`.
- **Tasks** is the column plus the open task (or New task). The list toggle sits next to the
  switch. **Harness** keeps its own section list; the task column is not shown there.
- **Settings is an overlay**, a panel from the right over wherever you were. Esc, X or the shade
  closes it, and you are back where you were. It is not a place in history, and the place beneath
  it does not redraw.
- **A task is one page**: its result or what it is doing now, progress, and the facts. Under the
  title, three buttons open **Steps**, **Technical** and **Files** over it. The open one is inked
  and carries an x; pressing it again (or Alt+1) closes it. "Overview" no longer exists as a word.
- **Removed:** the rail, the breadcrumb, the column's "Tasks" heading and search box, Harness's
  "Back to tasks" and title block, and Settings' "Back to tasks" (now a close button).

**Cuts, and why nobody will miss them:**
1. "Run again" in the header of a verified task. It worked; re-running is in More.
2. "Run again" in the outcome of a verified task. Same reason.
3. "Run again" on hover in the list for verified tasks. Same reason. Failed, stopped and doubted
   tasks keep it.
4. The "Overview" tab. It was the default view, so it needed no name.
5. "Overview" in the breadcrumb and the window title. The breadcrumb is gone.
6. The breadcrumb itself. The switch says the place and the header says the task.
7. The rail. Its seven buttons moved into the title bar.
8. "Tasks" twice (rail word, column heading). The switch says it once.
9. The column's search box. The title-bar search does the same.
10. The "Outcome" heading. It sat over the only thing in that column.
11. The big "Done and verified" word on verified tasks. The header already says it. Doubted and
    unverified keep the big verdict and reasons.
12. "An independent check agreed that the goal is met." It restated "verified".
13. The "Result" label over a verified answer. Unconfirmed answers keep their label.
14. The "What you can do" heading. The buttons speak for themselves.
15. "Continue this task" and "Continue with a note" buttons. They only focused the box right
    below.
16. "Review the files" and "Review what it did". They repeated Files and Steps, which sit under
    the title.
17. The "Now" heading over the live section.
18. The "At a glance" heading.
19. Time and Steps in the facts. The header shows both.
20. The "Usage and context" link. Cost now links there.
21. The dock title ("Continue this task" or "Note to the agent") and subtitle. The placeholder says
    what the box is for and which turn comes next.
22. "Ctrl+Enter continues" under the box. It is now in the button's tooltip.
23. The New task subtitle. It said what the screen is.
24. "Going on now" on New task. The task column beside it shows the same tasks.
25. The Ctrl+Enter keycaps beside Start. They are in the tooltip.
26. The default browser explanation on New task. The select's own second line says it. The
    experimental warning for "Your current browser" stays.
27. Harness eyebrows ("Every run, measured"). They restated the title.
28. Harness's brand block ("Harness, runs, bench results and traces"). The switch names the place.
29. "Back to tasks" in Harness and Settings. The switch and the close button do it.
30. Esc leaving Harness. Harness is a place now, not a sheet; Esc no longer throws you out.

**Never cut:** approvals, questions, "Don't allow", the 5-minute line, doubted and unverified
verdicts and reasons, Undo, the experimental-browser warning. The approval guards and the button
locking are unchanged. With Settings open the view is "settings", so digits do not answer
anything.

**Left:**
- With Settings open, the title bar is inert (the shade closes it).
- The column toggle is a small icon button.
- Not checked: themes other than light and dark, and a screen reader.

## Panes, Markdown and quieter states (19 Nov)

**Panes (`ui/panes.js`).**
- **Main pane:** the conversation, always shown. At its top sits anything waiting on the person:
  the approval or question card, whole (the 5-minute line included), never only in a side pane.
  Below that is the thread: your goal, follow-ups and notes; the agent's answers; what it is doing
  now (current step, last action, a live terminal). The composer is last.
- **Side panes:** Progress, Steps, Files, Technical and Details (cost, context instrument, model,
  mode, files changed, folder). They live in two docks, to the right and below the conversation.
  Each dock holds groups of tabs, with groups stacked in the right dock and side by side below.
- **Moving tabs:**
  - A tab drags to reorder, or to another group's tab bar.
  - Dropping it on the lower third of a right group (or the right third of a bottom group) makes a
    new group.
  - Dropping it on the right or bottom of the conversation makes a split there.
  - A drop hint shows the target; Esc cancels.
- **Closing and reopening:** tabs close with the x. The group's "+" menu reopens closed panes, moves
  the active pane between the docks, splits it into its own group, and resets the layout. "Reset the
  pane layout" is also in the task's More menu and the palette.
- **Resizing:** splitters drag (or use the arrow keys; a double-click resets). The docks never take
  more than about half the width or height.
- **Memory:** the layout is remembered (`cuse.panes`).
- **Keys:** Alt+1 is the conversation; Alt+2 to Alt+6 open or focus Progress, Steps, Files,
  Technical, Details. Tab bars use arrows, Home, End and Delete.
- **Default layout:** one group on the right (360 px) with Progress shown.

**Markdown (`ui/markdown.js`).**
- **Supported:** headings, paragraphs, nested ordered and unordered lists, task boxes, quotes,
  fenced code, tables with alignment, rules, inline code, bold, italics, strikethrough, links and
  bare URLs.
- **Safe by construction:** every piece of text is a text node, and no HTML passes through. Links
  are only http, https and mailto; they open with `target=_blank`, which the shells send to the
  default browser.
- **File paths:** inline code that names a file the task changed or produced becomes a button
  that opens its preview.
- **If parsing fails:** the text shows as written.
- **Lists and previews:** they show plain words (`firstLine` drops the marks).

**Quieter states.**
- **A task that worked** has no mark, no colour and no word anywhere: list, search, header or
  thread.
- **A task that ended badly** (failed, stopped, gave up, out of budget) shows a red mark with no
  word in the list. The thread says why in one red line.
- **Kept marked, in quiet amber with the words "May be wrong":** "Not verified" and "Doubted",
  because the answer may be wrong. The thread keeps the large mark and the reasons.
- **Waiting and running** keep their marks.

**Composer.**
- The send button appears only when there is text.
- Effort and mode sit on a slim quiet line under the box, not inside it.
- The context meter moved to Details.

**Zoom.**
- Ctrl+= or Ctrl++, Ctrl+-, Ctrl+0, and Ctrl+wheel: 80, 90, 100, 110, 125, 140 and 150 per cent.
  The level is remembered, and a toast shows it.
- The zoom is CSS zoom on the root. Floating layers (menus, selects, tooltips, drag hints)
  divide by it when they place themselves (`pop.js` `zoomOf`).
- The title bar folds by its own width (container queries), so it never overlaps when zoomed.

**Also:**
- Run again is gone everywhere, including the More menu, the list and the palette's "Duplicate".
- The title bar stays live while Settings is open: a place, Back or Settings itself closes it.
- A row's hover buttons replace its time on a solid ground.
- The settings icon is a gear with eight square teeth and a hub.
- Removed dead code: unused imports in `home.js`, `--rail-w`, `--rail-bg`, and the old tab and
  overview CSS.
- The mock adds a Markdown answer (quotes task), notes marked `from_person`, and
  `/dev/latency`.

**Left:**
- Dragging a tab is by mouse; by keyboard, the "+" menu moves and splits.
- Not checked: a screen reader on the panes, themes other than light and dark, and the real WebView2
  handling of Ctrl+= against its own zoom.

## One strip, steps in the conversation (19 Nov)

**One strip.** The title bar now carries the task, in the manner of Claude Code's top strip:
- **Left:** Back and Forward, the Tasks | Harness switch, and the task-list toggle.
- **Centre:** the task's small title with a chevron menu: pin or unpin, mark a checkpoint, show the
  folder, export, reset the pane layout. The full title, its state and its facts show on hover.
  - A state mark sits by the title for waiting, running, paused, may be wrong (with the words) and
    a bad end. A task that worked has none.
  - Pause, Stop and Resume are small icons beside the title.
- **Right:** pane openers as icons (Progress, Files, Technical, Details), pressed while they show;
  then Search, the needs-you jump, New task, Help, Settings and the window controls.
- The header row is gone: the conversation starts under the strip. Approvals stay at the top of the
  conversation.

**Steps in the conversation.**
- The Steps pane is gone. Between the messages, consecutive steps fold into one line: "N steps",
  failures in red, the latest step, the time.
- Opening the line shows the rows: icon, plain words, time. A tool row's arrow opens it in Technical.
  Checkpoint rows keep "Rewind here".
- The group of a running task is open; the others open on a click and remember it.
- `activity.js` keeps its row drawing (`stepRow`).

**Technical:** stacked sections that open on their own (Raw events, Commands), so they can be read
together.

**Details** is one pane: cost, the context instrument, model, mode, folder, files changed, then
Usage (totals, per turn, budget) and Context (Drop, Compact). Technical no longer has sub-tabs.

**Icons:** pane tabs show icons, with their names in tooltips and for screen readers.

**Vertical stack:** several groups on the right stack at their content's height and the column
scrolls once, with no scrollbar inside a pane.

**More menu:** "Keyboard shortcuts" and "Remove this task" left it. Shortcuts stay in Help and
"?"; remove stays on the list row.

**Connection:** no green dot. When the server is lost, a red strip across the task says so and
offers "Retry now".

**Keys:** Alt+1 is the conversation; Alt+2 to Alt+5 open Progress, Files, Technical, Details.

**Left:**
- There is no rename (the server has no rename call).
- Not checked: a screen reader on the folded steps, and themes other than light and dark.

## Strip and composer polish (19 Nov)

**Strip:**
- One height (40 px) and one button size (32 x 32, 16 px glyphs), with even gaps.
- **Left:** Back and Forward; Tasks | Harness; the list toggle, Settings and Help.
- **Centre:** the task's small title.
- **Right:** the pane toggles (icons), the needs-you jump, the window controls.
- Empty space between the groups stays draggable. The coordinator's "Native title bar behaviour"
  block (app-region drag / no-drag) is kept. Every interactive element in the bar is a button,
  which that block's no-drag selector already matches.

**Task list:** "New task" and "Search" moved from the bar to the top of the task list. Rows no
longer repeat the step count or the seconds: a row says what the task said or is doing, nothing
more.

**Panes:**
- Side-by-side splits work as well as stacks. Each dock has a direction (`dir`: col or row).
- Dropping a tab on a group's right third (or left fifth) puts it beside the group. Dropping on the
  bottom third stacks it.
- The "+" menu can put a pane beside or under its group, and switch the dock between stacked and
  side by side.
- A side-by-side right dock widens to at least 560 px.
- Open tabs show their names as text (13.5 px) with the icon beside them. The strip toggles stay
  icons.

**Composer:**
- Mode sits on the left of the slim line; effort sits on the right with no chevron. It is still a
  select: click, keyboard, and a focus ring.
- Send is an icon-only round button (accessible name "Continue" or "Send note", Ctrl+Enter in its
  tooltip), shown only when there is text.

## Commands in the chat, tab splits, new palette (19 Nov)

**Details folded away.** The Details pane is gone. Model, mode, cost and folder are in the task
title's hover card (and the folder in its menu). Usage and Context are now two panes with their
own strip icons (gauge and layers).

**Commands in the chat.**
- Typing "/" at the start of the composer opens a small picker above it: `/usage`, `/context` and
  `/help`. Arrows move, Enter runs, Esc closes.
- Each command shows a read-only card at the end of the conversation, marked "only you see this",
  with a close x. It is never sent to the agent and never touches an approval.
- Anything else, including other text starting with "/", is sent as usual.
- Cards are local to the view: up to six per task, gone on reload.

**Tabs side by side.**
- While a tab is dragged over a group, a guide shows four zones: Left, Right, Below, Join.
- Left and Right put the tab beside that group (the dock turns side by side); Below stacks it.
- This works within a single dock and on the tab's own group. For example, Context and Progress
  can sit side by side.

**Smaller details.**
- Icon buttons are tighter: 28 px hit size, focus ring kept.
- Send is a solid return glyph with no circle, in the accent colour only when there is text.
- The composer line shows "model · effort" (for example "deepseek-flash · Default"), which opens
  the effort list. Model choice for a follow-up is not offered: the follow-up call takes no model.
- Each task keeps its own unsent draft. Fixed: a draft used to carry over when switching tasks.

**Per-task mode.** The server cannot change one task's mode. `POST
/api/sessions/{sid}/follow_up` takes only `text` and `effort`, and there is no
`/api/sessions/{sid}/mode`. So the composer line shows this task's mode read-only, with a
tooltip. Wiring it needs either:
- `mode` accepted by follow_up (applied to the next turn, under the same narrowing rule as
  `POST /api/sessions`), or
- `PUT /api/sessions/{sid}/mode {mode}` for a run in progress.

**Palettes.**
- **Dark, redone** (the "dark" theme and the system dark): graphite surfaces in even steps,
  #111215 to #33353b. Secondary text is AA on every surface (5.5 to 6.9:1), and the accent is
  calmer (#8c9cf0). The coloured dark themes keep their accents on the same graphite steps instead
  of near-black.
- **New signature pair, Ledger light and Ledger dark:** paper and graphite, an ink-teal accent,
  amber kept for the person's turn, and the strip half a step off the panes. Text and accent
  contrast measured from 5.25 to 7.97:1.
- Selectable in Settings, Appearance. The old theme names still work.
