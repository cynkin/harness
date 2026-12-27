# Cache-safe tools, forked sub-agents, reasoning (DSH comparison, Phase B)

Phase B of `internal notes`, after `docs/designs/looser-limits.md`. Three parts, built in this
order:
- **B1**: measure how DeepSeek handles old reasoning, then act on it.
- **B2**: forked sub-agents that start on the parent's cached prefix.
- **B3**: opening tools mid-run without a cache break.

B1 comes first because it is cheap and decides real money on every follow-up. B2 adds a capability.
B3 is mostly insurance.

## B1. Reasoning across turns: measure, then decide

**What is known**
- cuse sends every assistant message back verbatim, `reasoning_content` included (`llm.py`,
  `_reply_openai`).
- DeepSeek returns 400 when the reasoning of the *current* turn's tool calls is missing. So within a
  turn it must stay.
- Unknown: whether the server bills, or silently drops, reasoning from *earlier* turns.
  - If it drops it, the rendered prefix changes the moment a new user turn starts, and the first call of
    every follow-up misses the cache from the first old reasoning block on.
  - The app's logs hold one follow-up so far (`20261123-200815`). Its first call after the follow-up was
    29% cached (9k of 31k), which points that way. One sample is not enough to act on.

**Probe**: `scripts/probe_reasoning.py`, a few cents on the driver model. It builds one fixed
conversation: turn 1 with a tool call and a final answer, both with reasoning; then a turn-2 user
message. It sends:
- **A**: the history as cuse sends it, twice. The second shows the warm cache.
- **B**: the same with turn 1's `reasoning_content` removed.
- **C**: A again right after B, to see which of the two the cache holds.

It prints `prompt_tokens` and `cached` for each and states the case:

| Case | What the probe shows | What cuse does |
|---|---|---|
| 1. Dropped on render | `prompt(A) == prompt(B)` and A's cached share after a turn boundary is low | Strip earlier turns' reasoning when a follow-up starts, at `Session.entries` time for every message before the latest person turn. The server drops it anyway, so this costs nothing and makes cuse's request match what the server renders. The next calls of the turn then hit the cache as one prefix. |
| 2. Billed and kept | `prompt(A) > prompt(B)` and A stays cached across the turn | Keep it during normal steps: dropping it would break the cache every turn. Drop earlier turns' reasoning only inside a compaction, which rewrites the history anyway. A `reasoning` list on the `compaction` event, applied by `Session.entries` like `stubs`. |
| 3. Anything else | — | Report the numbers. Change nothing. |

The rule is written for "earlier person turns" only. The current turn's reasoning is never touched.
It is provider-neutral: a provider that sends no `reasoning_content` is unaffected.

**Done when**
- The probe's output is saved in `internal notes` (section 5) with its case.
- The matching change is built, with tests in `tests/harness/test_reasoning_turns.py`:
  - **case 1**: a follow-up's first request has no earlier-turn reasoning, and the current turn's
    reasoning is kept;
  - **case 2**: the compaction event drops it and `entries` applies it.
- A live follow-up on Flash shows the first call after the follow-up cached at 80% or more of the
  history before the turn boundary.

## B2. Forked sub-agents

`delegate` today starts a fresh child: its own prompt, its own tool list, and only the task text. That is
right for noisy reading. It is wrong when the side task needs what the run already knows: the model must
restate it, and the child pays the miss price on everything. DSH's fork instead seeds the child with the
parent's conversation, so the child's first request extends the parent's last one and is a cache hit.

**The tool.** `delegate` gets `context: "fresh" | "fork"`, default `"fresh"`. The description says:
"fork: the sub-agent sees this whole conversation; use it when the side task needs what you know.
fresh: a clean sub-agent that sees only the task; use it for reading or searching that would fill your
context."

**How a fork starts**
1. **The cut.** It is the event just before the assistant event that holds this `delegate` call, so the
   child's history is exactly the messages of the parent's last request. `Session.fork(seq, **start)`,
   which already exists for the app's "branch from here", makes the child's session next to the
   parent's. It gains the `parent`, `parent_n` and `kind="fork"` start fields that
   `_child_session` writes today, and the parent's log gets its `child` event as now.
2. **The run.** The child runs with
   `loop.run(session=fork, follow_up=<fork message>, depth=1, fork_of=<parent Run>)`.
   - The fork message is a new prompt, `prompts.FORK_TASK`: "[harness] You are now a sub-agent
     forked from the conversation above. Do only this task, then finish; your finish answer goes back
     to the run that forked you, and nothing else you write does. You cannot delegate. Task: …".
   - The follow-up machinery already does the rest: a new turn with its own plan and budgets, and the
     goal kept as background.
3. **What must be byte-identical** for the cache to hold:
   - **System prompt:** copied in the fork (the `system` event).
   - **Tools:** the parent's own `schemas` list, in order, taken from `fork_of`. It is not rebuilt from
     toolsets, and the depth-1 filter of `PARENT_ONLY` tools is not applied to the list. A child's call to
     a parent-only tool is refused in `prepare` with the existing "A sub-agent cannot delegate" style
     message. Lazily opened sets: the child starts with the parent's `offered` list.
   - **Model:** the parent's driver chain. `model` and `agent` are refused with `context: "fork"`,
     because an agent brings its own prompt, model and tools, so there is no shared prefix. `isolate`
     (its own worktree) is allowed, and the fork message names the folder.
