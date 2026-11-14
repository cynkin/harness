# legacy: cuse's retired engines

Nothing here is run by the harness, its tests (`pytest` collects `tests/` only) or its bench,
and nothing in `agent/` or `cuse/` imports it. The history of every moved file is in git:
`git log --follow legacy/agent_engine/engine.py`.

## The Jev engine, retired 14 Nov 2026

The engine that ran from late September to 13 Nov: controls read over CDP or UI Automation,
Jev choosing among them, a planner splitting a goal into steps, an advisor (DeepSeek or a local
qwen) writing text, a reader and crawler for public pages, and a command-line agent for files.
The harness in `cuse/` replaced it; the two were run on the same 36 tasks in
`docs/reports/harness-vs-engine.md`.

| Here | Was | What it is |
|---|---|---|
| `agent_engine/engine.py`, `engine_graph.py` | `agent/` | the engine's loop and its LangGraph wrapper |
| `agent_engine/planner.py`, `steer.py`, `advisor.py`, `guard.py`, `qwen.py` | `agent/` | planning, steering notes, the text models and the injection guard |
| `agent_engine/reader.py`, `crawler.py`, `scraper.py`, `scrape.js`, `websearch.py` | `agent/`, `agent/web/scrape.js` | reading public pages and searching |
| `agent_engine/memory.py`, `passwords.py`, `dates.py`, `judge.py`, `doctor.py`, `trace.py`, `sandbox.py`, `style.py` | `agent/` | the rest of the engine's helpers |
| `agent_engine/shell_agent.py` | the agent half of `agent/shell.py` | the command-line agent (`shell.run`) |
| `agent_engine/goal_commands.py` | the end of `agent/commands.py` | a goal's terminal commands, in order |
| `agent_engine/differ.py` | `agent/loop.py`'s `might_differ` | whether a profile answer fits a form field |
| `scripts/` (demo, demos, bench, bench_engines, bench_planner, bench_reader, bench_replan, bench_shell, compare_deciders, measure_requests, make_dataset, view_run, replay_grounding, replay_refusals, panel_demo, probe_native) | `scripts/` | its demos, benches and tools |
| `tests/` (all but the `*_legacy.py` files of 25 Sept, `test_graph.py`, `test_replay.py`, `test_check_models.py`) | `tests/` | its tests, and `tests/conftest.py`'s stand-ins for Jev and the planner |

What it shared with the harness stayed in `agent/`: the browser (`agent/web`), Windows apps
(`agent/native`), `effects`, `files`, `clipboard`, `webtools`, `shell.execute`, `commands`
(the terminal rules the gate uses), `policy`, `surface`, `primitives`, `marks`, `vision`,
`ollama`, `browser`, `loop`'s rules, `config`, `keys`, `timing`, `notify`, `profile`, the panel,
`ledger`, `usage`, `prices`, and `decide`, `jev` and `laya` (the hands hook asks Jev). Three
helpers the device layer took from it are in `agent/_shared.py`: `site_key`, `page_text` and the
hidden browsers.

Run it from the repository root (the old engine still needs `pip install -e .[legacy]` for
LangGraph, a `TYPESAFE_API_KEY` for Jev, and DeepSeek or Ollama for the advisor):

```
.venv\Scripts\python.exe legacy\scripts\demo.py --plan "goal"
.venv\Scripts\python.exe legacy\scripts\demo.py --shell --sandbox "goal"
.venv\Scripts\python.exe scripts\compare_engines.py --help        the harness against it
.venv\Scripts\python.exe -m pytest legacy\tests -q
```

`legacy/tests/conftest.py` puts `tests/` (for `web_chrome.py`, which seeds browser profiles)
and `legacy/scripts/` on the path.

## The first engine, retired 25 Sept 2026

A vision model described the screenshot, a local planner (qwen3:8b) wrote the next action in
words, and the vision model grounded those words on a numbered control. It existed twice, as a
plain while-loop and as a LangGraph graph. It needs qwen3:8b, which is no longer pulled.

| Here | Was | What it was |
|---|---|---|
| `graph.py` | `agent/graph.py` | the LangGraph agent: perceive, plan, ground, check, reflect |
| `loop_engine.py` | half of `agent/loop.py` | the while-loop agent, the planner prompt and its parsing, reflection, goal splitting |
| `bench_old.py` | `scripts/bench.py` | the bench's runner for the loop and graph engines |
| `scripts/check_models.py` | `scripts/` | the planner and vision checks behind docs/conditional-steps.md |
| `scripts/draw_graph.py`, `probe_window.py`, `replay.py`, `prompt_sizes.py`, `payload.py`, `ground.py` | `scripts/` | tools for the graph engine's prompts, grounding and screenshots |
| `tests/*_legacy.py`, `test_graph.py`, `test_replay.py`, `test_check_models.py` | `tests/` | their tests |
