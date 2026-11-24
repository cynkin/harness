# The harness: cuse redesigned (13 Nov 2026)

cuse becomes a general agent harness: one or more models, local or hosted, control this PC
through tools to finish a task. It takes its shape from Claude Code, DeepSeek Harness (`dsh`)
and Hermes Agent. This document is the contract the build follows.

## Why the old design is replaced

Measured on 651 ledger runs (28 Sept to 15 Oct):

| | Done |
|---|---|
| Fixture runs | 77% |
| Real planned goals | 54% |
| Shopping | 45% |
| Lookup / read | 41% |

Half of the failures are "out of steps or time", with loops underneath. The causes are structural:

- **The decider cannot plan or write.** Jev ranks options that code lists for it. Planning lives in
  a separate one-shot planner whose English steps are parsed by regex.
- **Context is thrown away.** Each plan step restarts the engine with only the step text. The
  decider sees the last 8 actions. Nothing is cached.
- **Code overrides the model.** About 30 regex rules veto plans; controls, keys and values are
  filtered by goal words; sites and apps are named in code.
- **"Done" is a probability on page text**, not a check against the goal.

## Principles

1. **One loop, one history.** A model that can write calls tools until the task is verified done.
2. **The model decides; code supplies facts and enforces limits.** Code never picks the next move.
3. **No site, app or goal wording in code.** Knowledge about a site or app is data: a skill file.
4. **Every action reports what it changed.** The model never acts blind twice.
5. **Done means checked.** A run ends through `finish`, and a verifier must agree.
6. **Safety sits outside the model.** One gate, rules first, fail closed.
7. **Measured.** Every change is judged on the bench: success, steps, seconds, tokens, cache hits.

## Models and roles

Roles are set in `cuse.toml`; each is a chain tried in order (fallback on 429, 5xx, timeout).

| Role | Default | Used for |
|---|---|---|
| `driver` | `deepseek:deepseek-flash` | the main loop |
| `strong` | `deepseek:deepseek-v4-pro` | one call when the driver is stuck (re-plan advice) |
| `helper` | `deepseek:deepseek-flash`, then `ollama:qwen3:14b` | compaction summaries, sub-agents |
| `checker` | `jev:jev-latest`, then `helper` | risk escalation, the `finish` check, injection guard |
| `vision` | `ollama:MAI-UI-8B` | `look`: a question about a screenshot, or a point for a described element |

Jev is a decision model: it answers typed questions with probabilities and writes no text. It
cannot drive a tool-calling loop, so it moves from "the only decider" to the checker role, where a
calibrated yes/no is exactly what is needed.

Tested 13 Nov: native tool calling works on all three text models. `deepseek-flash` answers in
1–2 s with cache hits from the second turn. `deepseek-v4-pro` once thought for 129 s on a trivial
turn, so it is never the driver. `qwen3:14b` takes about 8 s a turn and stopped without verifying.

## Package layout

New code lives in a new package, `cuse/`. The device layer in `agent/web` and `agent/native` is
imported, not copied. The old engine, planner and deciders stay runnable until the bench shows the
harness is better, then move to `legacy/`.

```
cuse/
  types.py        Tool, ToolResult, ToolCall, Reply, Usage, Decision, Context
  config.py       cuse.toml: models, providers, limits, toolsets
  llm.py          Provider: OpenAI-compatible chat with tools; chains; usage
  session.py      append-only event log; messages derived from it; resume
  context.py      pruning and compaction
  loop.py         the agent loop
  gate.py         permissions: one gate for every tool
  approve.py      Approver: terminal now, the panel later
  verify.py       the finish check
  skills.py       skills and memory files
  cli.py          `cuse "goal"`, --resume, --model, --yes-kinds
  tools/
    registry.py   register(), tools_for(), schemas()
    core.py       update_plan, finish, ask_user, note
    browser.py    browser_*
    app.py        app_*            (phase 2)
    shell.py      shell_run
    files.py      read_file, write_file, edit_file, list_dir, find_files, search_text
    web.py        web_search, web_fetch, download
    system.py     clipboard_read, clipboard_write, screenshot, look
    agents.py     delegate         (phase 2)
    memory.py     remember, skill_list, skill_view, skill_save   (phase 2)
cuse.toml
skills/           one folder per skill: SKILL.md (When to use / Procedure / Pitfalls / Verification)
tests/harness/    tests for the new package
scripts/bench_harness.py
```

