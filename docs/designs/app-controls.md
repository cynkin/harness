# The app: real controls, real Harness views, motion (16 Nov 2026)

The owner asked Codex for interface features and motion, expecting the backend to be built
behind them. The review of 15 Nov (`internal notes`) removed two dead buttons
and flattened the look. This design puts both back, working. It replaces "The look" in
`docs/designs/app.md` where the two differ.

## 1. Run controls (every button does what it says)

| Control | Where | Server | Behaviour |
|---|---|---|---|
| **Pause / Resume** | run header, live run | `POST /api/sessions/{id}/pause`, `/unpause` | Sets or clears `ctx.state["pause"]` (a `threading.Event`). The loop waits on it between steps (top of the step loop in `Run.go`, never inside a tool call), still honouring `cancel`. Status `paused` on the stream. Time spent paused does not count against `limits.seconds`. A `pause` event is logged. |
| **Mode** | the permissions chip in the composer | `POST /api/sessions/{id}/mode` `{mode}` | Changes a going run's permission mode from its next action on (see "Mode" below). |
| **Checkpoint** | run header | `POST /api/sessions/{id}/checkpoint` `{label}` | Logs `{"type": "checkpoint", "label", "seq"}` and asks `undo` to mark the current backup number. It is a named point in the run, shown in the transcript. |
| **Rewind to checkpoint** | on a checkpoint row, run not live | `POST /api/sessions/{id}/rewind` `{seq}` | Restores every file backup made after it (`undo`), then forks: a new session whose log is the old one up to `seq`, ready for a follow-up. The old session is kept. The card says plainly that clicks, sent messages and commands already run are not undone. |
| **Export** | run menu | `GET /api/sessions/{id}/export?format=md\|json` | Markdown: goal, plan, each step's summary, the answer, the facts line. JSON: the log. Saved through the save dialog (Tauri) or a download. |
| **Browse** | working-folder chip, New task | `POST /api/pick-folder` | Opens the native folder dialog from the server process (tkinter `askdirectory`, already in the frozen build) and returns the path. |
| **Preview** | a file in Artifacts or Changes | existing `GET /api/sessions/{id}/file` | Text in a sheet, monospaced; images shown (add image types to the route, 5 MB cap). |
| **Open trace** | a run row in Harness, a step | none | Opens the Traces view on that session and step. |
| **Diagnostics** | Settings, About | `GET /api/doctor` | Keys present, each role's first model answering, browser found, Ollama host, home writable, versions. The same checks as `cuse doctor`. |
| **Artifacts tab** | inspector | `GET /api/sessions/{id}/artifacts` | Files the run created or wrote: from `tool` events of the file tools (their `data.path`) plus backups, de-duplicated, each with size, whether it still exists, Preview and Reveal. |

Any button whose backend is not there yet is not shown. No toast may tell the person to
"connect an API".

