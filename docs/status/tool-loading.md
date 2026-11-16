# Fewer tools at a time (W6, local-harness 3, parity O3) — 16 Nov

Design: `docs/designs/local-harness.md` section 3 and its "As built (W6)".

## Built
- `cuse/tools/registry.py`: `SET_LINES`, `LOADERS`, `LAZY_TOKENS = 6000`, `schema_tokens`,
  `lazy_wanted`, `search`.
- `cuse/tools/core.py`: `use_tools(set)`, `tool_search(words)` (they call `ctx.state["loader"]`).
- `cuse/loop.py`: `Run.lazy`, `Run.offered`, `Run.offer`, `Run.set_names`, `Loader`; the set
  list at the end of the first message; "open its set first" in `prepare`; the first such answer
  per tool skips the stall watch; resume and follow-up replay `data.added`.
- `cuse/config.py`: `Config.tool_loading()` (`[limits] tool_loading = "auto" | "lazy" | "all"`).
- `cuse/models.toml`: `max_tools = 12` on `qwen3:*`. `cuse/prompts.py`: `TOOL_SETS`,
  `NOT_OFFERED`, `SET_OPENED`, `SET_ALREADY_OPEN`, `NO_SUCH_SET`, `TOOLS_FOUND`, `NO_TOOLS_FOUND`.
- `cuse/summary.py`, `cuse/app/ui/summary.js`: a line each for the two tools.

## Tested
`tests/harness/test_tool_loading.py` (11): lazy start = core + set list; use_tools appends and
each list is a byte prefix of the next; opening twice is a no-op, an unknown set lists the sets;
the hint; the hint skips the stall watch only the first time; tool_search offers matches;
search scoring; a follow-up rebuilds the same list; auto follows `max_tools`, `all` forces off;
off = the same list and messages as `all`; the shipped list stays under the threshold.
`test_plan_alone.py` pins `tool_loading = "all"` (its qwen3 driver would now load lazily).
Off, the first request for a hosted driver (default toolsets, default limits) hashed identical
to the pre-W6 commit (`git archive HEAD`).
Whole `tests/harness`: 1173 passed, 9 failed before the test fix: 8 in `test_sandbox_*` (another
builder's area, not touched) and one of mine, now fixed.

## Measured
Full default tool list for a hosted model: 47 tools, 5988 estimated tokens: 12 under the 6000
threshold. Hosted runs stay eager today, but a few more description words or any MCP server
will flip "auto" to lazy for hosted models.

Files set, deepseek-flash, one pass:

| | passed | median steps | prompt tokens | cache hit | cost |
|---|---|---|---|---|---|
| eager (`20261116-171813`) | 8/8 | 6.5 | 400,750 | 95.9% | $0.0268 |
| lazy (`20261116-175426`) | 8/8 | 6.5 | 171,336 | 86.8% | $0.0241 |

Prompt tokens fell 57%; the cache-hit rate fell 9 points (each opened set is new, uncached
text), so the cost fell only 10%. Web set not run (another builder may use the browser).

## Not done
`max_tools` is an on-switch, not a cap. `/context` counts the full list. `tui/banner.py` lists
`use_tools`/`tool_search` among the core tools even when loading is off (not my file).
