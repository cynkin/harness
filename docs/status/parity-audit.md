# Parity audit (Job 0 of `docs/designs/parity.md`), 16 Nov 2026

Read-only on code; found with grep on branch `harness` while others were editing, so a row can
be out of date by the time it is read. Counts: **have 13, partly 20, missing 22** (rows F1-F36,
O1-O19; F1-F24 and O1-O16 alone: have 10, partly 15, missing 15).

## Evidence per row

| # | Finding | Evidence |
|---|---|---|
| F1 | missing | no `CUSE.md`, `AGENTS.md` or `CLAUDE.md` read anywhere in `cuse/*.py` |
| F2 | missing | `cuse/tui/commands.py` has only built-in `c_*` commands; no commands folder |
| F3 | partly | `cuse/tools/agents.py` `delegate`; no agent definition files |
| F4 | have | `cuse/hooks.py`; `Loop.hook` in `cuse/loop.py`; `c_hooks` |
| F5 | have | `cuse/mcp.py`; `c_mcp` |
| F6 | partly | `cuse/undo.py`; `c_undo`, `c_changes`; no conversation rewind |
| F7 | partly | `Session.fork` (`cuse/session.py`) used only by `cuse/app/runs.py`; `cuse/cli.py` has `--resume`, no `-c` or `--fork` |
| F8 | missing | no `/compact` or `/context` in `commands.py`; `Loop.compact` is automatic |
| F9 | partly | `cuse/cli.py` `--mode` choices ask, goal, plan; `gate.py` `_by_mode` |
| F10 | partly | `cuse/config.py` loads one `cuse.toml` (home or `CUSE_CONFIG`); no project file |
| F11 | missing | `cuse/llm.py` `_chat_ollama` sends `"stream": False`; openai path not streamed |
| F12 | partly | `llm.py` handles `image_url` parts (from `look`/`screenshot`); no attach in CLI |
| F13 | partly | `cli.py` `--json`, `--plain`; `cuse/__init__.py` exports no `run` |
| F14 | have | `cuse/tools/shell.py` `shell_output` |
| F15 | partly | `cuse/tools/files.py`: `edit_file` (exact replace, `old` unique) yes; multi-edit no; glob yes (`find_files`); grep yes (`search_text`); notebook edit no; LSP no |
| F16 | missing | no `worktree` in `cuse/` |
| F17 | missing | no scheduler; design in `next-features.md` 5 |
| F18 | missing | design in `mobile.md` |
| F19 | missing | no sandbox; `gate.py` HARD_DENY rules only |
| F20 | missing | no status line or style setting in `cuse/tui/` |
| F21 | partly | `commands.py` `c_model` sets a role's model; no effort switch |
| F22 | partly | `cuse/verify.py`; `Loop.review` |
| F23 | missing | dsh claims not confirmed (see below) |
| F24 | missing | deliberately not building |
| O1 | missing | as F11 |
| O2 | have | `loop.py`: `self.schemas` fixed for the run, "cached prefix"; `llm.py` reads `prompt_cache_hit_tokens` |
| O3 | missing | no `tool_search` or deferral in `cuse/tools/registry.py` |
| O4 | partly | `cuse/context.py` `stubs()` (KEEP=12, LONG=400, saved to file) runs only inside `compact()` when the limit is near; `Loop.record` saves long output with `save_output` |
| O5 | have | `Loop.act`/`Loop.parallel`: neighbouring `parallel_safe` calls run together |
| O6 | have | `delegate` gives a fresh context, returns only the answer |
| O7 | have | helper role used in `context.compact` (summary, `max_tokens=1500`) |
| O8 | missing | no hash or "unchanged" in `files.py` |
| O9 | have | `edit_file` |
| O10 | partly | `llm.py` sends `thinking` only when the caller or `think` setting says; `loop.py` never switches it per step |
| O11 | partly | `max_tokens` set on `advise` (600) and summary (1500); driver calls uncapped |
| O12 | partly | `Loop.budget` warns at 80% of steps, seconds, tokens; not context % |
| O13 | partly | `browser.py` `browser_fill(text, submit)` fills one control per call; no batch |
| O14 | missing | `web.py` `web_fetch(url, offset)`; no question parameter |
| O15 | have | `llm.py` `BACKOFF` retries, fallback chains, `_HTTP = requests.Session()` |
| O16 | have | `Session.messages()` rebuilds messages from the log |
| F25-F36, O17-O19 | see `parity.md` | new rows; cuse evidence: `Loop.read_inbox` (F28), `Loop.advise` (F29), `tools/memory.py` (F30), `cuse/app/server.py` (F33), `llm.py` ollama provider (F36), cache counting in `llm.py` (O18) |

## Sources read

- dsh README and file tree: https://github.com/deepseek-ai/deepseek-harness (plugin core on
  Cordis, local web UI on port 3080, run from source, `dsh-plugin` topic, developer preview).
- dsh with Ollama: https://docs.ollama.com/integrations/deepseek-harness.md (launch through
  Ollama, model choice, settings file, passthrough arguments, web search).
- Search results only (not read): a guide at docs.kanaries.net mentions a headless one-task
  profile and a `deepseek-harness-sdk` Python package; marked unconfirmed (F35).
- Claude Code overview: https://code.claude.com/docs/en/overview (redirected from docs.claude.com).
- Claude Code page index: https://code.claude.com/docs/llms.txt (titles of every page).

## Could not be reached

- dsh `docs/architecture.md` and `docs/user/guide/index.md` on GitHub: 404 (branch name likely
  not `main`); `/tree/main/docs`: 404.
- dsh docs site https://deepseek-harness.github.io/deepseek-harness/: only a title came back.
- So replay, sandbox policies, teams, caching and context handling in dsh remain unconfirmed;
  nothing about them was written from memory.

## Cheapest ten to build next (value for effort)

1. O8 file-read dedupe (a hash per path in `ctx.state`).
2. O11 `max_tokens` cap on driver steps.
3. F1 `CUSE.md` / `AGENTS.md` / `CLAUDE.md` read at start.
4. F7 `cuse -c` and `--fork` (fork already exists in `Session`).
5. O4 run stage-1 stubs early, not only near the limit.
6. O12 context percent in `budget()`.
7. F8 `/compact` and `/context` in the terminal.
8. O14 `web_fetch(url, question)` answered by the helper.
9. F9 `edits` mode.
10. O18 cache hit % in `/cost`.
