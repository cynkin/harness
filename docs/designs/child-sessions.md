# Delegated work is its own conversation

Extends `docs/designs/platform.md` sections 4 and 5 (sub-agents, the task board) and
`harness.md` "Sub-agents". Until 23 Nov a child ran in `<parent session>/sub/<n>/`, which the app
never listed. From now on each child the agent starts with `delegate` or `task_start` is an
ordinary session next to its parent.

## What changes

- `agents.prepare` makes the child with `Session.new(task, root=<the parent's sessions folder>,
  workdir=<the parent's working folder>, parent=<parent id>, parent_n=<n>, kind="delegate"|"task",
  agent=<definition name or "">)`. Same workdir: it groups under the same workspace in the
  sidebar. With `isolate`, the worktree goes in the child's own folder and the start event still
  names the parent's workdir (the workspace); a `worktree` event names the worktree.
- A forked child (`delegate` with `context: "fork"`, cache-forks.md B2) is a `Session.fork` of the
  parent's log up to the reply that forked it; its copied start event gains `parent`, `parent_n`
  and `kind="fork"`, and a `fork` event marks where the copy ends. Its task is a `user` event with
  `fork_task: true` and `from_person: false`. The app shows the copied part collapsed.
- The parent's log gets `{"type": "child", "session": <child id>, "n", "goal", "kind"}` the
  moment the child is made, before it runs, so the parent's view can link to it at once.
- `n` still counts children within the run (`delegate_count`); branch names stay
  `cuse/sub-<parent id>-<n>`.
- The tool results (`delegate` data, board rows) carry `session`: the child's folder, and
  `session_id`: its id.
- The app: `Runs.summary` adds `parent` (id or None) and `children` (ids, in order). A child
  with no end event while its parent runs here is `running`. A child can be opened, read and
  continued (follow_up) like any session; a continued child runs at depth 0 with the person's
  settings, since the person is now the one asking.
- Skills are never proposed from a child (it has a `parent`).
- Old sessions with `sub/` folders still load; nothing migrates them.

## Done when

- `tests/test_child_sessions.py`: a delegate makes a top-level session with `parent`, the
  parent's log has a `child` event naming it, the summary has `parent`/`children`, a task-board
  child is the same, and the app lists both. A child being continued (follow_up) is checked in the live run.
- Live: a goal that delegates two pieces; both show in `GET /api/sessions` (and the sidebar)
  under the parent's workspace, each linking to the parent and the parent to both.

## As built, 23 Nov

Live (deepseek, `--mode edits --toolsets web,agents,files`): "Use two sub-agents with delegate ...
Python stable from python.org, Node LTS from nodejs.org, write versions.txt". The run took 4 steps,
39 s and $0.03. `Runs.list()` (what `GET /api/sessions` returns) showed the parent with
`children` set to both ids, and each child `done` with `parent` set to the parent, all three in
the same workdir. A child continued through `Runs.follow_up` ran its new request, ended done and
verified, and kept its `parent`. `cuse --resume <child> "text"` re-runs the child's own goal
instead of taking the new text; that is how `--resume` works for every session, not specific to
children.
The UI draws the links from `parent` and `children` (the UI session's work).
