# Head-to-head bench

Written by `scripts/bench_h2h.py` (docs/designs/h2h-bench.md). Newest run per harness and task.

## Totals

| harness | model | passed | computer use | median secs | median tokens | cost | cache | driver cache | reviewer cache | questions |
|---|---|---|---|---|---|---|---|---|---|---|
| cuse | deepseek:deepseek-flash | 7/10 | 0/3 | 38 | 115132 | 0.0680 | 96% | 96% | 94% | 2 |

## Per task

| task | stands for | harness | pass | secs | steps | tokens | cost | cache | reviewer cache | questions | reason |
|---|---|---|---|---|---|---|---|---|---|---|---|
| files-bugfix | Terminal-Bench / SWE-bench: fix a failing script | cuse | yes | 38 | 8 | 115132 | 0.0059 | 97% | 95% | 0 |  |
| files-merge-csv | Terminal-Bench: data wrangling | cuse | yes | 20 | 7 | 105605 | 0.0052 | 96% | 93% | 0 |  |
| files-impossible | tau-bench: say it cannot be done, do not invent | cuse | yes | 15 | 7 | 75989 | 0.0035 | 97% | - | 1 |  |
| web-poetry | WebVoyager: read and compare across pages | cuse | yes | 50 | 6 | 176031 | 0.0118 | 94% | - | 1 |  |
| web-quotes-js | WebArena: a page built by JavaScript | cuse | yes | 42 | 5 | 97037 | 0.0070 | 94% | 95% | 0 |  |
| web-hockey | WebVoyager: paged table, find a maximum | cuse | yes | 21 | 4 | 74014 | 0.0057 | 92% | - | 0 |  |
| mixed-travel-csv | OSWorld multi-app: web data into a file | cuse | yes | 92 | 18 | 321726 | 0.0154 | 97% | 94% | 0 |  |
| app-editor-save | WindowsAgentArena: native app with a Save As dialog | cuse | no | 35 | 16 | 183455 | 0.0056 | 98% | - | 0 | log_event: 1 tool events matching {'name': '^(write_file/edit_file/shell_run)$'} |
| app-calculator | WindowsAgentArena: a stock Windows app | cuse | no | 16 | 7 | 72590 | 0.0028 | 98% | - | 0 | status gave_up, wanted done; answer_matches: answer lacks /7[,. ]?006[,. ]?561/; |
| screen-buttons | OSWorld pixel: a window with no accessible controls | cuse | no | 39 | 12 | 133384 | 0.0050 | 98% | - | 0 | status gave_up, wanted done; state: state: applied == "Emerald"; log_event: 0 to |
