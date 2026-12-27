# The harness: cuse redesigned (13 Nov 2026)

cuse becomes a general agent harness: one or more models, local or hosted, control this PC
through tools to finish a task. It takes its shape from Claude Code, DeepSeek Harness (`dsh`)
and Hermes Agent. This document is the contract the build follows.

## Execution and recovery (Phase 3.5)

A tool call has three boundaries. The run checks Stop and takeover during preparation, after
approval and before submitting work. A worker acquires the entire resource set, validates its
backup and claims the operation under the session journal lock. It checks Stop again before
entering the tool. A queued call has no durable claim. A worker that observes cancellation
before entry releases its own claim. A crash in the narrow interval between persisting intent
and entering the tool is conservatively ambiguous.

Both Run and the MCP device use Actions. A confirmed readback can mark the result verified.
An observed surface fingerprint, successful exit or server response alone has lower confidence.
A failed postcondition cannot be overridden by a model. The result and
substep events retain the outcome, dispatch flag, confidence and a short evidence description.
Skipped operations, definite failures and possible effects have different outcomes. Terminal,
background command and child task launches retain their claims through termination. A known
stop between individually journalled steps reports the completed prefix. Uncertain steps,
partial workflows and lost acknowledgments block an unqualified finish.

A resumed run can repeat safe reads. The durable start record links the call to its action key.
A confirmed journal completion survives a lost tool event. Legacy outside-action keys are
retained. Repeatable changes use exact arguments and the working context, ignoring wait controls
on commands. A successful repeatable operation can run again. Before starting, the journal also
checks the alternate key in case the gate classified the same operation differently. Parent and
child runs share an operation journal. Each events log retains its own sequence and writer lock.

After a crash, inspect the outstanding operation against the destination or an independent
receipt. Once the original worker has ended, an operator can use the following Python API in
the affected session directory. Never put a secret in evidence. Leave an unknown effect open.

~~~python
from cuse.journal import Journal

book = Journal(session_directory)
for row in book.unsettled():
    print(row["key"], row.get("tool"), row.get("step"))
# Set completed only from independent evidence for the selected operation.
book.reconcile(selected_key, completed=completed, evidence=short_nonsecret_observation)
~~~

Use True for an established effect and False only after establishing that retry is safe.
The decision is appended to history. A cleared operation still goes through approval on its
next attempt. The recovery API is outside the model's tool list.

### Resource ownership

Calls from all runs in a process use one admission table. The condition lock protects changes
to that table only. A worker takes its whole set in one step. It never waits for another set
while holding an exclusive lease. Coordinators leave acquisition to their leaves. Conflicting
calls in a reply remain ordered. The bounded workflow executor only queues ready dependencies.

| Registered tool families | Shared state and admission |
| --- | --- |
| Files, documents, artifacts, media and downloads | Resolved paths, ancestor trees, hard-link identity when available, including both ends of moves and conversions. Readers share. Publication excludes readers and writers. Speech also uses the speaker. |
| Browser | One exclusive connection domain covers selected tab, frames, windows and shared profile. Uploads also use local paths. Stop checks precede protocol sends and interrupt reply waits. |
| App, system, screen | One desktop domain covers windows, focus, pointer, keyboard and clipboard. Readers share. Input is exclusive even when a targeted route usually works. |
| Shell and persistent terminals | Command environment and working tree. An unfinished command retains ownership. The same terminal accepts reads, input and close while waiting. |
| Remote | Configured host and local transfer path. Incoming files are staged next to the destination before a guarded publish. |
| MCP | Exclusive connection per known server. Unknown identities use the conservative fallback. A server reply alone is an observation. |
| Agents, team, core, settings and memory | Board, run or configuration scope, with separate schedule-store synchronization. Delegation, plans, code, workflow and replay enter the same checks for their children. |
| Web queries and read-only tools | Independent reads can overlap. Unknown or inaccessible filesystem identities use exclusive admission. |

