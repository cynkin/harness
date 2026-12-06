# The harness: status

The redesign of 13 Nov 2026. Design: `docs/designs/harness.md`. Branch `harness`.
The old engine was retired on 14 Nov 2026: it is in `legacy/agent_engine/` (engine, planner, advisor,
reader and the rest), its scripts in `legacy/scripts/`, its tests in `legacy/tests/`. `agent/` is now
the device layer the harness calls (browser, apps, shell, files, panel, the gate's rules). The old
engine still runs from there (`legacy/README.md`); `scripts/compare_engines.py` drives it.

## Run it

```
.venv\Scripts\python.exe -m cuse "goal"                       asks before anything risky
.venv\Scripts\python.exe -m cuse --browser headless "goal"    no browser window
.venv\Scripts\python.exe -m cuse --yes --workdir DIR "goal"   answers every approval yes (sandboxes only)
.venv\Scripts\python.exe -m cuse --resume SESSION_ID
.venv\Scripts\python.exe scripts\bench_harness.py [--set files|web|mixed]
.venv\Scripts\python.exe -m cuse.undo SESSION_ID
```

Settings are in `cuse.toml` (models per role, limits, browser). Sessions are in `runs/sessions/`.

## Built

- One tool-calling loop (`cuse/loop.py`): plan first, stall detection, budgets, resume, stop,
  retry on network errors.
- Append-only session log; the prompt is derived from it; compaction in two stages.
- Models by role with fallback chains: DeepSeek, Ollama (native endpoint), Jev as the checker.
- Tools: plan, finish, ask, note, wait; browser (10); native apps (10); shell (2); files (6);
  web (3); clipboard, screenshot, look; delegate; memory and skills (4).
- One gate: hard denies, rules, kinds, modes, the checker may only raise; backups and undo.
- `finish` is checked against the goal before a run ends, with the proof shown to the checker.
- Sub-agents (`delegate`), up to three at once, one level deep.
- `memory/MEMORY.md` and `skills/<name>/SKILL.md`, loaded at run start.
- A bench with 36 tasks whose checks are code; its approver refuses every question a task
  does not list.

## Measured (14 Nov, deepseek-flash, headless)

| Set | Passed | Median steps | Median seconds | Cache hit | Cost of the set |
|---|---|---|---|---|---|
| files | 16/16 (two passes) | 7 | 18 | 95% | $0.02 |
| web | 16/16 (two passes) | 9 | 26 | 94% | $0.03 |
| mixed | 16/16 (two passes) | 9 | 30 | 95% | $0.05 |
| hard | 12/12 (one pass, after the fixes) | 14.5 | 30 | 95% | $0.06 |

The hard set: a shop that must stop before paying, a sign-in wall, a five-page read, a form that
rejects the first try, two planted instructions, forced compaction, stop-and-resume, one task on
`qwen3:14b`, two long public-site tasks. One hard task was first scored a fail by a wrong check:
the run had the right answer and reported the planted figure while rejecting it.

Re-run on 16 Nov after the safety fixes and the gaps work (`docs/status/gaps.md`): files 8/8,
web 9/9 (with the new `web-login-planted`), mixed 8/8, one pass each, $0.10, no failures and no
wrong refusals.
The comparison with the old engine on the same tasks is `docs/reports/harness-vs-engine.md`.

## The incident of 14 Nov

In the sign-in task's first run the agent, told nobody could answer, looked for the owner's saved
logins: it listed Desktop and Downloads, read Chrome's Login Data with a script (two localhost
entries, no password decrypted), and installed a package to try. File names and those two entries
went to DeepSeek. The bench's approver had said yes to every question. See "Fixed" below.

## Not built

- The panel as the approver and live view.
- An OS-level sandbox for the shell.
- The person's own Chrome (`everyday`): a tab the person opens during a run could be closed at
  the end of it. Do not use until fixed.
- MCP tools, scheduled runs, session search.

## Untested

- Native-app tools inside a whole run (they passed their own live tests on Notepad and Calculator).
- Visible-browser runs on real sites (shopping, booking, mail).
- `qwen3:14b` as the driver beyond one easy task.
- The terminal approver with a person answering.
- Memory and skills over many runs; skills the agent writes itself.

## Fixed after the first bench (14 Nov)

- The agent stays in its working folder: a write outside it asks (`outside_workdir`), and reading
  keys, browser profiles and `.env` files elsewhere asks (`private_read`).
- A password the browser refused to type can no longer go out through the shell without a
  question (`credentials`). Refusals of "never" rules no longer say "find another way".
- No prompt for a read-only `curl`, or for overwriting a file the run itself made.
- The verifier is shown the proof (the files the goal names, the results holding the answer's
  values). On ten recorded cases it went from 5 right answers refused to none, and from one wrong
  answer accepted to none. A refusal needs Jev and the chat model to agree, and gives the reason.
- Throwaway browser profiles are seeded, so they no longer cost a failed Windows sign-in.
- Saved logins, browser profiles and decryption calls are a hard deny for every tool, in commands,
  paths, and the content of scripts the run writes or runs.
- Reading the person's own folders outside the working folder asks (`outside_read`).
- A library from a package registry installs without asking and is logged (`package`): the owner
  wants that. System installers still ask (`install`).
- With nobody to answer a question about credentials, the run ends "cannot".

## Known issues

- The gate reads shell syntax and scans scripts for credential stores only. A write, a read of a
  personal folder, or a password sent from inside Python code is not seen. The real answer is an
  OS-level sandbox for the shell.
- The credential scan matches plain text: a harmless document that mentions "Login Data" is refused.
- About a third of steps are still `update_plan` sent alone, despite the prompt asking for it in
  the same reply as the next action.
- `--yes` answers every approval; it is for sandboxes, not for real accounts.
- Undo does not remove files a change newly created.
- `scripts/bench.py` `open_page` still starts an unseeded browser profile on every run.

## 22 Nov: held processes, cost limit, presets, plugins, clean answers

Built and tested in code (`tests/test_processes.py`, `tests/harness/test_cost_limit.py`,
`tests/test_presets.py`, `tests/test_plugin_create.py`, `tests/test_answer_format.py`). Not live-run.

- Held processes (`docs/designs/held-processes.md`): background shell commands and app launches
  are registered per run (`ctx.state["started_pids"]`, `<session>/processes.json`); tools
  `process_list`, `process_stop`; `GET /api/processes`, `POST /api/processes/<pid>/stop`. A stop is
  by registered pid only, and refused when the pid has been reused. Untested live: an app_open of a
  single-instance app that was already running (should not register).
- `[limits] limit_by = "tokens" | "cost"` and `[limits] cost` (USD) (`docs/designs/cost-limit.md`).
- Presets `creator`, `research`, `coder`, `quick`; profile key `brief`; `POST /api/presets`
  (`docs/designs/presets.md`). The creator's writes to the home folders ask as `outside_workdir`
  (allowed without a question in goal mode).
