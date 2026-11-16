# Live view: status (16 Nov 2026)

Design: `docs/designs/live-view.md`. Part A (live shell) and part B (the browser pointer).

## A. Live shell: built (17 Nov)

Files: `cuse/tools/shell.py` (`_follow`, Stop, Background emits), `cuse/live_output.py` (new:
`ShellStream`, `display`, `known_keys`), `cuse/loop.py` (call id for exec tools, goal secrets),
`cuse/app/runs.py` (`on_output`, `running`, `secrets`, `stop_call`), `cuse/app/server.py`
(stop route), `cuse/app/ui/term.js` (new), `app.js`, `store.js`, `views/run.js`,
`views/inspector.js`, `app.css`, `dev/mock_server.py`, `cuse/tui/app.py`, `cuse/tui/render.py`.

Tests: `tests/harness/test_live_shell.py` (17): the same result with and without a watcher, and
on timeout; lines arrive one by one (PowerShell, and a scripted run in the app through the
hub); one message per 100 ms per call; a flood loses its middle; a secret split across chunks,
and across the 200-character edge of a long line, is masked; the command line is masked; only
SGR survives (OSC 52, OSC 8, cursor moves, title, C1), also when split across chunks; Stop
ends only that command (the run's background command and an unrelated process live on);
a background command keeps one block; the loop names the running exec call.
`test_sandbox_windows.py::test_sandboxed_output_is_followed_and_stop_ends_it`.
`tests/harness/test_live_shell_ui.py` (14): `term.js` under node (escapes, SGR classes, `\r`,
2000-line cap), no `innerHTML` in the terminal code, the TUI tail (6 lines, gone at the end,
`/verbose` prints all). Full `tests/harness`: 1285 passed, 6 skipped, 1 failed
(`test_app_catchup::test_hooks_are_listed_read_only`, a connection abort on a 404; passes
alone, 20/20 in that file).

Live check: a scripted run in `Runs` (scripted model, real PowerShell) printing a line a second;
hub `shell` messages at 0.03 s (start), 0.30, 1.32, 2.33, 3.35 (ticks 1-4), 4.39 (done, code 0).
The stored `tool` event holds the usual result; no `shell` event is in the log.

Not run or not checked: the app UI was not looked at in a browser (block, timer, badge,
follow-tail, Show all, Stop button, Terminal tab are tested only as code); the mock server's
shell step was not watched; the terminal interface was not run live; Linux (`kill_tree` by
process group) not run.

## B. The browser pointer: built

Files: `agent/web/pointer.js` (new), `agent/web/page.py` (Page: `set_pointer`, `point_step`,
`pointer_hidden`, the pointer before `act`/`gesture`/frame clicks, scroll, keys),
`agent/web/observe.js` (skips the host), `extension/page.js` (regenerated),
`cuse/tools/browser.py` (`pointer_mode`, pill words in `_safe`), `cuse/tools/system.py`
(screen captured with the pointer hidden), `scripts/bench_harness.py` (pointer off),
`cuse.toml` (the setting, commented).

Tests: `tests/harness/test_browser_pointer.py`, 14 tests: drawn in a closed root that the page's
world cannot reach; reads and results identical on and off (a fill, two scrolls, a click,
reads on the form fixture); the model's screenshot byte-identical on and off while the raw
frame shows it; a page that removes the host on every mutation does not break a fill; the host
is put back once when removed; failure of the overlay is silent; added time capped; the
setting (default on, fast, off, junk off), never in headless, off for a tab not shown; the pill
quotes page names and keeps the closing quote at 60 characters; the bench sets it off; the
`screenshot` tool hides it around the capture. Full `tests/harness` + `tests/test_tab.py`:
1280 passed, 6 skipped, plus the 4 `test_system_tools` failures the first version caused
(fixed, re-run green).

## Live run (16 Nov)

One visible Chrome started by `tests/web_chrome.headless(show=True)` (seeded profile, killed by
its own handle), local `tests/fixtures/form` only. Windows bad-password counter: 0 before, 0
after (also 0 around every test run).

- The same tool results, as text, with the pointer on and off: identical.
- `Page.createIsolatedWorld` gives the same world each call: yes (the glide continues from
  the last place).
- Seen in captured frames: arrow with glow, halo then outline on the Name field, "typing" tag,
  pulsing border, pill "cuse | Typing “Ada Lovelace” into “Name” | Stop in the app"; the
  screenshot for the model has none of it.
- Added time per action (on minus off): fill +0.26 s, click +0.28 s, scroll +0.01 s each
  (pointer actions are capped at 0.30 s from the show call; the design's bar is 0.35 s).

## Not run or not checked

- The web bench with `pointer = "on"` on three tasks (Done when, last bullet): not run; the
  bench sets it off, so its results are unchanged by construction.
- `[browser] use = "everyday"` (the person's own Chrome): not run, by the safety rule.
- Cross-origin frame clicks, hover/drag gestures, `fast` mode and reduced motion: in code,
  not seen live.
- A page with a strict CSP or a PDF viewer: the isolated world is not subject to the page's
  CSP; a PDF tab was not tried (failure is silent by test).
- The app's own Reduce motion setting is not passed through (only the OS preference).
- Screenshots taken by app tools (`agent/native`) do not hide the pointer; only the
  `screenshot` and `look` tools and `Page.screenshot` do.
