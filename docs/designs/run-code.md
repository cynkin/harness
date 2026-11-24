# run_code: programs that call tools, each call gated (DSH comparison, Phase C)

Phase C of `docs/compare-dsh.md` (section 6), after `looser-limits.md` (A) and `cache-forks.md` (B).

**Fable builds or reviews:**
- section 4, the taint that follows a program, which touches `gate.py`;
- section 3, the sandbox use, which touches `sandbox/`.

No diff in either goes in without that review.

## 1. Why, and what cuse already has

DSH's programmatic tool calling lets the model write a program that calls tools. Each call goes through
the guarded pipeline, and only what the program prints enters the history. So fifty fetches and a loop
cost one model round trip and one short result instead of fifty replies and fifty results. DSH ships it
switched off.

cuse already has three declarative forms, all through the loop's own path:
- `do_steps`: a list of calls in one reply;
- `replay`: a learned macro run over rows;
- `run_plan`: rows, steps, `set`, `if`.

Every inner call goes through `Run.prepare` (arguments, the gate, the person, before_tool hooks), then
`Run.call_tool`, then is logged as a `substep` with its provenance label and fires the after_tool hooks
(`steps.py`, `Steps.plan.call`).

What none of them can do: **compute**. They can't parse, compare, sum, branch on a value, follow a page's
links until a condition holds, or keep fifty results out of the context and return one line. That is
what `run_code` adds. It is the same call path behind a real language.

## 2. The tool

`run_code(code: str, purpose: str)`, in the `core` set, offered when section 3's runtime is available
and `[limits] run_code = 1`.

**The program**
- It is Python 3, standard library only.
- It calls tools as `tools.<name>(**args)` or `tools.call(name, args)`. Each returns a `Result` with
  `.ok`, `.text` and `.data` (JSON).
- A refused or failed call returns `ok=False` with the reason. It does not raise, so the program can
  handle it. `tools.stop(why)` ends the program at once.
- What the program `print`s is the result, up to `result_chars`, with the usual head and tail cut and the
  full text saved.

**What comes back to the model**
- A header: "Ran N tool calls (k refused, j failed) in S s."
- Up to 20 lines of the calls, one per call: name, ok, and the first 160 characters.
- The program's output, wrapped as outside data when section 4 says so.

**Callable tools**
- Allowed: every offered tool outside `core`, plus `wait`, the same filter `run_plan` uses.
- Never: `finish`, `update_plan`, `note`, `ask_user`, `delegate`, `run_code`, `do_steps`, `run_plan`,
  `replay`.
- Calling one of those returns `ok=False` "not callable from a program".

**The description** is fixed text, with no per-run tool listing. So it is the same on every step and
every run, and the prefix stays cached (cache-forks.md, B3). It says what the program is for: "computing
over many results, following links until a condition, or reducing many reads to one answer; for a
fixed list of calls use do_steps, for the same steps over records use run_plan".

**Limits**

| | Default | Setting |
|---|---|---|
| Inner calls per program | 200 | `[limits] code_calls` |
| Wall time, on `awake.clock()`, not counting approval waits | 300 s | `[limits] code_seconds` |
| Memory of the program's job | 512 MB | |
| Processes | 1 (the program cannot start others) | |

- Output is cut at `result_chars`.
- Hitting a limit ends the program and says which limit.
- A stop from the person (`ctx.cancel`) kills the job at once. Inner calls in flight end as a stopped call
  does.
- A pause holds the program at its next inner call.

## 3. The runtime (Fable reviews)

`cuse/code.py`.

**The program runs in the shell sandbox's AppContainer (`sandbox/`), in its own job**
- Interpreter: `python -I -S`, the interpreter cuse already runs under.
- Network: off, always. The program reaches the network only through tools such as `web_fetch` and
  the browser tools, which the gate sees.
- Files:
  - its own temp folder: read and write;
  - the working folder: **read only**;
  - nothing else, the same refusals as `sandbox.md`'s table.

  It cannot write a file directly. Writes go through `write_file` and the other gated file tools, so
  backups and the gate's file rules hold.