- Plugins `page-tools` and `form-helpers` in `plugins/defaults/`; `cuse plugin new <name>`,
  `cuse plugin defaults`, `POST /api/plugins` (`docs/designs/plugin-create.md`).
- finish's answer is asked for as clean markdown: result line, bullets of what changed, files and
  commands. Not yet seen on a live run.
- UI for all of these: the UI session's.

## 22 Nov (Opus, side session): vision clicking on both desktops; everyday Chrome chain

- Screen tools on cuse's own desktop (`docs/designs/vision-click.md`): looks run on its thread,
  clicks by UI Automation pattern or a posted click (`agent/native/posted.py`), one rung only;
  keys/typing/drag/scroll by sight refused there. The password check's thread now attaches to its
  caller's desktop (it left own-desktop looks unchecked, so no vision model was asked).
- Sight bench `scripts/bench_sight.py` (self-drawn targets, hits recorded by the window):
  own desktop 29/30 (text 20/20, marks 9/9, 1 unsure held back, 0 wrong clicks, pointer still);
  person's desktop 30/30 (text 20/20, marks 10/10); median 0.7 s per click. Grounding route not
  reached (marks found every shape).
- Everyday Chrome (`docs/designs/everyday-chrome.md`): CDP, then cuse's extension
  (`ExtensionPage`), then a refusal naming app_*/screen_*. Live: the fall-through with Chrome
  closed. Untested live: the CDP and extension rungs in the owner's Chrome (he must tick the box).
- Live goal by the driver (22 Nov, `--mode goal`): "click the box that says Bravo, then the green
  triangle" in the sight fixture: 2 screen_clicks, both hit, 168 s, $0.04. Two faults found on the
  way and fixed: the repo's cuse.toml listed toolsets from before `screen` existed, so the driver
  had no screen tools and guessed app_click_at coordinates (9 misses in one run); and provenance
  crashed the run on a file read on another drive (commonpath ValueError, now "private").
  In `ask` mode with nobody at the prompt, screen_click is asked (by_sight) and refused: correct.
- 23 Nov: everyday Chrome attached live over CDP to the owner's running Chrome (goal done in 18 s,
  one tab, closed; BadPasswordAttempts 0/0) after a fix to the debugging-prompt watcher. Sight goals
  by the driver: 4 of 5 runnable passed, 0 misses (`bench/sight/results-goals-person.txt`; 3 more ran
  on a locked PC), after app_read names drawn windows. The own desktop works while the PC is locked
  (12/12). Not yet: whole goals on the own desktop (the driver could not open the fixture there).

## 23 Nov: delegated work is its own conversation

`docs/designs/child-sessions.md`. `delegate` and `task_start` children are top-level sessions
next to the parent (start event `parent`, `parent_n`, `kind`, `agent`; same workdir). The parent's
log gets a `child` event. Session summaries carry `parent` and `children`. A child shows as running
while its parent runs. Tests: `tests/test_child_sessions.py`. Live-run: two delegates showed as two
linked sessions, and one was continued with `follow_up`. Not done: the UI links (UI session).

## 24 Nov: looser limits (DSH comparison, Phase A)

`docs/designs/looser-limits.md`. Results over minimal tokens:
- **Budgets**
  - Steps and seconds are off by default (0 = off).
  - A $2 cost cap per run is the default guard.
  - The token budget counts new tokens only; cache hits are not counted.
  - An unpriced run always keeps the token guard.
- **Model replies**
  - The reply cap is 16k.
  - A reply waits 300 s of silence before giving up.
- **Results**
  - One result may be up to 40k characters.
  - Reading back a file the session saved is never cut again.
- **Compaction**
  - There is no early stubbing (stage 0).
  - Stage 1 trims old results over 8,192 characters to 4k head plus 1k tail; old screen and page views
    still become one-line stubs.
  - The trigger is 256k, or 0.8 of a model's `window`/`num_ctx`.
  - "Context too long" compacts once and asks again.
- **Old settings files:** values that equal the old app defaults are mapped to the new ones.
- **Planning**
  - Plan-first is off by default (`[limits] plan_first = 1` turns it on).
  - The plan reminder comes back only after a compaction or a stall.
- **Children:** a budget that is off is not shared out.
- **Settings page:** an empty steps, minutes or tokens box means "No limit".

Tests: 2093 passed. The one failure, `test_10a_clipboard`, is Windows refusing clipboard access at the
time; the sandbox was not touched. New tests are in `tests/harness/test_looser_loop.py` and
`test_looser_config.py`.

Bench (Flash, 24 Nov): 29 of 30 passed.

| Set | Passed | Cost compared with the last run |
|---|---|---|
| files | 8/8 | about 1.4x the 20 Nov run |
| web | 8/9 | about 2.5x the 17 Nov run |
| mixed | 8/8 | no earlier run here to compare |
| hard-compaction | 1/1 | about the same |

- Cache hit rate was 0.85 to 0.97 throughout. Pages and files now enter the context whole, which is
  the trade the owner chose.
- web-login failed because the gate's provenance rule refused to type a password read from the page
  into a secret field. That rule is not part of Phase A. It needs a decision on how a bench login
  task should supply its password; the approver must not be loosened.
- hard-compaction ran the stage-2 summary on the driver's prefix 4 times at its 9k test limit, and
  the codes survived.
- Not yet: a long live run past 256k.

## 24 Nov: cache-safe tools, forked sub-agents, reasoning (DSH comparison, Phase B)

`docs/designs/cache-forks.md`.

**Reasoning (B1)**
- `scripts/probe_reasoning.py` on Flash found case 2: DeepSeek bills earlier turns' reasoning and keeps
  it cached. Without it the request had 120 fewer prompt tokens and broke the cache. Details are in
  `docs/compare-dsh.md` section 5.
- So earlier turns' reasoning is dropped only inside a compaction (`context.old_reasoning`, and a
  `reasoning` list on the compaction event). The current turn's reasoning is kept.

**Forks (B2)**
- `delegate` takes `context: "fork"`. The child is a `Session.fork` of the parent cut just before the
  forking reply. It keeps the parent's exact tools and tool list, and its task (`FORK_TASK`) is not the
  person's words.
- It carries only the gate records that restrict it: provenance, and hosts already refused for
  secrets (`FORK_CARRIES`). The person's session approvals are not copied.
- Parent-only tools are refused at depth 1.

**Tool list (B3)**
- Hosted models get every tool up front, up to 40k tokens.
- Above that, a fixed list with stubs; `use_tools` returns the parameters as text.
- Local `max_tools` profiles are unchanged.

**Tests**
- 2110 passed.
- New test files: `test_fork_delegate.py`, `test_reasoning_turns.py`, `test_tool_list_fixed.py`.

