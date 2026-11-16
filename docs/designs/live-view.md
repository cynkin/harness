# Seeing the agent work: live shell and the browser pointer (16 Nov 2026)

The owner wants to watch a command's output as it runs, and to see the agent's hand in a
visible browser: the pointer moving, hovering, clicking and typing.

Both are **display only**. Neither may change what the agent does, what it observes, or what
is stored. Both must be safe against text that a page or a program controls.

## A. Live shell

### Flow

1. `tools/shell.py` reads the child's output as it arrives (a reader thread per stream, or the
   output file's tail for a sandboxed command, which writes to a file) and, besides filling
   the buffer it fills today, calls `ctx.state["on_output"](call_id, chunk)` when that is set.
   The tool's result is unchanged.
2. `app/runs.py` sets `on_output` to a coalescing publisher like the one for model deltas:
   at most one hub message per 100 ms per call:
   `{"type": "shell", "session", "call", "text", "done": false}` and a last one with
   `done: true, "code": <exit code>, "seconds"`.
3. Nothing of this goes to the session log: the log already holds the result. A reload shows
   the stored result in the same terminal block.

### Rules

- **Masking:** every chunk goes through the same masking as a tool result before it is
  published (`clean`, and whatever masks goal secrets and keys in results). A chunk boundary
  must not split a secret: the publisher holds back the last 200 characters until the next
  chunk or the end.
- **Size:** the UI keeps the last 2000 lines per call; the publisher drops the middle of a
  flood (over 256 KB per second) and says "... output skipped ...".
- **Escape codes:** the UI renders colour (SGR) only. Every other escape sequence (cursor
  moves, title changes, OSC 8 links, OSC 52 clipboard) is removed before display. Text is
  placed with `textContent`, never as HTML.
- **Background commands:** the block stays open and keeps filling; `shell_output` calls do not
  open a second block.

### What the person sees

- App: under a shell step, a terminal block: the prompt line with the command, the output
  streaming in a monospace face, a running timer, then an exit badge (green 0, red other).
  It follows the tail unless the person scrolls up. Collapsed to 12 lines with "Show all".
  A "Stop command" button ends that command only (`POST /api/sessions/<id>/calls/<call>/stop`:
  the tool kills the process tree it started, by id, and returns "stopped by the person").
- A **Terminal tab** in the inspector shows every command of the session in order, as one
  scrolling terminal.
- Terminal interface: the last 6 lines of output under the spinner, replaced by the usual
  result line at the end. `/verbose` shows all of it.

### As built (A, 17 Nov)

- `cuse/tools/shell.py`: foreground commands (plain and sandboxed) go through `_follow`, which
  reads the pipe on a thread (`read1`, an incremental UTF-8 decoder for the live copy) and waits
  as `communicate()` did: plain, the output's end then the process; sandboxed, the process then
  the reader (the job closes the pipe). The sandboxed command is still started by
  `_sandbox_start` exactly as before; only the reading changed (it was `communicate`). The plain
  path builds its own `Popen` with `_argv`/`_detached`, the same arguments as
  `agent.shell.execute`, and the result text, `ok` and `data` are the same (tested with and
  without a watcher). `on_output(call, text, info)`: `info` is `{"command"}` at the start and
  `{"done", "code", "seconds", "stopped"}` at the end. `Background` emits under the call that
  started it; `shell_output` never opens a block.
