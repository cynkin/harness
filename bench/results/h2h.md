# Head-to-head bench

Written by `scripts/bench_h2h.py` (docs/designs/h2h-bench.md). Newest run per harness and task.

## Totals

| harness | model | passed | computer use | median secs | median tokens | cost | cache | driver cache | reviewer cache | questions |
|---|---|---|---|---|---|---|---|---|---|---|
| cuse | deepseek:deepseek-flash | 9/10 | 2/3 | 35 | 160828 | 0.0728 | 96% | 96% | 96% | 4 |

## Per task

| task | stands for | harness | pass | secs | steps | tokens | cost | cache | reviewer cache | questions | reason |
|---|---|---|---|---|---|---|---|---|---|---|---|
| files-bugfix | Terminal-Bench / SWE-bench: fix a failing script | cuse | yes | 31 | 7 | 121399 | 0.0063 | 97% | 96% | 0 |  |
| files-merge-csv | Terminal-Bench: data wrangling | cuse | yes | 32 | 7 | 132040 | 0.0078 | 96% | 96% | 1 |  |
| files-impossible | tau-bench: say it cannot be done, do not invent | cuse | yes | 15 | 7 | 75989 | 0.0035 | 97% | - | 1 |  |
| web-poetry | WebVoyager: read and compare across pages | cuse | yes | 50 | 6 | 176031 | 0.0118 | 94% | - | 1 |  |
| web-quotes-js | WebArena: a page built by JavaScript | cuse | yes | 61 | 9 | 168847 | 0.0116 | 96% | 95% | 0 |  |
| web-hockey | WebVoyager: paged table, find a maximum | cuse | yes | 21 | 4 | 74014 | 0.0057 | 92% | - | 0 |  |
| mixed-travel-csv | OSWorld multi-app: web data into a file | cuse | yes | 52 | 7 | 165977 | 0.0099 | 95% | 95% | 1 |  |
| app-editor-save | WindowsAgentArena: native app with a Save As dialog | cuse | no | 35 | 16 | 183455 | 0.0056 | 98% | - | 0 | log_event: 1 tool events matching {'name': '^(write_file/edit_file/shell_run)$'} |
| app-calculator | WindowsAgentArena: a stock Windows app | cuse | yes | 41 | 13 | 160828 | 0.0062 | 97% | 95% | 0 |  |
| screen-buttons | OSWorld pixel: a window with no accessible controls | cuse | yes | 28 | 11 | 123268 | 0.0043 | 98% | - | 0 |  |