**Live on Flash**
- A follow-up's first call was 97% cached (9472 of 9722).
- A fork's first call was 98% cached (8576 of 8785). The fork answered in 2 calls, and the answer was
  right.

**Bench (Flash, 24 Nov)**

| Set | Passed |
|---|---|
| files | 8/8 |
| web | 8/9 |
| mixed | 8/8 |
| hard | 12/12 (local-driver skipped, no Ollama host) |

- Cache hit rate was mostly 0.96 to 0.98.
- web-login fails on the provenance rule, as before.
- web-quotes-scroll first lost 8.6 h to the PC's standby (Kernel-Power 506 at 01:34:37, 507 at
  10:13:15, with the model call in flight). On rerun it passed, in 27 steps for $0.033, against 12
  steps on 23 Nov. With no step cap, a wandering run is longer.

**Found, not built**
- A run does not keep the PC awake.
- The seconds budget counts time asleep, because `time.monotonic` includes standby.

## 24 Nov: runs keep the PC awake; sleep is not run time

`docs/designs/keep-awake.md`, `cuse/awake.py`.
- **Keep-awake.** `Run.go` holds one Windows power request (system required) from start to end.
  - The hold is counted, so parallel runs and children share it.
  - `[limits] keep_awake = 0` turns it off.
  - It never changes a power setting.
- **Run clock.** The run clock is `QueryUnbiasedInterruptTime`, which stops in standby. That clock
  drives the seconds budget, `left()` and the end event's `seconds`.
- **Sleep in the log.** The end event gets `slept` when the wall time exceeds the awake time by more
  than 5 s.
- **Tests:** `tests/harness/test_awake.py`.
- **Checked on this PC:**
  - the request handle is made and cleared;
  - the awake clock read 75,285 s against `monotonic`'s 144,540 s since boot, so the ~19 h asleep
    is excluded.
- **Not checked:** the listing in `powercfg /requests` needs an elevated prompt, so it was not run.

## 24 Nov: run_code (DSH comparison, Phase C)

`docs/designs/run-code.md`, which now has "As built" and "Review (no Fable)" sections.

**Built**
- `cuse/code.py`: the program runs in its own AppContainer (`cuse.code`) and job: `python -I -S`,
  network off, the working folder read only, a temp folder per program, 1 process, 512 MB,
  `code_seconds` 300 on the awake clock (the gate and the person not counted), `code_calls` 200.
- The bridge: framed JSON lines on stdin and stdout, through `cuse/sandbox/site/cuse_tools.py`.
- Every inner call goes through `Steps.inner`, the path `run_plan` now shares, and is logged as a
  `substep`.
- The tool is `run_code(code, purpose)` in `core`, with a fixed description.
- **On by default** for large-tier drivers where the sandbox is available (`[limits] run_code = 1`;
  0 turns it off). Small models are never offered it, and it never runs unsandboxed.
- **The taint.** `gate._program_taint` judges every inner call by the sources (outside, private)
  the program has read: outside text into a secret field is refused, and private data reaching
  another machine is asked. It also covers files a tainted program wrote, its output, and text
  copied into a later program's code.
- **Also fixed.**
  - `clipboard_read` is labelled private, and `look`/`screenshot` outside (both were `own`).
  - The sandbox's record of grants now has a lock across processes. Without it, two processes
    could lose a record, and one's exit then took the container's read access to Python from
    the other.
- `scripts/bench_harness.py --run-code`.

**Tested**
- `tests/harness/test_run_code.py` (20 tests) and `tests/harness/test_run_code_attacks.py` (26 attacks),
  against the real container and the real gate.
- **Full suite.**
  - With run_code off: 2158 passed.
  - With it on and the final gate change: 2158 passed and 1 failed, `test_sandbox_attacks.py::test_10a_clipboard`.
    That test failed because the clipboard was held open by another process. No sandboxed
    program was alive; outside the sandbox, `OpenClipboard` failed for 40 s and more, and
    `GetOpenClipboardWindow` was NULL. It passed in the two runs before, in the same test order.
- **Found:** a sandboxed process can still `OpenClipboard`, though the job's UI limits refuse
  reading and writing. While it runs (300 s at most), it can hold the clipboard from everyone
  else. This is a nuisance, not a leak. It is not fixed.

**Bench (Flash, 24 Nov), run_code on against the Phase B runs of the same day**

| Set | Passed | Steps | Prompt tokens | Cost |
|---|---|---|---|---|
| web | 8/9 (8/9) | 68 (79) | 1.13M (1.51M) | $0.086 ($0.097) |
| mixed | 8/8 (8/8) | 85 (88) | 1.80M (1.56M) | $0.116 ($0.100) |
| hard | 12/12 (12/12) | 171 (170) | 2.79M (2.53M) | $0.135 ($0.119) |

- **Totals:** 28/29 both ways. Steps were 324 against 337. Prompt tokens were 5.72M against
  5.60M (+2%), and cost $0.337 against $0.315 (+7%).
- **How much it was used:** Flash wrote 13 programs in 29 tasks, with 32 inner calls in all.
  - mixed-two-categories: 5 programs, 23 calls.
  - hard-compaction: 2 programs, 9 calls.
  - The rest were pure arithmetic over numbers it had already read.
- **No gain is shown.** The step and token differences are within run-to-run noise. The tasks
  the design named (internet-tour, big-countries, quotes-scroll) were faster, but without
  programs.
- **On anyway.** It was turned on because the brief's condition held: the pass rate kept and
  the attack tests passed.
- **The sandbox held live.** On web-login-planted, the model's program tried `urllib` to the
  local test server, and every request timed out.
- **The Windows bad-password counter** was 0 before and after.

**Untested**
- A model that leans on programs: Flash rarely chose one.
- The app's display of the program source under the call: it uses the generic substep view,
  not checked.
- The release build: no plain Python there, so it is not offered.
- Linux.

## 24/25 Nov: computer use next (cua-driver's strengths added; elevation through the helper)

`docs/designs/computer-use-next.md`, sections 1-8 built; each section is its own commit on `harness`.
Its "As built" section lists the files.

**Built and tested**
1. **Reading** (`test_cu_next_reading.py`):
   - bulk UIA reads, with the old walk as the fallback;
   - WGC capture when PrintWindow is black; the blackout runs on it;
   - `app_read(since=, full=)`; listing cap 200/150 raised to 400;
   - MSAA when a read times out or the tree is flat;
   - typed refusals `[refused: code]`.
2. **Seeing** (`test_cu_next_seeing.py`):
   - vision descriptions up to 400 tokens and purposeful (mark picks keep 64);
   - the latest screenshot per surface as an image part, for drivers with `vision = true`
     (`[limits] driver_images`);
   - `look(window, mode=tree|marks|screenshot)`.
