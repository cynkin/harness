# Phase 4 implementation report

27 December 2026 · Windows 11 · Python 3.12

**Release assessment.** The new execution paths are ready for supervised trials in the
tested workspace. Keep the four adaptive switches off by default. The controlled tests
support specific file, planning and recovery contracts. They cannot establish general
autonomy or production reliability percentages. The working tree includes necessary
earlier uncommitted changes in dispatch, resources, file handling and delegation.
A checkout of the Phase 4 commits alone lacks that integration.

The local `build/phase4-integration.patch` is a backup of the Phase 4 delta on top of
the starting workspace. It covers `loop.py`, `steps.py`, `resources.py` and the agents,
files, tasks and workflow tool modules. The edits are already in place. Run
`git apply --reverse --check build/phase4-integration.patch` to verify the delta
without changing the tree. Keep the previous phases with it.

## What changed

The [checklist](designs/adaptive.md) maps the original loop, journal, steps, replay,
worker pool, profile and workflow facilities. The focused Phase 3.5 baseline covered
dispatch, recovery, undo, observation and workflows (89 passes). Test registry setup
needed isolation across files. The existing gate, journal, device transports and tool
registry remain authoritative.

See the [home settings and management commands](user-guide.md#adaptive-execution-optional).
Existing settings and sessions need no migration. Remove the optional section to return
to ordinary selection, verification and replay. Extended workflow fields are opt-in per
call. Shared worker accounting, safer learning exclusions and workflow validation apply
without enabling adaptive mode. Back up a session before moving it. An incompatible
checkpoint requires reconciliation.

| Area | Status | Working behavior and boundary |
|---|---|---|
| 1. Capability resolution | Partial | The resolver ranks offered suggestions, alternative reads and search engines. Methods cover native, structured, API, DOM, CDP, UIA, OCR, pointer, keyboard, MCP and remote tools where registered. The caller must supply equivalent alternatives. There is no universal semantic planner. |
| 2. Strategy learning | Implemented for scoped feedback | Verified successes and dispatched failures affect the score. Two failures exclude a candidate in that run. Application versions and interface shape depend on available observations. |
| 3. Procedures | Implemented for five file contracts | Two distinct checked sessions, typed input bindings, expiry, invalidation, rollback and removal. Automatic learning of arbitrary app procedures is unsupported. |
| 4. Replay | Partial | File preconditions, intermediate results, a fresh final check, normal approvals and visible fallback. Legacy exact window replay remains available with procedures off. Changed external effects never qualify for learned replay. |
| 5. Dynamic planning | Implemented for bounded graphs | Earlier edges, conditions, verified fan-out, critical path priority, independent branches and partial progress. Replanning uses explicit branches or the driver. |
| 6. Coordination | Partial | Shared slots, ownership, conflicting path claims, child cancellation and usage totals. Deduplication covers matching exploration in a stage. Direct parent calls are serial. |
| 7. Model routing | Implemented for eligible roles | Same configured provider and settings, profile and budget checks, recent latency and failures. Injected drivers, mixed providers, children and explicit route hooks retain control. Provider tests were scripted. |
| 8. Observation | Partial | Surface revisions, unique control signatures and exact pixel OCR reuse complement existing waits and targeted capture. No continuous cross-app event feed. |
| 9. Recovery | Partial | Classifies failures, advises the driver and refreshes stale or missing browser controls after confirmed no change. Some categories use message matching. No automatic retries of uncertain effects. |
| 10. Long tasks | Partial | File graph checkpoints, milestones, existing task monitoring, budgets and stall handling. No unattended restart of opaque delegates or hours-long endurance claim. |
| 11. Memory | Partial | Working state and routing samples are temporary. Sessions hold evidence, home settings hold preferences, and local procedure and performance stores carry scoped metadata. Editing learned behavior means invalidating or removing and relearning it. |
| 12. Cross-surface work | Partial / externally blocked | Browser, app and file reads, explicit incoming remote copies and gated delegates. A simulated remote verified endpoint binding. No live paired-device or external MCP endpoint was exercised. Automatic device migration is unsupported. |
| 13. Goal evidence | Implemented for explicit contracts | Every trusted clause must match current receipts or the expected answer. Supported file tasks can prove completion directly. Arbitrary prose and general app state can remain unverified. |
| 14. Measurement | Partial | All controlled repetitions and selected fixture timings are recorded below. Human comparisons and hosted cost savings lack matched measurements. |
| 15. User control | Partial | Terminal and app events show methods, recovery, route, branch counts, checks, spend and estimated replay savings alongside existing stop and takeover controls. Store management is via CLI. No new graphical workflow editor. |
| 16. Maintainability | Implemented incrementally | Separate strategy, observation, procedure, routing, checkpoint and outcome modules. Integration stays in Run and Steps. The policy gate remains unchanged. |

## Contracts and failure behavior

**Method choice.** An adaptive `run_plan` step can use
`{"choose":[{"call":"read_file","args":{"path":"a.txt","offset":0,"limit":0,"question":""}}],"expect":"42"}`.
Supply complete tool arguments as required by the installed schema. The shared
expectation is mandatory. Up to eight alternatives may participate. Validation rejects
disabled or mutating choices before work. One selected read goes through Steps and the
normal gate. Authorization remains a dispatch decision. Denial never triggers a search
for a route around it. A score is advisory and resource ownership is checked again.

Each option uses a Beta(2,2) prior. Measured latency and cost gain weight with sample
count. Verification support, recoverability, readiness, contention and explicit
preferences also matter. Performance keys cover workspace, device, application,
available version, origin, interface, method, tool and effect. There are at most
512 stored strategy rows and 128 procedure entries with 30-day expiry. Disabling
memory suppresses persistent adaptive learning. Hashes limit exposure but are
unsuitable for storing secrets. Ordinary session history and file policies still apply.
Per-run observations retain up to 64 surfaces and inspect up to 512 controls per surface.
Identities help detect drift. They cannot authorize a click. The original tool must
still validate its target.

**Learning.** The [procedure design](designs/adaptive-procedures.md) covers
requests such as **Read `a.txt`.**, counting lines, summing two integers, extracting a
JSON field and replacing one word in a text file. Only short, supported file names
in the working folder qualify. Changing the replacement request or original bytes
prevents reuse. The storage format contains counters, slot order, versions and
digests. Code defines every action. A failed precondition or intermediate check stops
replay, records the fallback and returns control with prior calls visible. Inspect the
journal before retrying an uncertain edit. Displayed savings compare elapsed time
with the recorded historical mean and can vary.

**Planning.** In [workflow](designs/adaptive-workflows.md), omit `depends_on` to keep
stage order or use an empty list to declare independence. Reference only earlier
names. Conditions distinguish success, verification and failure. A verified source
can supply `for_each` items as delimited child data. Direct tool arguments are literal.
For example, a caller can give the workflow tool this graph.

```json
{
  "checkpoint": "collect",
  "stages": [
    {"name":"input","tasks":[{"tool":"read_file","args":{"path":"input.txt","offset":0,"limit":0,"question":""}}]},
    {"name":"check","when":{"stage":"input","status":"verified"},"tasks":[{"tool":"read_file","args":{"path":"expected.txt","offset":0,"limit":0,"question":""}}]}
  ]
}
```

Resubmit the identical graph with `resume: true` in the same session and folder.
The checkpoint binds the graph, mode and remote configuration. It records a started
mutation before dispatch. Fresh gated reads must match completed file identities and
digests. A changed artifact, partial write or missing acknowledgment blocks automatic
reissue. Checksums detect drift, assuming trusted local storage. Only file reads,
writes and incoming copies support this checkpoint. Resource claims serialize
conflicting workers. Already running children can consume budget before a stop takes
effect. The [routing design](designs/adaptive-routing.md) explains role choice,
provider constraints and the existing retry path.

**Verification.** With strict verification enabled, an embedding can supply
`state={"success_criteria":[{"tool":"write_file","path":"result.txt"},{"answer":"42"}]}`
to `loop.run`. This proves a verified write to the stated artifact and an exact
answer. The answer clause alone does not check file contents. Use an independent
content oracle for arbitrary documents. Latest file evidence is rechecked at finish.
The completion field distinguishes verified, partial, unverified, failed, uncertain,
awaiting user action and cancelled. The legacy status remains available.

## Measured before and after

The comparison switches procedures off and on in the same build with strict verification
in both arms. It measures the real loop, session, tools and file checks with a scripted
driver, permissive test gate and affirmative scripted checker. Each task has a separate
answer oracle. No hosted model was billed. Time runs from loop entry through completion,
excluding fixture setup. The three tasks read a short value, add two file integers and
extract a JSON scalar. Inputs vary on every repetition. Each arm uses a separate folder
per task. Execution order alternates. The first two repetitions are cold and the next
ten warm. Reported P95 uses nearest rank across all attempts within each row.

| Driver delay | State | Arm | Passed | Median ms | P95 ms | Driver calls | Checker calls | Tool calls | Scripted tokens |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 0 ms | cold | off | 6/6 | 14.7 | 221.5 | 14 | 6 | 14 | 1,540 |
| 0 ms | cold | on | 6/6 | 20.2 | 25.0 | 14 | 6 | 14 | 1,540 |
| 0 ms | warm | off | 30/30 | 12.7 | 16.7 | 70 | 30 | 70 | 7,700 |
| 0 ms | warm | on | 30/30 | 20.7 | 24.7 | 0 | 30 | 70 | 0 |
| 50 ms | cold | off | 6/6 | 147.1 | 315.6 | 14 | 6 | 14 | 1,540 |
| 50 ms | cold | on | 6/6 | 123.6 | 176.8 | 14 | 6 | 14 | 1,540 |
| 50 ms | warm | off | 30/30 | 114.2 | 171.9 | 70 | 30 | 70 | 7,700 |
| 50 ms | warm | on | 30/30 | 21.1 | 24.9 | 0 | 30 | 70 | 0 |

**Tradeoff.** Warm replay added about 8 ms at zero driver delay and saved about 93 ms
at 50 ms simulated delay. Driver calls fell from 2.33 per warm task to zero. One checker
call and 2.33 tool events including finish remained per task. Cold P95 is the maximum
of only six observations and includes startup effects. All 60 eligible warm replays
completed with zero fallback. Across 144 trials there were zero retries, incorrect
claims, approval questions or duplicate changes. These tasks were read-only. Recorded
cost per completion was zero for scripted providers. Token counts are fixture values.

[All 144 trials](benchmarks/phase4/measure4.jsonl), [24 preliminary trials](benchmarks/phase4/smoke.jsonl)
and [14 selected system fixtures](benchmarks/phase4/fixtures4.jsonl) are separate.
Every selected fixture passed. The real save dialog took 6.604 s, four browser gestures
took 0.220–0.825 s, and a changed target check took 7.495 s. The other fixtures cover a
spreadsheet, concurrent reads, a budget stop, simulated transfer, lost acknowledgment
and three recovery checks (3/3). These are JUnit durations including fixture overhead.
They do not measure end-to-end autonomous tasks. Missing costs and call counts are
unknown. Test retries are described separately below.

No matched human trials were available for this comparison. The existing head-to-head
reader can compare matching successful medians while retaining failures. No human
speed ratio is inferred from simulated delay. The sample sizes cannot establish
99.99% file reliability, 99% browser reliability, 98% desktop reliability, under 0.1%
incorrect completion or 95% recovery. Fault tests check specific duplicate and corruption
cases. They give no guarantee about other crashes, concurrency or remote systems.

## Validation and reproduction

Run from the checkout in a provisioned Windows Python environment with project and test
dependencies. Use the checkout on PYTHONPATH. Keep the normal Windows temp drive and
use a new test directory outside Git. Run the full suite separately from performance
work. The repository runner retries failing files and prints parallel-only failures.
Desktop tests require an interactive Windows desktop. Use the existing local Chrome
fixtures with disposable profiles and a new Calculator window. No personal documents,
real recipients, paid endpoints or financial transactions are needed.

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PYTEST_DEBUG_TEMPROOT = (New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))).FullName
python scripts/test_shards.py
python -m pytest -q tests/harness/test_own_desktop.py tests/harness/test_press_chrome.py tests/harness/test_password_form_chrome.py tests/harness/test_password_box_chrome.py tests/harness/test_password_sent_chrome.py --junitxml=build/live4.xml
$env:CUSE_DESKTOP_TESTS = '1'
python -m pytest -q tests/harness/test_app_tools.py::test_live_calculator_buttons_pressed_and_result_read
Remove-Item Env:CUSE_DESKTOP_TESTS
python -m pytest -q tests/harness/test_adaptive_metrics.py tests/harness/test_adaptive_runtime.py tests/harness/test_procedures.py tests/harness/test_workflow_adaptive.py tests/harness/test_adaptive_contracts.py tests/harness/test_adaptive_routing.py tests/harness/test_parallel_calls.py tests/harness/test_durable_turns.py tests/harness/test_office_text.py --junitxml=build/contracts4.xml
python scripts/bench_adaptive.py --fixtures build/live4.xml build/contracts4.xml --output build/fixtures.jsonl
python scripts/bench_adaptive.py --reps 12 --output build/measured.jsonl
python scripts/bench_adaptive.py --reps 12 --delay-ms 50 --output build/measured.jsonl
python scripts/bench_adaptive.py --h2h
Push-Location phone
node --test test/*.test.mjs
Pop-Location
Push-Location relay
node node_modules/vitest/vitest.mjs run
Pop-Location
cargo test --offline --locked --manifest-path desktop/src-tauri/Cargo.toml
python -m PyInstaller --noconfirm --log-level WARN --distpath dist --workpath build/pyinstaller packaging/cuse-server.spec
python packaging/check_imports.py --frozen
```

Use new output names for separate experiments. JSONL writes append. To reproduce the
table, group the measured rows by delay_ms, phase and harness and call
`scripts.bench_adaptive.summarize` on each group. The command prints per-task results.

### Test history

- The initial 55 batches had 13,261 passes, 107 skips and 16 failures. The runner
  exited unsuccessfully after 509 s. Issues included an export metadata leak, workflow
  assertions, interruption reporting, device dispatch checks and test paths inside Git.
  Fixed the affected paths and implementation, removed private branch metadata from
  the earlier report and reran with a separate temporary directory. The targeted
  Windows rerun passed 92 tests.
- The next full run passed in 321 s. The first pass had 13,282 passes, 106 skips and
  two gate timing failures. Both files passed on retry. Further checks added regression
  cases for disabled memory, partial writes and invalid alternative methods.
- The last 55 batches had 13,279 first-pass successes, 106 skips and 10 failures.
  Six gate timings, three Windows isolation checks and a plan limit check passed on
  retry. The plan preflight change had broken a three-argument validator call.
  Restoring the optional argument during this run fixed that failure. The runner
  exited successfully in 462 s. Timing and desktop contention remain test risks.
- A separate restricted-shell run during the extra suite passed 209 checks and failed
  four interruption checks involving child programs. The Windows host rerun after the
  suite passed all 214 checks in 19.15 s, including those four and the plan limit case.
- Windows and seeded local Chrome passed 242/242 in 131.85 s. The Windows failed
  sign-in count stayed at zero. Calculator checked 42, reset to 0 and then 10.
  The first independent capture was obscured. Skydive subsequently showed the owned
  Calculator window displaying 9 + 1 = 10. Light and dark app previews used mock runs.
- Phone passed 29 tests, relay passed 20 in a disposable source copy with matching
  lockfile dependencies, and Rust passed 2 offline. JavaScript syntax checks passed.
  Packaging used a separate environment with PyInstaller. The source import check
  covered 160 libraries. The frozen self-test loaded 22 tool modules and 167 libraries
  with zero failures. Build warnings covered winocr data, tzdata, UIAutomationClient
  DLL discovery and a PyAutoGUI escape sequence. A signed installer, live OCR in the
  packaged app and upgrades on a clean machine remain unverified.