### File history and search

Approval saves a pending backup. Successful publication with matching after-state commits a
numbered change. Failed or ambiguous operations can leave recovery copies without creating an
active undo. Undo and redo preflight every member, stage saved contents, persist transaction
progress and verify the result. Repeat the interrupted direction to resume. A conflict leaves
the current file in place. A second numbered undo is refused. Use
`python -m cuse.undo SESSION --restore-version N` for deliberate restoration of a saved image.
That operation creates a fresh backup. Old creation records without ownership evidence cannot
authorize deletion. Oversized files and folders are outside the regular-file backup guarantee.

Search enumerates eligible paths once. Ripgrep may eliminate proven negatives, and Python
decodes, counts and renders remaining files. Unusable accelerator results fall back within the
same deadline. Line mode counts matching lines and multiline mode counts occurrences after
CRLF normalization. Incomplete scans explicitly report errors, timeout or cancellation.

See [scheduled storage and recovery](scheduled-app.md) for the timer transaction.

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
    ok: bool = True                # False for both failure and uncertainty
    changed: bool | None = None    # action tools: did the surface change? None = not applicable
    signature: str | None = None   # fingerprint of the surface after the call (stall detection)
    data: dict = field(default_factory=dict)   # for the log only, never sent to the model
    structured: Any = None         # structured MCP data stays separate
    uncertain: bool = False        # the effect is unknown
    cancelled: bool = False        # stopped before dispatch
    dispatched: bool = False       # passed final admission
    evidence: str = ""             # non-sensitive description
    confidence: str = "unknown"    # observed | verified | unknown

@dataclass
class Tool:
    name: str
    description: str               # one to three sentences, says when to use it
    parameters: dict               # JSON schema: flat, every property required, no additionalProperties
    run: Callable[[dict, "Context"], ToolResult]
    toolset: str                   # core | browser | app | shell | files | web | system | agents | memory
    effect: str = "read"           # read | act | write | exec | external
    available: Callable[[], bool] = lambda: True
    parallel_safe: bool | None = None
    facts: Callable[[dict, "Context"], dict] | None = None
    resources: Callable[[dict, "Context"], set[str]] | None = None
    postcondition: Callable[[dict, "Context", ToolResult], bool | None] | None = None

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
4. The loop groups adjacent calls eligible for parallel execution. Reads can share a resource.
   A mutation waits for earlier calls on the same named resource or overlapping file paths.
   Tools can declare names such as `task:42` through `resources(args, ctx)`. Shell execution stays serial.
   A failed, uncertain or unchanged action stops later action batches in that reply.
5. A result longer than `limits.result_chars` (40,000; reading a saved file back is not cut again) is saved to a file; the model gets the head,
   the tail and the path, and can page through it with `read_file`.
6. Budgets (looser-limits.md): `limits.cost` ($2, the default guard), `limits.steps` and `limits.seconds`
   (0 = off, the default), `limits.tokens` (2,000,000 new tokens, cache hits not counted). At 80% a
   reminder says so. Out of budget: one last call with no tools writes a summary of what was done
   and what was not; status `out_of_budget`.

**Action outcomes.** Tool and substep events record `success`, `failed`, `uncertain` or `cancelled`.
A tool that loses an acknowledgment after dispatch should return `ToolResult(text, uncertain=True)`.
Use a read-only `postcondition(args, ctx, result)` to verify a successful action when possible.
Only `True` confirms the check. A failed check or exception leaves the effect uncertain.
File writes and edits compare the stored bytes with the intended contents.

The session journal reserves mutations at worker entry. Pending and unconfirmed operations
block duplicates. Confirmed outside effects remain blocked. A completed repeatable action
such as a keystroke or a command can be intentionally issued again. A definite failure releases the reservation. With `run.durable = 1`,
a resume checks the saved action key when a result is missing. A confirmed journal entry
restores success. An interrupted mutation without confirmation stays uncertain. Only eligible
reads can run again automatically.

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
| `browser_upload(id, paths)` | act | files to a file input; "Files given to a page" below |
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

