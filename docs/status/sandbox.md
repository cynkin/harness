# Shell sandbox: status (16 Nov 2026)

Design: `docs/designs/sandbox.md`. Steps done: 1 (spike), 2 (Windows runner and `shell_run`),
3 (the gate and the sandbox together), 3b (pip/mkdtemp in the container, the "sandboxed" word).
Off by default (`[sandbox] shell = "off"`).

## Step 3b: built

| Part | Tests |
|---|---|
| `cuse/sandbox/site/sitecustomize.py` (0o700 mkdir without the mode, 3.13+ Windows) | `test_sitecustomize_drops_only_the_0o700_mode`, `test_mkdtemp_works_in_the_sandbox` |
| Site folder first on the sandbox `PYTHONPATH` only; RX on it alone; `refused()` accepts it | `test_the_site_folder_is_first_on_the_sandbox_pythonpath_only`, `test_an_unsandboxed_python_does_not_get_the_site_folder`, `test_the_site_folder_holds_only_sitecustomize_and_may_be_granted` |
| pip in the sandbox (live, network) | `test_pip_installs_inside_the_working_folder`: **passes** (xfail removed), nothing under `sys.prefix` or the user site |
| Release build ships the file | `build_server_nuitka.ps1` `--include-data-files` (not rebuilt) |
| "(sandboxed)" / "(ran outside the sandbox)" on shell steps, unchanged without the key | `tests/harness/test_pause_and_marks.py`: `test_a_sandboxed_shell_step_says_so`, `test_an_outside_shell_step_says_so`, `test_without_the_key_the_line_is_unchanged`; JS checked by hand with node |

## Step 3: built (`tests/harness/test_sandbox_gate.py`)

| Part | Tests |
|---|---|
| `gate_last` from `Run.call_tool`, cleared after; `shell_run` not parallel-safe | `test_the_loop_hands_the_verdict_to_the_tool_and_clears_it` |
| `network` from the gate (package, fetchers) | `test_network_comes_from_the_gate` (5 cases) |
| Package env (`.cuse-packages`) | `test_pip_installs_inside_the_working_folder` (passes since 3b) |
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
- Fixed in 3b: `pip install` failed inside the container on Python 3.13+ (`tempfile.mkdtemp`
  0o700 folders got an ACL without the container's SID). The sandbox's own `sitecustomize`
  drops that mode. Windows still rewrites `TEMP`/`TMP` to `...\Packages\cuse.sandbox\AC\Temp`.
  A Python that runs with `-S`/`-I` skips `sitecustomize` and would still fail on mkdtemp.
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
