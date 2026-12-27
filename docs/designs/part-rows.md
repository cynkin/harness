# Part rows of compare-four, round 1: undo of new files and redo, a stdio RPC mode, a timeline (7 Dec 2026)

## 1. Undo removes new files; redo

**What there is.** `cuse/undo.py` copies the files a change will overwrite (`back_up`) and
`undo` puts them back. A file the change *created* is not recorded, so undo leaves it (Known
issues). There is no redo.

**What this adds.**
- `back_up` records a path that does not exist yet under `created` in `change.json`. A change
  with only new files still gets a record.
- `undo` first saves the current state of every file it is about to touch into `<change>/redo/`,
  covering both the files it puts back and the created files. It then puts the kept copies
  back and moves each created file into `<change>/redo/`. It never deletes outright: a created
  file is moved, so it can come back. A created path that is now a folder, or bigger than
  `undo.max_bytes`, is left where it is and listed.
- `redo(session_dir, n=None)` puts back what the latest undone change's `redo/` holds and
  clears its `undone` mark. A change that was never undone cannot be redone.
- `cuse undo --redo` and `/redo` in the terminal. `/undo` reports the new files it removed.

## 2. A stdio RPC mode (pi's RPC mode)

`cuse rpc`: JSON lines in on stdin and out on stdout, so another program can drive cuse
without the app's HTTP server. Requests are `{"id", "method", "params"}`. Each reply is
`{"id", "result"}` or `{"id", "error"}`, and events arrive as `{"event": {...}}` lines.

Methods:
- `run {goal, mode?, workdir?}`: starts a run on a thread and returns `{session}`. Each
  session event is then streamed as an `event` line.
- `message {session, text, now?}`: a note, the same as the app's message route.
- `answer {session, id, answer}`: answers an approval or a question. The run's approver sends
  `{"event": {"type": "request", "id", "kind", ...}}` and waits for this.
- `stop {session}`.
- `sessions`.

Behaviour:
- The gate, the approver and every limit are the same as in the terminal. Nothing is approved
  without an `answer`.
- Approvals wait `approval_seconds`; no answer is a no.
- stdout carries only protocol lines; the run's own printing goes to stderr.

## 3. A timeline of tool calls and their timing

`cuse export` (session-tree.md) gains a **Timeline** section. It shows each model call and tool
call as a bar on one time axis, with the start offset, the duration, the name and whether it
succeeded, plus the totals per tool. It is plain HTML and CSS in the exported page, with no
script. `cuse timeline <session>` prints the same as text. This is the minimal UI: no app
view.

## Done when

- `tests/harness/test_undo_redo.py`, `test_rpc_mode.py` and `test_timeline.py` pass, with no
  network (the RPC test drives a scripted driver through `cuse.rpc.serve` with in-memory
  streams).
- Live: undo and redo of a file a run created; one `cuse rpc` run from a small script; one
  exported timeline opened.

## 4. A whole-file diff in the app's Changes (added 7 Dec 2026, compare-four row 96)

The Changes diff sheet (`modules.js` `openDiff`) already showed an edit's own lines. A file
changed by a command or a whole-file write showed only "their lines are not kept". Now, when
that note shows and the file existed before, the sheet asks
`GET /api/sessions/{sid}/diff?path=...` (`undo.diff`). That diffs the copy kept before the
session first changed the file against the file now, as a unified diff, and shows it as one
hunk, "Since change N, the whole file". It says so instead of showing lines when the file is
binary, bigger than `files.diff_bytes` (Settings, default 2 MiB), unchanged or gone. With no
kept copy the route answers 404 and the note stays. The route is open on the phone, like
`/file`.

Done when: `tests/harness/test_change_diff.py` passes; live, the route returns the diff of a
kept copy and 404 without one (done 7 Dec in an isolated home).