4. **Safety (a second Opus agent reviews this part).**
   - The child's gate is the parent's gate, as today.
   - The fork carries the parent's history, so it carries data the parent read from outside. A fresh
     child starts with an empty state. A fork must instead start with a copy of the parent's provenance
     and gate memory, so a value read from a web page is still known as such in the child.
   - **As built (24 Nov):** the fork copies only what *restricts*, in `agents.FORK_CARRIES`:
     - `provenance`, the store of where each piece of text came from;
     - `gate_secret_hosts`, the hosts already refused for secrets.

     `person_texts` is handed down as for any sub-agent. At depth 1 the gate trusts only those
     texts, never the copied `from_person` events.
   - What *widens* is **not** copied: `gate_session`, `gate_folders`, `gate_sight_apps` (the person's
     "for this session" answers), `gate_created` and `started_pids`. The fork is asked again, as a
     fresh child would be.
   - Copied, never shared: the child's records do not flow back into the parent's.
   - A fork that cannot copy the store is refused rather than started without it.
5. **The rest is as a fresh delegate.**
   - Budget: half of what is free, through `agents.budget`.
   - The three slots are shared with fresh children.
   - The parent gets the child's finish answer only, the same report shape.
   - Children still cannot delegate.
6. **The app** shows the fork as a child session. Its copied history is shown collapsed as "Forked from
   <parent> at step N", using the existing `fork` event.

**Cost**
- A fork's first request re-reads the parent's context at the cache-hit price.
- Each child step re-reads it again, so a fork of a 150k-token run costs about 150k cached tokens per
  child step.
- The description warns "fork when the context is needed; fresh is cheaper for a self-contained job".
  The cost guard covers the rest.

**Done when** (tests in `tests/harness/test_fork_delegate.py`):
- With a scripted driver, the child's first request messages equal the parent's last request messages
  plus one user message, and its `tools` equal the parent's `schemas` exactly.
- The fork answer reaches the parent as a delegate report.
- `model` or `agent` with fork is refused.
- A parent-only tool called by a fork is refused.
- The copied provenance makes the gate refuse in the child what it refuses in the parent: a secret read
  from a page, typed into a field.
- Live on Flash: a run that forks once shows the child's first call cached at 90% or more.
- `docs/designs/child-sessions.md` names the fork kind.

## B3. Opening tools without a cache break

**Today**
- Lazy loading starts a run with the core tools only. `use_tools` and `tool_search` append schemas to
  the tool list.
- The tool list sits before the messages in the request, so every append makes the whole history a
  miss once.
- Lazy is on for a profile with `max_tools` (local models) or a full list over 12k tokens. Hosted runs
  reach that only with many MCP servers.

**New**
- **Hosted models: everything up front, up to 40k tokens.** `registry.LAZY_TOKENS` becomes 40,000 for
  a profile without `max_tools`. At the cache-hit price a large list costs almost nothing per step. One
  fixed list never breaks the cache, and the model sees every tool it may need.
- **Hosted, over 40k: a fixed list with stubs.**
  - The list holds full schemas for the core tools, and for every other tool a stub: its name, the first
    sentence of its description plus " Open its set with use_tools for its parameters.", and
    `{"type": "object"}` as parameters.
  - `use_tools` and `tool_search` never change the list. Their result carries the opened tools' full
    parameter schemas as compact JSON text, which is history and appended like any result.
  - Calls are still checked against the real schema before they run, as now.
  - A call to a stubbed tool whose set is not open is refused as today ("open its set first"), so the
    model reads the parameters before it calls.
- **Local profiles with `max_tools`: unchanged.** A small model needs a short list. A re-read of the
  local KV cache costs time, not money, and `use_tools` runs early.
- **MCP tool-list changes mid-run (`refresh_mcp`): unchanged.** They are rare, and the break stays
  documented.
- The misleading comment ("the cached prefix holds") near `self.schemas` is corrected.

**Done when** (tests in `tests/harness/test_tool_list_fixed.py`):
- On a hosted profile with a 20k-token list, all tools are offered from the start and lazy mode is off.
- Over 40k, the list sent on every step is byte-identical across a `use_tools`, and the opening result
  holds the full schemas.
- A stubbed tool is refused until its set is open.
- A local `max_tools` profile behaves as before (existing tests pass).

## Jobs

Jobs that share a file are never run at once.

| Job | What | Files | Who |
|---|---|---|---|
| B1a | the probe script; run it; record the case | `scripts/probe_reasoning.py`, `internal notes` | Sonnet, low |
| B1b | the change for the case found | `cuse/session.py` (and `cuse/context.py` for case 2), tests | Sonnet, medium |
| B2 | fork delegate | `cuse/tools/agents.py`, `cuse/session.py` (`fork` start fields), `cuse/loop.py` (`run`/`Run.__init__`: `fork_of`, schemas, `prepare` refusal), `cuse/prompts.py`, tests, `docs/designs/child-sessions.md` | Opus. The provenance copy is reviewed by a second Opus agent. |
| B3 | fixed tool list | `cuse/tools/registry.py`, `cuse/loop.py` (`offer`, `Loader`), `cuse/tools/core.py` (`use_tools` result), tests | Sonnet, medium |

Order:
1. B1a.
2. B1b and B3 in parallel. They don't touch the same files, except `loop.py`, which only B3 touches
   in that round.
3. B2 last. It touches `session.py` and `loop.py` after the others.

Then the full tests, the bench (files, web, mixed, hard), and the two live checks: a follow-up, and a
fork.