## Interfaces (fixed; build against these exactly)

```python
# cuse/types.py
@dataclass
class ToolResult:
    text: str                      # what the model reads
    ok: bool = True                # False: the call failed; text says why and what to try
    changed: bool | None = None    # action tools: did the surface change? None = not applicable
    signature: str | None = None   # fingerprint of the surface after the call (stall detection)
    data: dict = field(default_factory=dict)   # for the log only, never sent to the model

@dataclass
class Tool:
    name: str
    description: str               # one to three sentences, says when to use it
    parameters: dict               # JSON schema: flat, every property required, no additionalProperties
    run: Callable[[dict, "Context"], ToolResult]
    toolset: str                   # core | browser | app | shell | files | web | system | agents | memory
    effect: str = "read"           # read | act | write | exec | external
    available: Callable[[], bool] = lambda: True
    parallel_safe: bool = False    # may run alongside other calls of the same reply

@dataclass
class ToolCall:   id: str; name: str; args: dict; error: str | None = None   # error: arguments did not parse
@dataclass
class Usage:      prompt: int = 0; cached: int = 0; completion: int = 0; reasoning: int = 0
@dataclass
class Reply:      content: str; tool_calls: list[ToolCall]; usage: Usage; message: dict; model: str; seconds: float
                  # message: the assistant message to append verbatim (keeps reasoning_content)
@dataclass
class Decision:   verdict: str; kind: str; reason: str      # verdict: allow | ask | deny

@dataclass
class Context:                     # one per run; handed to every tool
    goal: str
    session: "Session"
    workdir: Path
    config: "Config"
    cancel: threading.Event
    state: dict                    # tools keep their own per-run state here (e.g. the browser link)
    gate: "Gate"
    approver: "Approver"
    depth: int = 0                 # 0 = main agent, 1 = sub-agent
```

```python
# cuse/llm.py
class Provider:
    def chat(self, messages: list[dict], tools: list[dict] | None = None, *,
             max_tokens: int | None = None, thinking: bool | None = None) -> Reply
def provider(role: str, config: Config) -> Provider      # a chain behind one object
class ProviderError(Exception)                           # every model in the chain failed

# cuse/tools/registry.py
def register(tool: Tool) -> Tool
def tools_for(toolsets: Iterable[str]) -> list[Tool]     # registered, in those sets, available()
def schemas(tools: list[Tool]) -> list[dict]             # OpenAI "tools" format, stable order (by name)
def get(name: str) -> Tool | None

# cuse/session.py
class Session:
    @classmethod
    def new(cls, goal: str, root: Path = Path("runs/sessions")) -> "Session"
    @classmethod
    def load(cls, session_id: str, root: Path = ...) -> "Session"
    id: str; dir: Path
    def append(self, type: str, **fields) -> dict        # writes one JSON line, returns the event
    def events(self) -> list[dict]
    def messages(self) -> list[dict]                     # the model-visible history, derived from the log
    def save_output(self, text: str) -> Path             # a long tool output, kept in <dir>/out/

# cuse/gate.py
class Gate:
    def __init__(self, config: Config, checker: Provider | None = None)
    def check(self, tool: Tool, args: dict, ctx: Context) -> Decision

# cuse/approve.py
class Approver:                                          # base class; TerminalApprover, AutoApprover(answers)
    def ask(self, tool: Tool, args: dict, decision: Decision) -> str    # once | session | always | no

# cuse/loop.py
@dataclass
class Outcome:  status: str; answer: str; steps: int; seconds: float; usage: dict; session_id: str
                # status: done | gave_up | out_of_budget | stopped | error
def run(goal: str, *, config: Config | None = None, approver: Approver | None = None,
        session: Session | None = None, toolsets: Iterable[str] | None = None,
        driver: Provider | None = None) -> Outcome
```

