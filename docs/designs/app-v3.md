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