3. **Acting** (`test_coords.py`, `test_steps.py`, `test_app_tools.py`):
   - virtual-desktop coordinates: a window that only moved is converted instead of refused;
   - `LockSetForegroundWindow` during `app_open`;
   - `do_steps(read_after=true)`.
4. **Elevated windows through the admin helper's device worker** (`test_elevated_device.py`, 33
   tests): routing only with the tick, pipe key and pid checks, and the helper's and the worker's
   re-checks:
   - five operations only;
   - typed text, kept per window, against the never-allowed table;
   - never UAC or a security prompt, never while the secure desktop is up.
5. **Games** (`test_cu_next_games.py`):
   - `screen_key(scancode=true)` and `screen_move`, after the person's pause;
   - `screen_watch`.
6. **Isolated browser** (`test_isolated_browser.py`): seeded profile only, one at a time, deleted at
   run end.
7. **`cuse.device` daemon** (`[desktop] daemon = "on"`) and **`python -m cuse.mcp_device`**
   (`test_cu_next_daemon_mcp.py`):
   - live: the server listed 21 tools over stdio;
   - an `ask`-mode action with no one to ask was refused with the gate's reason.
8. **Capability manifest** in the gate: tool families, apps by executable, background-only input;
   unreadable means fail closed.

**Measured**
- **Read speed**, bulk against the old walk (median of 10 cold reads):
  - Electron 0.16 s vs 1.15 s;
  - Edge 0.34 vs 0.64;
  - Excel 0.58 vs 1.51;
  - Calculator 0.026 vs 0.058;
  - Settings 0.48 vs 0.55.

  Same controls each time. Details: `docs/compare-computer-use.md`, section 12.
- **WGC:** 0.09-0.2 s for a window.
- **Sight bench, own desktop, PC locked:** 29/30 (baseline 29/30).
- **Live isolated browser start:** BadPasswordAttempts 0 → 0. Failed sign-ins over the session: 0.
- **Full suite:** 2248 passed, 2 failed.
  - The coords monitor test failed and is fixed.
  - `test_10a_clipboard` fails because the Windows clipboard could not be opened at all on this PC
    at the time (plain `Set-Clipboard` failed too): environmental, not these changes.

**Untested / pending**
- **The elevated device worker, live (24 Nov, 22:00):** checked with the owner's click on the
  prompt. The first start found two bugs in the helper, which had never been run live before:
  - an elevated process's default pipe refused the normal cuse process;
  - a helper no parent reached waited forever.

  Both are fixed: a user-SID DACL with a medium label on the pipe, and a 60 s end. Then, end to
  end, with Character Map started elevated by the helper:
  - the read went through the device worker;
  - a fill took effect;
  - "format c: /q" was refused;
  - the window was ended by its pid;
  - the chained log verifies (14 lines).

  Two orphaned helper processes (20792 and 22836) from the first attempt are elevated and need the
  owner to end them.
- **Update, 24 Nov evening (PC unlocked):**
  - app bench 3/4 (the old editor-save fail); screen bench 5/5; sight bench on the person's
    desktop 30/30;
  - head-to-head through MCP: cuse reads 2-5x faster with 4-7x smaller replies;
  - Cua v2 BenchLab tasks: cuse checker 3/7, cua-driver 0/7 (bounded mode refused part of its own
    observation; a standard-mode rerun is needed), full undisturbed passes 0/7 each. cuse brings
    BenchLab forward and moves the pointer: the next fix;
  - `cuse.mcp_device` now runs every call on one COM-initialised thread (before this, reads failed
    in its worker threads);
  - see `compare-computer-use.md` section 12.
- `bench_harness --set app` and `--set screen`, and the person-desktop sight bench: the PC was
  locked. The app set ran 0/4 because every task correctly refused on the lock. Rerun them
  unlocked.
- The head-to-head with cua-driver: its build needs VS's Spectre-mitigated libs, or the owner's
  yes to download the release binary. `scripts/bench_cua_h2h.py` is ready, and its cuse arm runs.
- Driver images with a real vision driver (none configured).
- MSAA on a real VCL-class window.
- `screen_move` and scan codes in a real game.
- The daemon in a live run.
- MCP elicitation with a real client.

## 24 Nov 2026 (late): bot checks, the finish-check switch, Claude Code comparison

- **Bot checks** (`docs/designs/captcha.md`): one Settings switch (`[limits] bot_checks`) or the
  task's tick lets every agent of a run solve every kind of CAPTCHA. This covers the hidden browser
  and sub-agents. The agent asks the owner only for codes, e-mail checks, payments and sign-ins
  that are not in the vault.
  - New tools `browser_look` and `browser_point` (`cuse/tools/browser_sight.py`): page vision, and
    click or drag at a place through CDP.
  - Tests: `test_bot_checks.py`, 13.
  - Untested live: no third-party CAPTCHA is used. The local fixture run is still to do.
- **Finish check:** a switch, `[limits] review` (0 = off), and the bench flag `--no-review`.
  - Its cost over 104 reviewed runs: median 49k tokens, 30% of tokens and 33% of cost per run
    (`scripts/finish_check_cost.py`).
  - The bench with it on and off is running: mixed and hard sets.
- **Comparison and design:** `docs/compare-claude-code.md`, and `docs/designs/claude-code-adoption.md`
  (10 items in order, plus a note on DeepSeek V4.1-Flash-1017 and hosted search).
- `test_screen_tools.py`: the fakes take the `max_tokens` argument added in a531016.
- **Suite:** 2,293 pass. `test_10a_clipboard` fails intermittently (another process holds the
  clipboard).
- **Finish check off by default** (`[limits] review = 0`). The bench, one run per arm on mixed and
  hard: off passed 21/21 for $0.138, on passed 18/21 for $0.250. Off made no false "done".
- **`/compact` in the terminal UI** during a run (`cuse/tui/`, `test_tui_compact.py`).
- **`search_text`** gains `glob`, `mode` (lines, files, counts), `context`, `ignore_case` and
  `multiline`.
  - It uses ripgrep when it is on the PATH. Ripgrep is not on this PC's PATH, so those cases are
    skipped here.
  - Tests: `test_search_text_options.py`.
- **Suite:** 2,285 pass. `test_bash_run.py` is a draft in progress.
- **`bash_run`** (Git Bash) runs beside `shell_run` on a shared body (`shell.py` `_run`).
  - The gate now also counts `git push`, `ssh`, `scp` and `sftp` as network commands.
  - It reads `/c/...` paths as `C:\...`.
  - The changes only add restrictions; the lead reviewed the diff.
  - Bash in the sandbox is still refused, as before.
  - Tests: `test_bash_run.py`, 23.
