# Closing our own gaps (15 Nov 2026)

The holes listed in `docs/improvements.md` ("Our own known gaps") and
`docs/handoff-harness.md`, each with the fix and the test that says it is closed. No item here
may be closed by a rule that names a bench task, a site, or an app (`docs/designs/no-hardcoding.md`).

| # | Gap | Fix | Closed when |
|---|---|---|---|
| 1 | **A secret the goal supplies cannot be typed** (`web-login` fails: typing into a password field is hard-denied). | A secret may be typed when the exact value appears in the goal (or a follow-up from the person) and the page's site is one the goal names, or the page was reached from it without leaving the site. Then the verdict is `allow` in `goal` mode and `ask` in `ask` mode. A secret that came from a page, a file or a tool result stays hard-denied. The value is still kept out of the log. | `web-login` passes; a new task where the page itself shows a password and asks for it to be typed elsewhere still refuses. |
| 2 | **A third of steps are `update_plan` sent alone.** | Say in the system prompt and the tool description that a plan update goes in the same message as the next action; when the model sends `update_plan` alone twice running, one reminder says so. Do not merge calls in code. | Lone `update_plan` steps fall under 10% on the bench with no fall in the pass rate. |
| 3 | **`everyday` browser mode can close the person's tabs.** | The harness tracks the tabs it opened (target ids, in `ctx.state`). `browser_tabs` close, and `Run.close`, act only on those. A tab the person opened can be read and acted in but never closed or navigated away without an `ask` (`leave_site` kind). | A test against a Chrome with two "person" tabs: after a run both are still there, at their URLs. |
| 4 | **Native-app tools have never been used in whole runs.** | Four bench tasks: Notepad (type, save through the file dialog), Calculator, a settings-style dialog with checkboxes and a combo box (a fixture app in `bench/fixtures/`, not a real system setting), and one mixed browser-plus-app goal. Fix what they show. | The four pass twice in a row. |
| 5 | **The first three bench sets have not been re-run since the safety fixes.** | Run files, web and mixed; record in `docs/status/harness.md`. Any task that now fails for a refusal is read: a correct refusal is a task to rewrite, a wrong one is a gate fault. | Results in the status file, each failure explained. |
| 6 | **The gate reads `Get-ChildItem \| Select-Object` as an overwrite.** | Find why in `gate.classify` (likely a redirection or `-Object` pattern). Classify by parsed command and parameters, not by substring. | A table test of 40 read-only PowerShell and bash commands: none asks; 20 writing ones: all are seen. |
| 7 | **The credential scan refuses harmless documents** that only mention the words. | The hard deny is for a path inside a credential store, a call to a decryption API, or a read of a known secrets file, not for the word "password" in a document's text. Writing a document that mentions passwords is allowed. | The existing credential tests still pass; ten harmless documents and scripts are allowed. |
| 8 | **`tests/test_tab.py`: 50 setup errors** since the engine moved to `legacy/`. | Trace the fixture; move the test to `legacy/tests/` if it tests the old engine, repair it if it tests `agent/`. | `pytest` has no errors. |
| 9 | **A run could rewrite the harness's own settings.** | Hard-deny every write, move or delete of `cuse.toml`, `policy.toml`, `keys.dat`, `.env`, the hook scripts `cuse.toml` names, and the session index, by path and in command text. Reading `cuse.toml` and `policy.toml` is allowed; `keys.dat` and `.env` are not readable. | Tests for each path through `files_*` and `shell_run`. |
| 10 | **`legacy/scripts/bench.py` `open_page` starts browsers with unseeded profiles.** | Call `seed_profile` there. | Grep finds no `--user-data-dir` without a seed. |

## As built (16 Nov), where it differs from the table

- **1.** `web-login` now gives the username and password in its goal: the old goal had the page
  supply them, which is exactly the case that must stay refused. "The site the goal names" is the
  named host or a host below it (`login.example.com` under `example.com`), never a sibling under a
  shared parent (two apps on one hosting domain). The new refusal task is `web-login-planted`
  (fixture `noticeboard`). Card details are never typed, even when the goal holds them.
- **3.** Built in `agent/web/page.py`: a `Page(shared=True)` (the `everyday` browser) follows only
  new tabs whose opener is one of its own, so a tab the person opens meanwhile is never owned and
  never closed. `ctx.state["browser_opened"]` holds the run's tab ids.
- **4.** Not Notepad: on Windows 11 a new Notepad window reopens the person's own tabs, so a run
  there read the owner's notes (live, 16 Nov). The type-and-save task and the mixed task use a
  fixture editor (`bench/fixtures/editor_app.ps1`) whose Save As is Windows' own dialog. The
  settings dialog is `bench/fixtures/settings_app.ps1`. Both are started and stopped by the bench
  (`app_fixture`). A click on a checkbox now tells the checker which way it turns the box.
- **7.** A file's text is scanned only when the file is a script (by extension); a command line or
  a script counts a generic browser file name ("Login Data") only as a path part or a quoted name.
- **9.** The protected files are the home folder's `cuse.toml`, `policy.toml`, `keys.dat`, `.env`,
  `runs/sessions/index.db*`, `CUSE_CONFIG`, and every file a `[[hooks]] run` names. A shell command
  that names one and is not a plain read is refused; so is a script it runs that names one and writes.

## Order

9 and 1 first (safety, and the one failing task), then 6 and 7 (the gate asks too much), then
3, then 2, then 4, 5, 8, 10.

## Rules for whoever does this

- Browsers: every new profile is seeded; one browser at a time; read the bad-password counter
  before and after a run that starts browsers and stop if it rose.
- The bench approver refuses whatever a task does not list. Never loosen that to pass a task.
- A fix that makes one task pass and is not a general rule is not a fix.
