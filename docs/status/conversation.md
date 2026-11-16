# Conversations, context and effort: status (16 Nov 2026)

Design: `docs/designs/conversation.md` (see its "As built").

## Built

- Turns: numbered `user` events with the request and effort; per-turn limits and `end` figures;
  turn dividers in the app's run view and the terminal; header totals over all turns.
- Composer: always present, hint "Adds to this task" / "Sends a note to the running task",
  "New task" button; an ended session's composer now always sends a follow-up (before, only a
  rewound one did).
- Context meter in the composer bar (amber 70%, red 90%), Context tab in the inspector: stacked
  bar by kind, cache figures in words, compactions, five largest results with "Drop from
  context", "Compact now" with keep words and the cache-restart cost sentence.
- Routes: `GET /context` (new figures), `POST /compact` (200 ended / 202 queued / 409 in a
  call), `POST /drop`, `effort` on start and follow-up; Settings effort per role.
- Effort: config, `effort_style` per provider, body fields in `llm.py` only, Ollama fallback,
  `/effort`, pickers in the composer, the new-task sheet and Settings.

## Tests

- `tests/harness/test_conversation.py` (new): prefix byte-identity, turn numbers and requests,
  effort reaching a Chain and recorded, figures adding up, drop, compact asked while running,
  body fields per style (thinking, reasoning_effort, think, none), Ollama 400 fallback, role
  effort from cuse.toml, settings save, compact 409/202, drop route, follow-up effort kept.
- Full harness suite: 1254 passed, 6 skipped (16 Nov, after this work).
- Changed: `test_app_store.py` (settings now include `effort`), `test_follow_up.py` (token budget is the turn's own), `test_context_commands.py`
  (new /context labels), `test_app_catchup.py` (context keys are a superset).

## Run live (16 Nov, DeepSeek deepseek-flash, scratch folder, `goal` mode)

Three requests in one session (write sum.txt; write product.txt; read both, larger number):
all three `done`, each with its own end.

| turn | effort | calls | cache hit (turn) | first call cached / prompt | reasoning |
|---|---|---|---|---|---|
| 1 | off | 3 | 66% | 0 / 2412 | 0 |
| 2 | high | 4 | 88% | 2176 / 3333 (65%) | 11 |
| 3 | default | 3 | 96.5% | 4096 / 4244 (96.5%) | 0 |

Turn 2's first call missed the 80% mark: turning thinking on between turns cost the cache on
DeepSeek (turn 3, same mode as turn 2, read 96.5%). The prefix itself is unchanged (unit test).

Effort on one question, direct to the driver chain: off 0 reasoning tokens (and no reasoning
text), low 75, high 87, default 88 (DeepSeek's default is high).

Session figures after the three turns: used 8605 of 60000, tools 5988, cache hit session 86%.

## Not run / not checked

- The app UI in a browser (the meter moving during a run, the panel, the pickers): built and
  checked with `node --check` and the dev mock's routes only.
- Drop and Compact now against a live DeepSeek session (unit and route tests only).
- Ollama `think` levels live (the Ollama host was not reachable).
- Whether DeepSeek's cache loss on a thinking switch is steady; one run only.
