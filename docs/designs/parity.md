# Catching up with Claude Code and DeepSeek Harness (16 Nov 2026)

What they have that cuse lacks, in two lists: features and optimisations. The guiding idea
stays: **more freedom for the agent than any of them, with stronger safety**. So nothing here
may add a prompt the person must answer where the gate can decide, and nothing may loosen a
hard deny.

How sure this is: the Claude Code column is from its documentation and from working in it.
The `dsh` column is weak: its docs could not be read (`docs/improvements.md`, "What the
comparison rests on"). **Job 0, before any building: one low-effort builder reads the dsh
repository's README and source tree and Claude Code's docs index, and for every row below
writes "have / partly / missing" against cuse's code, adding rows this list missed.** Its
output replaces the Status column. Rows already designed elsewhere point there.

## Features

| # | Feature | From | In cuse | Design |
|---|---|---|---|---|
| F1 | Project instructions file read at run start, with a hierarchy (home, then working folder, then subfolders as files there are touched) | CC (`CLAUDE.md`), dsh | missing | `CUSE.md`; also reads `AGENTS.md` and `CLAUDE.md` if present. Home file is trusted; a working-folder file is shown to the model as the project's notes, and cannot grant permissions. Cap 8 KB each. |
| F2 | Custom slash commands (a markdown file is a prompt with arguments) | CC | missing | `<home>/commands/*.md` and `<workdir>/.cuse/commands/`; `/name args` in the terminal and the app's composer. |
| F3 | Custom sub-agent types (a file names a prompt, tools, model) | CC | partly (`delegate` only) | `<home>/agents/*.md` with front matter `tools`, `model`, `mode`; `delegate(agent="name", ...)`. A sub-agent can never have more tools or a looser mode than its parent. |
| F4 | Hooks | CC | building | `hooks.md` |
| F5 | MCP | CC, dsh | building | `mcp.md` |
| F6 | Checkpoints and rewind (files and conversation) | CC | partly (undo) | `app-controls.md` 1; `/rewind` in the terminal. |
| F7 | Fork and continue sessions; `--continue` (last session) | CC | partly (resume) | `Session.fork(seq)`; `cuse -c`, `cuse --fork id`. |
| F8 | Manual `/compact [what to keep]` and `/context` (what fills the window) | CC | missing | terminal and app; `/context` shows tokens by system, tools, history, results. |
| F9 | Permission modes beyond ask/goal/plan: accept edits in the working folder without asking; a per-run allowlist typed by the person | CC | partly | mode `edits` (file writes inside the working folder allowed, the rest as `ask`); `/allow <rule>` for this run. |
| F10 | Settings hierarchy: defaults, home, project, command line | CC | partly | `<workdir>/.cuse/cuse.toml` may narrow (fewer tools, stricter mode), never widen, what the home file allows. |
| F11 | Streaming output (the answer and reasoning appear as written) | CC, dsh | missing | O1 below. |
| F12 | Images in: paste or attach a screenshot or file to a goal | CC | missing | terminal `@image.png`, app paste; sent to a vision-capable driver, else described by the vision role first. |
| F13 | Headless and SDK use: `--output-format stream-json`, a Python API | CC | partly (`--json`) | `cuse -p "goal" --stream-json` prints each log event as a line; `import cuse; cuse.run(...)` documented and stable. |
| F14 | Background shells and tasks the model can check later | CC | have (`shell_output`); no pane | `next-features.md` 7 |
| F15 | Code tools: exact-replace edit, multi-edit, glob, grep, notebook edit, LSP diagnostics | CC | to audit | Job 0 checks `tools/files.py`; add what is missing. LSP: later. |
| F16 | Git worktree isolation for parallel sub-agents | CC | missing | `delegate(isolate=true)` runs the child in a worktree when the working folder is a git repo, and reports the branch. |
| F17 | Scheduled and looping runs | CC | designed | `next-features.md` 5 |
| F18 | Remote control from a phone | CC | designed | `mobile.md` |
| F19 | Sandbox for shell commands | CC, dsh | designed | `next-features.md` 9 |
| F20 | Status line and output styles (terse, explaining) | CC | missing | terminal status line (model, mode, cost, context %); `style = "terse" \| "teach"` adds one paragraph to the system prompt. |
| F21 | Model and effort switching mid-session; fallback model | CC | partly (chains) | `/model`, `/effort low\|high` (maps to thinking on or off and the `strong` role). |
| F22 | Self-review before finishing code work (`/review`, security review) | CC | partly (verifier) | a shipped skill and command, not a mechanism. |
| F23 | Session replay (step through a past run), run teams, sandbox policies | dsh (unconfirmed) | missing | Replay is the Traces view (`app-controls.md` 2). Teams and policies: Job 0 confirms what they are before any design. |
| F24 | Plugins and a marketplace | CC | not building | `improvements.md`, "Deliberately not building". |

## Optimisations

| # | Optimisation | From | In cuse | Design |
|---|---|---|---|---|
| O1 | **Streaming** with early stop: the reply is read as it arrives; a cancelled run stops paying at once; a tool call starts when its arguments are complete | CC, dsh | missing | `llm.py` SSE for `openai` and NDJSON for `ollama`; `Reply` assembled from deltas; the session listener gets `delta` events (not logged). |
| O2 | Prompt caching with a fixed prefix | CC, dsh | have (95%) | keep; add a test that fails if the prefix changes between steps. |
| O3 | **Deferred tool schemas**: only names and one line each for rarely used tools until asked for | CC | missing | `local-harness.md` 3 (`tool_search`), on for all tiers when the tool list passes 6k tokens. |
| O4 | **Old tool results cleared** before any summarising (the cheapest compaction) | CC | partly (stage 1 stubs) | audit that stage 1 runs early and keeps the last N results; results over the cap are saved to a file with a pointer. |
| O5 | Parallel read-only tool calls | CC | have | keep; measure how often the model uses it and say so in the prompt once. |
| O6 | Sub-agents to keep bulky reading out of the main context | CC | have | default for "read many files/pages" in the prompt's guidance. |
| O7 | A cheap model for side jobs (titles, summaries, compaction) | CC | have (helper) | keep. |
| O8 | **File-read dedupe**: a second read of an unchanged file returns "unchanged since step N" | CC | missing | `files_read` keeps a hash per path in `ctx.state`. Same for an unchanged page. |
| O9 | Edits as exact replacements, not whole-file rewrites | CC | to audit | F15. |
| O10 | Thinking only where it pays (plan, stall, finish) | CC (effort), dsh | partly | `thinking` on for the first step, after a stall and before `finish`; off otherwise. Measure cost and pass rate both ways. |
| O11 | Output caps and "be brief" between tool calls | CC | to audit | `max_tokens` per step; the prompt already asks for no narration. |
| O12 | Token-budget awareness: the model is told what is left when it matters | CC | partly (`budget()`) | keep; add context-percent to it. |
| O13 | Batch several independent actions in one reply (browser: fill a form in one call) | CC (`browser_batch`) | to audit | `browser_fill(fields=[...])` if not there; fewer round trips. |
| O14 | Web results trimmed to the question (fetch with a prompt) | CC | to audit | `web_fetch(url, question)` answered by the helper, the page saved to a file. |
| O15 | Connection reuse, retries with backoff, provider fallback | all | have | keep. |
| O16 | Resume without re-reading: messages derived from the log | CC | have | keep. |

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