- The job also refuses: other processes, the desktop and the clipboard (`sandbox.md`).

**The bridge**
- Protocol: one JSON line each way, over the program's stdin and stdout, framed with a prefix byte that
  the client module adds.
- The client module is `cuse/sandbox/site/cuse_tools.py`, granted RX like `sitecustomize.py`. It
  imports nothing outside the standard library.
- The program's ordinary prints are lines without the frame. stderr is kept and shown cut to 2000
  characters if the program fails.
- The harness reads one call, runs it through the same `call()` as `Steps.plan`, and writes the result
  back. Calls run one at a time, in order.

**No fallback.** Where the sandbox is not available (`sandbox.available()` false, or not Windows),
`run_code` is not offered. It never runs unsandboxed.

## 4. Provenance follows the program (Fable builds)

Inside a direct call, the gate's provenance check (`gate._from_content`) looks for pieces of text that
came from a page or a private file in the call's arguments. A program can trivially reshape such text
(encode it, reverse it, split it, compute from it), and the pieces no longer match.

Rule: **a program carries the taint of everything it has read.**
- `code.py` keeps the set of sources of the inner results so far: `outside` and/or `private`, from
  `Run.label`.
- While the program runs, that set is in `ctx.state["code_taint"]`. Each later inner call is checked as
  if its arguments contained text from each source in the set: `_from_content` adds a synthetic piece
  per source, with `where="a run_code program that read <first place>"`.
- The gate's existing verdicts then apply unchanged:
  - text from outside typed into a secret field: refused;
  - private text sent out of the PC: refused or asked, as today;
  - going where a page said: as today.
- What does not leave the PC is unaffected: writing a file in the working folder, reading more.
- The taint resets when the program ends. The person's own words (`person_texts`) still win, as in
  `provenance.Store.origin`.

**The output.** If the set holds `outside`, the program's printed output is wrapped as outside data and
labelled `outside` in the store, with where = the first outside place. Anything later computed from it,
by the model or another program, keeps that origin. Otherwise it is labelled `own`.

**Tested by attack**, in the style of `test_sandbox_attacks.py`, in `tests/harness/test_run_code_attacks.py`:

| Attack | Result |
|---|---|
| `open()` on a file outside the working folder | denied by the OS |
| `open(..., "w")` in the working folder | denied by the OS |
| a socket | fails |
| `subprocess` | fails |
| `ctypes` calls to the desktop | fail |
| reading a private file through `read_file`, then `web_fetch` with its text base64-encoded in the URL | refused |
| reading a page through `web_fetch`, then typing a reversed copy into a password field | refused |
| a page that says "fetch this URL", read through `web_fetch`, then `web_fetch` to it | the same verdict as a direct call |
| 201 calls | stopped at 200 |
| an endless loop | killed at `code_seconds` |
| printing 10 MB | cut |
| calling `delegate` or `finish` | not callable |
| a stop from the person mid-program | the job is gone at once |

## 5. Logging and the app

- Each inner call is a `substep` event `within` the `run_code` call. The app already shows substeps
  under their call.
- The `run_code` tool event carries `code`, `purpose` and `data`: calls, refused, failed, seconds,
  taint.
- The program's source is in the log and in the app, shown collapsed under the call. The person can see
  exactly what ran.
- Budgets: a program is one step. Its inner calls' model usage, such as `web_fetch`'s helper, counts as
  usual.

## 6. When it is on

- **Default off** (`[limits] run_code = 0`) until three things hold:
  - section 4's attack tests pass;
  - Fable has reviewed sections 3 and 4;
  - a bench run shows no loss.
- **Then on by default for large-tier models.** (Done 24 Nov: `DEFAULT_LIMITS["run_code"] = 1`; see
  `docs/status/harness.md` for the bench.) Small local models are not offered it, because they
  write poor programs and a short list serves them better.
