# The desktop app (14 Nov 2026)

A desktop application for the harness, for people who are not the author: download, add a model,
give the PC a goal, watch it work, say yes or no when asked, undo what it changed.

## Decisions

- **Shell:** Tauri 2 (a small native window on WebView2) that starts the harness's local server
  as a child process and shows its pages. Chosen over Electron for size and memory (about 10 MB
  and no second browser engine, against about 100 MB and 150 MB of RAM), and over a bare web view
  for its installer, updater, single-instance lock and tray. It needs the Rust toolchain to build.
  `python -m cuse.app` with a plain `pywebview` window stays as the development shell.
- **UI:** plain HTML, CSS and ES modules. No framework and no build step: the files in
  `cuse/app/ui/` are what ships, whichever shell shows them.
- **Packaging:** the server is frozen with PyInstaller and shipped as Tauri's sidecar; Tauri
  bundles an NSIS `.exe` installer and an `.msi`. Per-machine install (a UAC prompt). Windows only.
- **Signing:** none at first: a certificate costs more than the budget allows, so Windows
  SmartScreen warns on first download. The download page gives the SHA-256.
- **Data:** an installed copy keeps everything under `%APPDATA%\cuse\` (`CUSE_HOME`): `cuse.toml`,
  `policy.toml`, `keys.dat`, `sessions/`, `memory/`, `skills/`. A checkout keeps using the repo.
- **Keys:** stored with Windows DPAPI (`CryptProtectData`, per user), never in plain text, never
  sent to the UI: the UI learns only whether a provider has a key.

## Layout

```
cuse/app/
  __main__.py     python -m cuse.app  (flags: --port, --no-window, --dev, --parent-pid)
  server.py       the local HTTP server and the event stream
  runs.py         running sessions: threads, stop, messages, pending requests
  approver.py     an Approver that asks the UI and waits
  store.py        CUSE_HOME, settings, keys (DPAPI)
  window.py       the pywebview window (development shell)
  ui/             index.html, app.css, app.js, modules, icons
