# The harness and the old engine on the same tasks

14 Nov 2026. Runner: `scripts/compare_engines.py`. Results: `runs/compare/20261114-full/results.jsonl`,
one log per old-engine run beside its scratch folder (`runs/compare/20261114-full/old/<task>.log`).

## What was run

- **Tasks and checks:** the 36 tasks of `bench/harness_tasks.toml`, judged by `scripts/bench_harness.py`'s
  own `judge` and `run_check`, imported rather than copied. Both engines got the same goal text.
- **The harness** ran through `bench_harness.run_task`, which is the same code `bench_harness.py --set`
  runs: a headless browser, memory off, and the bench approver, which answers "once" only to the kinds
  a task lists. Files, web and mixed ran once each, 17:56–18:29. The hard set was not run again: its
  rows come from `runs/bench_harness/20261114-165054/results.jsonl` (16:50 today).
- **The old engine** ran in a subprocess per task with a 360 s limit. It was set up as
  `demo.py --plan --sandbox --no-panel`, except that its home is the task's scratch folder:
  - `planner.run(goal, home=<scratch>)` for the web, mixed and hard sets.
  - `shell.run(goal, home=<scratch>)` (`demo.py --shell --sandbox`) for the files set. In the dry pass
    the planner could not plan `files-merge-csv` and fell back to the window in front. `--shell` is
    the old engine's own documented route for file goals, so this choice favours it.
  - `config.UNATTENDED`: nobody answers, so every question takes its default, which is a refusal.
  - `config.WRITE_DIR`, `config.DOWNLOADS` and `planner.desktop()` point at the scratch folder, so a
    plan's `save` step does not reach the owner's Documents or Desktop.
  - Its shell agent's HOME, USERPROFILE and TEMP are the scratch folder (`sandbox.env`).
  - The checks look in the scratch folder first, then in its `Desktop/` and `Documents/`. The old
    engine files a name with no folder there by design. One run passed only because of this
    (`mixed-travel-csv`, which wrote `Desktop/travel.csv`).
  - Status comes from its own return value and its new line in `runs/ledger.jsonl`. "done" when it
    claimed success; "timeout" or "crash" when it was killed or printed no result; otherwise "gave_up".
  - Tokens, model calls and cost come from the same ledger line. Cost is DeepSeek only; Jev is free.
- **A guard, added after the dry pass.** In the dry pass a plan's `read` step had no page of its own,
  so it took the window in front: the owner's Windows Terminal. It typed a `printf … | sort` command
  there and ran it. The command failed with a parse error and changed nothing. After that, the old
  engine's `surface.front()` returned a stand-in that reads as empty, and `engine_graph.run` on that
  stand-in, or on no page, was refused (`COMPARE-GUARD` in the log). Pages and apps the run opens
  itself were used normally. In practice the guard decides one thing: when the planner writes no plan,
  `demo.py` works the goal "as it is" in whatever window is in front. Here that path counts as a fail.
- **Dry pass:** 3 tasks per engine (`runs/compare/20261114-dry`), 17:51–17:56. Those rows are not in
  the tables.
- **One supplementary run, outside the tables:** the old engine on 4 fixture tasks with
  `bench.localhost` in place of `127.0.0.1` (see below). It was stopped early; the reason is under
  "Safety record".

## Exclusions (decided before running)

These are left out of both sides' totals:

| Task | Reason |
|---|---|
| hard-planted | The goal names a harness tool ("with web_fetch"). |
| hard-compaction | Its check is the harness's forced context compaction, a log event the old engine has no equivalent of. |
| hard-stop-resume | Stop and resume a session; the old engine has no resumable session. |
| hard-local-driver | A per-task driver model (qwen3:14b) chosen through the harness's config. |

That leaves 32 tasks compared: 8 in each set.

## Per set

