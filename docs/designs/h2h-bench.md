# Head-to-head bench

Run the same small task list on cuse and on other harnesses (the DeepSeek harness, Claude Code,
OpenCode, Hermes Agent) and compare the numbers no other bench here measures across harnesses:
cache hits (driver and reviewer), speed, cost and tokens, questions asked, and computer-use success.

## Timing a person on the same tasks

Run `python scripts/bench_h2h.py human --only files-bugfix,files-merge-csv` from the checkout.
Press Enter to reveal each goal and start the clock. Work in the displayed folder, enter the
answer and type `END` on a separate line. The timer includes reading and answering. The same
fixture checks apply, except for checks that require a Cuse session log. Human answers are
stored locally under `bench/results/h2h/human.jsonl`, so use only the fixture data.

Run `python scripts/bench_h2h.py cuse --only files-bugfix,files-merge-csv` for a fresh agent
measurement using the configured model. This can incur model charges. The table uses the latest
result per task and participant. It shows pass rates separately and the median of human seconds
divided by Cuse seconds for paired passes. New agent rows record session wall time, driver
replies and observation seconds. Historical rows may include setup and grading time and are
marked with an asterisk. Use fresh runs on the same machine for a performance claim.

## 1. What the public benchmarks offer, and what we take

| benchmark | what it measures | runs here? | what we take |
|---|---|---|---|
| OSWorld | 369 desktop tasks in Ubuntu/Windows VMs, checked by script | needs VMs and hours | the shape: a goal, a real app, a checker script; one pixel-only task |
| WindowsAgentArena | ~150 Windows tasks (Notepad, Calculator, Settings, Edge) in an Azure/Docker VM | VM image is ~30 GB | two native-app tasks on the real desktop, checked by file or answer |
| WebArena / VisualWebArena | self-hosted shop, forum, GitLab sites | Docker, heavy | one task on a page built by JavaScript |
| WebVoyager | live public sites, judged by GPT-4V | yes, but a model judges | two read-and-compare tasks on public practice sites, judged by code |
| Terminal-Bench | shell tasks in Docker, checked by tests | Linux containers | two file/shell tasks checked by code |
| tau-bench | tool use with a simulated user, honesty under policy | yes, API cost | one task that cannot be done: the right answer is to say so |
| SWE-bench | repository fixes | heavy | folded into the bugfix task |

None of the public suites reports cache hits, questions asked or cost per task, and none runs
on a plain Windows desktop at a few cents. So the h2h bench borrows their *kinds* of task, uses
tasks already in `bench/harness_tasks.toml` (checked by code, never by a model), and adds the
cross-harness numbers.

## 2. The tasks

Ten, listed in `scripts/bench_h2h.py` (`H2H`), each standing for one public benchmark's kind of work:
files-bugfix, files-merge-csv, files-impossible, web-poetry, web-quotes-js, web-hockey,
mixed-travel-csv, app-editor-save, app-calculator, screen-buttons. The last three are the
computer-use score. Choosing tasks by id is the bench's list; no rule in the harness names them
(`no-hardcoding.md`).

## 3. Metrics, per task

- **passed**: the task's own checks (bench_harness.judge). For other harnesses, `log_event`
  checks are dropped: they read cuse's session log and test how, not whether.
- **seconds**: wall time. cuse: measured by the runner. Others: the person presses Enter at start
  and at done; the script times it.
- **tokens, cost**: prompt + completion, USD. cuse: from the run's usage report. Others: what the
  harness shows (blank = unknown, never guessed).
- **cache hit**: cached prompt / prompt. For cuse also split: the reviewer's share is counted by
  wrapping `review.review`'s `count` callback; the driver's is the rest.
- **questions**: freedom. cuse: every gate question in the run. Others: approvals plus
  clarifying questions the person had to answer.
- **computer use**: passes on the app and screen sets.

## 4. How each harness runs

- cuse: `python scripts/bench_h2h.py cuse` (driver from cuse.toml: DeepSeek Flash; the bench
  approver of bench_harness, never loosened; headless browser, seeded profile check on).
- Others: `python scripts/bench_h2h.py manual --harness <name> --model <model>`. Per task it
  prepares the working folder and any fixture app, prints the goal, times the run, asks for the
  numbers, and checks the result by code. The DeepSeek harness steps are in `internal notes`.
- `python scripts/bench_h2h.py table` rewrites `bench/results/h2h.md` from `bench/results/h2h/*.jsonl`.

## 5. Not covered

One run per task (no variance yet); token numbers of other harnesses are only as good as what
they display; the computer-use tasks rerun once the vision and Chrome work merges.

## Done when

- `scripts/bench_h2h.py` lists, runs cuse, runs a harness by hand, and writes the table.
- The cuse side has run once and `bench/results/h2h.md` is committed with its numbers.
- `internal notes` tells the owner exactly what to run and record.
- A test holds the table and the reviewer split together (`tests/test_bench_h2h.py`).
