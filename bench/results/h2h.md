# Head-to-head bench

Written by `scripts/bench_h2h.py` (docs/designs/h2h-bench.md). Newest run per harness and task.

## Totals

| harness | model | passed | computer use | median secs | median tokens | cost | cache | driver cache | reviewer cache | questions |
|---|---|---|---|---|---|---|---|---|---|---|
| cuse | deepseek:deepseek-flash | 9/10 | 2/3 | 35 | 106366 | 0.0686 | 94% | 96% | 78% | 5 |

## Per task

| task | stands for | harness | pass | secs | steps | tokens | cost | cache | reviewer cache | questions | reason |
|---|---|---|---|---|---|---|---|---|---|---|---|
| files-bugfix | Terminal-Bench / SWE-bench: fix a failing script | cuse | yes | 30 | 9 | 106366 | 0.0096 | 88% | 71% | 0 |  |
| files-merge-csv | Terminal-Bench: data wrangling | cuse | yes | 23 | 9 | 100366 | 0.0057 | 96% | 70% | 0 |  |
| files-impossible | tau-bench: say it cannot be done, do not invent | cuse | yes | 12 | 4 | 38760 | 0.0028 | 97% | - | 0 |  |
| web-poetry | WebVoyager: read and compare across pages | cuse | yes | 38 | 8 | 111191 | 0.0096 | 90% | 72% | 1 |  |
| web-quotes-js | WebArena: a page built by JavaScript | cuse | yes | 39 | 5 | 68458 | 0.0066 | 91% | 85% | 0 |  |
| web-hockey | WebVoyager: paged table, find a maximum | cuse | yes | 52 | 8 | 100431 | 0.0062 | 93% | - | 0 |  |
| mixed-travel-csv | OSWorld multi-app: web data into a file | cuse | yes | 48 | 12 | 151505 | 0.0117 | 95% | 72% | 4 |  |
| app-editor-save | WindowsAgentArena: native app with a Save As dialog | cuse | no | 35 | 16 | 183455 | 0.0056 | 98% | - | 0 | log_event: 1 tool events matching {'name': '^(write_file/edit_file/shell_run)$'} |
| app-calculator | WindowsAgentArena: a stock Windows app | cuse | yes | 32 | 11 | 121777 | 0.0050 | 96% | 78% | 0 |  |
| screen-buttons | OSWorld pixel: a window with no accessible controls | cuse | yes | 27 | 8 | 102431 | 0.0056 | 95% | 88% | 0 |  |