Mode, while a run goes (26 Dec, the owner's request):
- `Runs.set_mode` sets `mode` in the run's own `Config`, which its gate reads at every check; sub-agents
  share that gate. The model is told nothing. It is logged as `{"type": "mode", "mode", "was"}` and kept
  in `app.json` for the next requests. A follow-up in another mode logs the same event, so the chip shows the mode now.
- An action already allowed goes on. One being judged at that moment is judged again when the mode got stricter (issue 159). A question already open keeps
  waiting for its answer.
- A sub-agent goes by its parent's mode now, or by its agent file's `mode` when that is stricter (issue 157).
- A start and a follow-up are never wider than the mode the folder's project file sets, also when the settings have the same one (issue 158; other ways are left, issue 160).
- The chip shows the gate's own mode while the task runs, else the one its next request takes. A phone's request narrows only
  itself (its event has `once`); a task rewound, branched or retried goes on in the mode it
  had there, but never in a looser one than it has now.
- A stricter mode is always taken. A looser one is never wider than the folder's project file or the organization's `mode_max`; the terminal's `/mode`, which
  always counted at once, keeps the second too.
- A looser mode needs the person's own mouse press (`answer_guard.MODE`); a pick with the keyboard is refused
  with "click the choice with the mouse", as a program could have moved the focus. The same or a stricter mode needs
  none; it names the mode it was chosen on (`was`), and is refused when that changed. Never from a phone.
- Tests: `tests/harness/test_mode_change.py`, `test_mode_holds.py`.

As built (16 Nov):
- The pause is logged by the app as `{"type": "pause", "on": true|false}`; the loop waits
  (`Run.hold`) at the top of `Run.go`'s step loop and again in `Run.act` after the model's reply,
  before its first tool runs (a pause pressed during the model call holds that reply's tools).
  Both move `Run.started` on by the paused time; a stop while paused runs none of the tools.
  A run that ends with a pause open writes `pause {on: false}` before `end`; `paused_seconds`
  also closes an unclosed pause at the `end` event.
- A checkpoint's `backup` field is `undo.mark()`; Rewind calls `undo.restore_after(mark)` (newest
  change first) and `Session.fork(seq)`, which writes the log up to `seq` and a
  `{"type": "fork", "source", "at"}` event. The fork is continued with
  `POST /api/sessions/{id}/follow_up {text}` (loop.run with `follow_up=`); in the run view, the
  composer of a forked run says "Continue". A checkpoint can be added to a finished run too.
- Export answers JSON `{filename, kind, content}`; the page saves it as a download (no Tauri
  save dialog yet).
- `/file` also serves a file the run itself wrote (from the artifacts list) when it lies outside
  the session's working folder, so Preview works for CLI and bench sessions.
- Diagnostics reuses `cuse.tui.commands.doctor_rows` (keys and models are checked for a key,
  not called), without the terminal row, plus home writable and versions. It opens from
  Settings, Workspace and from the command palette.
- Artifacts lists `write_file`, `edit_file` and `download` paths, backups, and pictures in the
  session folder; "Show" appears only when the file's folder is the run's working or session
  folder (`/api/reveal` allows nothing else).

## 2. Harness views on real data

One source: the bench's result files and the session logs. New module `cuse/app/harness_data.py`;
routes under `/api/harness/`. Nothing in `views/harness.js` may be a constant.

| View | Route | Data |
|---|---|---|
| **Overview** | `GET /api/harness/overview?days=30` | From session `end` events and bench results: pass rate, verified of total, finishes the checker refused, median seconds and cost per run, a daily trend. Release gates are thresholds in `cuse.toml` `[harness.gates]` (pass rate, false-claim rate, median time) compared with the last bench run. |
| **Suites** | `GET /api/harness/suites` | The sets in `bench/harness_tasks.toml`: tasks, tool sets, last result, last run date. **Run suite** asks first, showing the task count and an estimated cost from the last run, then `POST /api/harness/suites/{set}/run` starts `scripts/bench_harness.py` as a child process. |
| **Runs** | `GET /api/harness/runs`, `GET /api/harness/runs/{id}`, `GET /api/harness/compare?a=&b=` | Stored bench results (`runs/bench/*.json`): per task pass, steps, seconds, cost. Compare lists tasks that changed between two runs. |
| **Traces** | existing `/api/sessions/{id}/events` | The timeline of one session: every event with its time, duration, tokens; the detail pane shows arguments, result, the gate's decision, the verifier's facts. Screenshots through the file route. |
| **Datasets, Baselines, Schedules** | none yet | Hidden until designed (`next-features.md` 5 covers schedules). |

An installed copy has no `bench/` folder: Suites and Runs then say so in one line, and Overview
and Traces work from sessions alone.

As built (16 Nov): results are read from `runs/bench_harness/<stamp>/results.jsonl` (the bench's
real folder). A suite's "last result" is the newest bench run that holds any of its tasks. The
estimate is that run's cost for those tasks. The false-claim rate is the share of `done` rows
the bench judged failed. With no `[harness.gates]` in cuse.toml the Overview says how to add one.
Run suite starts `python scripts/bench_harness.py --set <set>` (one at a time, 409 otherwise).

## 3. Look and motion

The owner wants a designed interface with motion, not the flat one. Start from Codex's
stylesheet (saved by the reviewer; if the scratch copy is gone, take it from the commit before
2681d9c in `git stash`-free fashion: `git show 2681d9c^:cuse/app/ui/app.css` is the pre-Codex
file, and the review file describes Codex's block) and keep the review's bug fixes.

- **Themes:** Codex's themes come back, including its default pair. Light and dark still follow
  the system on first run, and the base `:root` must be the light theme, so a PC in light mode
  never gets a black window.
- **Motion:** page and panel transitions, list items entering, the running-step pulse, hover
  lift on cards, sheet open and close. 150 to 250 ms, ease-out, transform and opacity only.
  All of it is switched off under `prefers-reduced-motion` and by a Settings toggle.
- **Kept from the review:** error colour distinct from the accent; AA contrast in every theme;
  no text in gradients; table headers and chart labels fixed; the window controls only in the
  frameless development window, which must be resizable from its edges (use pywebview's
  `easy_drag=False` with a resize border, or go back to a normal frame).
- **Not negotiable:** untrusted text is never inserted as HTML; an approval card never invents
  a reason; no control without a working backend.

As built (16 Nov): Codex's default pair is back as the opt-in themes "Rose light" and "Rose
dark" (its error colour moved to an orange-red so it is not the accent); system, Light and Dark
keep the neutral ink look, and the base `:root` is light. Motion is one block at the end of
`app.css` (`m-*` keyframes, 150-250 ms); `html.reduce-motion` (Settings, Appearance, "Reduce
motion", stored as `cuse.reduce-motion`, applied before first paint by `theme.js`) and
`prefers-reduced-motion` switch all of it off. Every theme passes 4.5:1 for text, links and
status colours on every surface. The development window went back to the normal Windows frame
(pywebview 6.2 cannot resize a frameless WinForms window from its edges).

## Terminal (checkpoints and rewind)

- `undo.checkpoint`, `undo.rewind` and `undo.auto_checkpoint` are the one path; the app's routes and
  the terminal both call them.
- At the start of every follow-up turn (app `follow_up`, terminal next message) a checkpoint
  "Before: <request>" is made unless `run.auto_checkpoint` is off. A new goal makes none.
- `/rewind` lists the checkpoints (oldest is 1); `/rewind n` puts back the files changed after it and
  switches the conversation to a fork cut at it; the old session is kept. Like the app it needs
  the run stopped (the terminal refuses it while a run goes). Clicks and commands already run are
  not undone.

## Files

- Server: `cuse/app/server.py` (routes), `cuse/app/runs.py` (pause, checkpoint, rewind),
  `cuse/app/harness_data.py` (new), `cuse/undo.py` (checkpoint mark), `cuse/loop.py` (the pause
  wait: one place), `cuse/session.py` (fork up to a seq).
- UI: `cuse/app/ui/**`, the mock server gets the same routes.

## Done when

- Unit tests for every new route, pause (a scripted run stops between steps and resumes),
  rewind (files restored, fork made), artifacts, export, harness data from fixture logs.
- In the browser against the real server: every button in the run view and the Harness views
  either works or is absent; no console errors; light, dark and each theme; 800 and 1280 wide;
  reduced motion.
- A real run: pause, resume, checkpoint, finish, rewind, follow-up on the fork.
