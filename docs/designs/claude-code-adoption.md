# What cuse takes from Claude Code

From `docs/compare-claude-code.md`, section 8, and the owner's decisions of 24 Nov 2026:
- proceed in the suggested order;
- artifacts as an option;
- bench the run without the finish check, to decide whether the check becomes optional and off by
  default.

Every item below **adds** to cuse. Nothing is replaced, except where an item says so; there the
owner is told first (`add-features-never-silently-replace`). No rule may name a site, app or
bench task.

## 0. The finish check as a switch (measured first)

- `[limits] review` exists in the loop (`loop.run`: 0 means no acceptance list and no review; the
  cheap check remains). It is now in `config.DEFAULT_LIMITS` (1) and `store.save_settings` takes 0.
  The bench takes `--no-review`.
- **The bench:**
  - the files, web, mixed and hard sets, review on and off, the same driver;
  - metrics: full pass, false "done" (the grader fails a task the run called done), cost and
    seconds per task;
  - results go to `docs/compare-claude-code.md`, section 9.
- **Decision rule:** if review off loses no passes and adds no false "done", the default becomes 0
  and the switch stays in Settings. Otherwise the default stays 1, and the numbers say what it buys.
  Changing the default is a replacement: the owner is told before it lands.

## 1. `/compact` in the terminal UI

- The app's "Compact now" (`Loop.compact_asked`, `conversation.md` §2) runs from the terminal too:
  `/compact [what to keep]` puts `control["compact"]` on the live run.
- Files: `cuse/tui/`.
- Test: the command reaches `control`.

## 2. `bash_run` beside `shell_run`

- A second shell tool for Git Bash (`bash.exe` from Git for Windows; `available` is false
  without it).
- It shares everything with `shell_run`:
  - the same gate kinds and command reading;
  - the same AppContainer sandbox switch;
  - the same output streaming, timeouts and secrets scrub.
- Bash-specific reading in the gate:
  - `rm -rf`, `>` redirections, `curl | sh` map to the same kinds as their PowerShell twins;
  - a command the reader cannot parse is asked, as for PowerShell.
- The gate is a crucial file: the lead reads the diff.
- Files: `cuse/tools/shell.py`, `cuse/gate.py` (the reader), `cuse/sandbox/`.
- Tests:
  - the kinds per command;
  - sandboxed and unsandboxed runs;
  - unavailable without Git Bash.

## 3. Faster search

- `search_text` gains:
  - ripgrep when found, with Python's own walk as the fallback;
  - a `glob` filter;
  - `mode` files, lines or counts;
  - `context` lines;
  - `ignore_case`;
  - `multiline`.
- The current parameters stay valid.
- Files: `cuse/tools/files.py`.
- Tests: each option, with and without ripgrep.

## 4. Independent calls run together

- Today neighbouring `parallel_safe` calls run together (`Loop.act`).
- Widen the default:
  - every `effect="read"` tool;
  - `web_*`, `download`;
  - file tools on different paths;
  - `shell_run` and `bash_run` with `parallel_safe` reads;
  - `delegate` and `task_start`.
- Never in parallel:
  - `browser_*`, `app_*`, `screen_*` actions and `look`: one pointer, one focus;
  - two writes to the same path.
- Each call still passes the gate on its own. Results go back in call order.
- Files: `cuse/loop.py` (`act`), `cuse/tools/registry.py`, tools' flags.
- Tests:
  - the grouping rule;
  - order of results;
  - a refused call in a batch leaves the others run.

## 5. Plan mode (an option, off by default)

- A run started with `plan: true`, from the new-task form or `--plan`, gets only read tools and
  `update_plan`, until it calls `finish` with status `plan`.
- The app then shows the plan with **Approve** and **Change**:
  - Approve continues the same session with all tools, a follow-up on the same cached prefix;
  - Change sends the person's words as a follow-up.
- Files: `cuse/loop.py`, `cuse/app/runs.py`, `cuse/app/ui/views/home.js`, `task.js`, `cuse/cli.py`.
- Tests:
  - tools are limited while planning;
  - Approve keeps the prefix.

## 6. Sub-agents in Claude Code's style

- **Built-in types** in `delegate(type=...)`:
  - `explore`: read tools only, helper model, a short report;
  - `plan`: read tools, returns a plan;
  - `general`: today's default.
- Agent files (`agents/*.md`) keep working.
- **`background=true`:** the child runs as a task (`task_start`), and the parent is told with a
  reminder when it ends.
