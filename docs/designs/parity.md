# Catching up with Claude Code and DeepSeek Harness (16 Nov 2026)

What they have that cuse lacks, in two lists: features and optimisations. The guiding idea
stays: **more freedom for the agent than any of them, with stronger safety**. So nothing here
may add a prompt the person must answer where the gate can decide, and nothing may loosen a
hard deny.

How sure this is: the Claude Code column is from its documentation and from working in it.
The `dsh` column is weak: its docs could not be read (`docs/improvements.md`, "What the
comparison rests on"). **Job 0 was done on 16 Nov**: the "In cuse" column below is now from the
code, rows F25 on and O17 on were added, and the evidence, sources and what could not be read
are in `docs/status/parity-audit.md`. The dsh docs still could not be read past its README.
Rows already designed elsewhere point there.

## Features

| # | Feature | From | In cuse | Design |
|---|---|---|---|---|
| F1 | Project instructions file read at run start, with a hierarchy (home, then working folder, then subfolders as files there are touched) | CC (`CLAUDE.md`), dsh | missing (no project file read) | `CUSE.md`; also reads `AGENTS.md` and `CLAUDE.md` if present. Home file is trusted; a working-folder file is shown to the model as the project's notes, and cannot grant permissions. Cap 8 KB each. |
| F2 | Custom slash commands (a markdown file is a prompt with arguments) | CC | missing | `<home>/commands/*.md` and `<workdir>/.cuse/commands/`; `/name args` in the terminal and the app's composer. |
| F3 | Custom sub-agent types (a file names a prompt, tools, model) | CC | partly (`delegate`, no agent files) | `<home>/agents/*.md` with front matter `tools`, `model`, `mode`; `delegate(agent="name", ...)`. A sub-agent can never have more tools or a looser mode than its parent. |
| F4 | Hooks | CC | have (`hooks.py`, `/hooks`) | `hooks.md` |
| F5 | MCP | CC, dsh | have (`mcp.py`, `/mcp`) | `mcp.md` |
| F6 | Checkpoints and rewind (files and conversation) | CC | partly (`undo.py`, `/undo`; no rewind) | `app-controls.md` 1; `/rewind` in the terminal. |
| F7 | Fork and continue sessions; `--continue` (last session) | CC | partly (`Session.fork` in app; CLI `--resume` only) | `Session.fork(seq)`; `cuse -c`, `cuse --fork id`. |
| F8 | Manual `/compact [what to keep]` and `/context` (what fills the window) | CC | missing (auto compaction only) | terminal and app; `/context` shows tokens by system, tools, history, results. |
| F9 | Permission modes beyond ask/goal/plan: accept edits in the working folder without asking; a per-run allowlist typed by the person | CC | partly (ask, goal, plan; no `edits`) | mode `edits` (file writes inside the working folder allowed, the rest as `ask`); `/allow <rule>` for this run. |
| F10 | Settings hierarchy: defaults, home, project, command line | CC | partly (one home `cuse.toml` plus flags) | `<workdir>/.cuse/cuse.toml` may narrow (fewer tools, stricter mode), never widen, what the home file allows. |
| F11 | Streaming output (the answer and reasoning appear as written) | CC, dsh | missing (`stream: False`) | O1 below. |
| F12 | Images in: paste or attach a screenshot or file to a goal | CC | partly (images from `look`; no attach) | terminal `@image.png`, app paste; sent to a vision-capable driver, else described by the vision role first. |
| F13 | Headless and SDK use: `--output-format stream-json`, a Python API | CC | partly (`--json`, `--plain`; no API) | `cuse -p "goal" --stream-json` prints each log event as a line; `import cuse; cuse.run(...)` documented and stable. |
| F14 | Background shells and tasks the model can check later | CC | have (`shell_output`); no pane | `next-features.md` 7 |
| F15 | Code tools: exact-replace edit, multi-edit, glob, grep, notebook edit, LSP diagnostics | CC | partly (replace, glob, grep; no multi-edit, notebook) | Job 0 checks `tools/files.py`; add what is missing. LSP: later. |
| F16 | Git worktree isolation for parallel sub-agents | CC | missing | `delegate(isolate=true)` runs the child in a worktree when the working folder is a git repo, and reports the branch. |
| F17 | Scheduled and looping runs | CC | missing (designed) | `next-features.md` 5 |
| F18 | Remote control from a phone | CC | missing (designed) | `mobile.md` |
| F19 | Sandbox for shell commands | CC, dsh | missing (designed; gate only) | `next-features.md` 9 |
| F20 | Status line and output styles (terse, explaining) | CC | missing | terminal status line (model, mode, cost, context %); `style = "terse" \| "teach"` adds one paragraph to the system prompt. |
| F21 | Model and effort switching mid-session; fallback model | CC | partly (`/model` per role; no effort) | `/model`, `/effort low\|high` (maps to thinking on or off and the `strong` role). |
| F22 | Self-review before finishing code work (`/review`, security review) | CC | partly (`verify.py` checker) | a shipped skill and command, not a mechanism. |
| F23 | Session replay (step through a past run), run teams, sandbox policies | dsh (unconfirmed) | missing (dsh claims unconfirmed) | Replay is the Traces view (`app-controls.md` 2). Teams and policies: Job 0 confirms what they are before any design. |
| F24 | Plugins and a marketplace | CC | missing (not building) | `improvements.md`, "Deliberately not building". |
| F25 | Agent teams: several instances share a task list and message each other | CC | partly (`delegate`; children cannot talk) | a shared plan file in the session folder the children read and append to; no new permissions, each child keeps its parent's mode. |
| F26 | Structured output: the final answer validated against a JSON schema | CC (SDK) | missing | `cuse -p goal --schema s.json`; `finish` refused until the answer parses; no gate change. |
| F27 | Trace export (OpenTelemetry) of steps, tools and cost | CC | missing | the log events mapped to OTLP spans when `[telemetry] endpoint` is set; off by default, never sends goal text unless asked. |
| F28 | Channels: outside events (webhooks, chat) pushed into a running session | CC | partly (`read_inbox`) | a local inbox folder or MCP server writes to the inbox; pushed text is content, never a permission. |
| F29 | Advisor: a stronger model consulted for a plan or when stuck | CC | have (`Loop.advise`, `strong` role) | keep. |
| F30 | Auto memory across sessions | CC | have (`remember`, `memory_rewrite`) | keep. |
| F31 | `/loop` and `/goal`: repeat a prompt, or keep working until a condition holds | CC | missing | with F17; the condition checked by the verifier, the budget still caps it. |
| F32 | Deep links that open a session with a folder and a prompt | CC | missing | `cuse://run?dir=..&goal=..` opens the app with the goal typed, never started unasked. |
| F33 | Web interface served locally, opened in the browser | dsh (README) | have (`cuse/app/server.py`) | keep. |
| F34 | Everything-is-a-plugin core (Cordis) with a plugin topic for discovery | dsh (README) | missing (not building) | as F24. |
| F35 | Headless one-task profile and a Python SDK package | dsh (unconfirmed: secondary guide only) | partly | as F13. |
| F36 | Launch through Ollama with model choice and passthrough arguments | dsh (Ollama docs) | partly (`ollama` provider in `llm.py`) | keep; document `--driver ollama:model`. |

## Optimisations

| # | Optimisation | From | In cuse | Design |
|---|---|---|---|---|
| O1 | **Streaming** with early stop: the reply is read as it arrives; a cancelled run stops paying at once; a tool call starts when its arguments are complete | CC, dsh | missing | `llm.py` SSE for `openai` and NDJSON for `ollama`; `Reply` assembled from deltas; the session listener gets `delta` events (not logged). |
| O2 | Prompt caching with a fixed prefix | CC, dsh | have (fixed schemas, `loop.py`) | keep; add a test that fails if the prefix changes between steps. |
| O3 | **Deferred tool schemas**: only names and one line each for rarely used tools until asked for | CC | missing | `local-harness.md` 3 (`tool_search`), on for all tiers when the tool list passes 6k tokens. |
| O4 | **Old tool results cleared** before any summarising (the cheapest compaction) | CC | partly (stubs only when compaction triggers) | audit that stage 1 runs early and keeps the last N results; results over the cap are saved to a file with a pointer. |
| O5 | Parallel read-only tool calls | CC | have (`Loop.parallel`) | keep; measure how often the model uses it and say so in the prompt once. |
| O6 | Sub-agents to keep bulky reading out of the main context | CC | have (`delegate`) | default for "read many files/pages" in the prompt's guidance. |
| O7 | A cheap model for side jobs (titles, summaries, compaction) | CC | have (helper role) | keep. |
| O8 | **File-read dedupe**: a second read of an unchanged file returns "unchanged since step N" | CC | missing | `files_read` keeps a hash per path in `ctx.state`. Same for an unchanged page. |
| O9 | Edits as exact replacements, not whole-file rewrites | CC | have (`edit_file` exact replace) | F15. |
| O10 | Thinking only where it pays (plan, stall, finish) | CC (effort), dsh | partly (`think` setting only, not per step) | `thinking` on for the first step, after a stall and before `finish`; off otherwise. Measure cost and pass rate both ways. |
| O11 | Output caps and "be brief" between tool calls | CC | partly (caps on side calls, not driver) | `max_tokens` per step; the prompt already asks for no narration. |
| O12 | Token-budget awareness: the model is told what is left when it matters | CC | partly (`budget()`, no context %) | keep; add context-percent to it. |
| O13 | Batch several independent actions in one reply (browser: fill a form in one call) | CC (`browser_batch`) | partly (`browser_fill` one field per call) | `browser_fill(fields=[...])` if not there; fewer round trips. |
| O14 | Web results trimmed to the question (fetch with a prompt) | CC | missing (`web_fetch` pages by offset) | `web_fetch(url, question)` answered by the helper, the page saved to a file. |
| O15 | Connection reuse, retries with backoff, provider fallback | all | have (backoff, chains, pooled session) | keep. |
| O16 | Resume without re-reading: messages derived from the log | CC | have (`Session.messages()`) | keep. |
| O17 | Code mode: the model writes one script that makes several tool calls in a step | CC (experimental) | missing | later; each call in the script still passes the gate one by one, so no rule loosens. |
| O18 | Cache hit rate shown, and a warning that switching model mid-session rebuilds the cache | CC | partly (`prompt_cache_hit_tokens` counted) | show hit % in `/cost`; `/model` says the cache restarts. |
| O19 | Tool search over very large tool sets | CC (SDK) | missing | same as O3. |

## Freedom with safety: the rule for every row

- A new capability goes behind the gate with a `kind`; it is allowed by default unless its
  target is harmful (money, credentials, deletion outside the working folder, the system, the
  person's own folders). The person is asked only where a wrong guess cannot be undone.
- Project files (`CUSE.md`, project commands, project agents, project settings) are content
  from the working folder: they can guide, and can narrow permissions, but can never widen them.
- Each row ships with a bench task that shows the freedom and one that shows the refusal.

## Order

Job 0 (the audit). Then O1, O8, O4, F1, F7, F8 (cheap, felt every run). Then O3 with
`local-harness.md` 3, F9, F10, F12, F13. Then F2, F3, F16, F20, F21. The rest follow their own
designs. Each row is built from a short design section added to this file by whoever takes it,
with settings, files and "Done when", before code.

## Built 16 Nov

**F1, project instructions.** `cuse/instructions.py` (`load(root, workdir)`) reads `<home>/CUSE.md`
under "Your standing instructions from the person", then the first of `CUSE.md`, `AGENTS.md`,
`CLAUDE.md` in the working folder under "Notes found in the working folder ..." wrapped in the
`<data>` marker; each capped at 8000 characters with a note. `loop.run` puts them first in the
first message's extra, before memory and skills, only on a new run (not resume or follow-up);
sub-agents get them through `family["extra"]`.

**O11, cap on the driver's reply.** `limits.step_tokens` (default 4000, `cuse/config.py`) goes
as `max_tokens` on every step call in `Run.ask`. A reply whose tool arguments fail to parse and
whose completion reached the cap gets the `prompts.REPLY_CUT` reminder: it was cut, write large
content in smaller pieces.

**O4, old results cleared early.** `context.early()` (stage 0) reuses stage 1's stubs with
`old_only=True`, so nothing in the newest 12 messages changes. `Run.compact` runs it once the
prompt passes half of `Run.context_limit()`, and again only after the prompt has grown by a
sixth of the limit since; logged as a `compaction` event with `stage: 0`. The full text stays in
the saved file the stub names.

**O12, context percent.** The 80% budget warning from `Run.budget()` adds "context N% full"
when the context is over 60% (`Run.context_full()`).

**F8, `/compact [what to keep]` and `/context`.** `loop.context_report(session, config)` gives
tokens by system prompt, tool list, goal and first message, history and tool results, with the
total and the limit; `loop.compact_now(session, config, keep)` runs stage 1 and 2 on a stopped
session, `keep` added to the summary instruction (`prompts.SUMMARY_KEEP`). The terminal commands
are in `cuse/tui/commands.py`; both wait while a run goes. Not yet in the app.

**O18, cache hit in `/cost`.** `/cost` shows the conversation's cache-hit percent and the last
run's (from the session's last `end` event). The `/model` cache warning is not done.

**Follow-up planning fault.** `prompts.follow_up_message` now says plainly that a new plan is
needed (update_plan first, exactly one step in_progress), and shows the previous plan with every
step marked done. The plan-first rule is unchanged.

**O1 / F11, streaming.** `Model.chat(..., on_delta, cancel)` streams when a listener is given and
the provider's `stream` (cuse.toml, default true) is on: SSE for `openai` with
`stream_options.include_usage`, NDJSON for `ollama`. The pieces are put back into the shape of
the non-stream answer and read by the same parser, so the `Reply` is identical (`reasoning_content`
kept, `tool_choice` never sent). A stream that breaks off, or ends without usage, is asked once
without streaming, so usage is never recorded as zero. `cancel` set while reading closes the
response; the chain stops at once (`ProviderError("stopped")`) rather than trying the next model.
`Run.ask` always streams the driver through our own providers (a no-op listener when
`ctx.state["on_delta"]` is unset), so a stop stops paying in every front end; the terminal shows
the last 60 characters or "calling <tool>" on the spinner line and `/verbose` prints reasoning
line by line; the app forwards `{"type": "delta"}` at most 20 a second per session
(`runs.Deltas`) to a live row in the run view, cleared by the logged assistant event. Deltas are
never logged. Not done: a tool call starting before the whole reply has arrived.

**O8, F15, O13, O14 and `move_file` (W4).** `read_file` keeps `files_seen` in `ctx.state`
(mtime, size, sha1, the ranges read and the step of each, the compaction count); the same range
of an unchanged file returns "unchanged since you read it at step N", and any compaction since
sends it again. `edit_file` takes `edits: [{old, new}]` after `old`/`new`, applied in order and
written once, all or nothing; its description says text contents only. `move_file(source,
destination)`: the gate judges it as a write of the destination plus a delete of the source
(facts `parts`, see below), so the outside-folder, harness-settings and backup verdicts are the
ones those calls get. `web_fetch(url, offset, question)`: with a question the helper (the run's
family helper, else the `helper` role) answers from the first 60 000 characters wrapped in
`<data>`; the full text is saved with `session.save_output` and its path is in the result,
which the loop wraps as data like any web result. The helper's tokens are in the result's data
only: they are not yet added to the run's cost (that needs `loop.py`). `browser_fill_form(fields:
[{id, text}])` checks every field as `browser_fill` does before typing any and presses no Enter.
Gate: a tool's facts may carry `parts: [(args, facts)]`; `classify` judges each part as its own
call and merges them (`_merge`: first hard deny and first question stand, kinds, backups, places
and creates added). `edit_file` with several edits uses it so every `new` is checked.

**F7, F9, F10 and four small items (W5).** F7: the start event keeps the run's `workdir`;
`Session.newest(root, workdir)` finds the newest session of a folder, `Session.fork_last()` copies
the whole log. `cuse -c ["request"]` continues that session (a follow-up with a request; a run
that stopped midway is carried on without one; an ended one needs a request); `cuse --fork <id>
["request"]` does the same on a copy; `/fork [n|id]` moves the conversation to a copy. F9: mode
`edits` and `/allow <rule>`, as `harness.md` "The gate" 5: in `gate.py` a file tool's facts fill
`Call.writes` / `Call.removes`, `_by_mode` allows `overwrite` and `delete` in `edits` mode only when
there is a write and every write and removal is inside the working folder (`_edits_inside`), so a
move goes ahead and a delete alone is asked; `/allow` rules live in `config.extra_rules["allow"]`,
checked after policy.toml's, skipped for any call with a checker question or a kind in
`NEVER_RULED`. F10: `config.load(workdir=)` then `config.narrow()`; project deny and ask rules are
`config.extra_rules`; ignored keys are `config.ignored`, said by `ignored_line()` once at run start
(CLI, terminal, `project_settings` event). The app's `runs.py` and `store.py` still list three
modes. Small items: a "no" to an `unasked_change` says to ask the person or finish, and that the
same thing through another tool is the same refused action (`prompts.UNASKED_REFUSED`, set in
`loop.py` over approve's text); a `goal_secret` call's `text` is `•••` in the `tool` and
`approval` events (the `assistant` event is not touched: it is what goes back to the provider,
and the log is append-only and written before the gate decides); `web_fetch`'s helper usage is
added through `Run.count`; `doctor` rates the writable home `low` when the only other writers are
Authenticated Users / Users and `Get-LocalUser` shows one enabled account with id 1000 or above.

**O3, fewer tools at a time (W6).** `[limits] tool_loading` (`auto` default, `lazy`, `all`):
lazy when the profile has `max_tools` (shipped on `qwen3:*`) or the full list is over 6000
estimated tokens. The run starts with core tools plus `use_tools(set)` and `tool_search(words)`
and a one-line-per-set list in the first message; opened schemas are appended, never re-sorted,
so the cached prefix holds; a call to a tool not yet offered gets "open its set first". Off, the
request is byte-identical to before. Details in `local-harness.md` "As built (W6)" and
`docs/status/tool-loading.md`.