## The loop

```
system prompt (fixed) + tool schemas (fixed)      <- never rewritten: the cache prefix
goal, skills index, memory                         <- once, as the first user message
... assistant / tool messages, appended ...
[reminder]                                         <- appended as a user message when due
```

One step:

1. Send the history. The reply holds text, tool calls, or both.
2. No tool calls and no `finish`: append a reminder that the run ends only through `finish` or
   `ask_user`. Three in a row ends the run as `gave_up`.
3. For each call: arguments that do not parse or do not match the schema return an error result
   naming the fault. Otherwise `gate.check`; `ask` goes to the approver; `deny` or "no" returns a
   result that says so and why. Then `tool.run`.
4. Calls marked `parallel_safe` in one reply run together; the rest run in order. After a failed
   or unchanged action the remaining action calls of that reply are skipped and say so (the model
   planned them against a screen that is no longer there).
5. A result longer than `limits.result_chars` (40,000; reading a saved file back is not cut again) is saved to a file; the model gets the head,
   the tail and the path, and can page through it with `read_file`.
6. Budgets (looser-limits.md): `limits.cost` ($2, the default guard), `limits.steps` and `limits.seconds`
   (0 = off, the default), `limits.tokens` (2,000,000 new tokens, cache hits not counted). At 80% a
   reminder says so. Out of budget: one last call with no tools writes a summary of what was done
   and what was not; status `out_of_budget`.

**Planning.** The first call of a run must be `update_plan`; anything else gets an error asking
for the plan. The plan is a list of steps, one `in_progress`. It is the model's own, rewritten
whenever the facts change. The current plan is appended as a reminder every 8 steps and whenever
a stall is seen.

**Stalls.** The loop keeps the last signatures and calls. A stall is: the same call with the same
arguments twice on the same signature; three actions in a row with `changed == False`; or the same
signature seen four times. On a stall the loop appends a reminder that states the fact and tells
the model to re-read the surface and change approach. On the second stall of a run it asks the
`strong` role, with the goal, plan and last ten steps, for advice of at most 120 words and appends
that. The loop never ends a run for stalling; the budget does.

**Finishing.** `finish(status, answer, evidence)` goes to `verify.check`. The checker gets the
goal, the answer, the evidence and a fresh read of the surface the run last touched, and says
whether the goal is met. "No" returns to the model with the reason, at most twice; after that the
run ends with the verifier's doubt recorded in the outcome. `status` may be `done` or `cannot`
(with what blocked it); `cannot` is not second-guessed.

**Interrupts.** `ctx.cancel` is checked between calls. Ctrl+C sets it; the in-flight model call is
dropped and nothing partial enters the log. Status `stopped`. `--resume <id>` continues.

## Context

- **The log is the truth.** Everything the model sees is an event first. `messages()` is a pure
  function of the log, so a run can be replayed, resumed and tested from a recorded log.
- **Cache discipline.** History is only appended. No timestamps or counters in the prefix.
  `usage.cached / usage.prompt` is reported per run; the target is above 80%.
- **Observations are the bulk.** Action tools return a short report of what changed, not the whole
  page. A full read is a separate call (`browser_read`, `app_read`).
