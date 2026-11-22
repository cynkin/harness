# Head-to-head bench

Written by `scripts/bench_h2h.py` (docs/designs/h2h-bench.md). Newest run per harness and task.

## Totals

| harness | model | passed | computer use | median secs | median tokens | cost | cache | driver cache | reviewer cache | questions |
|---|---|---|---|---|---|---|---|---|---|---|
| cuse | deepseek:deepseek-flash | 8/10 | 1/3 | 39 | 106366 | 0.0766 | 94% | 96% | 77% | 6 |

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
| app-editor-save | WindowsAgentArena: native app with a Save As dialog | cuse | no | 82 | 25 | 332271 | 0.0131 | 98% | - | 1 | log_event: 5 tool events matching {'name': '^(write_file/edit_file/shell_run)$'} |
| app-calculator | WindowsAgentArena: a stock Windows app | cuse | no | 60 | 9 | 106509 | 0.0069 | 96% | 85% | 0 | log_event: 0 tool events matching {'name': '^app_(click/key/fill)$'}, wanted at  |
| screen-buttons | OSWorld pixel: a window with no accessible controls | cuse | yes | 18 | 8 | 85603 | 0.0042 | 93% | - | 0 |  |