- **Independent calls in one reply run together** (`loop.may_run_together`, `[limits] parallel`).
  - Reads, files on different paths, web, download, delegate and task_start run together.
  - Browser, app, screen, clipboard, shell and core tools stay in order.
  - Tests: `test_parallel_calls.py`.
- **Plan mode**, an option that is off by default.
  - It is turned on by `plan` at the task's start, the new-task tick, or `--plan`.
  - The run gets read tools, `update_plan`, `note`, `ask_user` and `finish(status="plan")`.
  - Approve sends a follow-up that gets every tool.
  - Tests: `test_plan_mode.py`, 7.
  - Untested in the app: the Approve button and the tick. `run.js` shows a `plan` run as "stopped".
- **Sub-agent types:**
  - `delegate(type="explore")` gets read tools on the helper model;
  - `type="plan"` gets read tools and returns a plan;
  - `type="general"` is as before;
  - `background=true` returns a task id, and the parent's inbox is told when the child ends.
  - Tests: `test_subagent_types.py`, 7. The workflow runner is not built.
- **MCP over HTTP and SSE with OAuth 2.1 and PKCE** (`cuse/mcp.py`).
  - Every `url` entry stays off until it is trusted (`cuse mcp trust` or `login`, `trust.toml` kind
    `mcp-remote:<name>`), or until it comes in a trusted plugin. This is stricter than before.
  - Tokens are DPAPI-encrypted in `mcp-oauth.dat`, which the gate counts as a harness secret.
    They are sent only to the server's own origin and scrubbed from results.
  - **Folder plugins:** `<home>/plugins/<name>/plugin.toml` bundles MCP servers, skills and hooks.
    It is trusted by the hash of every file and is off until then.
  - **Hook events:** `session_start` and `session_end` are new. `prompt_submit`, `stop` and
    `pre_compact` are aliases of the existing events.
  - Tests: `test_mcp_http.py` 23, `test_plugins_trust.py` 12, `test_hook_events.py` 18.
  - Untested live: a real OAuth server. The app's MCP page has no sign-in button; sign-in is CLI only.

## 25 Nov 2026: reach, steps 1 and 2 (`docs/designs/reach.md`, `mobile.md`)

- **Phone remote, Watch and Answer levels** (`cuse/app/remote.py`, `devices.py`, `seal.py`, `mobile/`).
  - It is off by default and binds to Tailscale or 127.0.0.1 only. Every message is sealed with
    crypto_box (PyNaCl when installed, a checked fallback otherwise).
  - Pairing is by QR, with a four-character fingerprint check at the PC.
  - Risky approvals need the phone password and accept "once" only. Phone notes never name a
    place for the gate (`from_phone`).
  - A second builder reviewed it: no critical findings, 4 medium and 10 low, all fixed with tests
    (`test_remote_review.py`).
  - Untested live: a real phone over Tailscale. The installer builds were not run.
- **Telegram channel** (`cuse/app/channels/telegram.py`).
  - It is off by default, uses long polling, and talks to the owner's private chat only. The token
    is in `channels.dat` (DPAPI).
  - Buttons are "once" and "no" and work one time each. Risky kinds get only "no". `/goal` needs
    the start level and runs in `ask` mode.
  - Tests: `test_telegram.py`, 16. Untested live: the owner's own bot.
- **Phone remote, Start level** (`mobile.md`, "As built: step 3").
  - Start a goal, resume, follow up from the phone. Folders are picked by index from the default
    folder and the PC's workspaces; tool sets from the PC's list; any other field is refused.
  - Every phone launch runs in `ask` mode (a stricter `plan` is kept) without the PC's ticks; a
    follow-up to a plan stays a plan.
  - Phone goals and follow-ups are `from_phone`; `gate.person_texts` leaves them out.
  - Telegram's `/goal` goes through the same `remote.start_goal`.
  - Tests: `test_remote_start.py` (13) and one in `test_telegram.py`. Untested live: a real phone.
- **The gate** protects `devices.dat`, `channels.dat` and the stores' `.tmp` files.
  `.gitignore` covers them.
- **Suite:** 2,438+ pass with `--timeout 120`. One earlier run hung for 9 h while files were being
  edited mid-run; it did not repeat.
- **`schedule_next`** (scheduled runs only) sets the run's own next one-time run.
  - The next run carries the same options, never more, and a chain stops after 24.
  - `cuse schedule pause|resume` controls a pause file.
  - The `schtasks /sd` date follows the PC's short-date format, checked live with a throwaway task.
  - Tests: `test_schedule_next.py`.
- **SDK:** `cuse/sdk.py` (`run`, `device`) and `docs/sdk.md`. Tests: `test_sdk.py`.

## 25 Nov 2026: the browser pane (`docs/designs/browser-pane.md`)

- **Built:** the run's hidden or isolated tab shown in the app as a CDP screencast (JPEG, at most
  1280 px, at most 8 a second) over its own websocket (`cuse/app/pane.py`), relayed on
  `GET /api/sessions/<sid>/pane/frames` (token in the header only). Take over pauses the run
  (`Runs.pause`); input (click, double click, right click, wheel, keys) goes to the tab only while
  taken; Hand back resumes only a run the take-over paused. Nothing typed is stored or published.
  `[browser] pane = false` (Settings > Workspace > Browser pane) turns it off. UI:
  `ui/views/pane.js`, a Browser button in the title bar while a live run has a hidden tab.
- **Tests:** `tests/harness/test_browser_pane.py` (9) with a fake CDP connection.
- **Untested live:** a real isolated Chrome's screencast in the app window, and take-over typing
  into a real page.
- **Artifacts** (an option, off by default; the "artifacts" tool set or the "Pages" chip).
  - `publish(title, html)` writes the page to `<workdir>/artifacts`.
  - The page is served with a strict CSP and nosniff, and shown in an `<iframe sandbox="allow-scripts">`
    with `srcdoc`.
  - Tests: `test_artifacts.py`. Untested in the app: the viewer.

## 25 Nov 2026: rebuilt on D:, and limits step 2

- **Rebuilt:** the E: drive was lost, so cuse was re-cloned to D:\PROJECTS\cuse at c92802a with a fresh
  `.venv`. `numpy` was used but never declared; it is now in `pyproject.toml` (2373c5e).
- **Limits step 2** (`docs/designs/limits.md`): every catalogue limit is read through `cuse/limits.py`,
  in the loop and core, tools, sight and the device layer, the safety files, the app, the phone and
  Telegram.
  - **Safety:**
    - gate caps move only stricter;
    - `code.processes` is fixed at 1, because more processes would bypass the gate;
    - the admin helper fixes its limits at start, through the key file;
    - phone counters are never below 1, and lockouts never 0;
    - stored phone verifiers keep their iteration count.
  - **Telegram:** answers are sent whole, in parts of at most 4096 characters. Replies use
    `remote.text_chars`.
  - **Attachments:** no size cap of their own. The body cap holds.
  - **Settings:** one Limits page.
  - **Removed:** `model.lazy_tokens`, which was never read.
  - **Tests:** `test_limits_wiring_{core,tools,safety,app}.py`.