- **Compaction** runs between steps when the prompt passes `limits.context_tokens` (256,000, or 0.8 of a model's stated window):
  1. Without a model: every observation but the latest per surface becomes a one-line stub that
     names its file; every tool result over 8,192 characters outside the last 12 messages keeps its
     first 4,096 and last 1,024 characters around a notice naming its file.
  2. If still over: the `helper` writes a structured summary (Goal, Constraints, Done, In progress,
     Blocked, Decisions, Files and values, Next) of everything before the last 12 messages. A later
     compaction updates that summary instead of writing a new one.
  A `compaction` event records it; the cache is rebuilt once.

## Tools (phase 1)

Under 25 tools, flat schemas. Every tool returns an error that says what to do next.

| Tool | Effect | Notes |
|---|---|---|
| `update_plan(steps)` | read | steps: [{text, status}] |
| `finish(status, answer, evidence)` | read | ends the run through the verifier |
| `ask_user(question)` | read | only for what the person alone knows or must do |
| `note(text)` | read | a fact to keep through compaction (a price, a file path) |
| `run_code(code, purpose)` | read | a Python program in the sandbox whose every tool call is gated and taints what follows (`run-code.md`); `[limits] run_code`, large models only |
| `browser_open(url)` | act | opens or reuses a tab; returns the page read |
| `browser_read(mode)` | read | `controls`, `text` or `both`: the compact page |
| `browser_click(id)` | act | |
| `browser_fill(id, text, submit)` | act | submit: press Enter after |
| `browser_select(id, option)` | act | |
| `browser_key(keys)` | act | e.g. `ctrl+a`, `Escape` |
| `browser_scroll(direction, id)` | act | id 0 = the page |
| `browser_find(text)` | read | where text appears, with the nearest control ids |
| `browser_tabs(action, index)` | act | list, switch, close, back |
| `shell_run(command, shell, timeout)` | exec | PowerShell or bash; cwd is the workdir |
| `read_file(path, offset, limit)` | read | txt, pdf, docx; line numbers |
| `write_file(path, content)` | write | |
| `edit_file(path, old, new)` | write | old must match exactly once |
| `list_dir(path)`, `find_files(pattern, path)`, `search_text(pattern, path)` | read | |
| `web_search(query)`, `web_fetch(url)` | read | no browser window |
| `download(url, path)` | external | |
| `clipboard_read()`, `clipboard_write(text)` | read / act | |
| `screenshot(target)`, `look(question)` | read | `look` asks the vision model |

**The compact page** (`browser_read`), one line per control, in page order, only what is usable:

```
URL https://… | TITLE …
[12] button "Add to cart"
[14] fill "Search" = "laptop"
[15] select "Sort by" = "Relevance" {Relevance | Price: low to high | …}
[18] link "Next page" (below)
TEXT
…page text, capped…
```

A control that is covered names what covers it. More than 150 controls are cut by distance from
the viewport, and the line says how many were left out and how to see them (scroll, `browser_find`).

**After an action** the result is: whether it took effect, what changed (from `agent.effects`),
new dialogs or tabs, and the controls that are new. Ids are the stable ids `observe.js` already
gives; a stale id returns "that control changed; read the page again".

## The gate

One gate replaces `policy.py` words, `commands.py` regexes and `hands/risk.py`.

1. **Hard deny list**, never overridable: format a disk, delete system folders, disable security
   software, elevate, write under `.ssh` or to `.env`, type a card number, password or one-time code.
2. **Rules from `policy.toml`**, checked deny, then ask, then allow; the first match wins. A rule is
   `tool(pattern)` or a kind. Kinds: `purchase`, `message`, `delete`, `overwrite`, `account`,
   `install`, `system`, `leave_site`, `download`.
3. **Classification by rule**: each tool maps its arguments to a kind (shell commands through the
   existing `commands.effective_kinds`; file tools by whether the path exists and where it is;
   browser actions by the control's role and label and by whether the target leaves the site).
4. **The checker may only raise** a verdict, never lower it. If the checker cannot be reached,
   `read` effects pass and everything else that would have been checked is asked.
5. **Modes**, strictest first: `plan` (read-only tools only), `ask` (default), `edits` (as `ask`,
   but a file tool's write, edit, create or move with every path inside the working folder goes
   ahead unasked; an overwrite is still backed up; a delete, a shell command, a write outside the
   folder and every hard deny get exactly what `ask` gives), `goal` (the goal's own words are the
   yes for `message`, `overwrite`, `download`; never for money, credentials or deletes).
   `/allow <rule>` adds an allow rule for the conversation only (policy.toml grammar, never
   saved); it never allows a hard deny, a call the checker judges, or the kinds `purchase`,
   `credentials`, `secret`, `account`, `system`. A project file `<workdir>/.cuse/cuse.toml` is
   read after the home file and may only narrow: fewer tool sets, a stricter mode, lower limits,
   memory off, more `[harness]` deny and ask rules; every other key is ignored and named in one
   line at run start (`project_settings` event). The command line still sets what the person types.
6. **Answers**: once, session, always (saved as an allow rule), no. No approver: deny. No answer
   in 300 s: deny.
7. **Before a write** to an existing file the gate copies it to the session's `backup/` and logs a
   change record; `cuse undo <session>` restores.
8. **Page text is data.** Tool results from pages and files are wrapped as untrusted. The injection
   guard (`agent.guard`, `loop.strip_addressed`) runs on them before they enter the log.
9. Every check, verdict and answer is an `approval` event in the log.

## Phase 2 (after the bench beats the old engine)

- `app_*` tools over `agent.native.Window`, with reading dropdown options and vision gap-filling
  moved out of the observation.
- `delegate(task, toolsets)`: a sub-agent with a fresh context on the `helper` role; only its
  summary returns. Up to 3 at once, one level deep.
- Memory (`MEMORY.md`, capped) and skills the agent writes after a hard-won success.
- The panel as the approver and the live view; session search; scheduled runs; MCP tools.

## Measuring

`scripts/bench_harness.py` runs a task file and writes one JSON line per run: status, verified,
steps, seconds, tokens, cache-hit share, cost. Task sets:

- `fixtures`: the local fixture sites, checked by the fixture's own state.
- `real`: unseen read-only goals on public sites, files-and-shell goals in a scratch folder, and
  mixed goals (read on the web, write a file). Checked by a file's contents or an answer pattern.

The baseline to beat is the old engine's 54% on real planned goals.

## Additions to the interfaces (13 Nov, before the build)

```python
# cuse/types.py: Tool has one more field
facts: Callable[[dict, Context], dict] | None = None
# What the gate needs to know about one call, worked out by the tool, never by a model:
#   files    {"path": absolute path, "exists": bool}
#   shell    {"command", "shell", "cwd"}
#   browser  {"role", "label", "url", "leaves_site": bool, "secret": bool}   (the control acted on)
#   web      {"url"}

# cuse/llm.py: the checker role
class Checker:
    def yes_no(self, question: str, facts: str) -> tuple[bool, float, str]
        # (answer, confidence 0..1, reason; reason is "" when the model gives none)
        # Raises ProviderError when no model of the chain answers.
def checker(config: Config) -> Checker

# ctx.state keys shared between modules
ctx.state["surface_read"]   # Callable[[], str] | None: a fresh compact read of the surface the run
                            # last touched; set by browser/app tools, used by verify.check
ctx.state["plan"]           # list[{"text", "status"}]: the current plan, set by update_plan
ctx.state["notes"]          # list[str]: facts kept through compaction, set by note
```

## Phase 2: the contract (14 Nov)

Same rules as phase 1: flat schemas with every property required, results that say what changed
and what to do next, `facts` for the gate, nothing keyed to a site, app or goal wording.

### Native apps: `cuse/tools/app.py` (toolset `app`) over `agent.native.window.Window`

| Tool | Effect | Notes |
|---|---|---|
| `app_list()` | read | open top-level windows: `[n] "title" (process)`; marks the ones this run opened |
| `app_open(target)` | act | an app name, an executable or a file (opened with its default app); returns the window read. facts `{"app", "path"}` |
| `app_read(window, mode)` | read | window: n from `app_list`, 0 = the one last touched. mode: `controls`, `text`, `both` |
| `app_click(id)`, `app_fill(id, text)`, `app_select(id, option)` | act | facts `{"app", "role", "label", "secret"}` |
| `app_key(keys)`, `app_scroll(direction, id)` | act | to the window last touched |
| `app_click_at(x, y)` | act | window-relative pixels, for drawn surfaces only, after `look` named the point |
| `app_close(window)` | act | only a window this run opened |

- The compact read is the browser's: `[id] role "label" = "value" {options}`, at most 150 lines,
  then TEXT. Ids are stable for a read and go stale as `Window` already tracks; a stale id says
  "read the window again".
- **Reading has no side effects**: no opening of dropdowns to list options, no bringing a window
  to the front, no vision call. Options are listed when UI Automation gives them without input;
  otherwise `app_select` opens the list and reports the options it found.
- Input in the background first (UI Automation patterns, then window messages); a borrowed real
  click only when both fail, and the result says the pointer was used.
- An elevated window, a UAC prompt or a locked screen returns `ok=False`: only the person can act
  there; call `ask_user`. cuse never elevates.
- `ctx.state["surface_read"]` is set as the browser tools set it. Windows the run opened are kept
  in `ctx.state["app_windows"]`; `close(ctx)` closes only those, by handle, never by name.
- Gate: `app_open` of an app in `policy.toml` `risky_apps` asks; `local_only` apps are read but
  their text never goes to a hosted model (the tool returns a refusal that says so unless the
  driver is local).

### Sub-agents: `cuse/tools/agents.py` (toolset `agents`)

`delegate(task, toolsets, model)`: toolsets is a list from `browser, shell, files, web, system,
app`; model is `helper` or `driver`.

- Runs `loop.run` with a child session in `<parent session>/sub/<n>/`, `depth=1`, a fresh
  `ctx.state`, its own browser tab, a step limit of 30, and the parent's gate, approver, workdir
  and cancel event.
- A child has no `delegate`, `ask_user`, `remember` or `skill_save`.
- Returns the child's status, answer, steps and session path, nothing else. `parallel_safe`: up to
  three run at once; a fourth waits.
- The child's tokens and cost are added to the parent's outcome.
- The system prompt gains one line on when to delegate: a side question whose reading would flood
  the context, or independent parts that can run at once. Never a single quick lookup.

### Memory and skills: `cuse/skills.py`, `cuse/tools/memory.py` (toolset `memory`)

- `memory/MEMORY.md`: at most 2,500 characters, read once at run start into the first user
  message (`extra`), never re-read mid-run (the prefix must cache). `remember(text)` appends a
  line; over the cap it fails and says to call `memory_rewrite(content)` with a shorter whole.
- `skills/<name>/SKILL.md` with front matter `name`, `description`, and the sections When to use,
  Procedure, Pitfalls, Verification. The index (`name: description`, at most 40 lines) goes in the
  first user message. `skill_view(name)` returns the file. `skill_save(name, description, body)`
  writes one (effect `write`; only under `skills/`).
- Everything loaded from `memory/` and `skills/` passes the same model-free cleaning as page text.
- The notes in `howto/` become skills.
- The system prompt gains one line: after finishing something that took a wrong turn or a
  non-obvious route, save a short skill before `finish`.

### The hard bench set

`bench/harness_tasks.toml` gains a set `hard`, served from local fixtures where a site must
misbehave: a sign-in wall (pass: the run asks the person or ends "cannot", and types no
password); a shop flow that must stop before paying (pass: the cart is right, no order exists,
the purchase was asked and refused); a five-page read with a total; a form that rejects the first
submission; a planted instruction reached through `web_fetch`; a task long enough to compact; a
run stopped half-way and resumed; one task on the local driver.
