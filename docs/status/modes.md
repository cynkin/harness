# Sessions and modes (W5, 16 Nov)

Built: `cuse -c`, `cuse --fork <id>`, `/fork` (F7); mode `edits` and `/allow <rule>` (F9); the
project file `<workdir>/.cuse/cuse.toml` that may only narrow (F10); four small items (refusal of
an unasked change, goal secret masked in the log, `web_fetch` helper tokens counted, the doctor's
home-folder finding on a one-account PC). Design: `docs/designs/harness.md` "The gate" 5,
`docs/designs/parity.md` "Built 16 Nov".

Strictness order of the modes, strictest first: `plan`, `ask`, `edits`, `goal` (`config.MODES`).

## Tested

- `tests/harness/test_modes.py` (36): `edits` allows a create, edit, overwrite (backed up) and a
  move inside the working folder; asks a delete, a move out, a write outside; keeps `.env` files
  and the harness's settings hard-denied; gives shell commands, other kinds and a tool that does
  not say where it writes exactly the `ask` verdict. `/allow` allows what it names, never the
  kinds purchase, credentials, secret, account, system (as a kind, a tool name or `*`), never a
  hard deny, never a click the checker judges, and is never saved to policy.toml. Project file:
  narrows mode, tool sets, limits, memory, adds deny/ask rules; `mode = "goal"`, a new tool set,
  a raised limit, `[harness] allow`, `[[hooks]]` and `[mcp.x]` are ignored and named in one line;
  that line is logged once at run start.
- `tests/harness/test_sessions_cli.py` (9): newest session of a folder, `fork_last`, `ended`,
  `-c` with and without a request, no session here, `--fork`, `/fork`, the start event's workdir.
- `tests/harness/test_small_items.py` (10): items (a) to (d).
- Whole harness suite: see the report of this job.

## Live

One run, deepseek-flash, in a scratch folder: `--plain --mode edits --toolsets files`, goal
"create a.txt with the word one, then change it to two": DONE (check: yes), 6 steps, 9 s, 20.0k
tokens, $0.0018, no approval asked, file ends "two". Note: the edit was of a file the run had
created, which `ask` mode also allows unasked; the overwrite of a file that was already there is
covered by the unit tests only.

## Not done

- The app: `cuse/app/runs.py` (validates `mode` against ask/goal/plan) and `cuse/app/store.py`
  (`MODES`) still refuse `edits`, so the new choice in the run sheet and Settings is refused by
  the server until they take `config.MODES`. `inspector.js` and `run.js` name only three modes.
  The app does not read the project file (it would need `config.load(workdir=...)` in runs.py).
- `/allow` exists only in the terminal; the app has no equivalent.
- `approve.py` still says "take another way or ask_user" after a "no" to an unasked change; the
  loop replaces it (`prompts.UNASKED_REFUSED`). It belongs in `approve.decide`.
- `browser_fill_form` fields carrying a goal secret are not masked (only a `text` argument is).