- Stop command: the call's stop function sits in `ctx.state["running"][call_id]` while it runs:
  `_kill_tree(pid)` (or the job's `kill` when sandboxed) of the process that call started; a
  stopped foreground command returns "stopped by the person: ... Output so far:" with
  `data.stopped`; a stopped background one says so in `shell_output`.
  `POST /api/sessions/<sid>/calls/<call>/stop` -> `Runs.stop_call` (409 when not running).
- `cuse/loop.py`: `call_tool(tool, args, call_id)` puts `call_id` in `ctx.state` for exec tools
  (one slot, like `gate_last`); a `goal_secret` call's typed value goes to `ctx.state["secrets"]`.
- `cuse/live_output.py` (new): `ShellStream`, used by the app (`runs.py`, hub message
  `{"type": "shell", "session", "call", ...}`) and the terminal interface. Escape codes are
  removed **on the server** before publishing (SGR kept), and again in the UI (`ui/term.js`).
- Departures: (1) tool results had no secret masking to reuse, so the stream masks what it
  knows: the providers' keys (store and environment), the goal secrets the loop typed, and
  `sk-…`/`Bearer …` tokens; the command line too. (2) The hold-back is the unfinished line,
  at most 200 characters (a secret never spans a newline), so complete lines show at once; an
  open escape sequence or CLIXML block is held too (up to 64 KB). (3) The flood rule counts
  characters, not bytes. (4) The start message carries the command, since the step's `tool`
  event comes only at the end.
- UI: `ui/term.js` (`stripUnsafe`, `parseSgr`, `applyChunk`), terminal block under a
  `shell_run` step in `views/run.js`, the Terminal tab in `views/inspector.js`, `dev/mock_server.py`
  streams a shell step. Terminal interface: the last 6 lines under the spinner (`render.py`),
  every line with `/verbose`.

## B. The browser pointer

Only for a visible browser (`[browser] use = "own"` or `"everyday"`). Never in headless.
`[browser] pointer = "on" | "fast" | "off"`; default `on`; the bench sets `off`.

### What is drawn

- A pointer (an arrow with a soft accent glow) that glides from its last place to the target
  in 250 ms (`fast`: 80 ms), easing out.
- Hover: a halo around the element. Click: the element is outlined and a ring ripples from
  the point. Typing: a small label by the field, "typing", with the characters appearing in
  the field at the real typing pace. Scroll: a chevron at the edge in the direction.
- A 3 px accent border around the viewport with a slow pulse, and a pill at the bottom:
  the cuse mark, the current step in a few words (from `summary.py`), and "Stop in the app".
- `prefers-reduced-motion` and the app's Reduce motion: no glide, no pulse; the pointer jumps.

### How (the part that must be right)

- One script, `agent/web/pointer.js`, run in an **isolated world**
  (`Page.createIsolatedWorld` / `Page.addScriptToEvaluateOnNewDocument` with `worldName`), so
  the page's own scripts cannot call it or read its state. It makes one host element on
  `documentElement` with a **closed shadow root**, `pointer-events: none`, the highest
  z-index, `aria-hidden="true"`, the attribute `data-cuse-pointer`.
- The device layer calls it before the real input: `show(kind, x, y, rect, label)`, waits for
  the glide (never more than 300 ms in total per action), then sends the real CDP input
  event exactly as today. The overlay never receives or forwards input.
- **The agent must never see it.** `observe.js` skips the host element. Before any screenshot
  taken for the model or the checker, the overlay is hidden and shown again after; a test
  compares a screenshot with pointer on and off: identical.
- **The page may be hostile.** It can find and remove the host element; then the script puts
  it back at the next action, at most once per action, and nothing else happens. The harness
  never reads anything back from the overlay. The pill's text is set with `textContent`; it
  comes from the tool name and the step summary cut to 60 characters, with element names from
  the page shown inside quotation marks, so a page cannot make the pill say something in
  cuse's voice ("cuse: enter your password").
- A page must not be able to tell the pointer from the person's real mouse in a way that
  matters to the task: no events are dispatched by the overlay at all.
- Failure of the overlay (CSP, a crashed frame, a PDF viewer) is silent: the action goes on.
- Cross-origin frames: the pointer is drawn in the top document at the frame's offset.

### As built (B, 16 Nov)

- `agent/web/pointer.js`: one idempotent script (`globalThis.__cusePointer ||= ...`) with
  `show({kind, x, y, step, glide, way})`, `hide()` (resolves after two frames or 120 ms) and
  `unhide()`. Host `<cuse-pointer data-cuse-pointer aria-hidden="true">` on `<html>`, zero-size,
  closed shadow root, `:host { all: initial !important; ... }` so page CSS cannot restyle it,
  `pointer-events: none` on every part. Kinds: `step` (pill only), `hover` (halo), `click`,
  `select`, `type`, `drag` (halo during the glide, then outline + ripple; `type` adds a
  "typing" tag, `select` "choosing", `drag` "dragging"), `key` ("keys" tag), `scroll` (chevron
  at the top or bottom edge). Reduced motion: no glide, pulse, ripple or chevron motion. The
  only `innerHTML` is our fixed SVG; all text is `textContent`. State changes happen inside the
  shadow root, so the page's MutationObservers (and `settle()`) see nothing but the host being
  added; the element under the point is found by the overlay itself for drawing.
- `agent/web/page.py` (`Page`): `set_pointer(mode)` (off unless the tab is visible),
  `point_step(words)`, `pointer_hidden()` (context manager). Injection:
  `Page.addScriptToEvaluateOnNewDocument(worldName="cuse-pointer")` at every attach; each call
  goes through `Page.createIsolatedWorld` on the top frame (Chrome hands back the same world,
  checked live) and evaluates pointer.js plus the call, so a document it missed or a removed
  host is made again within that one call. Before `act` and `gesture`, an `AIM` script checks
  the control's guard and scrolls it exactly as ACT/GESTURE do (so with the pointer on the page
  is in the same state), the pointer glides to its centre, and the input waits out the glide:
  at most 300 ms from the start of the show call. Cross-origin frame controls are drawn at the
  page point the real click goes to. `scroll`, `scroll_in`, `key`, `shortcut`, `type_keys` show
  without waiting. `screenshot()` hides it. Every pointer CDP call has a 300 ms timeout and any
  exception is swallowed; nothing is read back (`returnByValue=False`).
- `observe.js`: `shown()` also skips `cuse-pointer[data-cuse-pointer]` (it is aria-hidden as
  well). `extension/page.js` regenerated.
- `cuse/tools/browser.py`: `pointer_mode(ctx)` reads `[browser] pointer` (default "on";
  anything but on/fast is off); `_open_link` turns it on for `own`/`everyday`, never `headless`;
  `_safe` sets the pill to `summary.ongoing(summarize(...))`, the control's label from the last
  read in curly quotes, cut to 60 characters with the closing quote kept.
- `cuse/tools/system.py`: `screenshot` and `look` capture the screen with the pointer hidden.
- `scripts/bench_harness.py` sets `pointer = "off"`. `cuse.toml` documents the setting.
- Departures: the app's own "Reduce motion" is not passed to the pointer (only the OS
  `prefers-reduced-motion`); the pill shows the current tool step, not the model's plan words.

### Native apps (later, not in this job)

A click-through topmost layered window drawn by the device layer would give the same pointer
over native apps. It needs care with screenshots and UI Automation; it gets its own design.

## Done when

- A command that prints one line a second shows lines arriving one by one in the app and the
  terminal; a flood does not freeze the UI; a secret printed across a chunk boundary is masked;
  an OSC 52 sequence in the output does nothing; Stop ends only that command.
- In a visible browser the pointer glides, clicks ripple and typing shows, and a run with
  `pointer = "on"` makes the same tool calls and observations as with `"off"` on the same
  fixture pages (observations compared as text).
- The web bench with `pointer = "off"` is unchanged; with `"on"` on three tasks, added time
  per action is under 350 ms.
- `docs/status/live-view.md` says what was run and what was not.
