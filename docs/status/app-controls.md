# App controls, Harness data, look and motion: status (16 Nov 2026)

Design: `docs/designs/app-controls.md`. Nothing committed.

## Part A: run controls (works, seen in the browser against the real server)
- Pause / Resume: the run waits after the step under way and shows "Paused". Resume carries on. In the live run, 25 s paused did not count: end seconds were 5.3.
- Checkpoint: works on live and finished runs. It shows as a row in the transcript.
- Rewind here: asks first (the card says that clicks, messages and commands are not undone). It puts the backups back and opens the fork. The composer then says "Continue" and sends a follow-up.
- Export menu: Markdown or JSON, saved as a download. The route was checked. A real download was not clicked.
- Preview: works for text in Artifacts and Changes. Pictures are covered by a unit test.
- Open trace (step body, Artifacts): opens Traces on that session and event.
- Diagnostics: available in Settings, Workspace and in the palette. It shows the real doctor rows.
- Artifacts tab: lists files the run wrote, backups and pictures, with their size and whether they still exist. Each has Preview, and Show for files in the run's own folders.
- Browse in New task: wired to `POST /api/pick-folder` (tkinter dialog). Tested only with a stand-in picker. It was not clicked live because it would open a native dialog on the owner's desktop.
- The mock server has the same routes. They were only parse-checked, not opened in the browser.

## Part B: Harness on real data (works)
- Overview: done rate, checked-and-agreed count, refused finishes, median time and cost, the done-per-day chart, latest runs, and the gates. No `[harness.gates]` exists, so the page says how to add one.
- Suites: 7 sets with their task counts and last result. "Run" asks first, showing the task count, the cost estimate and whether a browser is needed. Cancelled; no suite was started.
- Runs: the bench result list, a run's tasks, and Compare. The table scrolls inside its panel at 800 px.
- Traces: the event timeline with time, duration and tokens. The detail shows arguments, result, the gate's decision and the checker's facts, plus Copy JSON and Open the run.
- Datasets, Baselines and Schedules are removed.

## Part C: look and motion (works)
- Codex's pair is back as the opt-in themes "Rose light" and "Rose dark". Its error colour was moved off the accent. The base `:root` is light, and System follows the OS.
- Motion: page and panel entry, list items entering, a pulse on the running dot, hover lift on cards, sheets animating in and out, menus and toasts. Timings are 150-250 ms, using transform and opacity only.
- Motion is off under prefers-reduced-motion and when the new Settings toggle "Reduce motion" is on. The toggle is remembered, and `theme.js` applies it before the first paint.
- Contrast: a script checked every theme for at least 4.5:1 (text, link, ok, warn and bad on all surfaces, and button text on the accent). It now passes in all 10 themes after the fixes appended to `app.css`.
- The development window has a normal frame again, so it is resizable and snaps. pywebview 6.2 has no edge hit-testing for frameless windows. Not opened live.
- Seen in light, dark (system), Rose dark and Ocean light, at 1280 and 800 wide. No page-level horizontal scroll and no JS errors in the console. The only errors logged were 401 and reset responses on the old stream after server restarts.

## Live run
"Write the numbers 1 to 5 … numbers.txt, then read it back", with tool sets core and files, in a scratch folder.
1. Paused after the first step, then made a checkpoint while paused.
2. Resumed; the run finished done and was checked.
3. Rewound to the checkpoint, which made a fork.
4. Follow-up "append 6": the write was approved once, and the run finished done (file is 1-6).
5. Rewound the fork: numbers.txt was restored to 1-5.

## Tests
- New: `tests/harness/test_app_controls.py` (8) and `tests/harness/test_harness_data.py` (4). All pass.
- `pytest tests/harness`: 934 passed, 5 skipped, 1 failed. The failure is `test_browser_tools.py::test_a_sub_agents_tab_opens_behind_and_its_close_leaves_the_parents` (FakePage has no `opened`). It is in another builder's `cuse/tools/browser.py` change.

## Not done / notes
- Export uses a browser download; there is no Tauri save dialog.
- The run header's clock counts paused time. Only the end record leaves it out.
- Diagnostics checks for keys but does not call the models (the same as `cuse doctor`).

## UI pass, 17 Nov (docs/designs/app.md, "UI pass, 17 Nov")

- Built and checked in the mock server: approval key guard (no repeat, not while typing, 0.8 s
  after first sight), buttons lock after one answer, runs panel floats under 760 px, wrapping
  approval buttons and composer bar.
- Untested: the real server with a live approval; the Tauri window at narrow widths.

## Visual overhaul "Whose turn", 17 Nov (docs/designs/app-visual.md, "As built")

- Built and checked in the mock server, light and dark, 1280 and 375 px: the turn band (working,
  needs you with the 240 ms fill, paused, done, done not confirmed, doubted, failed), the rail with
  numbered nodes and the approval card on it, runs-list notches with "Needs you", Bahnschrift
  numbers. UI tests pass (282). Shots in `docs/status/shots/app-visual-*.png`.
