# Session tree and HTML export (7 Dec 2026)

From `internal notes` §5, gap 4 (pi: `/tree`, `/fork`, `/clone`, a summary of a branch you
leave, `/export` to HTML, `/share`). pi is read as a reference only.

## What cuse has

- **Branching, as copies.** `Session.fork(seq)` copies a session's log up to an event into a new
  session and appends `fork {source, at}`; `cuse --fork ID`, `/fork [n|id]`, and `/rewind n`
  (which also puts files back) use it. The original is never changed. So branches exist; what
  is missing is seeing them.
- No export: a session is `events.jsonl`, read by the app and the terminal only.

## What this adds

1. **The family of a session.** `cuse/tree.py`: `family(root, id)` scans `runs/sessions/*/
   events.jsonl` for `fork` events (each file's text is searched for the marker before it is
   parsed) and returns the tree that holds `id`: from its oldest ancestor down, each node with
   its id, where it was cut from its parent (`at`, the event number), its status (the last
   `end`), its first request and its last request, and its cost.
   - `cuse tree [ID]` and `/tree` in the terminal print it as an indented list, the current
     session marked. Without an id: the newest session of the working folder.
2. **HTML export.** `cuse/export.py`: `html(session) -> str`, one self-contained page (inline CSS,
   no script, no outside link), in the order of the log: the request, each reply's text, each
   tool call with its arguments, its result (cut to `[limits] export.result_chars`, 4,000; the
   full text is in the session folder), reminders and the harness's lines as quiet rows, then
   the end (status, answer, steps, seconds, cost). All text is escaped.
   - **What it never writes:** the log's own masking stays (secrets the person gave are `•••`
     in the log already), and `held` values are never read. Images are left out (the log
     describes them).
   - `cuse export ID [--out FILE]` (default `<session>/session.html`) and `/export` in the
     terminal, which writes the current session's and prints the path.
3. **Not in this step:** a summary of the branch left behind (it costs a model call; pi makes
   one), `/share` to a link (an upload: the person's call), and a tree view in the app.

## Done when

- `tests/harness/test_session_tree.py`: a session forked twice, one fork forked again, gives
  one tree with the right parents, cut points and statuses, from any member; an unrelated
  session is not in it.
- `tests/harness/test_export.py`: the page holds the request, a tool call and its result, and
  the end; `<script>` in a result comes out escaped; a long result is cut with the path named;
  a `•••` in the log stays `•••`.
- Live: `cuse tree` and `cuse export` on real sessions on this PC (one with forks from
  `/rewind`), and the page opened in a browser.

## As built (7 Dec)

- `cuse/tree.py` (`family`, `render`), `cuse/export.py` (`html`, `write`); `cuse tree [id]`,
  `cuse export [id] [--out FILE]`, `/tree`, `/export`; `[limits] export.result_chars` (4,000).
- Tests: `tests/harness/test_session_tree.py` (4).
- Live (7 Dec): `cuse --fork` of a real session with a follow-up; `cuse tree` showed the parent
  and the fork "from event 50", each with status and cost; `cuse export` of the fork opened in
  the browser pane with the request, plan, tool calls and results.
