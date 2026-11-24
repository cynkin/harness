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
- **Then on by default for large-tier models.** Small local models are not offered it, because they
  write poor programs and a short list serves them better.
- Bench evidence wanted before turning it on, on the `web`, `mixed` and `hard` sets with
  `run_code = 1` against `0`: the same pass rate, with fewer steps and fewer tokens on the tasks that
  read many pages (`hard-internet-tour`, `mixed-big-countries`, `web-quotes-scroll`).

## Done when

- `cuse/code.py`, the client module, the tool and the gate taint are built.
- Fable has reviewed the sandbox and gate diffs.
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