desktop/          the Tauri shell: src-tauri/ (Rust, tauri.conf.json), build.ps1
packaging/        cuse-server.spec (PyInstaller, the sidecar)
```

## The server

`127.0.0.1` on a free port. Every request carries the token the window was opened with
(`X-Cuse-Token`, or `?token=` for the event stream). No other origin is answered. JSON in and out.

| Method and path | Does |
|---|---|
| `GET /api/state` | `{version, home, workdir, config: {mode, toolsets, limits, browser, memory, models: {role: [..]}}, providers: [{name, kind, url, has_key}]}` |
| `GET /api/sessions?q=` | newest first: `[{id, goal, status, started, ended, steps, seconds, cost, verified, folder, mode, workdir, toolsets, model, paused_seconds}]` (with `q`, also `snippets`, matched words in `[ ]`, shown bold from text nodes under the session); `started`/`ended` are seconds since the epoch (as is every event's `t`). status: `running`, `waiting` (on the person), `paused`, `done`, `gave_up`, `stopped`, `error`, `out_of_budget` |
| `POST /api/sessions` | `{goal, mode?, driver?, workdir?, toolsets?, browser?}` → `{id}`; the run starts |
| `GET /api/sessions/{id}/events?after=seq` | `{events: [...], status, pending: [...]}`: the session log as written |
| `POST /api/sessions/{id}/stop` | stops the run |
| `POST /api/sessions/{id}/resume` | carries on a stopped run |
| `POST /api/sessions/{id}/message` | `{text}`: a note from the person, read by the model before its next step |
| `DELETE /api/sessions/{id}` | removes a finished session's folder |
| `GET /api/sessions/{id}/changes` | the backups made: `[{n, tool, paths, when}]` |
| `POST /api/sessions/{id}/undo` | `{n?}` → `{restored: [...]}` |
| `GET /api/sessions/{id}/file?path=` | a text file under the session folder or its working folder, or one the run wrote, capped at 200 KB; a picture (png, jpg, gif, webp) as a data URL with `image: true`, capped at 5 MB |
| `POST /api/sessions/{id}/pause`, `/unpause` | waits (or carries on) between steps; status `paused`; a `pause {on}` event |
| `POST /api/sessions/{id}/checkpoint` | `{label?}` → the `checkpoint {label, backup}` event |
| `POST /api/sessions/{id}/rewind` | `{seq}` of a checkpoint, run not going → `201 {id, restored}`: backups after it put back, a fork made |
| `POST /api/sessions/{id}/follow_up` | `{text}`: carries a finished, stopped or forked run on with the next request |
| `GET /api/sessions/{id}/artifacts` | `[{path, name, how, exists, size, image}]`: files the run wrote, backed up, or pictures in its folder |
| `GET /api/sessions/{id}/export?format=md\|json` | `{filename, kind, content}` |
| `POST /api/pick-folder` | `{start?}` → `{path}` ("" when cancelled): the native folder dialog |
| `GET /api/doctor` | `{rows: [{what, ok, detail}]}`: the checks of `cuse doctor` plus home and versions |
| `GET /api/doctor/security` | `{rows: [{severity, what, fix}]}`: `cuse.doctor.security`, worst first; read-only (Settings, About, "Security check") |
| `GET /api/mcp` | `{servers: [{name, configured, command, state, error, tools, skipped}]}`: `mcp.manager().status()` merged with `[mcp.*]`; `state` is `running`, `failed` or `not started yet` (Settings, Connections) |
| `GET /api/hooks` | `{hooks: [{on, match, run, timeout}]}`: `Config.hooks`, read-only (Settings, Connections) |
| `GET /api/sessions/{id}/context` | `{parts, total, limit}`: `loop.context_report` (inspector, Details, a stacked bar) |
| `POST /api/sessions/{id}/compact` | `{keep?}` → `{before, after, stage}`: `loop.compact_now`; 409 while the run is going |
| `GET /api/harness/overview?days=`, `/suites`, `/runs`, `/runs/{id}`, `/compare?a=&b=`; `POST /api/harness/suites/{set}/run` | the Harness views (docs/designs/app-controls.md, section 2) |
| `POST /api/requests/{rid}` | answers a pending request: `{answer: once\|session\|always\|no}` or `{text}` |
| `GET /api/stream` | server-sent events, one JSON object each (below) |
| `GET`, `PUT /api/settings` | mode, toolsets, limits, browser, memory, models per role |
| `PUT`, `DELETE /api/keys/{provider}` | `{key}`; stores or removes it |
| `POST /api/providers/{name}/test` | one tiny call: `{ok, detail, seconds}` |
| `GET`, `PUT /api/memory` | `{content}` |
| `GET /api/skills`, `GET`/`PUT`/`DELETE /api/skills/{name}` | list, read, write, remove |
| `GET`, `PUT /api/policy` | the gate's rules: `{deny: [..], ask: [..], allow: [..]}` |
| `POST /api/reveal` | `{path}`: shows a session or working folder in Explorer; nothing else |

The stream carries:

```
{"type": "event",   "session": id, "event": {...}}        every session-log event as it is written
{"type": "status",  "session": id, "status": "...", "paused_seconds": n}   the header's clock subtracts paused time
{"type": "request", "session": id, "request": {"id", "kind": "approval", "tool", "args", "why", "what"}}
{"type": "request", "session": id, "request": {"id", "kind": "question", "question"}}
{"type": "settled", "session": id, "id": rid}             a request was answered or timed out
```

A run's settings are `config.load(workdir=<its working folder>)`: the project file may only narrow,
and a run's own mode or tool sets cannot widen what it narrowed. What it tried to widen is the
`project_settings` event, drawn as a harness note at the top of the transcript. Every mode of
`config.MODES` is accepted; the interface names them from one list in `ui/store.js`. The streamed
reply row shows the newest lines only (at most five), is never announced piece by piece, and is
cleared when the run stops.

A request that gets no answer in `limits.approval_seconds` is a "no". A message from the person
enters the log as a `user` event before the next model call (`loop` reads `ctx.state["inbox"]`).

## The interface

One full-width window, like Claude Code: the run fills it. Two side panels can be shown or hidden
and the choice is remembered.

- **Centre: the run, always.** A readable column (about 860 px at most, centred) in the full
  window. The goal as the title, with status, elapsed time and cost. Below it the transcript: one
  row per step.
  - A tool call is one line: an icon for its kind, a plain-words summary ("Opened
    books.toscrape.com", "Ran a command", "Wrote travel.txt"), its duration, and a mark when it
    failed or changed nothing. Clicking it opens the arguments and the result, monospaced.
  - What the model says is plain text, quiet.
  - Harness notes (reminders, compaction, retries) are small and grey, folded by default.
  - An approval is a card in the flow: what it wants to do, why it is being asked, and
    **Allow once**, **Allow for this run**, **Always allow**, **Don't allow**. Keys 1 to 4.
  - A question from the agent is a card with a text field.
  - The end of a run is a card: the answer, whether the check agreed, steps, time, tokens, cost.
  - At the bottom, the composer: while idle it takes a new goal; while a run is going it takes a
    note to the agent, and shows **Stop**.
- **Left panel, 260 px: sessions** (`Ctrl+B`). "New task" at the top, then sessions by day: one
  line of the goal, a status dot, the time. A search field filters them. Settings at the bottom.
  Hidden, it leaves a thin strip with New task, the toggle and Settings.
- **Right panel, 320 px: the inspector** (`Ctrl+I`), hidden until asked for. Tabs: **Plan** (the
  checklist, live), **Changes** (files the run changed, each with Undo), **Details** (model, mode,
  working folder, tools, budgets used). With it hidden, the current plan step shows as one quiet
  line above the composer.
- A top bar of one row carries the two panel toggles, the session's title and the window's drag
  region; nothing else.

New task is a centred sheet, not a page: the goal (multi-line), then one quiet row of choices
with sensible defaults: mode (Ask before risky actions / Follow the goal / Plan only), working
folder, model, browser (hidden / visible), and which tool sets are on.

Settings is a page with sections: Models and keys (per provider: key, test button, the model for
each role), Permissions (mode; the rules, editable), Limits, Memory, Skills, Connections (MCP
servers and hooks, read-only: edited in `cuse.toml`), About (with the Security check).

First run (`tests/harness/test_first_run_app.py`): a short sheet that asks for one model (a key for a hosted one, or a local Ollama
address), tests it, and ends. Nothing else is asked.

## The look

Professional and quiet. It should read as a tool, like a good code editor or a mail client.

- **Colour:** neutral greys, one accent used sparingly (a muted ink blue, `#3b5bdb` range, for
  focus, links and the primary button only). Status uses small dots: green done, amber waiting,
  red failed, grey stopped. No gradients, glows, sparkles or coloured backgrounds. Light and dark
  follow the system; both are designed, not inverted.