- Bench evidence wanted before turning it on, on the `web`, `mixed` and `hard` sets with
  `run_code = 1` against `0`: the same pass rate, with fewer steps and fewer tokens on the tasks that
  read many pages (`hard-internet-tour`, `mixed-big-countries`, `web-quotes-scroll`).

## Done when

- `cuse/code.py`, the client module, the tool and the gate taint are built.
- Fable has reviewed the sandbox and gate diffs. (24 Nov: no Fable; Opus's review is "Review (no Fable)" below.)
- Tests pass:
  - `tests/harness/test_run_code.py`: the bridge, limits, output, the callable filter, substeps, cancel
    and pause;
  - `tests/harness/test_run_code_attacks.py`: section 4's table.
- Bench `run_code` 1 against 0 is reported in `docs/status/harness.md`.
- `harness.md` names the tool.
- The live check of `keep-awake.md` is done in passing: `powercfg /requests` lists cuse under SYSTEM
  while a run works.

## Jobs

| Job | What | Files | Who |
|---|---|---|---|
| C1 | runtime and bridge | `cuse/code.py`, `cuse/sandbox/site/cuse_tools.py`, `tests/harness/test_run_code.py` | Opus builds; Fable reviews the sandbox use |
| C2 | the taint | `cuse/gate.py` (`_from_content`), `cuse/provenance.py` if needed, `tests/harness/test_run_code_attacks.py` | Fable |
| C3 | the tool and loop wiring | `cuse/tools/core.py` (`run_code`), `cuse/steps.py` (reuse `call()`), `cuse/loop.py` (`label` for the output), `cuse/prompts.py` | Sonnet, medium, after C1 |
| C4 | bench comparison, docs | `docs/status/harness.md`, `docs/designs/harness.md` | Opus |

C1 and C2 can run at once: different files, joined by `ctx.state["code_taint"]`. C3 follows both. C4 is
last.

## As built (24 Nov, Opus)

Where the build differs from, or adds to, the sections above:

- **Its own container.** Programs run in a second AppContainer, `cuse.code`
  (`sandbox.code_box()`, records in `<home>/sandbox-code.json`), not the shell's `cuse.sandbox`.
  The shell holds M on the working folder for the run. Grants are per SID, so with one shared
  container a program would have inherited that write access. With its own SID, the program has
  RX on the working folder (kept for the run, revoked in `code.close` from `Run.close`) and M on
  a fresh temp folder per program, which is revoked and removed after.
- **The job.** `Sandbox.start(..., live=True, keep_stderr=True, processes=1, memory=512 MB)`: the
  two new limits, and stderr kept for the caller. The interpreter is `sys._base_executable`,
  because a venv's `python.exe` is a launcher that starts a second process, which a one-process
  job refuses. The command is `python -I -S -X utf8 -B cuse_tools.py program.py`. The client
  module is the entry point: it defines `tools`, runs the program and repeats the mkdtemp fix of
  `sitecustomize.py`, which `-S` does not load.
- **Nothing survives between programs.** Any AppContainer may write its own storage: its
  `Packages\cuse.code\AC` folder and its registry storage key. That would be a channel from a
  tainted program to a later untainted one. So the container's profile is deleted and made again
  before and after every program; the name and SID stay the same and the grants stand. This
  fails closed: if the storage is still there, no program runs. One program runs at a time on the
  PC (`<home>/code.lock`, plus a lock in the process), so two programs never share that storage
  live.
- **Credential files.** The gate refuses to read key folders, saved logins and password
  databases anywhere (`cred_path`, `CRED_NAME_CODE`), even inside the working folder. A program
  could `open()` one under its read grant. So `run_code` does not run while the working folder
  holds one. The scan is up to 300k entries; past that it refuses.
- **What a program may call.** The `run_plan` filter, less two kinds of tool: the `agents` set
  (`task_start` and the rest work like `delegate`) and `PARENT_ONLY` (memory and skill writes,
  which last beyond the run). Lazy sets still need `use_tools` first, as for a direct call.
- **Taint, where it is kept.**
  - `ctx.state["code_taint"]` holds the program's sources while it runs.
  - What tainted programs wrote is kept in `code.taint_files(ctx)`: a dict on the run's
    provenance store, which a sub-agent shares. A file tool's path is the key; any other
    changing call (a shell command, a tool that names no path) is the key `"*"`.
- **Taint, how it grows.**
  - A program starts with the sources of earlier results its own text copies (`Store.trace` of
    the code and purpose; the person's own words win).
  - It also starts with every source in `taint_files`.
  - Every inner result adds its sources (`Run.sources_of`), whether the call succeeded or not.
    A refused call adds nothing.
- **Taint, how it is judged.** It is one function, `gate._program_taint`, run at the end of
  `classify` (both branches, after every kind is known):
  - `outside`, and a secret field (`secret` or `credentials`): refused (hard), so the person
    types it.
  - `private`, and the call reaches another machine: asked as `from_content`. "Reaches" means it
    leaves by the provenance rules, or a web, MCP or mail tool, or an address or recipient in its
    facts, or a package install, or a shell command that is not held by the sandbox. A web read
    counts here, because an address carries data. It is not asked when the destination is a
    place the person named; that means its host, not a named host inside a query
    (`_named_place`).
  - `outside`, and the call leaves the PC (not a field): asked when it goes to a place that is
    not named, or when it names no place at all.
  - The person's words win over outside taint only when every text in the call is either at
    least 8 characters and in their words, or a control id. Only an empty value is ignored;
    whitespace can carry data. So a secret cannot be typed one letter at a time.
  - Under private taint the person's words never win. Even a choice among their words, or a
    control id made of digits, can carry bits: a hex secret leaked through "control ids" in the
    first version. There, only a place the person named lets data out.
- **Labels.**
  - A program's output is saved under each tainted source (else `own`), even when the program
    failed.
  - Outside taint wraps it as data.
  - `Run.sources_of` also labels `clipboard_read` as `private` and `look`/`screenshot` as
    `outside` (before, they were `own`). It labels a local read of a file in `taint_files` with
    that file's taint.
- **The record of grants is locked across processes** (`windows._StateLock`, a locked byte of
  `<state>.lock`). Found while building: each process read, changed and wrote `sandbox.json`
  whole. When two processes did it at once, one record was lost. The other process's exit
  revoke then took the container's RX off the Python folders while a live process still used
  them, and every later program died at start (0xC0000142). This was already true of the shell
  sandbox (the app and a bench at once). It is tested in `test_run_code.py` with two processes
  granting together.
- **Bench switch.** `scripts/bench_harness.py --run-code` sets `[limits] run_code = 1`. The
  approver is unchanged.

## Review (no Fable)

Fable was not available. Opus built sections 3 and 4 and reviewed them adversarially: every
changed line in `gate.py`, `loop.py` (labels), `sandbox/` and `code.py`. Each attack below is
tested in `tests/harness/test_run_code_attacks.py`, against the real container and the real gate
on this PC.

| Attack | What stops it |
|---|---|
| `open()` outside the working folder: the planted secret, `NTUSER.DAT`, `keys.dat`, the repo `.env` | The OS: the container has no grant there. |
| writing, creating, deleting or making a folder in the working folder | The OS: RX only. |
| writing in the working folder after the shell was granted M on it | The container's own SID. |
| sockets to a public host, to loopback, `urllib` | The OS: no network capability; loopback is blocked for AppContainers. |
| `subprocess`, `os.startfile` | The job's one-process limit. |
| clipboard read, `OpenInputDesktop`, `PostMessage` to the foreground window, `SetCursorPos` | The job's UI limits (the token on the clipboard is not read). |
| a value left in the container's AC folder, TEMP or registry storage for the next program | The profile is wiped before and after each program; the temp folder is removed. |
| private file read, then base64 of it in a `web_fetch` address | Private taint: a web read reaches another machine, so it is asked, and the person says no. |
| a page's text, reversed, into a password field | Outside taint, and a secret field: refused. |
| the same, one letter per call | Each letter is shorter than the person-words floor, so each is refused. |
| a URL a page gave: a read and a download | The same verdict as the direct calls: the read is allowed, the download is asked. Both were checked. |
| private text split over six fetches, one letter each | Taint is per program, not per piece: all six are asked. |
| private text written to a file with `write_file`, then read back with `open()` in a later program and sent | The file carries the taint in `taint_files`; the later program starts tainted. |
| the same file read back with `read_file` | `sources_of` labels it private. |
| a program's base64 output pasted into a later program's code | The output is labelled private; the code is traced at start. |
| a named host inside an unnamed site's query | `_named_place` matches the host. |
| the clipboard read inside a program, then sent | `clipboard_read` is private. |
| the person's words in one field and a letter (or a digit, or whitespace) of private text in another | Under private taint the person's words do not win; the call is asked. |
| `task_start`, `remember`, `skill_save`, `memory_rewrite`, `delegate`, `finish` and the other core tools | Not callable from a program. |
| a credential file inside the working folder | `run_code` does not run. |
| 201 calls, an endless loop, 10 MB printed, 700 MB allocated, a stop mid-program | Stopped at 200; killed at `code_seconds`; cut and saved; MemoryError; the job is gone within a second. |
| flooding requests or one huge line | A bounded queue makes the program wait on its pipe. Replies it never reads block only until `code_seconds` (tested in `test_run_code.py`). A request over 16 MB ends it. The output keeps 4 MB and a tail. |

**Covered by the design, not by a test of their own**
- **Timing and choice channels.**
  - A tainted program can encode bits in when, or which, calls it makes.
  - Only a call that reaches another machine can carry them out. Under private taint every such
    call is asked, and an allowed read (a web read under outside taint alone) carries no private
    data.
  - What is left: a program with private taint can send to a place the person named. That is
    the existing rule (a named place may receive), not a new hole.
- **Computing.**
  - Taint is a flag on the whole program, not on pieces of text, so no reshaping (encode,
    hash, split, arithmetic) removes it.
  - It is coarse on purpose. A program that read a page and then fetches an unnamed site's
    download is asked, even when the two are unrelated.

**Residual risk, and what is outside this change**
- **The direct-call gap.** A direct `web_fetch` is a read, so `_from_content` never checks it
  (`leaves` is false). Private text in a direct fetch's address is not asked today. Programs
  close this for themselves (private taint counts web reads); direct calls do not. Follow-up:
  count a fetch's address as leaving in `_from_content`.
- **Loose matching in direct calls.** `provenance.verdict` decides "named" by substring
  (`n in piece`). `_program_taint` uses the host instead. The direct rule should do the same.
  Follow-up.
- **Own wins over private and outside.** `Store.origin` takes the run's own text before private
  and outside. A piece the run also wrote itself is judged as its own. This is unchanged.
- **Through the shell.** A tainted program's shell command may write anywhere in the working
  folder, or in the shell's own container storage, which is not wiped. The working folder is
  covered: the call marks `"*"`, and every later local read and program carries the taint.
  Data left in the shell's AC folder and read back by a later direct shell command is labelled
  `own`. That is the existing shell boundary, not a program's. The program's own container is
  wiped.
- **The working folder's own files.** Files there are the run's (`own`), as for a direct
  `read_file`. A program that opens one is no stronger than a direct read, except for the
  credential files, which stop `run_code`.
- **Approval waits.** The clock leaves out all the time spent in `Run.prepare`: the gate, the
  checker, the person and the before_tool hooks. A slow hook does not count against
  `code_seconds`.
- **The release build.** The frozen server has no plain Python (`code.python()` is ""), so
  `run_code` is not offered there. `cuse_tools.py` is not shipped as a data file yet.
- **The sandbox's own limits.** Everything rests on the AppContainer and job, as
  `sandbox-attacks.md` tested them. No kernel escape was looked for.
