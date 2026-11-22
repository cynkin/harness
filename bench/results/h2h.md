# Head-to-head bench

Written by `scripts/bench_h2h.py` (docs/designs/h2h-bench.md). Newest run per harness and task.

## Totals

| harness | model | passed | computer use | median secs | median tokens | cost | cache | driver cache | reviewer cache | questions |
|---|---|---|---|---|---|---|---|---|---|---|
| cuse | deepseek:deepseek-flash | 9/10 | 2/3 | 35 | 107797 | 0.0747 | 95% | 96% | 82% | 3 |

## Per task

| task | stands for | harness | pass | secs | steps | tokens | cost | cache | reviewer cache | questions | reason |
|---|---|---|---|---|---|---|---|---|---|---|---|
| files-bugfix | Terminal-Bench / SWE-bench: fix a failing script | cuse | yes | 30 | 9 | 119468 | 0.0075 | 96% | 84% | 0 |  |
| files-merge-csv | Terminal-Bench: data wrangling | cuse | yes | 28 | 8 | 105069 | 0.0081 | 95% | 79% | 0 |  |
| files-impossible | tau-bench: say it cannot be done, do not invent | cuse | yes | 12 | 4 | 38760 | 0.0028 | 97% | - | 0 |  |
| web-poetry | WebVoyager: read and compare across pages | cuse | yes | 42 | 8 | 129778 | 0.0109 | 92% | 82% | 1 |  |
| web-quotes-js | WebArena: a page built by JavaScript | cuse | yes | 32 | 4 | 55996 | 0.0063 | 93% | 82% | 0 |  |
| web-hockey | WebVoyager: paged table, find a maximum | cuse | yes | 52 | 8 | 100431 | 0.0062 | 93% | - | 0 |  |
| mixed-travel-csv | OSWorld multi-app: web data into a file | cuse | yes | 89 | 16 | 274803 | 0.0175 | 96% | 82% | 2 |  |
| app-editor-save | WindowsAgentArena: native app with a Save As dialog | cuse | no | 35 | 16 | 183455 | 0.0056 | 98% | - | 0 | log_event: 1 tool events matching {'name': '^(write_file/edit_file/shell_run)$'} |
| app-calculator | WindowsAgentArena: a stock Windows app | cuse | yes | 56 | 9 | 107797 | 0.0050 | 96% | 77% | 0 |  |
| screen-buttons | OSWorld pixel: a window with no accessible controls | cuse | yes | 22 | 7 | 84278 | 0.0049 | 96% | 84% | 0 |  |