**Files given to a page** (24 Dec 2026). A read lists every file input, also one hidden behind a styled
button, after the controls, with its own id:

```
FILE INPUT [5] "Your CV (PDF)" (one file; accepts ".pdf"; required; empty)
FILE INPUT [6] "file" by "Choose a photo" (several files; holds "a.png")
```

- `browser_upload(id, paths)` attaches the files (`Page.upload`) and says what the input holds after.
  Refused with nothing attached: a missing file, a folder, an id that is no file input, several files for
  a one-file input, an input that takes a folder, a page or document that is no longer the one read.
- The ids come from the same counter as the controls', so no id is both; each tool names the other when
  it gets the wrong one.
- A click that asks for a file (on the input, its label or a button whose script presses it) does not open
  the file dialog and names `browser_upload`. This holds only for that click, and not for a script that
  calls `showPicker()`, for Enter or Space on a focused input, or for a page that asks more than 3 seconds
  after the click: there Windows' own dialog can open.
- Works in the page and in frames of its own site. An input in a frame from another site is shown without
  an id and refused; so is the extension route, with its reason.
- A page without file inputs reads exactly as before, with no extra call; with some, one call (0.4 ms).

The gate judges the files as really attached (`..` and links followed), and the tool attaches those or
none. The strictest file decides. A `policy.toml` pattern is held against each file: `browser_upload(*cv.pdf)`
allows a call only when every file in it matches, and one denied file refuses the call.

