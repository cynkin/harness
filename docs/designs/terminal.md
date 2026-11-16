# The terminal interface (15 Nov 2026)

`cuse` in a terminal, on Windows and Ubuntu: a conversation with the harness that looks as good
as Hermes Agent's and Claude Code's, and stays readable in a plain pipe.

## Decisions

- **Libraries:** `rich` draws (banner, panels, live status, markdown, tables), `prompt_toolkit`
  reads input (history, multi-line, completion, key bindings). Not a full-screen app: output
  scrolls in the terminal's own scrollback, as Claude Code's does, so copy, search and resize
  just work. Both are pure Python and run on Windows Terminal, conhost, and Linux terminals.
- **One entry point:** `cuse` with no goal opens the conversation. `cuse "goal"` runs one goal
  with the same drawing and exits. `--plain` (or output that is not a terminal, or `NO_COLOR`)
  gives today's one-line-per-event text, unchanged, so scripts and the bench keep working.
- **Code:** `cuse/tui/` (`app.py` the conversation, `render.py` events to rich, `banner.py`,
  `commands.py` slash commands, `approver.py`, `theme.py`). `cuse/cli.py` stays the argument
  parser and calls into it. The tui never imports Windows-only modules.

## What it looks like

```
  ██████ ██  ██ ██████ ██████        cuse 0.1.0 · deepseek-flash · ask mode
  ██     ██  ██ ██     ██            E:\work\reports
  ██     ██  ██ ██████ ████          42 tools · 3 skills · 1 MCP server
  ██████ ██████ ██████ ██████        /help for commands

  ╭─ Tools ──────────────────────────────────────────────────────────────╮
  │ browser  open, click, type, read, tabs …     shell  run, output      │
  │ apps     open, click, type, menu …           files  read, write …    │
  ╰──────────────────────────────────────────────────────────────────────╯

› find the three cheapest books on books.toscrape.com and save them to books.csv

  ● Plan
    ✓ Open the catalogue          ▸ Sort by price          ○ Write books.csv
  ✓ Opened books.toscrape.com                                         1.2s
  ✓ Read the page (20 books)                                          0.4s
  ⠹ Writing books.csv …                               step 6 · 14s · $0.002

  ╭─ Allow this? ────────────────────────────────────────────────────────╮
  │ Write books.csv in E:\work\reports                                   │
  │ It would overwrite a file this run did not create.                   │
  │ 1 once   2 this run   3 always   4 no                                │
  ╰──────────────────────────────────────────────────────────────────────╯

  ✓ Done · checked · 9 steps · 21s · 18k tokens (94% cached) · $0.003
  The three cheapest books are saved in books.csv: …
```

- **Banner:** the wordmark in block letters with a two-step shade, then one line each for
  version, model, mode, working folder, counts. Below it a panel of tool sets and, if any, MCP
  servers and skills, in two columns, the way Hermes lists them. `--no-banner` and a setting
  turn it off. Narrow terminals (under 80 columns) get a one-line header instead.
- **A step** is one line: a mark (`✓` done, `✗` failed, `–` changed nothing), a plain-words
  summary, the time right-aligned. The summaries are the app's: `cuse/app/ui/summary.js` is
  ported to `cuse/summary.py` and used in the drawn output (the app keeps its own JS). `--plain`
  stays the old one-line-per-event text, byte for byte, because scripts parse it.
- **The step in progress** is a spinner line with step number, elapsed time and cost. It is the
  only live region; everything above it is already printed, so nothing ever redraws scrollback.
- **The plan** is printed when it changes, as one compact row (or a short list when it does not
  fit). `update_plan` calls are not shown as steps.
- **What the model says** is plain text, dim. Reasoning is not shown (`/verbose` shows it, with
  tool arguments and result text).
- **Approvals and questions** are panels; keys 1 to 4 answer without Enter. A hard deny is a
  one-line note with the gate's reason.
- **The end of a run** is one line of facts and the answer rendered as markdown.
- **Colour:** restrained. One accent (default a warm amber, like the wordmark), green/red/amber
  only for the marks, the rest in the terminal's own foreground and dim. Themes: `amber`
  (default), `ink` (blue, matches the desktop app), `red`, `purple`, `neon-red`,
  `neon-purple`, and `neon-green` (each uses only its respective hue, including state marks),
  `mono`. 16-colour terminals and `NO_COLOR`
  are respected. No emoji; the marks are in the basic Unicode ranges every terminal font has,
  with ASCII fallbacks when the output encoding is not UTF-8.

## The conversation

