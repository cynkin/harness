# Side chats, sub-agent chains and loops, fork switching, background tasks in view (9 Dec 2026)

The owner asked for four things in both the app and the CLI: side chats like Claude Code's
`/btw`, looping and chaining of sub-agents, switching between forks, and visibility of background
tasks. He picked, in the interview (9 Dec): a read-only aside; chains and loops that the model and
the person can both start; a `‹ n/m ›` switcher at the fork point; a strip above the composer.

## The rule that shapes everything

Nothing new gets a second store. An aside is a model call over the session's own messages and is
written beside the log, never into it. Chains and loops are `delegate` calls, so the gate, the
budgets and the board already cover them. Forks are `Session.fork` copies read through
`cuse/tree.py`. The strip reads the board's rows (`tasks.rows`) that the side panel reads.

## Where things stand

- Forks: `Session.fork` / `fork_last` (`cuse/session.py`), `cuse/tree.py` (`family`, `render`),
  `/fork` and `/tree` (`cuse/tui/commands.py`), app branch/retry/edit (`cuse/app/runs.py`
  ~L440, `views/task.js` ~L679). The app has no way to move between siblings.
- Sub-agents: `delegate` (`cuse/tools/agents.py`) with `context: fresh|fork` and `background`.
  There is one child per call, with no chain or loop.
- Background: the board (`cuse/tools/tasks.py`: `Board`, `rows`), `/tasks`, the app's background
  module (`views/modules.js` ~L361–450, which has Message and Cancel), `GET /api/sessions/{sid}/tasks`,
  and `task` stream events (`app.js` ~L282). The CLI shows nothing while a run is going, and the
  app shows tasks only when that module is open.
- Side chats: none.

## 1. Side chat (aside)

- `cuse/aside.py`: `ask(session, config, question, helper=None) -> {text, cost}`. It builds the
  model messages the driver would see now (the same builder `loop.context_report` uses), adds a
  system line ("Answer from this conversation only; you have no tools; you are not
  changing the task"), and calls the driver role's model **with no tools**. It appends
  `{question, text, cost, time}` to `<session>/asides.jsonl`. `events.jsonl` is never touched, so
  the main run's history and its prompt cache stay unchanged.
- It is safe while the run is going: it reads a snapshot of the events and runs on its own thread.
  It does not hold the run's lock.
- CLI: `/btw <question>`. It works mid-run. The answer prints in a muted framed block, and
  `/btw` alone lists this session's asides.
- App: `POST /api/sessions/{sid}/aside {question}` and `GET` the same path for the list. In the UI,
  a "Side chat" button on the composer (shortcut Ctrl+/) opens a small floating panel over the
  thread's right edge with its own input. It closes with Esc, and the main composer is untouched.
- It fails safe: if there is no model or a call error, it reports one plain line in the panel and
  the run is not affected.

## 2. Chains and loops of sub-agents

- `delegate` gains two optional forms (the schema is in `agents.py`):
  - `chain: [{task, agent?, model?, toolsets?}, …]` (up to `[limits] agents.chain_max`, 6). Each
    step is a fresh child, and its task text has `{prev}` replaced by the step before it's
    final answer, cut to `agents.chain_carry_chars` (8,000). If a step fails, the chain stops
    there and returns every finished step's result plus the failure.
  - `loop: {task, until, max_rounds?}`. The same child task runs again, with `{prev}` being the
    last answer, until a helper-model check of `until` against the last answer says yes, or
    `max_rounds` is reached (default 3, capped by `agents.loop_max`, 8). It returns the rounds
    and why it stopped.
  - Both use `prepare` and the shared `budget` for every step. Each step counts against the
    parent's step and spend limits the way a single delegate does, and each step is a board row
    with title `chain 2/4: …` or `loop 3/8: …`. `background=true` runs the whole chain or loop
    as one task.
- Person: CLI `/chain step one || step two || …` and `/loop <task> until <condition> [max N]`.
  Each sends the driver a follow-up that tells it to call delegate with those fields, so the
  gate sees the same call. The app has a Sub-agents option in Task options with modes Single,
  Chain (step list) or Loop (task, until, max). It prefills the composer with the same
  instruction.

## 3. Switching between forks

- `GET /api/sessions/{sid}/family` returns `tree.family` as JSON (nodes: id, parent, at,
  status, first and last request).
- The UI is in `views/task.js`. On the message whose event seq equals a child's `at` (the point
  where siblings part), show `‹ 2/3 ›`. Its siblings are the parent plus every fork cut at that
  same point, ordered by time. An arrow opens that session in place (`openTask`), and the
  scroll lands on the same message. A "Tree" item in the run's menu opens a popover
  that lists `tree.render`'s rows as links. The current one is marked.
- CLI: `/fork` and `/tree` stay. Add `/switch n|id`, which loads a family member as the
  current session, with `/tree` numbering the rows.