- Untested: the real server and the Tauri window; the band's paused line with a real
  `[desktop] handover_key`; Windows high-contrast mode.
- **Calm desk redesign (17 Nov, `docs/designs/app-redesign.md`)**: built and checked in the mock
  (dark and light, 1440, 1100x700, 800x600). Refined surfaces, one type and spacing scale,
  resizable remembered sidebar, clearer status words, answer-first result card with a visible
  verification chip, rebuilt composer (Esc leaves the field). UI tests pass (282). Shots in
  `docs/status/shots/redesign-*.png`. Untested: Tauri window, display scaling above 150 %.
- **App v3 "Desk and ledger" (17 Nov, `docs/designs/app-v3.md`)**: frontend rebuilt (replaces Calm
  desk; old version tagged `ui-calm-desk`): app rail, task column grouped by Needs you / Running /
  Pinned / day with two-line previews and hover actions, search palette with snippets and filters,
  a New task screen, a task workspace with header, attention area, Overview / Activity / Technical
  / Files tabs and a "Continue this task" dock. Approval guards and locking carried over. Checked
  in the mock (dark and light, 1440, 1100x700, 900x600); UI tests pass. Shots in
  `docs/status/shots/v3-*.png`. Untested: real server, Tauri window, dev window controls, scaling.
- 18 Nov, micro UI and navigation (`docs/designs/app-v3.md`, last section): custom select with consequences, menu, drawer (file preview), tooltip with keys, segmented, switches, instrument context meter, toasts; view history (Alt+Left/Right, mouse buttons), per-task tab and scroll memory, breadcrumb, Ctrl+J and "needs you" button, `?` shortcuts sheet, focus landing. Bugs fixed: plan step "in progress" on ended tasks, clip mojibake, header rebuilt each second, settings focus loss. UI tests pass; checked in the mock dark and light. Shots `docs/status/shots/v4-*.png`. Untested: screen reader, Tauri, real mouse side buttons.
- 18 Nov, arrangement and polish (`docs/designs/app-v3.md`, last section): Help with "Where things are", task column only in task views, labelled More menu, glance links; Windows-style title bar (`?chrome=1`, `?chrome=preview`); still first-load shell with fade; kind glyphs; palette grouping and colour; new 20-grid icon set with one stroke weight; short-window Continue box; full "Don't answer". UI tests pass. Shots `docs/status/shots/v5-*.png`. Untested: real frameless window (shell needs `decorations(false)` and a window API), other themes, screen reader.
- 18 Nov, less and a new way around (`docs/designs/app-v3.md`, last section): the title bar is the navigation (arrows, Tasks | Harness switch, search, needs-you, New task, Help, Settings); rail and breadcrumb removed; Settings is an overlay over the current place; a task is one page with Steps / Technical / Files opening over it (no "Overview"); 30 cuts listed with reasons; Run again only where it helps. UI tests pass; mock walked in light and dark. Shots `docs/status/shots/v6-*.png`. Untested: screen reader, other themes.
- 19 Nov, panes, Markdown and quieter states (`docs/designs/app-v3.md`, last section): conversation main pane with draggable, splittable, remembered side panes (Progress, Steps, Files, Technical, Details); safe Markdown answers with path previews; success unmarked, bad end a red mark, may-be-wrong amber; composer with send only on text and effort/mode below; Ctrl+/-/0/wheel zoom; Run again removed; title bar live over Settings; new gear icon. UI tests pass; mock checked light/dark and 125%. Shots `docs/status/shots/v7-*.png`. Untested: screen reader on panes, WebView2 zoom keys.
- 19 Nov, one strip and steps in the conversation (`docs/designs/app-v3.md`, last section): task title, state mark, run buttons and pane icons in the top strip; header row removed; steps folded inline in the conversation (Steps pane removed); Technical sections stacked; usage and context merged into Details; icon tabs; stacked right panes scroll as one; More menu trimmed; green dot removed, red strip with Retry when disconnected. UI tests pass. Shots `docs/status/shots/v8-*.png`. Untested: screen reader on folded steps; rename (no server call).
- 19 Nov, strip and composer polish (`docs/designs/app-v3.md`, last section): strip regrouped and resized (Settings/Help left, pane toggles right, drag space kept); New task and Search at the top of the task list; no step/second counts in rows; side-by-side pane splits; text labels on open tabs; effort right without chevron; icon-only send. UI tests pass. Shots `docs/status/shots/v9-*.png`.
- 19 Nov, commands in the chat, tab splits, new palette (`docs/designs/app-v3.md`, last section): /usage /context /help as local cards with a "/" picker; Usage and Context panes (Details removed); drag zones for side-by-side tabs; tighter icons; filled return glyph; "model · effort" control; per-task drafts; redone dark and new Ledger light/dark. Per-task mode is read-only (server API missing, named in the doc). UI tests pass. Shots `docs/status/shots/v10-*.png`.
- 20 Nov: a task's permission mode can be changed from the composer line; it applies from the task's next request (POST /api/sessions/{sid}/follow_up takes `mode`, checked by _configure as for a new run).
