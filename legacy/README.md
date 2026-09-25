# legacy: cuse's first engine, retired

Retired on 25 Sept 2026. Nothing here is run by the tests (`pytest` collects
`tests/` only) or by the bench, and nothing in `agent/` imports it.

This was cuse's first way to work a screen: a vision model described the
screenshot, a local planner (qwen3:8b) wrote the next action in words, and the
vision model grounded those words on a numbered control. It existed twice, as a
plain while-loop and as a LangGraph graph. The Jev engine
(`agent/engine.py`, `agent/engine_graph.py`) replaced it: controls read over CDP
or UI Automation, Jev choosing among them in one call.

| Here | Was | What it was |
|---|---|---|
| `graph.py` | `agent/graph.py` | the LangGraph agent: perceive, plan, ground, check, reflect |
| `loop_engine.py` | half of `agent/loop.py` | the while-loop agent, the planner prompt and its parsing, reflection, goal splitting |
| `bench_old.py` | `scripts/bench.py` | the bench's runner for the loop and graph engines |
| `scripts/check_models.py` | `scripts/` | the planner and vision checks behind docs/conditional-steps.md |
| `scripts/draw_graph.py`, `probe_window.py`, `replay.py`, `prompt_sizes.py`, `payload.py`, `ground.py` | `scripts/` | tools for the graph engine's prompts, grounding and screenshots |
| `tests/` | `tests/` | their tests; `*_legacy.py` are the old engine's tests split out of files that stayed |

What stayed in `agent/loop.py` is what the Jev engine still uses: the rules
for risky clicks, consent, CAPTCHAs, private fields, which site a goal names,
and where a typed value may come from. `loop_engine.py` imports those from there.

The code still imports (`python -c "import legacy.graph"`), but it needs qwen3:8b,
which is no longer pulled on the host. Its history is in git: `git log --follow
legacy/graph.py`.