| What | Verdict |
|---|---|
| A credential store, a key folder, `.env` and `*.env`, a private key (by name, or a `.pem`/`.key` that holds one or lies on a network path, where it is not opened), `.npmrc`, `.envrc`, `credentials.json`, a browser's own store, the harness's own files | never |
| A path form that hides the file (`\\?\`, `\\.\`), or a network path to a PC's own drive (`\\localhost\C$`, this PC's name) | never |
| cuse's own app page, a blocked site | never |
| A file outside the working folder, on any drive | `outside_read`: asked. A session yes is for that file (or the folder that was packed) on that site |
| A page on a site the person's words do not name | `leave_site`: asked. A session yes is for that site |
| A file a page, a fetch or a mail named, or one picked by a `run_code` program that read one | `from_content`: always asked, also after a session yes |
| A site a page gave: named in outside text first (a search result too), or reached by a link or a redirect | `from_content`: asked the first time, and a session yes holds for that site; in `goal` mode the checker decides (the owner, 25 Dec). `Gate._page_gave_site` is the one place to change that |
| Anything else: a working-folder file, on the request's own site | allowed |

- In `goal` mode the yes for a file outside the working folder, a site not named and a site a page gave is the
  checker's, to three short questions, asked again when the person adds words. The file: is it
  what the request asks to send? The site: is it a genuine address of the one meant, or, when the person gave the
  address, a place to send to and not only to read? Asked as one, it let a look-alike through (25 Dec, real checker):
  apart, 0 of 96 wrong ones; genuine sites it does not know may still be asked about.
  The third: does the request send different things to different places? Then the person is asked, for a file and a
  site can each be right and not belong together (1 of 42 crossed pairs got through; asking which goes where did worse). A yes to reading the folder or visiting the site is not used.
  It is told the person's own words, never the task a model wrote for a sub-agent.
- A page did not choose a file that the person's words name, that this run made (also one of the working
  folder that was not there before a command of the run; Windows only), or that this site was already given.
  Nor a site that the run opened by itself before any outside text gave it.
- Outside text is kept for this (`gate.outside_chars`), and only whole file names count. A name that is one
  plain word ("cover") counts when it is quoted, ends a path or stands beside "file".
- A copy, move, link or archive that the run made is judged by the files it was made of too, read from the
  shell line or from `move_file` and `convert_document`. What the run wrote or downloaded is its own.
  A packed folder is listed when its archive is given to a page (`gate.copied_files`), not when the command is
  judged. When the person's words name that folder its files are not judged one by one, but a secret in it is
  still refused.
- Past `gate.copied_files` a packed folder is gone through by file name only, and a secret there is refused
  too. The number of files alone is no reason to ask; past `gate.scan_entries` it is asked.
- A file unpacked from an archive is as the archive is: free from one the run downloaded or packed from its own
  files, the person's from one of theirs (25 Dec). Then its own name is judged, also when the request names only
  the archive, and the archive's place. When files go to a page, the archives the run's commands named are looked
  in (zip, tar, gz, bz2, xz; by name, size and CRC), so what a program made of an archive's files stays the run's.
  One that cannot be looked in (7z, rar, gone or changed since, over 256 MB unpacked or 50,000 files) counts by
  the command: what a line that unpacks it makes is the person's. A copy or archive of one unpacked file is judged
  by that file's name too.
- What cuse's own tools save (a file written, a download, a picture) is the run's until a command changes it: its
  size and date are noted before the next command (`gate_tool_made`), and once they differ it is that command's.
- A file with the same bytes as one a command named is a copy of it, whatever made it and whenever: over a file
  that was there, while the next command ran, on Linux too. Looked at only when files go to a page, and not for
  what the run wrote with a file tool or files under 8 bytes. For this alone, the files count too that a text of
  the run's gives by full path (the first 200) when a command reads that text.
- A new file whose source the line does not show (a path in a variable, `certutil`, a program's code, a script
  the run wrote) may hold any file that the last command before it named: it is judged by those too. Programs,
  scripts, network paths, what the run wrote with a file tool and the project's own secrets do not count.
  A name also counts in a folder the same line names (`Join-Path`), and one without an extension when its
  path is given.
- A sub-agent is told what its parent's pages said, which sites the parent chose and what it copied, for its
  uploads only: its other tools are judged as before. What the sub-agent reads is known to the parent at once,
  for the parent's uploads only; its answer does not count as a page's text. What any run of the family copied,
  unpacked or named in a command is known to all of them, nested ones too, at once (`gate_kin`): it only adds
  sources, and makes no file another run's own. Of several agents at work the last command before the file
  counts, and any that began up to 5 seconds before it.
- A network path in a command is kept as a source by its text; nothing looks at it.

## The gate

One gate replaces `policy.py` words, `commands.py` regexes and `hands/risk.py`.

1. **Hard deny list**, never overridable: format a disk, delete system folders, disable security
   software, elevate, write under `.ssh` or to `.env`, type a card number, password or one-time code.
   Packing a secrets file (tar, zip, 7z, `Compress-Archive`, Python's `zipfile` and the like) or giving it a second
   name (a hard or symbolic link) counts as copying it; a packed folder that holds one is judged as a copied folder.
   A network path to this PC's own drive (`\\localhost\C$\x`, `ADMIN$`) is judged, in every rule, as the drive path it means (issue 112).
2. **Rules from `policy.toml`**, checked deny, then ask, then allow; the first match wins. A rule is
   `tool(pattern)` or a kind. Kinds: `purchase`, `message`, `delete`, `overwrite`, `account`,
   `install`, `system`, `leave_site`, `download`.
3. **Classification by rule**: each tool maps its arguments to a kind (shell commands through the
   existing `commands.effective_kinds`; file tools by whether the path exists and where it is;
   browser actions by the control's role and label and by whether the target leaves the site).
4. **The checker may only raise** a verdict, never lower it. If the checker cannot be reached,
   `read` effects pass and everything else that would have been checked is asked, a click on any
   button or link too: until 25 Dec only one that submits a form was, so "Buy now" went ahead (the
   owner, 25 Dec). With no checker at all, clicks are asked the same way; a shell command the rules
   let through still runs. The question names the button and says how far a yes goes: "for this run"
   covers every button of that tool until a checker answers again, then it is over; it never counts
   when the request says not to delete. A button without a name is never "always" allowed: its rule
   would be the bare tool; by sight a mark's number or a point is no name. A yes to a
   press the checker raised, "for this run" or "always", is for that button on that site or app only, as
   it was shown, and never for one without a name (the owner, 25 Dec; before, it opened every later press
   of that kind with that tool). The card names the button and says so. A yes "for this run" given before the
   request said not to delete, or while the checker could not say which kind it was, does not count for
   what is asked after. "Always" saves the app, the form Enter sends and the direction of a toggle with the
   button (`app_click(Mail :: Archive)`), matched whole; a rule a person wrote matches the button's words alone,
   as before, in every app. If the checker says yes and then fails on which kind it is, it is asked whatever
   `unasked` allows: it may be a purchase. A scheduled run waits for the owner once, not once per click. The MCP
   server and the SDK have no checker by design, and there only a submit is asked, as before.
   **Every way to press a control is judged as the click on it** (issue 134, 25 Dec): a double, triple,
   ctrl or shift click (`browser_gesture`), a click at a place (`browser_point`, `app_click_at`), and
   Enter or Space with the keyboard on a control (`browser_key`, `app_key`, `app_type`, `screen_key`,
   `screen_type`), in `do_steps` and a replay too. The tool's facts carry `press`: what `browser_click` or
   `app_click` would say of that control (`browser_press.py`, `app_press.py`), so question, cache and
   subject are the same; a deny or ask rule on the keys or the place still holds, an old "always" on them
   is no yes to a button. Free as before: hover, a drag from one thing to another, moving keys, typing, a
   field, plain text, a canvas, a disabled control. A control that cannot be told (keys that moved the
   keyboard before Enter, a frame or window that cannot be read, words no vision model finds) is
   judged as one without a name, for those keys or that place only; in a page Tab is followed. Characters
   typed after a Tab are for a field, so a line break after them is free in an app. Keys that press or send
   something more after the first are named in the question, and a yes to them is for that call: what they
   come to can be another control the next time. A page's control that has only its role for a name has none.
   **What was judged is what is pressed** (`cuse/judged.py`): the gate reads these facts once per call, and
   the tool looks once more before it sends anything (`browser_point` after its pointer came there) and
   refuses when another control is there, or a tick stands the other way. An app window that is no longer in
   front may not say what has the keyboard; then the judged control's name is checked, and the whole look
   comes once the window is in front, before the first real key. Keys posted to a window that stays behind
   get only the first of the two.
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

## Workflow performance

A `workflow` stage waits for all earlier stages by default. Set `depends_on` to a list of
earlier stage names to wait only for those stages, or use an empty list for independent work.
References such as `{prices[1]}` always add a dependency. A stage with `stop_on_failure`
blocks all later stages until it succeeds. Results follow declaration order.

```json
{"stages": [
  {"name": "prices", "tasks": [{"task": "Read prices.csv"}]},
  {"name": "stock", "depends_on": [], "tasks": [{"task": "Read stock.csv"}]},
  {"name": "join", "depends_on": [], "tasks": [{"task": "Compare {prices} with {stock}"}]}
]}
```

Use independent stages only when their side effects can safely overlap. The workflow pool uses
`agents.at_once` (default 3). Within a single model reply, `run.parallel_workers` (default 4,
range 1–32) caps each group of compatible tools. A value of 1 serializes calls. Existing path,
resource, surface and approval checks still apply.

Checked goal replay resolves every recorded window by title and application before acting.
Missing or ambiguous targets return control to the driver. Long recordings run as consecutive
lists capped by `steps.max_steps`, with one final surface check. An exact successful terminal
read supplies that check directly. See [the human benchmark](h2h-bench.md) for paired timings.
