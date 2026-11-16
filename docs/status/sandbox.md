# Shell sandbox: status (16 Nov 2026)

Design: `docs/designs/sandbox.md`. Steps done: 1 (spike), 2 (Windows runner and `shell_run`).
Off by default (`[sandbox] shell = "off"`); the gate rule (step 3) is not built.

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
- Network is always off in the sandbox: the gate's facts do not tell the tool which commands
  fetch or install. `pip install` / `npm install` will fail with the sandbox on until step 3.
- `node` here is an nvm shim; its folder is granted, the real Node folder it points at is not
  (untested).
- The first sandboxed command in a process takes a few seconds: icacls writes the RX entry on
  every file of the base Python folder. Granting a large working folder costs the same.
- The real profile `cuse.sandbox` stays after the tests (it is the install's own profile);
  test-only profiles are deleted.

## Untested

`pwsh`, Git and Node inside the sandbox; the attack list (step 6); the mixed and hard sets.