- **Type:** the system UI face (`Segoe UI Variable`, then `system-ui`), 13 px body, 1.5 line
  height; `Cascadia Code`, then `Consolas`, for code. No web fonts: the app works offline.
- **Space and line:** a 4 px grid; hairline borders (`1px`, low contrast); 6 px radii; no shadows
  except on sheets and menus.
- **Motion:** 120 ms or less, opacity and position only; none when the system asks for reduced
  motion.
- **Density:** many steps fit on a screen; rows are 28 to 32 px.
- **Words:** plain verbs, sentence case, no exclamation marks, no "AI" in the chrome.
- **Keyboard:** everything reachable. `Ctrl+N` new task, `Ctrl+K` command palette, `Ctrl+F`
  search sessions, `Esc` closes, `Ctrl+.` stop, `Ctrl+Enter` send.
- **Access:** visible focus rings, AA contrast in both themes, roles and labels on every control,
  the live transcript announced politely.
- **Icons:** a small set of 1.5 px line icons drawn for the app, inline SVG.

Empty states say what to do in one line. Errors say what happened and what to try.

## The shell and the server

The shell starts the server with `--no-window --parent-pid <its own pid>`. The server prints one
JSON line on stdout when it is ready, `{"port": n, "token": "..."}`, and the shell opens its window
at `http://127.0.0.1:<port>/?token=<token>`. The server exits when that parent process is gone, so
a crashed shell never leaves a server running. A second launch brings the first window forward.

## UI pass, 17 Nov