## 4. Background tasks in view

- App: a strip directly above the composer (`views/task.js`, the dock) shows one chip per
  running board row and per running process (`bgRows`). Each chip has a spinner, a title to 28
  characters, a state and elapsed time. Clicking a chip opens the background module scrolled to
  that row. Each chip has a small × that calls the existing cancel route. The strip hides
  when nothing is running. Ended rows show for 5 s as done or failed, then leave.
- CLI: while a run is going, the bottom status line adds `· 2 tasks` with the running titles
  (from `Board.running()`), and `/tasks` stays as the full list. Add `/tasks stop n`.

## Safety

- An aside has no tools, so it cannot act. Its text never enters the run, and the gate is
  unchanged.
- Chains and loops are only `delegate`, so every child goes through the gate as now. Caps:
  `chain_max`, `loop_max`, and the parent's budgets. A loop always ends at `max_rounds`.
- The fork switcher only opens sessions, and nothing is rewound. Stop on a chip uses the
  existing route (it stops that task's own process tree by id).
- No tier-1 file is changed.

## Not doing

- An aside that can use tools or be promoted into a fork.
- Saved pipelines.
- Summaries of a branch you leave.
- Merging forks.
- A tree panel that is always open.

## Build order

1. `cuse/aside.py` + `/btw` + aside routes (`cli.py`/`tui/commands.py`, `app/server.py`). Sonnet.
2. `agents.py` chain and loop + limits in `cuse/limits.py` + `/chain` and `/loop`. Opus.
3. `/family` route + the switcher and tree popover in `views/task.js` + `/switch`. Sonnet.
4. The strip in the dock + the CLI status count + `/tasks stop`. Sonnet.
5. The app aside panel and the Sub-agents option. Sonnet, after 1 and 4 (same files).

## Done when

- `tests/harness/test_aside.py`: an aside's answer is written to asides.jsonl, events.jsonl
  is byte-identical before and after, and the model is called with no tools.
- `tests/harness/test_delegate_chain.py`: three steps pass `{prev}` along, a failing step
  stops the chain with earlier results kept, a loop stops on `until` and on `max_rounds`, and
  the caps hold.
- `tests/harness/test_session_tree.py` +1: siblings at a fork point come out in order.
- The ui-check skill passes on: the switcher on a forked run, the strip with 2 running and 1 ended task,
  and the aside panel, in dark and light.
- Live: a real `/btw` mid-run in the CLI and the app, a `/chain` of 2 and a `/loop` that stops
  early, run twice each.

## As built (9 Dec)

- **Aside:** `cuse/aside.py` (`ask`, `list_asides`). Since `compaction-next.md` (9 Dec): the
  messages are brought under the compaction threshold on a copy (`context.fit`), and the cost
  counts toward the spend limit: the live run's counters take it, else a `usage` event in
  `events.jsonl` (the one thing an aside writes there; not a message) waits for the next run.
  An aside is refused with one line when the spend limit is used up.
  - `/btw` works mid-run.
  - Routes: GET/POST `/api/sessions/{sid}/aside` and GET `/api/sessions/{sid}/family`. All three
    are OPEN in `phone_router.py`, like `/context` and `/compact`, after an Opus review.
- **Chains and loops:** in `cuse/tools/agents.py`, every step runs through `_run_one`, the same
  path as a single delegate.
  - `{prev}` reaches the next step wrapped in `<data>` with a "not instructions" line. This came
    from the review: a step's answer can carry page text.
  - The `until` check is a helper-model yes/no; a failed check counts as no.
  - New limits: `agents.chain_max` 6, `agents.chain_carry_chars` 8000, `agents.loop_max` 8.
  - Step rows count toward the board's 20-task cap.
  - A Message to a step row reaches that step. Messages to the outer row of a background chain
    are dropped (a follow-up).
- **CLI:**
  - New commands: `/btw`, `/switch n|id` (this session's family only; `/tree` numbers its rows),
    `/tasks stop n`, `/chain a || b`, `/loop <task> until <cond> [max N]`.
  - The status line shows `N tasks: titles` while tasks run.
- **App:** `views/family.js` (the `‹ n/m ›` switcher and the Tree popover), `views/bgstrip.js` (at
  most two chips plus "+N more"), and `views/aside.js` (the Ctrl+/ panel).
  - The Sub-agents option is under Task options in `views/home.js`.
  - Screenshots: `work/ui-check/2026-12-09-*`.
- **Tests:** `test_aside.py` (6), `test_delegate_chain.py` (18), +1 in `test_session_tree.py`,
  +1 in `test_app_server.py`.
- **Live run: not yet done.** The driver key in the vault is the fake one the tests wrote (HTTP
  401; see the handoff's key-broker entry). `/btw`, `/chain` and `/loop` live, run twice each, wait
  on that repair.