- **Several delegate calls in one reply** start together (item 4).
- **`workflow(stages)`** (built 29 Nov 2026, `cuse/tools/workflow.py`). Changed from "a script
  through run_code": a run_code program may not start agents (code.py), and that wall stays. So a
  workflow is data:
  - stages run in order; the tasks of one stage run at the same time;
  - a stage is `{name, tasks: [...]}` or `{name, for_each: [...], task: {task: "...{item}..."}}`;
  - `{name}` / `{name[i]}` in a later task puts in earlier answers (cut at
    `workflow.answer_chars`); `stop_on_failure` per stage;
  - each task is an ordinary `delegate` call: budget share, `agents.at_once` slots, the gate;
  - caps: `workflow.max_stages` (8), `workflow.max_tasks` (24).
  Done when: fan-out runs together, a join sees the earlier answers, the caps and bad references
  are refused, a stop ends it between stages.
- Files: `cuse/tools/agents.py`, `cuse/tools/tasks.py`, `cuse/code.py`.
- Tests: the types' tool sets, the background notice, the workflow join.

## 7. MCP, plugins and hooks

- **MCP over HTTP and SSE with OAuth** (already accepted from Hermes): `cuse/mcp.py`.
  - OAuth tokens go in the vault, never in config.
  - `mcp.py` is a crucial file.
- **Plugins:** a folder with `plugin.toml` bundling MCP servers, skills and hooks.
  - Trusted by content hash in the trust store, like project hooks.
  - Off until trusted.
- **Hook events** to match Claude Code's:
  - before and after a tool;
  - prompt submit;
  - stop;
  - session start and end;
  - before compaction.
- Files: `cuse/mcp.py`, `cuse/plugins.py`, `cuse/hooks.py`, `cuse/trust.py`.
- Tests: per event; an untrusted plugin is not loaded.

## 8. Reach

- **Phone remote:** `mobile.md`, with the phone password for risky approvals.
- **One messaging channel:** Telegram first.
- **Self-paced runs:** a scheduled run may set its own next time (`schedule_next`). It runs
  beside Task Scheduler, and a scheduled run never gains permissions.
- **A small Python SDK** over the one-shot run and `cuse.mcp_device`.
- Each is its own design file before code; this file only orders them.

## 9. The browser pane

- The isolated, seeded browser shown inside the app window: a Tauri webview of the isolated
  Chrome's screencast (`live-view.md`).
- The person can take over by clicking into it. Their real Chrome stays the default.
- Files: `desktop/`, `cuse/app/`, `agent/web/hidden.py`.

## 10. Artifacts (an option)

- **`publish(title, html)`** writes a self-contained page into `<workdir>/artifacts/` and shows it in
  the app's artifacts pane. Sharing stays local.
- **The default is off:**
  - the tool is in the `artifacts` tool set, not in the default sets;
  - Settings or a task's tool chips turn it on.
- **Cost:** only when called, about 4,500 output tokens a page (`compare-claude-code.md` §8.8).
- **The gate:** a page's scripts are not run by cuse. The app shows it in a sandboxed iframe with
  no network (CSP `default-src 'none'`; inline style and script only).
- Files: new `cuse/tools/artifacts.py`, `cuse/app/server.py` (serve), `cuse/app/ui/`.
- Tests:
  - the file is written in the working folder;
  - the iframe sandbox and CSP headers.

## 11. Note (24 Nov): DeepSeek's model upgrade

The owner reports that DeepSeek's model was upgraded:
- **The model:** V4.1 Flash is now `V4.1-Flash-1017`, with "significantly enhanced project
  development capabilities".
- **The API:** it now supports web search and fetch on DeepSeek's side
  (https://api-docs.deepseek.com/api/search).
- **To do:** add a hosted-search option to `cuse/llm.py` beside cuse's own `web_search` and
  `web_fetch`; never replace them.
  - Keep them, because provenance and the gate see cuse's own fetches. A server-side fetch is out of
    the gate's sight, so its results enter as `<data>` from the web, with the same provenance as
    `web_fetch`.
  - Bench both: answer quality, cost, and cache effect.

Further, general to the upgrade:
- Before building items 4 to 6 and 10, read DeepSeek's release notes for what the new model adds,
  for example:
  - images in, which would turn on `driver_images`;
  - a longer window;
  - better parallel tool calls;
  - cheaper cache or output prices.
- Then use what fits in these items, and update `profiles` and the prices in config.
- Re-run the bench once on the new model, to set a fresh baseline.

## Done when

Each item is:
- built with tests;
- given the full suite and a live run or bench where observable;
- recorded in `docs/status/harness.md` and the handoff;
- committed and pushed.

Items 8 and 9 each start with their own design file.
