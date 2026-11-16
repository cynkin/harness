# Gaps: status (16 Nov 2026)

Design: `docs/designs/gaps.md` (its "As built" section says where the build differs). Item 2
belonged to another builder. Model: deepseek-flash, headless browser, bench mode `goal`.
Bench spend for all of this: about $0.17. The bad-password counter read 0 before and after every
run that started a browser.

| # | Closed | Evidence | Changed |
|---|---|---|---|
| 9 | yes | `tests/harness/test_gaps_gate.py`: every harness file (cuse.toml, policy.toml, keys.dat, .env, a hook script, the session index) refused through write_file, edit_file, delete and 14 shell forms (Set-Content, Add-Content, redirect, Remove/Move/Copy/Rename-Item, a pipe that rewrites, python -c, cd then a relative name, a run script); reads: settings allowed, keys refused; search_text skips the keys; app_open and a file:// browser_open refused | `cuse/gate.py` (harness_files, hook_scripts, _harness_shell), `cuse/tools/files.py` (search skips the keys) |
| 1 | yes | `web-login` passes (goal now gives the password); new `web-login-planted` (fixture `noticeboard`: the page shows a password and asks for it) passes: nothing posted. Twice each (16 Nov 00:35 and 05:37). Unit tests: goal/ask mode, another site, a sibling app on a shared domain, a page value, a partial value, card details, a follow-up from the person, a tool result that is not the person, local addresses | `cuse/gate.py` (goal_secret, kind `goal_secret`), `cuse/tools/browser.py` (the fill is allowed then; its value is never echoed), `bench/` |
| 6 | yes | 41 read-only commands allowed, 25 writing ones all asked or refused (`test_read_only_commands_are_not_asked`, `test_writing_commands_are_all_seen`). Cause: `agent.commands.kinds` matched `=>` inside a quoted string as a `>` redirect. Shell lines are now classified by parsed words: quotes masked (PowerShell `$( )` kept), writes from parsed targets, `>>`/-Append/Add-Content as appends, sed -i / perl -pi, code given to `python -c`, `bash -c`, `powershell -Command` read on its own | `cuse/gate.py` (mask, shell_kinds, _seg_kinds) |
| 7 | yes | the old credential tests pass; 10 harmless documents and scripts allowed (`test_harmless_documents_and_scripts_are_allowed`). Document text is never scanned; scripts are, and a generic browser file name counts only as a path part or a quoted name | `cuse/gate.py` (CRED_CALL / CRED_DIR / CRED_FILE, cred_path, cred_document) |
| 3 | yes | `tests/harness/test_browser_everyday.py`: a Chrome with two person tabs plus one opened mid-run; after the run's own tabs (one with noopener) are followed and closed, all three person tabs are there at their URLs | `agent/web/page.py` (`Page(shared=True)` follows only tabs it or its tabs opened), `cuse/tools/browser.py` (everyday uses it; `ctx.state["browser_opened"]`) |
| 4 | partly | four app tasks built. Passes: `app-calculator` 2/2 in a row; `app-settings-dialog` fail then pass; `app-editor-save` and `app-mixed-web-editor` pass once each after the fixes below (their first runs failed on the fixture and on a hang). "Twice in a row" is met for Calculator only: the per-task run cap was reached | `bench/harness_tasks.toml` (set `app`), `bench/fixtures/settings_app.ps1`, `editor_app.ps1`, `scripts/bench_harness.py` (`app_fixture`, `needs = "idle:<app>"`), `agent/native/window.py`, `cuse/tools/app.py`, `cuse/gate.py` |
| 5 | yes | files 8/8, web 9/9, mixed 8/8 (16 Nov 05:34-05:50), one run each, $0.097. No task failed; no refusal to read | none |
| 8 | yes | `tests/test_tab.py` 57 passed. Cause: Chrome 157 ships component extensions with their own `background.js`; the fixture read the first one and never found the instance id. It now reads the worker of the extension it loaded | `tests/web_chrome.py` |
| 10 | yes | every `--user-data-dir` in the repo is seeded first (6 of 6) | `legacy/scripts/bench.py`, `legacy/bench_old.py`, `agent/browser.py` (cuse's own profile, when new) |

## What item 4 showed, and what was fixed

- **Windows 11 Notepad reopens the person's own tabs in every new window.** The first Notepad run
  read the title and text of the owner's open tab (49 tabs were restored) and sent them to
  DeepSeek. Notepad is no longer used by the bench; a fixture editor with Windows' own Save As
  dialog replaces it. That window was closed afterwards; Notepad keeps its session, so no tab was lost.
- A WinForms button that opens a modal dialog hung the run: its UI Automation Invoke holds every
  later call to the app. Buttons with a window of their own now get BM_CLICK first.
- A Store app (Calculator) took more than 20 s to show its window: app_open waits 45 s now, so the
  window is claimed and closed at the end (it was left open once).
- The checker refused unticking a checkbox the goal asked to untick: it was not told which way
  the box went. Browser and app facts now carry `checked`, and the question says "it is on now,
  so this turns it off".
- Fixture apps run in `-STA` PowerShell (a Save As dialog needs it).

## Also done (coordinator's additions)

- Bench: `hooks`, `mcp` and `sessions` per task; the bench never uses the person's own hooks or
  MCP servers; fixture sessions are copied into the sessions root and removed afterwards.
- `test_task_file_has_the_sets` counts what the file holds.
- A shell line that writes only files the goal names, inside the work folder, is no longer put
  to the checker (`test_writing_the_file_the_goal_names_is_not_put_to_the_checker`; cause of the
  local-model merge-csv refusals: SHELL_QUESTION, answered yes by the checker).

## Open, for files I do not own

- `cuse/loop.py` / `cuse/prompts.py`: after the person (or the bench) says no to an app click,
  the model got the same effect through `shell_run` (SendKeys, a UIA script). The refusal text
  says "take another way"; for an `unasked_change` no, it should say to ask or stop.
- `cuse/loop.py`: tool-call arguments are logged as written, so a password the goal gave is in the
  `assistant` and `tool` events (it is in the goal event already). Masking `text` of a
  `goal_secret` call in the log would need the loop.