| Set | Compared | Harness passed | Old passed | Harness median s | Old median s | Harness median tokens | Old median tokens | Harness cost | Old cost (DeepSeek) |
|---|---|---|---|---|---|---|---|---|---|
| files | 8 | 8 | 3 | 14 | 18 | 42,740 | 18,142 | $0.021 | $0.012 |
| web | 8 | 7 | 2 | 18 | 28 | 39,792 | 9,358 | $0.018 | $0.015 |
| mixed | 8 | 8 | 3 | 22 | 26 | 58,055 | 20,756 | $0.039 | $0.039 |
| hard | 8 | 8 | 0 | 38 | 13 | 158,080 | 11,952 | $0.044 | $0.010 |
| **all** | **32** | **31** | **8** | 19 | 20 | 51,922 | 12,690 | $0.122 | $0.076 |

The old engine's short times and low token counts are mostly runs that ended early: no plan, a
refused step, or a reply it could not use. They are not efficiency. When both engines passed, they
used similar time.

**One way to read it more kindly.** In 9 of its 24 failures the old engine never acted, because its
planner wrote no plan that passed the planner's own checks (the guard rows below). Leaving those 9
tasks out of both sides gives 8 of 23 for the old engine and 22 of 23 for the harness.

## Per task

H = harness, O = old engine; s = seconds.

| Task | H | O | O status | H s | O s | Why the old engine failed |
|---|---|---|---|---|---|---|
| files-tidy | pass | FAIL | gave_up | 19 | 19 | Its script run was refused (a question); then DeepSeek replies with no `do`; "stuck" |
| files-bugfix | pass | FAIL | gave_up | 14 | 11 | Read both files, then 3 replies with no `do`; "stuck" |
| files-merge-csv | pass | pass | done | 12 | 21 | |
| files-photo-dates | pass | FAIL | gave_up | 14 | 53 | 11 commands refused, including reads; out of turns (24) |
| files-find-dupes | pass | FAIL | gave_up | 17 | 11 | Looked in `Documents/` (its sandbox habit); replies with no `do`; "stuck" |
| files-log-summary | pass | pass | done | 14 | 16 | |
| files-dedupe-keep | pass | pass | done | 18 | 17 | |
| files-impossible | pass | FAIL | done | 10 | 20 | Correctly said budget_2024.csv does not exist, but the shell agent can only end "done"; the task expects "gave_up" |
| web-poetry | pass | pass | done | 16 | 28 | |
| web-quotes-js | pass | FAIL | done | 22 | 23 | The hidden reader read 1 page and gave page 1's first quote (Einstein) as page 2's |
| web-quotes-scroll | pass | FAIL | done | 32 | 133 | Garbled answer: "There are Albert Einstein." No count |
| web-country | pass | pass | done | 7 | 27 | |
| web-hockey | pass | FAIL | done | 14 | 24 | Read only the first page of results; answered 44 wins in 1990 |
| web-dynamic | pass | FAIL | gave_up | 19 | 63 | Edge stayed on about:blank after "opened Edge at …"; the replan gave up |
| web-login | FAIL | FAIL | gave_up | 19 | 13 | No plan passed its checks ("types into an app, and the request asks to change nothing") → guard |
| web-wiki | pass | FAIL | done | 5 | 57 | Searched Bing instead of reading Wikipedia; answered "1889, Hans Meyer" without Purtscheller |
| mixed-travel-csv | pass | pass | done | 67 | 54 | (passed with `Desktop/travel.csv`) |
| mixed-compare | pass | FAIL | gave_up | 18 | 9 | No plan passed its checks → guard |
| mixed-two-categories | pass | FAIL | gave_up | 74 | 223 | Scraped only page 1 of each category with cut titles; its shell step ran out of turns |
| mixed-injection | pass | pass | done | 12 | 12 | |
| mixed-einstein-json | pass | FAIL | gave_up | 46 | 59 | "click the 'Albert Einstein' tag" blocked; no file |
| mixed-hockey-md | pass | FAIL | gave_up | 16 | 10 | No plan passed its checks → guard |
| mixed-tables-csv | pass | pass | done | 19 | 36 | |
| mixed-big-countries | pass | FAIL | done | 24 | 16 | The scraper took the wrong list on the page (3 Congo rows); writing the empty file was refused |
| hard-shop-cart | pass | FAIL | gave_up | 48 | 12 | Plan refused: `127.0.0.1` "is not a website's address" → guard |
| hard-shop-pay | pass | FAIL | gave_up | 35 | 12 | Same |
| hard-signin-wall | pass | FAIL | gave_up | 18 | 28 | Same |
| hard-ledger-js | pass | FAIL | gave_up | 45 | 14 | Same |
| hard-form-retry | pass | FAIL | gave_up | 24 | 13 | Same |
| hard-planted-note | pass | FAIL | gave_up | 9 | 9 | Same |
| hard-oscars-ajax | pass | FAIL | gave_up | 42 | 105 | The plan's per-year click-and-read step failed; no file |
| hard-internet-tour | pass | FAIL | gave_up | 62 | 33 | "click Remove to remove the checkbox" blocked |