A look over the app in the mock server (`cuse/app/ui/dev/mock_server.py`), dark and light, wide
and 375 px wide. Most of it held up; three real faults were fixed.

- **Approval keys 1-4 are harder to press by accident.** A held (auto-repeating) key no longer
  answers, nor does a key typed while focus is in a field, an editable area or the terminal, nor
  any key in the first 0.8 s after the card first appeared (measured from first sight, so a
  redraw does not restart it). The digit now clicks the card's own button.
- **One answer per approval card.** The four buttons lock on the first click or key, so a double
  click cannot send two answers; they unlock if the answer did not reach the server.
- **Narrow windows (under 760 px).** The runs panel used to stay docked and squeeze the run to a
  sliver, which made an approval card unreadable. It now floats over the run with a scrim (like
  the inspector under 1100 px), the strip stays beside it, a click outside or picking a run closes
  it, and a narrow window opens with it closed. The run column padding drops to 16 px, the
  approval buttons and the composer bar wrap, and the composer hint is hidden.

Nothing about what an approval says, shows or defaults to was changed.

Done when: at 375 px the approval card shows all four answers and the exact-action toggle with
no sideways scroll; a held "3" answers nothing; a double click on "Allow once" sends one answer.

## UI round, 22 Nov (second)

- **Sidebar.** Top row: New workspace (top left; opens New task with the add-workspace form) and
  New task. Below them one Search box: it matches a chat's goal or its workspace's name or folder,
  and shows the matches grouped by workspace (live ones too). Esc clears it; Ctrl+K still opens
  the palette.
- **Pane tabs.** A tab shows its icon; only the open tab also shows its name. A small grip (⋮⋮)
  on the tab drags it; a press on the name is a click. Dropping is purely directional, from where
  the drag started: right docks it to the right, down below, left to the left, up above. Over a
  group it goes beside or under that group; over the task it goes to the right dock (left end
  when dragged left) or below the task. On a tab bar it joins that group. No overlay buttons.
  A pane does not repeat its tab's name as a first heading. Switching tabs never takes the
  chat out of the page, so its scroll stays.
- **Look.** One identity colour, purple, across System, Light and Dark; a Black (OLED) theme with
  true black surfaces. Segoe UI Variable, body 13.5 px, headings 600, one spacing scale
  (4/8/12/16/24); icon buttons 26 px with less padding.
- **Plugins.** Settings › Plugins lists the plugins shipped with cuse (`GET /api/plugins/defaults`)
  with ticks; Add ticked plugins sends `POST /api/plugins {defaults: [names]}`.
- **Limits.** Tokens and Cost ($) show together; with a cost the run stops at whichever comes first
  (`[limits] limit_by = "both"`), without one tokens only.
- **Compact card.** The field and Compact now are one height (32 px), aligned, 8 px apart.

Done when: each of the above works on the mock and in the real window, and the tests pass.

## Minimal look and a remembered window (22 Nov, third)