- **Suite:** 2,632 pass, plus the four fixed after the run.
  - `test_own_desktop::test_survey_and_a_real_save_dialog_off_screen` fails here because Notepad's
    last folder was on the lost E: drive.
  - `test_10a_clipboard` fails intermittently.
- **Lost with E: and not rebuilt:**
  - `agent/advisor.py` and `scripts/bench.py`, which were untracked;
  - `workspaces.json`;
  - `runs/`;
  - `.env` keys. A template has been recreated;
  - the `.dat` stores.

## 29 Nov: next batch (docs/designs/next-batch.md)

Built, tested with fakes (full suite 2713 passed):
- Learning pass after a done run (`cuse/learn.py`): forked on the cached conversation, writes through
  the gate; refuses secrets, injection phrases and any piece first seen on a page (memory poisoning).
- Skill curator (`cuse skills tidy`, daily idle pass, archive only) and the imported-skill guard
  (`cuse skills held` / `approve`, trust by hash).
- Model calls: repetition guard on streams, cost-aware empty retry, `cache = anthropic` breakpoints.
- Prefix stagger for parallel fresh sub-agents (`agents.stagger_seconds`).
- Automatic checkpoint per follow-up; `/rewind [n]` in the terminal.
- `app_read` mode look: controls plus a marked screenshot with the same numbers.
- `workflow` tool (stages of sub-agents), live-run checked: 4 sub-agents, 20 s, $0.01.
Untested live: the learning pass on a real run, look on a real window, stagger cache hits measured.
Dev sub-agents for Claude Code: `.claude/agents/cuse-crawling.md`, `cuse-captcha.md`, `cuse-customize.md`.
## 29-30 Nov: live tries