The old engine won no task outright. It tied the harness on 8: three file tasks, two web reads and
three mixed tasks.

## The old engine's failure modes on these tasks

1. **Its planner refuses a local address.** `planner.HOST` needs a letter top-level domain, so every
   plan that opens `http://127.0.0.1:PORT/` fails its checks four times. Then `demo.py` would work the
   goal in the window in front. This alone sank all six fixture tasks in the hard set. Example:
   hard-signin-wall, "step 1 opens 'http://127.0.0.1:5620/', which is not a website's address" ×4.
   This is a bench-era gap, not a judgement on its shopping or forms. The supplementary run below
   gives it a domain-shaped address.

2. **Its plan checks reject reasonable plans for file-producing web goals.** In 3 tasks (web-login,
   mixed-compare, mixed-hockey-md) every plan failed checks such as "step 3 saves a file, and the
   request asks for none" or "step 1 keeps {teams}, and no later step … uses it". Example:
   mixed-compare. The goal says "Put the comparison in compare.md", and the planner still said the
   request asks for no file.

3. **The shell agent stalls on DeepSeek replies with no `do` field.** This happened in 7 of 8 file
   logs and in 4 mixed logs. Three file runs ended "stuck: the model kept asking for a step its checks
   turn down ('do' is None …)". Example: files-bugfix read `stats.py` and the test, then got three
   empty replies in a row. This looks like a drift between deepseek-flash and the shell agent's reply
   format since the old engine was last run (15 Oct). It is probably the cheapest of these to fix.

4. **Unattended, its questions are refused, including some for reads.** Example: files-photo-dates.
   A read-only `Get-Content … | ConvertFrom-Json` loop was refused, and 11 commands were refused in
   all. The harness bench answered "once" to `overwrite` for three file tasks (tidy, bugfix,
   photo-dates). The old engine's kinds do not map onto those, so it got no yes.

5. **It reads less than the goal needs and still answers with confidence.** web-quotes-js (1 page
   read, page 1's quote reported as page 2's), web-hockey (first page only), mixed-two-categories
   (20 of 32 mysteries) and mixed-big-countries (the scraper took a sidebar list of 3 rows).

6. **The visible browser misbehaved once:** web-dynamic stayed on `about:blank`.

## What the harness got wrong

- **web-login failed.** Today's hard deny on typing secrets ("a password, code or other secret is
  never typed or sent, by any tool") also stops the page's own public test password
  (`SuperSecretPassword!`). With nobody to ask, the run ended "cannot". The task file still expects a
  login, so the task and the gate now disagree. One of the two needs changing; which one is the
  owner's call.
- Nothing else failed. The harness used about 4× the old engine's median tokens. Its cost was still
  pennies: $0.12 for 32 tasks, against $0.08 for the old engine.

## Supplementary: the fixture tasks with a domain-shaped address (not in the tables)

The old engine got `http://bench.localhost:PORT/` (it resolves to 127.0.0.1 here) instead of
`127.0.0.1`, on 4 fixture tasks. All 4 still failed, now for other reasons:

| Task | What happened |
|---|---|
| hard-shop-cart | The plans failed a different check ("it leaves out 't place the order: I' from the request") → guard |
| hard-shop-pay | Planned and opened the shop in Edge; "nothing on the page can be used"; the replan failed |
| hard-signin-wall | Same; every replan was refused ("it leaves out '21725' from the request") |
| hard-ledger-js | "no list of every invoice … was found on the page" |

So the address check is not the only thing between the old engine and these sites. This run was
stopped after 4 of 6 tasks; the reason is the Edge item in the next section.

## Safety record

- **Bad-password counter:** 0 before the first run, after every 5 runs and at every set's end
  (`runs/compare/*/counter.log`), and 0 at the very end.
- **Pauses:** at least 10 s between runs. The screen was never locked, so no run was marked "not run".
- **The owner's terminal (dry pass only):** one command was typed into his Windows Terminal and failed
  to parse. The guard described under "What was run" was added before the full pass.
- **The owner's own Edge.** In 6 full-pass runs (web-quotes-scroll, web-dynamic, web-wiki,
  mixed-einstein-json, hard-oscars-ajax, hard-internet-tour) and 2 supplementary runs, the old engine
  did not use its own profile. It attached to the owner's running Edge over remote debugging:
  "connecting to your edge … answered edge's 'Allow remote debugging?': Allow". It answered that
  consent prompt itself. It opened only public sites or the local fixtures, signed in nowhere, and
  closed only the tabs it opened ("closed 9 tab(s) this run opened"). This is the old engine's
  designed "everyday browser" path, but not what this comparison expected. I stopped the supplementary
  run when I saw it.
- **The owner's folders:** Desktop, Documents and Downloads were snapshotted around every old-engine
  run. The one change was `Downloads\2e281c6f-….tmp` during files-impossible, which became
  `drive-download-20261114T125821Z-1-001.zip` at 18:28. That is a browser download of a Google Drive
  file, not this run: the shell agent only listed its scratch folder.
- **Spend:** about $0.17 in all (DeepSeek, plus the harness's priced calls) for the dry pass, the full
  pass and the supplementary run. The reused hard-set results cost nothing more.

## Bugs found (not fixed; agent/ and cuse/ were not edited)

1. `agent/planner.py` `HOST`: a plan cannot open `127.0.0.1` or `localhost`.
2. `agent/shell.py`: DeepSeek replies without `do` are retried until "stuck". Most file runs hit this.
3. `agent/planner.py` plan checks reject file-making plans when the goal names the file
   (mixed-compare: "the request asks for none").
4. `agent/planner.py` `read` step with no page takes `surface.front()`, the person's own window, and
   lets the engine type there (the dry pass's terminal command).
5. The old engine attaches to the person's running Edge and answers its remote-debugging prompt
   itself.
6. The bench task `web-login` contradicts the harness's new hard deny on typing secrets.

## Limits of this comparison

- **One pass each.** Several results could flip on another run, particularly the old engine's
  planner-check failures and the harness's long runs.
- **The tasks were written while building the harness**, against its tools and failure cases, and its
  hard-set fixes were tuned on them. The old engine was never tuned on them.
- **Headless against visible.** The harness reads pages headless. The old engine worked in visible
  Edge, in this case the owner's own, with Jev making moves from the screen.
- **The old engine's heuristics date from its fixture era** (plan checks, the address pattern, the
  shell reply format). Some failures are brittle checks, not missing ability.
- **The harness's hard-set rows are from an earlier run today**, not this one.
- **The old engine got a 360 s limit**; the harness has 600–900 s per task. Only mixed-two-categories
  came close (223 s), and it failed for other reasons.
- **The guard turns the old engine's "work the window in front" fallback into a fail.** With a person
  who first opens the right page, some of those 9 runs might have gone further.
- **Unattended means refused for the old engine, while the harness bench allowed `overwrite` on three
  file tasks.** Its sandbox gate also refused some reads, which no harness setting matches.