- **The look the owner chose:** neutral greys (sidebar #1c1c1e, page #18181a, raised #2a2a2d),
  few lines, a quiet purple (#8b7cf0) only on send, focus and selection; primary buttons are a
  filled grey with a thin edge.
- **Sidebar:** a full-width New task; Plugins, Harness and Commands as plain links; a "Workspaces"
  header with search and New workspace icons (the search box opens on demand); each workspace a
  folder row with its tasks nested under it. Needs you and Running stay on top when not empty.
- **New task:** a centred title; workspace and mode as pills above one rounded box; attach and
  effort on the left inside it, the model and a round send on the right; ideas as pills below.
- **Remembered window:** the server listens on the port it used last time when it is free
  (`<home>/app-port`, checked with an exclusive bind), so the window's address, and with it the
  saved pane layout and theme, stay the same across restarts. `--port` still wins.

## 23 Nov round

- **Panes, rebuilt.** A dock is a row of columns; a column is a stack of groups; a group holds
  tabs (`layout.side.cols[].groups[]`; the older one-direction form is converted on load). The
  tab strip shows icons only; the open tab's name heads its pane with its close button. A tab
  drags by its icon (5 px of movement; less is a click) or by its grip. Dropped on a tab strip it
  joins that group at the nearest gap. Dropped elsewhere, the nearest edge of what is under the
  pointer decides: near a group's left or right edge it becomes a new column beside it; near its
  top or bottom edge it stacks above or below it; over the task, near the right edge it opens a
  column at the end of the right dock, near the left edge one at its start, near the bottom a
  column in the dock below. Esc cancels. A lone tab dropped beside its own group does nothing.
  Each new column on the right widens the dock by 280 px, leaving the chat at least 360 px.
- **Sidebar.** `<icon> <name>` rows: New, Search (tasks, workspaces and commands), Plugins,
  Scheduled (`GET /api/schedules`, read-only). Harness is only in the title bar: one button per
  destination. Workspaces has one icon, New workspace. The sidebar resizes from its right edge
  (200 to 520 px, kept on the device; double-click resets).
- **Workspaces.** Add workspace opens Windows' folder picker; the folder's name is the name.
- **Failed tasks.** A red "Failed" (or Stopped, Gave up, Out of budget) pill and the reason.
- **New task.** "+" attaches; pictures show as 56 px tiles, documents as a type badge and name.
  Model and effort read as words (no chevrons). The send button has one hover state. Model,
  browser and tools is a card: labelled selects, switches, tool sets as toggle pills.
- **Commands in the chat.** A running command's output streams in a scrolling box that follows
  the end; a finished command's output sits in its disclosure the same way.
- **OLED2.** Black with signal colours (`data-signals="on"`): blue when the context has room,
  yellow for doubts and the middle range, red when nearly full or failed.

## 23 Nov, second round

- Panes have no tab strip: the task's top bar opens and closes them. A new pane goes under those
  already open; a column scrolls when its panes (220 px at least) do not fit. A pane drags by its
  name to an edge of another pane or beside or under the task.
- The sidebar's folder icon opens Windows' folder picker at once; the folder's name names the workspace.
- Every overlay (Search, Scheduled, other sheets) has the Settings surface (`--bg`).
- The task's send button is round and steady on hover, with the same arrow as New task.
- Attachments sit at the top of the box as 104 px tiles.

Done when: no `.pn-bar` is shown; opening a pane from the top bar adds it at the bottom and in
view; the folder icon opens the picker without the New task screen; the tests pass.

## Per-prompt actions (23 Nov)

Under each of the person's prompts (the goal and every follow-up), on their own line below the bubble and right-aligned, quiet until hovered (always shown
on touch): how long ago ("4 minutes ago", the clock time as its tooltip), then four icon buttons.

- **Branch** (branch icon): a new conversation from this point. The run is forked to just before
  the prompt (`Session.fork`, as rewind does); nothing runs, and the prompt waits in the fork's box.
- **Retry** (circular arrow): the same fork, and the same prompt sent again.
- **Edit** (pencil): a sheet with the prompt; Run makes the fork and sends the edited text.
- **Copy**: the prompt's text to the clipboard.

At the goal there is nothing before it: Retry and Edit start a new run with the same settings, and
Branch opens New task with the goal filled in. A note sent during a run gets Copy only. The original
conversation is always kept; files a run changed are not put back (rewind to a checkpoint does that).
A running task must be stopped first. Retry and Edit start work, so they are refused while an
update is required.

Server: `POST /api/sessions/{sid}/from-prompt` `{seq, action: branch|retry|edit, text}` returns
`{id, text}` (`id` null for Branch at the goal). `Runs.from_prompt` does the work.

Done when: the four buttons show under each prompt with their tooltips; Retry and Edit make a
fork that runs the prompt (`test_branch_retry_and_edit_at_a_prompt`); Branch makes a fork that runs
nothing; the original keeps all its turns.

## Notifications (26 Dec 2026)

The owner asked for one whenever cuse has a question. When a question or a permission request opens and
no cuse window has the focus, Windows shows a notification with a sound: "cuse has a question" and its
words, or "cuse needs your permission" and what the call would do, cut to 200 characters. It only tells;
nothing can be answered from it. The floating card shows as before. `cuse/app/attention.py` decides,
`agent/notify.py` shows it; the words reach PowerShell by the environment, never in the command. It never
holds up the request. Windows only, the app only (not the terminal). Windows lists it under "Windows PowerShell".
