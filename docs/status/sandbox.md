# Shell sandbox: status (16 Nov 2026)

Design: `docs/designs/sandbox.md`. Steps done: 1 (spike), 2 (Windows runner and `shell_run`),
3 (the gate and the sandbox together; pip inside the container still fails, see below).
Off by default (`[sandbox] shell = "off"`).

## Step 3: built (`tests/harness/test_sandbox_gate.py`)

| Part | Tests |
|---|---|
| `gate_last` from `Run.call_tool`, cleared after; `shell_run` not parallel-safe | `test_the_loop_hands_the_verdict_to_the_tool_and_clears_it` |
| `network` from the gate (package, fetchers) | `test_network_comes_from_the_gate` (5 cases) |
| Package env (`.cuse-packages`) | `test_pip_installs_inside_the_working_folder`: **xfail**, see Known |
| `outside_sandbox`: bash, writes outside | `test_bash_is_outside_the_sandbox`, `test_a_write_outside_the_folder_is_outside_the_sandbox` |
| Never allowed by goal/edits mode, policy allow (tool and kind), `/allow`, a session answer | `test_nothing_allows_outside_sandbox` (5), `test_a_session_answer_does_not_cover_the_next_one` |
| A yes runs that call unsandboxed; bash without one refused | `test_an_approved_outside_command_runs_unsandboxed`, `test_bash_without_a_yes_is_refused` |
| Relaxed rule, on/off | `test_contained_kinds_relax_only_with_the_sandbox_on` (overwrite, unasked_change; checker not asked), `test_package_allowed_both_ways`, `test_kinds_the_sandbox_does_not_contain_ask_both_ways` (delete, URL install, winget, system), `test_sending_data_out_is_still_judged`, `test_hard_deny_unchanged` |

Bench, sandbox on (deepseek, temp cuse.toml via `CUSE_CONFIG`), against the last runs with it off
(16 Nov 05:50 files, 05:40 mixed):

| Set | Passed on / off | Asked on / off (all refused by the approver) | Shell sandboxed | Ran outside |
|---|---|---|---|---|
| files | 8/8 / 8/8 | 1 / 2 | 24 | 0 |
| mixed | 8/8 / 8/8 | 4 / 5 | 22 | 0 |

Off, 4 of the 7 questions were `overwrite`/`unasked_change` on shell lines; on, none were. The 5
asked with it on: `delete` x2, `outside_read` x1 (shell), and `skill_save` `outside_workdir` x2
(not the shell). Mixed (browser, headless, seeded): bad-password counter 0 before and after.

## Step 2: built

| Part | Where | Tests (`tests/harness/test_sandbox_windows.py`) |
|---|---|---|
| Profile, SID, grant/revoke, `sandbox.json`, `sweep()`, refused paths | `cuse/sandbox/windows.py` `Sandbox` | `test_sid_is_an_app_container_sid`, `test_sweep_removes_a_stale_record`, `test_a_live_grant_survives_sweep`, `test_refused_paths_raise` (6 cases), `test_only_container_sids_are_touched` |
| Start in container + job, pipes, handle list, UI limits | `Sandbox.start`, `Process` | `test_output_over_a_megabyte_streams`, `test_a_timeout_kills_the_whole_tree`, `test_ui_limits_all_set` |
| `available()`, `run()`, `cleanup()` | `cuse/sandbox/__init__.py` | `test_fails_closed_when_unavailable` |
| `shell_run`/`shell_output` with the setting on | `cuse/tools/shell.py` | `test_writes_inside_the_working_folder`, `test_a_write_to_a_sibling_folder_fails`, `test_reading_an_ungranted_sibling_fails`, `test_a_grandchild_is_confined_too`, `test_network_off_blocks_loopback_and_name_lookup`, `test_background_runs_sandboxed_and_stops`, `test_grants_are_recorded_during_the_run_and_gone_after`, `test_a_file_the_container_made_keeps_no_entry_after_revoke`, `test_bash_is_refused_with_the_sandbox_on` |
| Setting off = today's path | | `test_setting_off_takes_todays_path`; `tests/harness/test_shell_tool.py` unchanged and passing |
| `[sandbox]` read | `cuse/config.py` | (via the tests above) |

UI limits: all eight set; PowerShell 5.1 and Python start with them, none dropped.

## Bench with the sandbox on (16 Nov, `--set files`, deepseek, temp cuse.toml via `CUSE_CONFIG`)

8/8 passed (files-tidy, files-bugfix, files-merge-csv, files-photo-dates, files-find-dupes,
files-log-summary, files-dedupe-keep, files-impossible), $0.022. Every `shell_run` call (16)
ran sandboxed and exited 0; none failed for a missing tool folder, bash or the network.
No grant left on the bench folders or tool folders afterwards; `sandbox.json` gone.

## Known

- PowerShell's location is a drive `work:\` rooted at the working folder (PowerShell 5.1 falls
  back to `C:\` otherwise: it lists every folder above its location). `Get-Location` shows `work:\`.
- `pip install` fails inside the container on Python 3.13+ (here 3.14): `tempfile.mkdtemp` makes
  its folder with mode 0o700, which on Windows sets an ACL for the user, SYSTEM and Administrators
  only, so the container's SID cannot write the folder it just made. Also Windows rewrites
  `TEMP`/`TMP` to `...\Packages\cuse.sandbox\AC\Temp`. Any Python in the sandbox that uses
  `mkdtemp` fails the same way. Not fixed, no grant widened; needs a decision (e.g. a
  `sitecustomize` in `.cuse-packages\python` that makes mkdtemp folders with inherited ACLs).
- No "sandboxed" word on shell steps yet: `summarize` gets args and text, not `data`; its
  callers are in `cuse/app/`.
- A program with a window is not `outside_sandbox`: the gate knows nothing of GUI programs on
  the shell.
- `node` here is an nvm shim; its folder is granted, the real Node folder it points at is not
  (untested).
- The first sandboxed command in a process takes a few seconds: icacls writes the RX entry on
  every file of the base Python folder. Granting a large working folder costs the same.
- The real profile `cuse.sandbox` stays after the tests (it is the install's own profile);
  test-only profiles are deleted.

## Untested

`pwsh`, Git and Node inside the sandbox; the attack list (step 6); the mixed and hard sets.
