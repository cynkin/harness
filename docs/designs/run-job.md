# A nested cuse cannot be pointed at settings a run wrote (open issue 64, items 2 and 3)

Status: **accepted 8 Dec 2026, being built.** The owner took all three options.

## Why

A run's shell may start cuse (the owner allowed runs to use cuse's own commands, 7 Dec). Before
this design, such a nested cuse read its settings from variables the run could set:
`$env:CUSE_POLICY='p.toml'; cuse "..."` ran under a policy file the run wrote, `CUSE_FREE=1` turned
free mode on, `CUSE_CONFIG` chose the providers, and `CUSE_HOME` swapped in a whole home, with its
own policy.toml. Each one gives the run free mode, or settings it chose, in a process the gate
does not watch. Option (b), a marker variable, was turned down: "limitation of b doesn't sound
nice".

## What changes

1. **A Job object (Windows).** When a run starts, the cuse process joins the named job
   `Local\cuse-runs` (`cuse/runjob.py`). The job has no breakaway flag, so every process the run
   starts (shell, terminal, `run_code`, an app it opens), and every child of those, is in it and
   cannot leave. A cuse that finds itself already in that job when it starts (`IsProcessInJob`) is
   a nested cuse. It ignores `CUSE_HOME`, `CUSE_CONFIG` and `CUSE_POLICY`, and says so in one line
   on stderr. `CUSE_HOME` is not in the owner's list, but it is the same hole one level up, so it
   is closed the same way (reported to the owner with the build).
   - The check is made once, before the process joins the job, and kept for the process's life.
     A cuse the person starts with `CUSE_CONFIG` keeps it after it joins.
   - The job only tags processes: it sets no limits and kills nothing on close.
2. **Override files only from places a run cannot write.** Outside a run's job, `CUSE_CONFIG` and
   `CUSE_POLICY` are honoured only for the home's own `cuse.toml` and `policy.toml`, or a file in
   `<home>/overrides/`. The gate refuses a run's write there, the same as cuse.toml, because the
   folder is one of `gate.harness_files`' protected places. Any other path is ignored, with one
   line naming the file. `CUSE_HOME` is not limited this way: it is how the installer and the
   person pick a home, and inside a run it is already ignored (1).
3. **`CUSE_FREE` is gone.** Free mode comes only from `policy.toml` `mode = "free"`, which the
   person sets in the app's Settings or in their own editor. A run cannot write policy.toml. A
   `CUSE_FREE` left in `.env` is ignored. `cuse doctor` says so, and the app no longer shows
   "set by CUSE_FREE".
