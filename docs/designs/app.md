# The desktop app (14 Nov 2026)

A desktop application for the harness, for people who are not the author: download, add a model,
give the PC a goal, watch it work, say yes or no when asked, undo what it changed.

## Decisions

- **Shell:** a native window holding a web view (`pywebview` on WebView2, already a dependency),
  over a local server in the same Python process. One language, one process, no Node toolchain.
- **UI:** plain HTML, CSS and ES modules. No framework and no build step: the files in
  `cuse/app/ui/` are what ships.
- **Packaging:** PyInstaller (one folder) and an Inno Setup installer. Windows first; the harness
  itself is Windows-only today.
- **Data:** an installed copy keeps everything under `%APPDATA%\cuse\` (`CUSE_HOME`): `cuse.toml`,
  `policy.toml`, `keys.dat`, `sessions/`, `memory/`, `skills/`. A checkout keeps using the repo.
- **Keys:** stored with Windows DPAPI (`CryptProtectData`, per user), never in plain text, never
  sent to the UI: the UI learns only whether a provider has a key.

## Layout

```
cuse/app/
  __main__.py     python -m cuse.app  (flags: --port, --no-window, --dev)
  server.py       the local HTTP server and the event stream
  runs.py         running sessions: threads, stop, messages, pending requests
  approver.py     an Approver that asks the UI and waits
  store.py        CUSE_HOME, settings, keys (DPAPI)
  window.py       the pywebview window
  ui/             index.html, app.css, app.js, modules, icons
packaging/        cuse.spec, installer.iss, build.ps1
```

## The server

`127.0.0.1` on a free port. Every request carries the token the window was opened with
(`X-Cuse-Token`, or `?token=` for the event stream). No other origin is answered. JSON in and out.

| Method and path | Does |
|---|---|
| `GET /api/state` | `{version, home, workdir, config: {mode, toolsets, limits, browser, memory, models: {role: [..]}}, providers: [{name, kind, url, has_key}]}` |
| `GET /api/sessions?q=` | newest first: `[{id, goal, status, started, ended, steps, seconds, cost, verified}]`. status: `running`, `waiting` (on the person), `done`, `gave_up`, `stopped`, `error`, `out_of_budget` |
| `POST /api/sessions` | `{goal, mode?, driver?, workdir?, toolsets?, browser?}` → `{id}`; the run starts |
| `GET /api/sessions/{id}/events?after=seq` | `{events: [...], status, pending: [...]}`: the session log as written |
| `POST /api/sessions/{id}/stop` | stops the run |
| `POST /api/sessions/{id}/resume` | carries on a stopped run |
| `POST /api/sessions/{id}/message` | `{text}`: a note from the person, read by the model before its next step |
| `DELETE /api/sessions/{id}` | removes a finished session's folder |
| `GET /api/sessions/{id}/changes` | the backups made: `[{n, tool, paths, when}]` |
| `POST /api/sessions/{id}/undo` | `{n?}` → `{restored: [...]}` |
| `GET /api/sessions/{id}/file?path=` | a text file under the session folder or its working folder, capped at 200 KB |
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
{"type": "status",  "session": id, "status": "..."}
{"type": "request", "session": id, "request": {"id", "kind": "approval", "tool", "args", "why", "what"}}
{"type": "request", "session": id, "request": {"id", "kind": "question", "question"}}
{"type": "settled", "session": id, "id": rid}             a request was answered or timed out
```

A request that gets no answer in `limits.approval_seconds` is a "no". A message from the person
enters the log as a `user` event before the next model call (`loop` reads `ctx.state["inbox"]`).

## The interface

Three columns; the outer two collapse.

- **Left, 260 px: sessions.** "New task" at the top, then sessions by day: one line of the goal,
  a status dot, the time. A search field filters them. Settings at the bottom.
- **Centre: the run.** The goal as the title, with status, elapsed time and cost. Below it the
  transcript: one row per step.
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
- **Right, 320 px: the inspector.** Tabs: **Plan** (the checklist, live), **Changes** (files the
  run changed, each with Undo), **Details** (model, mode, working folder, tools, budgets used).

New task is a centred sheet, not a page: the goal (multi-line), then one quiet row of choices
with sensible defaults: mode (Ask before risky actions / Follow the goal / Plan only), working
folder, model, browser (hidden / visible), and which tool sets are on.

Settings is a page with sections: Models and keys (per provider: key, test button, the model for
each role), Permissions (mode; the rules, editable), Limits, Memory, Skills, About.

First run: a short sheet that asks for one model (a key for a hosted one, or a local Ollama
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