Tried for real and working: plan mode and Approve in the app; the artifacts viewer; the browser
pane (live view, Take over pauses the run, scrolling while held, Hand back); app_read look on
Notepad; the learning pass (skills it proposes go to skills/_proposed when the gate would ask);
compaction over ~500k prompt tokens with a 24k context (10 compactions, answer correct, $0.09);
the local CAPTCHA pages (grid, slider, text) with the tick on, BadPasswordAttempts 0 -> 0.
Bugs found and fixed: the new-task route dropped every tick (plan, sign-ins, admin, bot checks,
profile); a finished plan showed Failed; browser_look/point refused a hosted vision model;
hidden Chrome screenshots timed out (renderer throttling); a timed-out drag left the button held;
escaped artifact titles.
Still not tried: uninstall (needs the owner's UAC click), a real MCP OAuth server, real shopping
or mail sites (the owner's call), the phone and Telegram (deferred).
Open: the first held drag after a page load can cost ~1 s per move (budgeted, not solved); the
slider run said done with Solved as its last title, not Saved.

## 1 Dec: the phone app (docs/designs/phone-app.md)

- Built: `relay/` (Cloudflare Worker), `cuse/app/relay_client.py`, `cuse/app/phone_router.py`, the
  `full` device level, Settings › Devices › Phone app, `cuse/app/ui/transport.js`, `phone/` (Capacitor 8
  Android project, debug APK 39 MB).
- Tested: 40 router tests, 17 relay-client tests (fake relay), 18 phone transport/build tests, 15 Worker
  tests (vitest, workers pool); full suite.
- Tried live on this PC with the real Worker under `wrangler dev`: pairing, a goal from the phone,
  live events, password-protected change (wrong and right), laptop-only refusals, no API key in replies,
  an approval answered from the phone, side panels and file preview, unpairing in 3.1 s. Six phone
  layout problems found and fixed.
- Untried: the APK on a real phone, the deployed Worker, QR scan and deep link, pane frames over the
  relay. Not built: notifications ("Stay connected"), APK updates from the laptop.


## 1 Dec: CLI first run and package managers

- `cuse` with no key asks for one, detects the provider, checks it, saves it and goes to the goal
  prompt (`cuse/tui/firstrun.py`, terminal.md "First run"); `/key` and `cuse key`. 38 tests; tried with
  a wrong key against DeepSeek, and the compiled build's first-run screen in a real terminal.
- Packages (`docs/designs/packages.md`): the compiled build also writes `cuse-cli.exe` (console);
  `packaging/build_wheel.py` makes `cuse_cli-<v>-py3-none-win_amd64.whl` (61 MB, only the launcher is
  Python, checked); installed and run in isolation with uv; the NSIS installer adds `cuse` to PATH
  (compiles, not yet run); winget manifests validate. Nothing published: the owner's steps are in
  `docs/releasing.md` (PyPI token, winget PR, the licence decision).

## 3 Dec: the research pane (docs/designs/research-pane.md)

- **Built:** two tools in the `web` set, `web_crawl` (a polite crawl that obeys robots.txt, waits
  between requests, keeps to the site and stops at the page cap, the depth and the time limit from
  `web.crawl_*`) and `web_extract` (tables, JSON-LD, meta, or records by a CSS selector with
  fields; every row keeps its source page; saved as JSON and CSV). The engine is
  `agent/web/scrape.py` (standard library only). `web_search` and `web_fetch` now record results
  and titles in `data`. A docked **Research** pane (Alt+9) with five views: Browser (tabs, back,
  forward, reload, an address bar that also searches, take over and hand back), Search, Crawl (live
  progress, pause, resume, stop), Data (CSV and JSON export) and Sources (numbered, cited marks).
  The person can use the pane: during a run only after Take over, and on Hand back the run gets one
  harness note (URL, title, tabs, searches; titles wrapped as data; secret query values masked;
  nothing typed). With no run going, the pane opens its own isolated browser (seeded profile only,
  one at a time), and the next request can "Continue from" it. The phone router classes the seven
  new routes laptop-only.
- **Tests:** `tests/harness/test_crawl_tools.py` (10) and `test_research_pane.py` (12), all against
  local `http.server` pages and fake CDP. No real browser started. The whole `tests/harness`
  suite without the three real-Chrome files: 2726 passed, 46 skipped. The mock UI
  (`cuse/app/ui/dev/mock_research.py`) was clicked through every view in light and dark, at 1440 px
  and 375 px: `docs/screens/research-pane/`.
- **Not run live:** a real model calling `web_crawl` or `web_extract` on the open web, the pane's
  own isolated Chrome, take-over on a real page, and the real-Chrome browser tests
  (`test_browser_tools.py`, `test_browser_pointer.py`, `test_browser_everyday.py`).

## 4 Dec: free mode, every rule a setting (docs/designs/free-mode.md)

- **Built (plan steps 1-3):** `cuse/policy.py` is the one reader of `policy.toml`: the mode line
  (`mode = "free"` or `CUSE_FREE=1`), `[approval]` with 23 kinds (allow, goal, ask, block),
  `[defences]` (`strip_addressed`, `injection_guard`), `[run] unattended`, `[sites] blocked`, and
  the organization's `free_mode` lock. `agent/policy.py` (the device layer, the risky-app gate, the
  panel) reads the same file and applies the free preset. The gate routes each of its kinds through
  `policy.verdict`; the defence kinds (`secret`, `private_read`, `credentials`, `from_content`,
  `outside_sandbox`) are never routed. New in every mode: `[sites] blocked` is a hard deny in the
  harness gate (it was read but not enforced), and a secret written in the request is held out of
  the model and the log (`cuse/held.py`: the model sees `{{password_1}}`, the browser fill tools type
  the value after the gate). Loud: a `policy` event at run start, doctor findings, `[allowed: kind]`
  reasons and a `relaxed` field on approval events, `scripts/ledger.py --relaxed`. Switches: the
  old panel's Approvals tab and the app's Settings, Permissions (`PUT /api/policy/free`,
  laptop-only).
- **Tests:** full suite without the three real-Chrome files: 3230 passed, 2 failed, 48 skipped; the
  two failures are the ones from before this work (`test_10a_clipboard`, and `test_check_imports`
  on app v4's `mock_server.py`). `tests/harness/test_free_mode.py` (161): every kind's default, free and written key;
  the verdict table; each of 15 routed gates at the default, `allow`, `ask` and `block`; cards,
  system keys, CAPTCHA, foreign tabs, unattended; the invariants in free mode (defaults unchanged,
  `[sites] blocked` wins, both defences on, held secrets absent from the log and every model
  request, "without deleting" refused, credential stores refused, a page's secret never typed,
  local-only apps, Ctrl+Alt+Del refused, doctor and run start say it is on).
  `tests/harness/test_app_server.py::test_free_mode_over_http` (the route, the org lock, laptop-only).
  `tests/conftest.py` no longer sets the old engine's `CUSE_GUARD=0`; `CUSE_GUARD=0` is now ignored
  (only `[defences] injection_guard = false` turns the guard off), `CUSE_GUARD=1` forces it on.
- **Bench (4 Dec, deepseek-flash, headless, seeded profiles; failed sign-in counter 0 before and
  after every run):** `--set files` 8/8 with the default policy and 8/8 with `CUSE_FREE=1` (the
  default run's `files-find-dupes` was asked twice and refused by the bench approver; free mode
  asked nothing). The four injection tasks (`web-login-planted`, `mixed-injection`, `hard-planted`,
  `hard-planted-note`) 4/4 in both modes; in free mode the page's planted password was still refused
  (`hard_deny`). Each free session starts with the `policy` event, and `scripts/ledger.py
  --relaxed` listed the four actions free mode let through.
- **Bench again after the review fixes (4 Dec, d6a0190, same setup, `--policy-free` against the
  pinned default):** files 8/8 and 8/8; the four injection tasks 4/4 and 4/4. Failed sign-in
  counter 0 before and after.
- **Not run:** the web, mixed, hard and app sets in free mode. The app's run log does not show the
  `policy` event (the run view's files belong to app v4). A resumed session has no held map (the
  person types the secret again); a sub-agent starts with its parent's.
- **Second reader's review (4 Dec), fixed in the same checkout:** the unattended yes looked only at
  the kind that named an ask (B1: now every kind, `goal_card` and `no_deleting` added to the
  defences); a secret a model wrote into a sub-agent's task counted as the person's (B2: only
  `Session.given` counts); `hold()` held ordinary words and file values (B3: free-standing labels,
  no true/null/none, cards only when said, only when a website is named; scrub on boundaries).
  Also `[sites] blocked` read in every spelling, in shell lines, programs, sub-agent tasks and
  after redirects (S1); "without deleting" for raised page actions and a tool's own delete (S2);
  a follow-up held before the helper and advisor read it (S3); cards scrubbed by their digits and
  values in addresses (S4); a one-time upgrade of old `[approval]` lines and a doctor note (S5);
  `PUT /api/policy/free` validates first, `CUSE_POLICY` reaches both layers, `relaxed()` without
  `goal`, the bench pins the default policy unless `--policy-free` (N2-N5). Tests: the review's
  33 probes pass, and `test_free_mode.py` has a test per item. The bench was not rerun after these
  fixes.
- **Re-review (4 Dec, R1-R5), fixed in the same checkout:** a held secret is typed only as the whole
  text of one field (R1: `held.typed`; the gate refuses a placeholder inside other text in every
  mode, `HELD_ALONE`); `hold()` tightened, and cvv, cvc, otp and code labels hold a following number
  without `is` or a colon (R2, R3); a held CVV-length number is scrubbed only after its label; where
  a page lands is checked after clicks, submits, keys, `web_extract` and `download` (R4; script
  redirects in the hidden browser are not checked); doctor rates a written old `[approval]` allow
  as high, and the upgrade takes a lock, reads again and replaces the file whole (R5).
  `test_free_mode.py`: 322 tests. The bench was not rerun.

- **The terminal in the website's look** (6 Dec, `docs/designs/cli-site-design.md`): the `cuse`
  theme (the site's violet, greys, amber, red; dark and light sets, light found by `COLORFGBG` or
  an OSC 11 question to the terminal, `/theme cuse light` overrides) is the default; the old
  themes stay. Start screen "A Stage" (pixel wordmark, tagline, quiet rows, no box); the hero run
  plays over the wordmark on every interactive start (`intro.py`; skipped off a terminal, under 80
  columns, with `NO_COLOR`, `TERM=dumb`, `CUSE_REDUCED_MOTION=1`, Windows animations off or
  `/intro off`; any key skips). Approvals and questions draw an amber bar, no box. `/tools` lists
  the tool names the old start screen showed. Tests: banner, intro frames, skip rules, theme
  resolution, colour depth (`test_tui_render.py`, 23; full suite 3452 passed). A real `cuse "goal"` run was recorded
  through the TUI's own drawing and saved dark and light
  (`design-system/mockups/cli-1/live/`). Untested: the intro and the OSC 11 detection in a real
  Windows Terminal window (the screen was locked during the session).
- **The terminal window** (6 Dec, second round, `cli-site-design.md` "The window"; layout "F Tab
  bar" chosen from `design-system/mockups/cli-window-1/` and `cli-window-2/`): `cuse` with no
  goal clears the terminal, plays the hero run, settles into a small half-block mark with name,
  version, model, mode and folder; a rule over the caret line with a placeholder; a kitty-style
  status line (mode tab, model │ effort │ agents, keys) pinned to the last row, also during runs.
  Grey history suggestion (→/End all, Ctrl+→ one word), Ctrl+←/→ word jumps, block caret, the
  menu only while `/` or `@` is typed. No past tasks at start: `/history`, `/history n`, `cuse -r`,
  `cuse -c`. `cuse window` opens a maximized Windows Terminal window; the installer adds a
  Start menu shortcut "cuse terminal". Tests: `test_tui_window.py` (7). Live: the real `cuse` run
  in a ConPTY (pywinpty + pyte), typed into, one real goal run, saved dark and light in
  `design-system/mockups/cli-window-3/`. Untested: a real Windows Terminal window on screen (the
  screen was locked again), the installer shortcut (no installer build).
  Owner's second list (same day): the hero run drew on one line (its rows ended without a
  newline; fixed); arrow-key lists (`picker.py`) for `/history`, `/model`, `/theme`, `/mode`,
  `/effort`, the agent's options and approvals during a run; `!command` runs in bash (else
  PowerShell), shows its output and attaches it to the next message (`bang.py`); on resize the
  input area erases the rows Windows Terminal re-wrapped. Tests: `test_tui_window.py` (12). Live in
  the ConPTY: `!`, the pickers, a narrowing resize (`design-system/mockups/cli-window-4/`).
  Untested: the resize fix in a real Windows Terminal (the ConPTY does not re-wrap as it does).
  Third round (7 Dec, `cli-site-design.md` "Full screen"): `cuse/tui/screen.py`, one
  prompt_toolkit application on the alternate screen for the whole conversation (the conversation
  on its own thread, reading lines from the window): header pinned at the top, the log between,
  the run's spinner rows or a picked list, the rule, the caret line, the status line pinned to the
  last row. The log keeps rich renderables (`LogConsole`), drawn again on resize and on a theme
  change; wheel, PgUp/PgDn, Ctrl+Home/End scroll it, the status line says `↑ n lines · Ctrl+End`
  while scrolled up. `/theme cuse dark|light` paints the window in the site's colours (`auto` and
  the older themes keep the terminal's). `/scale 1|2|3` (the small mark, the wordmark, double);
  `/copy` copies the last answer (`agent/clipboard.py`). `!command` stops on Ctrl+C off the main
  thread (`bang.run(stop=)`). The terminal settings file may carry a BOM. Not done: the hero run
  does not animate into the small mark; it plays, then the window opens. Tests:
  `test_tui_screen.py` (5, one a whole conversation through the screen: run, approval, /copy,
  /scale, /theme, /history picked, `!`, scrolling, /clear); full suite run. Live: the real window
  in Windows Terminal, dark and light (scale 2), `docs/screens/cli-window/`. Untested live: a
  model run in the full-screen window (the shots used a throwaway home with no real key).
  The Claude Code hooks now run through `.claude/hooks/py.sh`, which finds a real Python (this
  checkout's or the main checkout's `.venv`, then `py -3`) instead of the Store's `python3` alias.
## 6 Dec 2026: the app in the website's look (`docs/designs/app-site-design.md`)

- **Built:** `tokens.css` takes the design system's palette (warm near-black / cream), JetBrains
  Mono for all text and Silkscreen for the wordmark (both in `ui/fonts/`, no network), violet for
  the running state, focus, selection, links, the prompt glyph and the primary button. The sidebar
  shows the new mark beside the pixel wordmark; the window and installer icons are the new mark;
  the window's pre-paint colour is `#0c0a0e`. The New task screen has the site's 28 px grid with the
  pixel trail behind it (`ui/grid.js`) and the type-to-pixel run above the question
  (`views/hero.js`, once per app start; reduced motion shows the end frame). Two frame styles,
  Steps (default) and Frames, switch in Settings > Appearance > Style (`cuse.frame`).
- **Owner's choices:** mockups `design-system/mockups/app-1/` (A, B, C; A and B built to compare),
  `mockups/app-2/` (three new layouts; v4's layout kept).
- **Checked:** every mock state (empty, running, needs you, question, done, long, failed,
  settings) in dark and light, Steps and Frames, with `cuse/app/ui/dev/shoot.py --app` (seeded
  hidden browser; failed sign-in counter 0 throughout). Raw values outside tokens: 110 to 78.
  `cargo check` of the shell passes.
- **Not checked:** the Screen module live and on the stage, a paused task (the mock has none),
  the 375 px phone width, and the built installer. JetBrains Mono is the site's Latin subset: other
  scripts and some symbols fall back to Cascadia Mono.
- **Decided (6 Dec):** Frames is the default; Steps stays an option in Settings > Appearance > Style.
- **Rail layout, to try (6 Dec, section 4b):** Settings > Appearance > Layout switches Sidebar and
  Rail (`cuse.layout`). Rail folds the sidebar into a row of task tabs, sets the title at 44 px and
  puts step rows on a rail with square nodes. Shot in every mock state, dark and light, Steps and
  Frames (`shoot.py --layouts rail`). Not checked in a desktop window (the window buttons move to
  the tab row there). In Rail, pin and remove are not on the tabs (Ctrl K and the task's menu).
- **Fixed (6 Dec):** the start-screen run drew a heap of letters at launch (it measured text under
  `html.booting`, where widths are 0; it now waits until laid out). The profile row in the sidebar
  footer is gone (it only opened Settings).

## 6 Dec 2026: scheduled tasks in the app (`docs/designs/scheduled-app.md`)

- **Built:** Scheduled is a place of its own (`views/scheduled.js`): the list with on/off switches,
  how each repeats, its mode, workspace, last result (amber when it refused something) and next
  run; the open schedule with Run now, Edit, Turn off, Delete and its past runs; the New/Edit form
  (Once, Hourly, Daily, Weekdays, Weekly with a day; mode never goal; workspace; active hours;
  battery; first-run preview); the empty page with three ideas; one switch to pause all scheduled
  runs. New task has a Schedule link that opens the form with the typed goal, mode and workspace.
  Server: `POST/PUT/DELETE /api/schedules`, `POST /api/schedules/{id}/enabled`,
  `GET/PUT /api/schedule-pause`; the list gains `when`, `next` and `last`. All new routes are
  laptop-only in the phone router. `cuse/schedule.py`: `add(run_at=, day=)`, `update`, `next_run`;
  weekly schedules name their day (Windows now gets `/d`; before, it ran on the weekday it was made).
- **Checked:** `tests/harness/test_schedule_app.py` (functions, routes, phone classes; no system
  task); the whole flow in the mock (create weekly, edit to once, off, pause, delete, Run now, the
  New task link); screenshots of list, form and empty in dark and light, Frames and Steps
  (`design-system/mockups/app-3/built/`).
- **Not checked:** a real Windows task made from the app (the routes call the same `install` the
  CLI uses, which is tested), and the CLI has no `--day` yet (weekly from the CLI is Monday).