4. **Tests and the bench** get a switch that a run cannot reach, because it lives in the
   process's memory, not in a variable or a file:
   - `config.ANY_OVERRIDE = True` (tests' `conftest.py`) honours `CUSE_CONFIG`/`CUSE_POLICY` from
     any folder;
   - `policy.FREE_SWITCH = True` (the bench's `--policy-free`) turns free mode on;
   - `scripts/bench_sight_goals.py` writes its temporary cuse.toml into `<home>/overrides/`.

## As built after the Opus review (8 Dec)

- **The job's own lock.** It is created with the DACL `D:P(A;;0x5;;;OW)(A;;0x5;;;WD)`: anyone may
  only query it and assign to it. `OWNER RIGHTS` takes away the owner's implied WRITE_DAC, so not
  even the creating user can later open it to set limits or breakaway. The full-access handle from
  creation is closed at once and is not inheritable.
- **A name cuse cannot trust: no run starts (fail closed).** If `Local\cuse-runs` is held by
  another kind of object, or by a job that lets processes leave (breakaway) or that anyone may
  change, or cuse cannot join it, every cuse ignores the three variables, prints a loud
  `WARNING: the run job ...` line, and starts no run: `loop.run` ends at once with an error that
  says what is wrong with the name and how to clear it (close the program that holds it, or sign
  out of Windows and back in). Otherwise a run's processes would not be tagged, and
  `CUSE_HOME=<a folder the run wrote>` would give a cuse they start a policy the run chose.
  Commands that start no run (Settings, `keys`, `/share`, `doctor`) still work. A squatter is
  already code running as the owner, so letting it stop runs costs little next to a silent escape
  (coordinator's review, 8 Dec). `runjob.run_refusal()`; the stop sits beside the broken-policy
  stop in `loop.run`, so the CLI, the app, schedules and the SDK all meet it.
- **Code that flips the test switches is refused.** `gate.CUSE_SWITCH` hard-denies code naming
  `FREE_SWITCH`, `ANY_OVERRIDE`, `NESTED_IGNORED`, `_started_nested` or `runjob`.
- **The sandbox never grants `<home>/overrides/` or a folder in it** (`sandbox.harness_refusal`,
  shared by the native and Docker sandboxes). A junction or link in the overrides folder that
  leads out is not followed: `override_file` resolves it first. An 8.3 short name for the folder
  is the same folder.
- **`CUSE_HOME` outside a job stays free** (2): the installer and test processes pass it. A run
  cannot use it, because any cuse a run starts is in the job.
- **A nested goal stays in the mode it was given.** The owner's choice. Not built: a nested cuse runs under the home's own policy and the gate's hard
  denies, and settings changes still ask when started by a run (settings-mcp.md).

## As built: a run job nested under another job (open issue 69, 9 Dec)

A job is nested under the job its creator was in. The desktop app was started from a shell
that was itself in a job (another tool's terminal), so `Local\cuse-runs` sat under that job.
After that, Windows refused every process outside it (`AssignProcessToJobObject`, error 5),
and no run started from a normal shell. The probe of 9 Dec showed all processes at medium
integrity, so the first guess (an elevated creator) was wrong. The failure was reproduced with
a parent job.

- `runjob._names()`: `Local\cuse-runs`, then the spares `-1` to `-32`.
- `_in_job()` (and so `started_in_run_job`) counts membership in any of the names. Trust
  (`problem(name)`) is checked for the main name only, or for a job this process is in: a job
  cuse cannot trust under the main name counts as nested, which is the safe side.
- Test: `test_a_run_job_nested_under_another_job_moves_the_next_cuse_to_a_spare`.
- **Opus review of e4b39a9 (9 Dec), fixed:**
  1. **Every name, the main one included (the owner's choice of (a), 9 Dec):** a job is joined
     only when this process is already inside it (a nested cuse) or has just made it fresh
     (`_create` with error 0). One that exists (183 or any other non-zero error) or is refused
     (5 or 6) is skipped, whatever its name. So a top-level cuse never joins a job it did not
     create, and every cuse after the first gets a spare of its own. When all 33 names are
     taken, the run is refused (fail closed). A main job cuse cannot trust still refuses runs
     outright, as before. So nobody else can hold a
     handle with every right to the job a cuse joins, and the plant-and-toggle-breakaway attack
     is gone. Tests: `test_a_spare_someone_else_made_is_never_joined`, where a planted spare
     with cuse's DACL is refused (5), a loose one gives 183, and the newcomer makes and joins
     the next one.
  2. `problem()` also tries to open the job with `WRITE_DAC` and `WRITE_OWNER`. A job whose
     DACL has no OWNER RIGHTS entry is untrusted
     (`test_a_job_whose_dacl_can_be_rewritten_is_untrusted`).
  3. `started_in_run_job` counts as nested a process whose token is an AppContainer, a
     restricted token, or below medium integrity. Such a process resolves `Local\` elsewhere,
     so it could not see the job by name (`_token_reduced`).
  4. `_in_job` checks trust only for the main name. A spare counts only when this process is in
     it, so a planted loose spare no longer makes the owner's own cuse count as run-started.
     `trusted_env`'s message gives the real reason, for example "an untrusted job named X
     exists".
  5. A failed check in `started_in_run_job` counts as nested (fail closed), and so does an
     `IsTokenRestricted` that fails.
- Tests for (a): `test_a_main_job_someone_else_made_is_skipped_for_a_spare` and
  `test_two_top_level_cuses_at_once_are_both_tagged`. The HOLD_MUTEX tests now take every name, so they test the all-taken refusal.
- Not done: adding `cuse-runs` to `gate.CUSE_SWITCH`'s text match (tier-1, optional extra layer).

## Done when

- `cuse/runjob.py`: `enter()`, `started_in_run_job()`, and `trusted_env(name)`. The CLI run path
  and the app call `enter()`. `config.home`, `config._load_home`, `Config.policy_path`,
  `policy.settings`, `gate.harness_files` and `keylock` read the three variables only through
  `trusted_env`.
- `CUSE_FREE` is not read anywhere. The bench's `--policy-free` and `test_free_mode.py` use
  `policy.FREE_SWITCH`.
- Tests: a nested process in the job ignores each variable (a real child process in a real job);
  an override outside `<home>/overrides/` is ignored; `CUSE_FREE=1` gives no free mode; a gate
  write to `<home>/overrides/x.toml` is a hard deny.
- Live: a run's shell runs `$env:CUSE_POLICY='<work>\p.toml'; cuse policy explain`, with p.toml
  saying `mode = "free"`, and the nested cuse reports default mode and the ignored-variable line.
  The keys installer (UAC, so outside the job) still gets its `CUSE_HOME`.
- The Opus review is done (tier-1: gate.py, process start), each must-fix fixed with a test.
  Issue 64 is closed, issue 63's `CUSE_FREE` half is marked closed, and status and the handoff
  are updated.
