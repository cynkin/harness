# Streaming (W1, parity O1) — 16 Nov

Design: `docs/designs/parity.md`, "Built 16 Nov", O1.

## Built
- `cuse/llm.py`: `Model.chat(on_delta=, cancel=)`; `_stream`, `_read_sse`, `_read_ndjson`; the
  request body and the reply parser split (`_body_*`, `_reply_*`) so both paths share one parser.
  `_Broken` (fall back once without streaming), `_Stopped` (the chain stops). `Chain.chat` passes
  both through.
- `cuse/loop.py` `Run.ask`: streams through `Chain`/`Model` drivers with `ctx.state["on_delta"]`
  (or a no-op) and `ctx.cancel`.
- `cuse/tui/render.py` `Renderer.delta`, `cuse/tui/app.py` `_delta`: spinner line, `/verbose`
  reasoning.
- `cuse/app/runs.py` `Deltas`: `{"type": "delta", session, kind, text}`, 20 a second at most.
  `app/ui/app.js` keeps `run.stream`; `views/run.js` `renderStream` shows the live row.
- `cuse.toml`: `stream = true` under `deepseek` and `ollama`.

## Tested
`tests/harness/test_streaming.py` (14): text only equals non-stream; one tool call in five
pieces; two tool calls; reasoning then text keeps `reasoning_content`; usage (with cache hits)
counted from the last chunk; no usage falls back to one plain call; broken stream falls back;
cancel stops reading and closes; `stream = false`; no listener, no stream; Ollama NDJSON equals
non-stream; Ollama cut off falls back; renderer live line; delta coalescing. Whole suite:
954 passed, 5 skipped.

## Live (16 Nov, DeepSeek flash, `--plain --toolsets files`, same goal: count lines of a
5-line file into count.txt)
| | steps | tokens | cache | cost | result |
|---|---|---|---|---|---|
| stream on | 6 | 16,503 | 91% | $0.0011 | done, check yes |
| stream off (`CUSE_CONFIG`, `stream = false`) | 8 | 23,473 | 94% | $0.0016 | done, check yes |
The difference is the model's own choice of steps (an extra re-read and plan update), within noise.

## Untested
- Whether the live streamed run used the stream or fell back (the log does not say); the fake
  tests cover both paths.
- The app's live row and the terminal spinner, by eye. Ollama streaming live.
- A stop during a live stream.
