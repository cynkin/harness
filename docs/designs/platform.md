# Policy layers, typed hooks, agents, tasks, plugins, run profiles, MCP (17 Nov 2026)

Eight things the owner asked for. Several are partly built; each section says what exists and
what is added. One idea runs through all of them:

> **Anything that can run a command or widen what a run may do comes from the person or the
> administrator, never from a project folder, a plugin or a model, unless the person has
> looked at it and said yes to that exact content.**

Order of building: 2 (policy and the trust store) first, because 3, 4, 6, 7 and 8 use it.

## 0. The trust store (shared by 3, 6, 8 and project settings)

- `<home>/trust.toml`: entries `{path, kind, sha256, date}`. `kind` is `project-hooks`,
  `project-mcp`, `plugin:<name>@<version>:<capability>`.
- The hash is over the canonical text of the part that can run something (the `[[hooks]]`
  tables; the `[mcp.*]` tables; a plugin's lock entry). Any change to that text makes the
  entry stale: the thing is off until the person says yes again, and the prompt shows what
  changed.
- A yes is asked in the app or the terminal with the command lines shown in full. It is
  never asked of the model, never answered by `--yes`, a hook, a scheduled run or a remote
  session without the person's own tap. Headless with no person: the answer is no.
- The path is compared after `realpath`, so a junction cannot borrow another folder's trust.
- `cuse trust list|remove` and a Trust page in Settings.

## 1. Sandbox under the shell (P0)

Built for Windows (`sandbox.md`: AppContainer and a job object, attacked 32 ways), off by
default. Remaining, unchanged from that design: step 4 Linux (bubblewrap), step 5 first-run
self-test and then on by default. Added here:

- **Rules per run profile** (section 7): `[sandbox] shell`, `network = "off" | "on" |
  ["host", ...]`, `read = [...]`, `write = [...]`.
- **Network by host:** with a host list, the container gets no direct network; a small proxy
  inside the harness (loopback, a port per run, a random token in the proxy URL) carries only
  CONNECT and plain HTTP to listed hosts and logs each one. Environment proxy variables are
  set for the child. A program that ignores them simply has no network.
- Hooks from a project and MCP servers marked `sandbox = "on"` start in the same container
  code (sections 3 and 8).
- The gate stays above it and unchanged: the sandbox decides what a command *can* reach, the
  gate decides what needs a yes.

## 2. Policy layers and administrator locks (P0)

Exists: home `cuse.toml` and `policy.toml`; a project `.cuse/cuse.toml` that may only narrow;
`/allow` per conversation; `NEVER_ALLOWED`, `NEVER_RULED`.

### Sources, strongest first

| Source | File | Who can write it |
|---|---|---|
| organization | `%ProgramData%\cuse\policy.toml`; `/etc/cuse/policy.toml` | an administrator |
| user | `<home>/policy.toml`, `<home>/cuse.toml` | the person |
| project | `<workdir>/.cuse/cuse.toml` | whoever wrote the repository |
| session | `/allow`, the run profile, command-line flags | the person, for this run |

- **Merging:** `deny` and `ask` rules are the union of all sources. An `allow` counts only
  from organization, user and session, and never beats a `deny` or an organization `ask`.
  Mode, tool sets, limits: each lower source may only narrow. The project source can never
  add an `allow`, a hook, an MCP server or a provider (those go through trust, section 0).
- **Locks:** the organization file may fix values the others cannot change:

  ```toml
  [locks]
  mode_max = "ask"                  # nobody may run in edits or goal
  toolsets_denied = ["system"]
  sandbox_shell = "on"
  providers_allowed = ["deepseek", "ollama"]
  mcp_servers_allowed = ["notes"]
  plugins_allowed = []              # empty list: none
  project_trust = false             # nobody may trust project hooks or MCP
  remote = false
  ```

  A locked setting is shown in the app greyed with "Set by your organization".
- **The organization file is only read.** cuse never writes it and never elevates to do so.
  If it exists and cannot be parsed or fails the schema, runs do not start (fail closed) and
  the message names the line. If the file or its folder is writable by the current
  non-administrator user, `cuse doctor --security` reports it as high.
- **Schema:** one module, `cuse/policy_schema.py`, describes every key of `cuse.toml`,
  `policy.toml` and the locks: type, allowed values, which sources may set it. Loading any
  source validates against it. An unknown key is an error in organization and user files
  (with the nearest known key suggested) and in a project file. `cuse config check` prints
  the result; `cuse config schema` prints a JSON Schema generated from the same table.
- **Provenance:** `Decision` gains `source` (which layer), `rule` (the rule text) and
  `where` (file and line). The approval prompt shows it in one line: "Asked because of the
  rule `shell_run(git push*)` in your policy" / "... set by your organization". The log's
  `approval` event stores the same. "Always" is offered only when a user-level allow could
  take effect; otherwise the button is absent and the line says why.
- `cuse policy explain <tool> [args json]` prints the decision and its provenance without
  running anything.

**Crucial part, done by the lead:** the merge function and the `Decision` change in `gate.py`
and `approve.py`, with tests that a lower source can never widen (property test over random
layer contents: the result of adding any project file is never more permissive than without).

## 3. Typed lifecycle hooks (P0)

Exists: `hooks.py`, events `run_start`, `before_tool`, `after_tool`, `finish`, `run_end`;
exit codes 0 / 2; `/hooks`.

- **New events:** `prompt` (a request from the person arrives; may add a note or block it),
  `approval` (the gate asked; before the person sees it), `verify` (after the checker's
  verdict), `before_compact`, `after_compact`. `run_end` is the session-end event.
- **Typed:** every payload carries `"v": 1` and the fields of its event, defined once in
  `hooks.py` as dataclasses; the JSON written to stdin is generated from them and documented
  from them. A hook may answer with JSON on stdout instead of an exit code:
  `{"decision": "block" | "continue", "reason": "...", "note": "...", "keep": "..."}`
  (`keep` only for `before_compact`). Unknown fields are an error that is logged.
- **A hook can refuse and add; it can never grant.** `approval` may answer `block` (the call
  is refused without asking) or add a note the person sees. No hook output can turn an ask
  into a yes, change a tool's arguments, or change the gate's decision upward.
- **Built-in kinds, no shell needed:**
  - `kind = "log"`: appends one JSON line per event to `path`; each line holds the SHA-256 of
    the previous line, so a removed or edited line is detectable (`cuse hooks verify-log`).
    Arguments are masked exactly as in the session log.
  - `kind = "tests"`: `after_tool` on file changes matching `match_path`; runs `run` in the
    working folder (inside the sandbox when it is on), at most once per 10 seconds; a failure
    reaches the model as a note with the last 40 lines.
  - `kind = "facts"`: `run_start`; the first 2000 characters of a file or of a command's
    output are given to the model as project facts, marked as content.
- **Where hooks may come from:** organization and user files: they run. A project file's
  hooks: off, listed in `/hooks` as "not trusted", until the person trusts them (section 0).
  Project hooks always run inside the sandbox, or not at all where there is no sandbox.
  Plugins: section 6.

### As built, 20 Nov (Opus), W17
- Events added: `prompt` (the goal and each follow-up; a block stops the request), `approval`
  (before the person is asked: `_HookedApprover` in loop.py wraps the approver; a block answers
  "no" without asking, a note is added to the question, nothing can answer yes), `verify` (after
  each logged verdict), `before_compact` (`keep` words go to the summary), `after_compact`.
- Payloads carry `"v": 1`. A hook may answer JSON `{decision, reason, note, keep}`; any other
  field makes the answer an error that is logged and not heard; plain stdout is still a note.
- Built-in kinds: `log` (chained SHA-256 lines, secret-like arguments masked; `hooks.verify_log`),
  `tests` (after_tool on a changed file matching `match_path`, at most once per 10 s, the last 40
  lines to the model on failure), `facts` (run_start, a file or a command's first 2000 characters,
  marked as content).
- Not done: `cuse hooks verify-log` as a command; payload dataclasses (the fields are written in
  `_payload`); project hooks inside the sandbox are W16/section 0's trust path, unchanged.

## 4. Agent definitions with their own scope (P1)

Exists: `delegate` (a generic child), depth and concurrency limits.

- A definition is a markdown file: `<home>/agents/<name>.md`, `<skill>/agents/<name>.md`, a
  plugin's `agents/`, or `<workdir>/.cuse/agents/` (project).

  ```markdown
  ---
  name: reviewer
  description: Reads a change and reports faults. Changes nothing.
  toolsets: [core, files]
  tools: [file_read, grep, glob, finish]     # optional allowlist inside the sets
  mode: plan
  model: strong                               # a role; provider:model only in a user-level file
  effort: high
  budget: {steps: 25, tokens: 200000, seconds: 300}
  memory: own                                 # none | own | read
  isolate: false                              # true: a git worktree
  ---
  The system prompt, in plain words.
  ```
- **Scope is an intersection.** The child gets (parent's scope) ∩ (definition): tool sets,
  tools, mode (never above the parent's), allow rules, MCP servers, sandbox (never weaker).
  Its budget is taken out of the parent's remaining budget (section 5). A definition cannot
  name a provider outside `providers_allowed`.
- `memory: own` is `<home>/memory/agents/<name>.md`, read at start, written only by that
  agent's `remember`. `read` gives the main memory read-only. Project definitions get `none`.
- A project definition's prompt is content from the repository: it can steer only a child
  that is already no stronger than its parent, so it needs no trust, but the board and the
  log mark it "project agent".
- `delegate(agent="reviewer", task="...")`; the agents are listed to the model by name and
  description. Shipped: `reviewer` (read-only), `researcher` (web and read), `tester` (shell
  in the sandbox, files in the working folder).

### As built, 20 Nov (Opus), W19
- `cuse/agentdefs.py`: markdown definitions in `<home>/agents/` and `<workdir>/.cuse/agents/`
  (project: memory none, no provider:model, marked "project agent"; the home one of a name wins).
- `delegate(..., agent="name")`: tool sets are the parent's intersected with the definition's,
  the `tools` allowlist goes to the child as `only_tools` (core tools stay), the mode only ever
  stricter, steps/tokens/seconds the smaller of the two, its role (helper/driver/strong) or a
  home definition's provider:model, its effort, its prompt before the child note; `memory: own`
  reads `<home>/memory/agents/<name>.md`, `none` turns memory off. The child's log gets an
  `agent` event. The main run's first message lists the agents by name and description.
- Shipped: `reviewer`, `researcher`, `tester` in `agents/`.
- Not done: `isolate` (a git worktree) is refused with a plain message; the child's own
  `remember` writing to its own memory file; skills' and plugins' `agents/` folders; budget
  taken out of the parent's remaining budget (section 5).

## 5. Background work, the task board, teams (P1)

Exists: `delegate` (blocking), background shells, `read_inbox`.

- **Task:** `{id, title, agent, state, parent, budget, spent, claims, result}` with state
  `queued | running | waiting | blocked | done | failed | cancelled`. Stored as events in
  the session's `tasks.jsonl`; a child's own log is a session folder under the parent's.
- **Tools:** `task_start(agent, task, background=true, claims=[paths])`, `task_list`,
  `task_result(id)`, `task_send(id, text)`, `task_cancel(id)`; in a child: `report(text)`
  and the inbox. A blocking `delegate` is `task_start` followed by a wait.
- **Budget tree.** A session has one pool (steps, tokens, seconds, cost). Starting a task
  moves part of the starter's remaining budget to the child; unspent budget returns when it
  ends. A start with nothing left to give is refused. Defaults stay: depth 2, three running
  at once; new: 20 tasks per session. These are settings a profile may lower.
- **Messages are content.** A message from another agent is shown to the receiver as "from
  task 3 (tester)", never as the person's words (`person_texts` already guards this). No
  agent can answer an approval for another; a child's approval request goes to the person
  with the task's label, and a background child that needs a yes waits in `waiting`.
- **Two writers:** a task lists the paths it will write (`claims`, globs). A second task
  whose claims overlap a running one is refused unless it runs in a worktree (`isolate`).
  A write outside a task's claims by a background child is asked like any other write.
- **Cancel** stops the task and its descendants: the model call is cancelled, processes the
  task started are ended by id, the state becomes `cancelled`, budget returns.
- **Board:** a view in the app: one column per state, a card per task (agent, title, steps,
  cost, the last line of activity, claims). A card opens the child's trace. Buttons: Message,
  Cancel. The run header shows "3 tasks: 1 running, 1 waiting for you". Terminal: `/tasks`.

## 6. Plugins: versioned packages (P1)

- A plugin is a folder with `plugin.toml`:

  ```toml
  name = "review-kit"
  version = "1.2.0"                 # semver
  description = "..."
  cuse = ">=0.9"
  [contents]
  skills = ["skills/*"]
  agents = ["agents/*.md"]
  commands = ["commands/*.md"]
  profiles = ["profiles/*.toml"]
  hooks = "hooks.toml"              # same shape as [[hooks]]
  mcp = "mcp.toml"                  # same shape as [mcp.*]
  tools = "tools/server.py"         # optional: an MCP stdio server
  ```
- **Capabilities are granted one by one.** Prompt-only parts (skills, agents, commands,
  profiles that narrow) are on after install. `hooks`, `mcp` and `tools` are each off until
  the person enables them, shown with every command line; each is a trust entry (section 0).
- **No plugin code is ever imported into the harness process.** A plugin's tools are an MCP
  server, started in the sandbox, with the plugin's folder read-only and the run's working
  folder as allowed by the run. This is the main safety decision of this section.
- **Install:** `cuse plugin add <folder | .zip | git URL>` copies to
  `<home>/plugins/<name>/<version>/` and writes `plugins.lock` with the SHA-256 of every
  file. At load the hashes are checked; a changed file disables the plugin and says so.
  Nothing is fetched or run during install except the copy (no install scripts).
- **Update** is never automatic. `cuse plugin update` shows the difference in capabilities
  and command lines and asks again for anything new.
- A plugin cannot ship policy, locks, allow rules or providers. A plugin's profile is
  applied like a project's: it may only narrow.
- Organization lock `plugins_allowed`. Signed plugins (the publisher's key over the lock)
  come with the updater's signing work (W14); until then a hash can be pinned by hand.
- No marketplace. A list of sources (git URLs with pinned hashes) is the later step.

### Folder plugins (24 Nov 2026, internal notes 7)

- A folder dropped into `<home>/plugins/<name>/` with `plugin.toml` right there (not installed by
  `cuse plugin add`) is a folder plugin. `plugin.toml` may name its servers and hooks inline
  (`[mcp.<server>]`, `[[hooks]]`) or by file in `[contents]`; skills are folders in `[contents]`.
- It is off, every part of it (skills, agents, commands and profiles included), until the person
  trusts the whole folder: trust kind `plugin:<name>@<version>:folder` over the SHA-256 of every
  file (`cuse plugin trust <name>` shows the files, hook commands, servers and skills, and asks;
  `cuse plugin untrust <name>`). One changed, added or removed file, or a new version, turns it off.
- `plugins.installed` lists it (`loose: true`) with the reason it is off; `plugins.apply` notes
  it at run start. A remote server it brings needs no second yes (`Config.mcp_plugin`).
- Tests: `tests/harness/test_plugins_trust.py`.

## 7. Run profiles (P1)

`[profiles."pattern"]` already means model profiles; these are **run profiles** and live in
their own files so the two cannot be confused: `<home>/profiles/<name>.toml`, a plugin's
`profiles/`, `<workdir>/.cuse/profiles/` (may only narrow).

```toml
description = "Read the web and files; change nothing."
mode = "plan"
toolsets = ["core", "web", "files", "memory"]
effort = "medium"
[models]
driver = ["deepseek:deepseek-flash"]
[limits]
steps = 40
[sandbox]
shell = "on"
network = ["*.wikipedia.org"]
[mcp]
servers = []
[agents]
allowed = ["researcher"]
[hooks]
enabled = ["log"]
```

- `cuse --profile safe-research "goal"`, a picker on the new-task sheet, `/profile`.
- A profile sits below policy: locks and deny rules win, and a profile can never give more
  than the user's own settings allow (the same narrowing function as a project file, except
  for a user-level profile, which is the person's own and may set anything the user file
  could).
- **One reviewed unit:** the start event records the profile's name and SHA-256; the session
  header shows the name. Changing a profile file does not change a running session.
- Shipped: `safe-research` (above), `coding` (edits mode, files and sandboxed shell in the
  working folder, package registries on the network list), `desktop-operator` (ask mode,
  browser and native apps, no shell outside the sandbox), `benchmark` (what the bench sets
  today, so the bench reads a profile and stops setting fields by hand).

### As built, 20 Nov (Opus), W18
- `cuse/profiles.py`: `<home>/profiles/<name>.toml` (the person's own: sets mode, toolsets,
  effort, models, limits, sandbox.shell, memory) and `<workdir>/.cuse/profiles/` (only narrows,
  through `config.narrow`). Policy locks still apply after, in the gate.
- `cuse --profile NAME "goal"`, `cuse profiles`, and the app's task-start option `profile`
  (applied first, so the task's own choices override it). The session gets a `profile` event
  with name, SHA-256 and level; the file is read once at start.
- Shipped: `safe-research`, `coding`, `desktop-operator`, `benchmark`.
- Not done: `[agents] allowed` and `sandbox.network` are named
  in `info["later"]` and not applied (`[mcp] servers`, `[hooks] enabled`, `browser` and the picker: profiles-app.md, 8 Dec); `/profile` (UI); the
  bench reading `benchmark` instead of setting fields itself.

## 8. MCP, finished (P1)

Exists (`mcp.md`): stdio servers, tool allowlist, effects, timeouts, a clean environment,
start at run begin, kept for the process.

- **A boundary per server:** `sandbox = "on"` starts the server in the container with
  `read`, `write` and `network` of its own. Gate rules may name `mcp__<server>__<tool>`.
  A server from a project file needs trust (section 0); one from a plugin, section 6.
- **Pinning (the important one).** A tool's name, description and schema are text from
  outside. On first use the person approves the server; the SHA-256 of each tool's
  definition is stored. If a definition later changes (a server that turns hostile after
  approval), that tool is off until the person looks at the difference and says yes.
  Descriptions are cut to 1000 characters and shown to the model inside a marked block.
- **Discovery:** MCP tools are not in the first message; they are found with `tool_search`
  and `use_tools("mcp:<server>")`. `list_changed` re-reads the list, under pinning.
- **Transports:** stdio, and HTTP (streamable) with a key from the key store named by
  `key = "<name>"`. No token is written in `cuse.toml`.
- **Lifecycle:** started at first use, stopped after 10 idle minutes, restarted up to three
  times with a growing wait, then marked failed until the next run. State in `/mcp` and the
  app (running, idle, failed, why).
- **Output limits:** text cut to `result_chars`; at most two images, each resized; a result
  over the cut is saved to a file in the session folder and the model is told the path.
  Every result is content, never instruction.
- **Provenance in the log:** each MCP tool event stores server, tool, the definition's hash
  and the server's reported version.
- **Resources and prompts:** `mcp_read(server, uri)` (effect read); a server's prompts
  appear as commands the person can run, never ones the model can.
- **Scope:** a run profile lists the servers it enables; a sub-agent gets the servers its
  definition and its parent both allow.

### As built, 20 Nov (Opus), W20 part 1: pinning
- `mcp.digest` is the SHA-256 of a tool's name, description and schema as the server gave them.
  A server's first sight pins every allowed tool in `<home>/mcp-pins.json` (writing it into
  your own cuse.toml was the approval). Afterwards a tool whose digest changed, or a new tool on
  a pinned server, is held off (`Manager.held`); the run's log gets an `mcp` event naming them.
- `cuse mcp list` and `cuse mcp approve <server>` (shows each held definition, pins on a typed
  `y`; never from a run, a hook or --yes). `mcp-pins.json` is in the gate's list of files no run
  may change, and in .gitignore.
- Each MCP result's data carries `definition` (the digest) and `version`.
- Already true before: results over `result_chars` are saved to a file by the loop's cut.
- Not done: `sandbox = "on"` per server; HTTP transport with a key; stopping after 10 idle
  minutes and restarting up to three times; `list_changed`; `mcp_read` and prompts;
  `use_tools("mcp:<server>")` discovery; profiles and agent definitions naming servers.

### As built, 20 Nov (Opus), W20 part 2: the rest
- Lifecycle: a server unused for 10 minutes is stopped (a reaper thread, every 30 s) and started
  again on its next call; a server that dies gets three restarts a run (waits 1, 3, 9 s), then
  is off until the next run (`Manager.new_run`, called at each main run's start).
- HTTP: `[mcp.x] url = "https://..."`, `key = "<name>"` read from the app's key store and sent as
  a bearer token. http:// only for localhost. A `token` or a token-like header written in
  cuse.toml is refused.
- `mcp_read(server, uri)`: lists a server's resources (uri "") or reads one; effect read; offered
  when a server is connected. The server's reported name and version go with each result.
- Profiles `[mcp] servers = [...]` and agent definitions `mcp: [...]` keep only the named
  servers of what the run already has; neither can add one.
- `sandbox = "on"` for a server is **refused with a reason** and the server is not started: the
  sandbox takes a command's input whole and has no live two-way pipe yet. Project-file servers
  therefore stay off (they must run sandboxed).
- Not done: `list_changed` re-reading under pinning; a server's prompts as person-only
  commands; `use_tools("mcp:<server>")` discovery; the live state in the app.

## Done when

- 2: the property test passes; a project file that adds an allow, a hook or a server changes
  nothing; an invalid organization file stops runs with the line named; an approval prompt
  shows where its rule came from; `cuse policy explain` agrees with what the gate then does.
- 0, 3: a project hook does not run until trusted, runs after, and stops again when one
  character of it changes; no hook answer can produce a yes; the log chain detects an edit.
- 4, 5: a `reviewer` child cannot write though its parent can; a child's budget comes out of
  the parent's; overlapping claims are refused; cancel ends a child's processes; the board
  shows live state; a message between agents is never treated as the person's.
- 6: installing a plugin runs nothing; its hooks, servers and tools stay off until enabled;
  a changed file disables it; its tools run out of process in the sandbox.
- 7: the four profiles run; a profile cannot exceed a lock; the bench runs from `benchmark`
  with unchanged scores.
- 8: a server whose tool description changes after approval loses that tool until re-approved;
  an idle server stops; an oversized result goes to a file.
- Each part has a `docs/status/` file saying what was run and what was not.

## As built (17 Nov 2026): the core of section 2, by the lead

- `cuse/policy.py`: `Rule` (text, verdict, source, where), `Layers`, `read_org` (strict: unknown
  table, key or lock, or a wrong type, is a `PolicyError` naming file and line), `layers(config)`
  (organization and user rules), `apply_locks`, `provenance(decision)`, `org_path()` (never from
  the environment).
- `Decision` has `source`, `rule`, `where`. The gate's rule section reads the layers; the
  project's deny/ask and `/allow` are still read live from `config.extra_rules`. The `approval`
  log event stores the three fields. `Gate.can_always(decision)` is false for an organization or
  project ask; `remember("always")` then saves nothing.
- A broken organization file: every call is denied with the file and line. `toolsets_denied`
  is also refused in the gate, and `mode_max` is applied when a `Gate` is made, so both hold for
  a `Config` built by hand.
- `tests/harness/test_policy_layers.py`: 17 tests, with 300 random worlds for "a lower layer
  never widens" and "an organization deny or ask always holds".
- One thing the property test made plain: a rule on the kind `delete` does not cover a run
  deleting a file that same run created (the gate does not call that a delete). An
  administrator who wants every `del` asked writes a tool rule such as `shell_run(*del *)`.

Left for the Opus lead (W16): the schema module for `cuse.toml` and `cuse config check|schema`;
`cuse policy explain`; the trust store (section 0); the run refusing to start, with the reason,
when `layers.problem` is set (today each call is refused); the provenance line and the hidden
"Always" in the app's and the terminal's approval prompts (`policy.provenance`,
`gate.can_always`); locked settings greyed in Settings; the doctor check on the organization
file's permissions; `plugins_allowed`, `project_trust` and `remote` are read and validated but
nothing enforces them yet.

## As built (17 Nov 2026): the core of section 0, by the lead

- `cuse/trust.py`: `canonical` and `digest` (the parsed value with sorted keys, the kind mixed
  in), `place` (realpath, case folded), `status` (`trusted | new | changed | locked`), `grant`,
  `revoke`, `before` (the content trusted last time, to show a change), `commands` (every
  command line in full, for the prompt). A file that cannot be read trusts nothing.
- `config.load`: `[[hooks]]` and `[mcp.*]` of a project file are taken out before narrowing.
  Trusted content goes to `cfg.project_hooks` / `cfg.project_mcp`, **kept apart from**
  `cfg.hooks` / `cfg.mcp`: nothing runs them yet, and whoever does (W17, W20) must start them
  in the sandbox. The rest waits in `cfg.untrusted`; `config.untrusted_line` is the one line
  for run start. `project_trust = false`, or a broken organization file, trusts nothing.
- The gate's list of files no run may change now has `trust.toml`, `schedules.toml`,
  `plugins.lock` and the organization's policy file.
- `tests/harness/test_trust.py`: 10 tests.

Left for the Opus lead: the prompts that call `trust.grant` (the app, the terminal; never a
tool, a hook, `--yes`, a scheduled or a remote run), `cuse trust list|remove`, the Trust page,
saying `untrusted_line` at run start, and showing `before` beside the new content.


### As built, 20 Nov (Opus), W16 remainder part 1
- A run refuses to start when `policy.layers(config).problem` is set (`loop.run`, main agent): it
  ends `error` with the reason before any model call.
- `cuse policy explain`: every rule by verdict and layer with where it was written, then the locks.
- `cuse trust list` and `cuse trust remove <folder> [kind]`. Granting stays with the app's and the
  terminal's prompts only.
- Still left: the `cuse.toml` schema and `cuse config check|schema`; the provenance line and the
  hidden "Always" in approval prompts; locked settings greyed in Settings; the doctor check on the
  organization file's permissions; enforcing `plugins_allowed`, `project_trust`, `remote`; the
  trust prompts and the Trust page.

### As built, 20 Nov (Opus), W16 remainder part 2
- `cuse/schema.py` and `cuse config check [file]` / `cuse config schema`: a setting cuse does not
  read (a typo), a wrong type or a value outside its choices is named; the owner's real
  cuse.toml checks clean.
- `policy.org_writers()` and a `cuse doctor` row: anyone but administrators who can change the
  organization file is named.
- `project_trust` and `plugins_allowed` were already enforced in `trust.status`. `remote` has
  nothing to enforce: no remote access is built yet (mobile.md); it must be checked there first.
- Still left (UI): the provenance line and hidden "Always" in approval prompts, locked settings
  greyed in Settings, the trust prompts and the Trust page.

### As built, 20 Nov (Opus), W16 remainder part 3: the UI
- Approval prompts (app and terminal) carry `rule` (`policy.provenance`) and `always`
  (`Gate.can_always`). "Always" is not shown when it is false; the terminal also refuses its key
  then, and the app's digit keys follow each button's own number. No answer was added or
  pre-selected; the gate still ignores an "always" it would not save.
- `GET /api/state` carries `locks` (an unreadable organization file: security_auto, admin_helper
  and project_trust off). Settings › Permissions lists them under "Set by your organization" and
  greys modes beyond `mode_max`; providers outside `providers_allowed` are greyed; the new-task
  form greys `toolsets_denied` and the sign-ins tick under `security_auto = false`. No
  administrator tick exists in the app yet: when it is built it must read `locks.admin_helper`.
- Trust: the start event carries `untrusted` (kind, status, commands, content, `before` when
  changed, digest, folder) and `untrusted_line`; the task shows a card per kind with "Trust these"
  and "Keep them off". `POST /api/trust {folder, kind, digest}` grants only when the folder's
  project file still matches the digest shown (409 otherwise); `GET /api/trust` and
  `POST /api/trust/remove` back Settings › Trust. Nothing else grants.

## As built (20 Nov 2026): W21, section 5 (background tasks and the board)

- `cuse/tools/tasks.py`: `task_start` (background by default; `background=false` waits),
  `task_list`, `task_result`, `task_send`, `task_cancel`, and `report` for a child. Children
  are built by `agents.prepare`, the same code `delegate` uses, so scope rules are shared.
- Events in `<session>/tasks.jsonl`; `tasks.rows()` gives the latest row per task.
- Budget tree: a child gets `budget` or half of what is left of the starter's tokens and
  seconds, minus what running children hold (`Run.left`, in `family["left"]`). Nothing left:
  refused. Unspent budget returns because only running tasks hold it. 20 tasks a session.
- Claims: overlapping globs (same file, a folder and a file in it, or globs in one folder)
  against a running task are refused. The child is told which paths it may write.
- Messages: another agent's words reach the receiver as `(label, text)` in the inbox and are
  logged `from_person=False` with "another agent's words, not the person's"; the person's
  own message from the board goes in as their note.
- Cancel: the task's own stop event (the starter's stop and its end also set it); its run
  ends and closes what it started by id. State `cancelled`; the starter hears of every end.
- App: `GET /api/sessions/{sid}/tasks`, `POST .../tasks/{id}/cancel|message`, and live
  `{"type": "task"}` events. The board view itself is with the UI session.
- Not yet: `waiting` and the task's label on a child's approval (it is asked like the starter's),
  `isolate` worktrees, the terminal `/tasks`, a profile lowering the task limits.

## As built (20 Nov 2026): W22, section 6 (plugins)

- `cuse/plugins.py`; `cuse plugin add <folder|.zip> | list | enable <name> <hooks|mcp|tools> |
  disable | remove`. Install copies to `<home>/plugins/<name>/<version>/` and writes
  `plugins.lock` (SHA-256 of every file, already a protected harness file). Nothing is run;
  links, paths outside the plugin, zip-slip and manifests naming policy, rules or providers
  are refused.
- Each load re-hashes: a changed, missing or added file turns the whole plugin off and says
  which file (a line in `cfg.ignored`, shown at run start).
- `enable` shows exactly what will run and asks in the terminal; it is a trust entry
  `plugin:<name>@<version>:<cap>` over that content, so another version or another hooks file
  needs a new yes. Organization `plugins_allowed` is honoured.
- Enabled hooks join `cfg.hooks`; enabled servers join `cfg.mcp` as `<plugin>-<server>`; the
  plugin's `tools` server is entered with `sandbox = "on"`, which the MCP manager refuses
  until the sandbox has a live pipe: no plugin code runs in the harness process or outside it.
- Agents and profiles from an intact plugin load like a project's (project agent, narrowing
  profile).
- Not yet: skills and commands from plugins, fetching from git, `cuse plugin update` with a
  capability diff, signed plugins, the app's plugin page.
- Fixed on the way (20 Nov): trusted project hooks were stored but never loaded. Now
  `hooks.load` adds them as `project` hooks: kind `command` only, run in the sandbox in the
  working folder (never outside it; no sandbox, no run). A trusted project's MCP servers join
  in `mcp.entries_of` as `project-<name>` with `sandbox = "on"` forced, so they stay refused
  until the sandbox has a live pipe.

## As built (21 Nov 2026): gaps of W16, W17, W18 closed

- W16: reading anything in cuse's own program folder (`gate.SOURCE`, the repo or the install)
  outside the run's own folders and the interpreter is an `outside_read` ask, like the
  person's folders. The harness's own settings files keep their own rule.
- W17: `cuse hooks verify-log [file]` checks a log hook's chain (every log hook in cuse.toml
  when no file is named); exit 1 when a line was changed, removed or reordered.
- W18: the bench applies a profile (`--profile`, default `benchmark`, now `mode = "goal"`, what
  the bench always set), so each bench session records the profile's name and hash. The
  picker in the app is with the UI session.
- Also (21 Nov): `ask_user` takes `options` (2-6) and `multi`; a number answer becomes the
  option's words, own words are kept. The app gets them as buttons; the terminal as numbered lines.

## As built (21 Nov 2026): gaps of W19-W22 closed

- W19: `delegate` takes its budget from the parent's like a task (`agents.budget`: half of
  what is free, refused when nothing is). `memory: own` gives the child `remember` and
  `memory_rewrite` on `memory/agents/<name>.md` only. `isolate` (in a definition, or
  `isolate=true` on delegate/task_start) gives the child a git worktree at
  `<child session>/worktree` on branch `cuse/sub-<session>-<n>`; the branch stays for the
  person to merge; an isolated task's claims do not block others.
- W20: a server's `notifications/tools/list_changed` marks it stale; the loop lists it again
  at its next step and swaps its tools (changed or new definitions stay held by the pins).
  `use_tools("mcp:<server>")` offers one server's tools. Prompts: `cuse mcp prompts <server>`
  and `cuse mcp prompt <server> <name> key=value`, run by the person only, print the text.
- W21: a task child's approval reaches the person with "[task N (agent)]" in front, and the
  card is `waiting` while they decide. `/tasks` in the terminal. `[limits] tasks` (default
  20) is a limit a profile may lower.
- W22: an intact plugin's `skills` are offered (the person's own skill of the same name
  wins). `cuse plugin add|update <https git URL>`: shallow clone with hooks off, `.git`
  dropped, the commit recorded. `cuse plugin update` shows each capability as new, changed,
  removed or same, asks, and turns every capability off again.
- Still open: sandboxed MCP servers and plugin tools (the sandbox needs a live two-way pipe);
  plugin `commands` (cuse has no custom commands yet); signed plugins (with W14's signing);
  the app's live MCP state and plugins page (UI).

## As built (21 Nov 2026): sandboxed MCP servers and plugin tools run

The sandbox's `start(..., live=True)` keeps stdin open as `proc.stdin` and gives stderr its own
pipe (drained, dropped), so stdout carries only the server's JSON lines. `mcp._pipe_transport`
speaks MCP over those pipes. A server with `sandbox = "on"` (a trusted project's servers, and a
plugin's `tools`, always) runs in the AppContainer with no network, its own folder read-only
(RX), a temp folder of its own, and nothing else; checked live: it answered, and could not read
a file in a folder it was not given. No sandbox on the system: not started at all.