- The prompt is `› `. Enter sends; `Alt+Enter` or a trailing `\` makes a new line; pasted
  multi-line text stays one message. History is kept in `<home>/runs/terminal/history` (up
  arrow, `Ctrl+R`); the theme and banner settings in `<home>/runs/terminal/settings.json`
  (under `runs/`, so a git checkout stays clean).
- **A follow-up continues the same session.** After a run ends, the next message goes to the
  same session with its whole history. This needs one addition to the loop:

  ```python
  loop.run(goal, session=session, follow_up="text", ...)
  ```

  `follow_up` appends a `user` event with the text and runs the loop again on the same log.
  Step and time budgets start again for each follow-up; the token budget is the session's.
  The verifier judges the finish against the latest request, with the first goal as background.
  `/new` starts a fresh session.
- **While a run is going** the input line stays live (prompt_toolkit's `patch_stdout`): a typed
  line is a note the model reads before its next step (the loop's inbox, as in the app).
  `Esc` or `Ctrl+C` once stops the run and keeps the session; `Ctrl+C` twice, or `Ctrl+D` at an
  empty prompt, leaves.
- `@` completes file paths under the working folder; `/` completes commands.

## Commands

| Command | Does |
|---|---|
| `/help` | the commands and keys |
| `/new`, `/clear` | a fresh session (`/clear` also clears the screen) |
| `/sessions`, `/resume [id]` | list recent runs; pick one and carry on |
| `/search words` | search past runs (`docs/designs/session-search.md`) |
| `/model [role] [provider:model]` | show or set the model of a role for this conversation |
| `/mode ask\|goal\|plan` | the permission mode |
| `/tools` | tool sets on and off |
| `/plan` | the current plan |
| `/undo [n]` | undo the last change, or change n, of this session |
| `/changes` | the files this session changed |
| `/memory`, `/skills` | show memory; list skills |
| `/mcp`, `/hooks` | what is configured and whether each MCP server started |
| `/cost` | tokens, cache rate and cost of this conversation |
| `/verbose` | show tool arguments, results and reasoning |
| `/theme name` | amber, ink, red, purple, neon-red, neon-purple, neon-green, mono |
| `/doctor` | check keys, models, browser, Ollama host |
| `/exit` | leave |

`cuse search "words"`, `cuse sessions`, `cuse doctor` are the same things without the conversation.
They are subcommands only as a word of their own: `cuse "search the web for x"` is a goal.
While a run goes, only `/help`, `/verbose`, `/plan`, `/cost`, `/changes` and `/theme` work; the
rest say they wait for the run to end.

## Ubuntu

- The conversation, core, files, web, shell (bash), memory, agents, MCP, hooks and search work.
- The browser tools work with Chrome or Chromium over CDP (`agent/web`); check the launch path
  and the profile seeding (seeding is a Windows matter and must be a no-op elsewhere).
- The `app` tool set (UI Automation) is Windows-only: `available()` is false and its tools are
  not offered. `screenshot`, `clipboard` and `look` are offered only if they work.
- Keys: the DPAPI store is Windows-only; on Ubuntu keys come from the environment or `.env`
  (`store.get_key` must fail softly).
- The home folder is `$XDG_CONFIG_HOME/cuse` or `~/.config/cuse`.
- Nothing Windows-only may be imported at module level by `cuse/loop.py`, `cuse/cli.py`,
  `cuse/tui/` or the tool modules that are meant to work. A test imports them with the Windows
  modules blocked.
- Install: `pipx install .` (or `pip install cuse` once published). Tested under WSL Ubuntu if
  no Ubuntu machine is at hand; say which in the status.
- As built (W3, 16 Nov): `registry.load()` skips a tool module that fails to import and keeps
  `registry.failed = {module: reason}`; `doctor.missing_tools` lists them (in `--security`).
  `agent/browser.py` imports `surface` inside `start()`; `surface.py` and `web/tab.py` touch
  `windll` only on win32 and import `winreg` inside `browser_exe`. `agent/shell.py` and
  `tools/shell.py`: off Windows the only shell is `bash` (`shutil.which("bash")`), the `shell`
  enum is `["bash"]` and an empty `shell` means bash; processes get their own session and are
  stopped with `killpg` by PID. `store`: no keys file off Windows (reads give none, writes say to
  use the environment). `seed_profile` returns False off Windows. A git checkout with
  `cuse.toml` is still its own home, on Linux too (an editable install from /mnt/e uses the repo).

## As built (16 Nov)

- `cuse/cli.py` keeps the old parser and `show()`; `drawn()` picks the terminal interface only when
  stdin and stdout are terminals and none of `--plain`, `--json`, `--quiet`, `NO_COLOR` is set.
  New flags: `--plain`, `--no-banner`, `--theme`, `--verbose`. `--yes` in the terminal answers
  approvals "once" without a panel. The working folder is the current folder unless `--workdir`.
- `cuse "goal"` in a terminal draws the one-line header (not the full banner), runs, exits with 0
  only for `done`. `--resume <id>` carries a stopped session on, drawn.
- The live line is prompt_toolkit's prompt message: the spinner line above `› `. The spinner is
  a pulsing dot (`·•●•`), not Braille, which conhost's default font lacks.
- The approval panel names the call in plain words (`Write notes.txt in <folder>`), the gate's
  reason, and the keys; the answered approval is then one line from the log event. `y s a n`
  answer too. No answer in `limits.approval_seconds` is a no.
- `/resume` replays the session's log, then carries a stopped one on at once, or makes a finished
  one current so the next message is a follow-up. `/resume n` picks from `/sessions`.
- A follow-up whose loop has no `follow_up` parameter starts a new session and says so (a dim line).
- Tests: `tests/harness/test_tui_render.py` (stored files under `tests/harness/fixtures/terminal/`,
  `CUSE_UPDATE_EXPECTED=1` rewrites them), `test_tui_app.py` (pipe input), `test_cli_plain.py`,
  `test_summary.py`, `test_tui_portable.py`.

## Done when

- `cuse` opens the banner and takes a goal on Windows Terminal and on Ubuntu (or WSL).
- A run shows steps, a plan, an approval answered by a key, a stop with `Esc`, a follow-up in
  the same session, `/undo`, `/resume`.
- `cuse "goal" --plain` prints exactly what the old CLI printed (the bench parses `--json`).
- Rendering is tested without a terminal: `render.py` turns a recorded session log into text
  through a `rich.console.Console(record=True)`, compared with a stored file.
- A screenshot of the banner and of a run is in `docs/status/`.
