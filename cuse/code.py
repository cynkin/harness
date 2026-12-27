"""run_code: a program that calls tools, each call gated (docs/designs/run-code.md).

    result = run(run, {"code": ..., "purpose": ...}, outer_call_id)     # the run_code tool
    offered(config, profile)                                             # is the tool offered

The program is Python 3, standard library only, started as `python -I -S` in its own
AppContainer ("cuse.code", sandbox.code_box) and its own job: network off, one process,
512 MB. It may read the working folder and write only its own temp folder. Its calls come
over stdout as framed JSON lines (sandbox/site/cuse_tools.py) and each goes through
Steps.inner: Run.prepare (the gate, the person, before_tool hooks), Run.call_tool, the
substep log with its provenance label, watch, the after_tool hooks. There is no other path.

Taint (section 4): ctx.state["code_taint"] = {source: first place} for "outside" and "private"
while the program runs; gate._program_taint judges every later inner call by it. It starts with
what the program's own text was copied from (a value an earlier result held), and what an
earlier tainted program wrote into the working folder (taint_files), and grows
with every inner result. It is cleared when the program ends.

What a program could leave behind for a later one is wiped: its temp folder is removed, and
the container's own storage (its AC folder and registry key, which any AppContainer may
write) is deleted and made anew before and after each program. One program runs at a time on
this PC (a lock in cuse's home), so two programs never share that storage.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import sys
import threading
import uuid
from pathlib import Path

from . import awake, platform_paths, prompts, provenance
from .types import ToolResult

FRAME = b"\x1e"
# The numbers below are the defaults of [limits] code.* (cuse/limits.py), read at use time.
MEMORY = 512 * 1024 ** 2
PROCESSES = 1                    # a wall, not a size: fixed at 1 by the catalogue
LINES = 20                       # call lines in the result
LINE = 160                       # characters of each
STDERR = 2000                    # characters of stderr shown when the program fails
KEEP = 4_000_000                 # bytes of output kept (the rest counted, its tail kept)
TAIL = 65_536
FRAME_MAX = 16 * 1024 ** 2       # one request
REPLY_MAX = 8_000_000            # characters of one result's text handed to the program
NOT_CALLABLE = ("finish", "update_plan", "note", "ask_user", "delegate", "run_code", "do_steps", "run_plan",
                "replay", "use_tools", "tool_search")
IN_A_PROGRAM = ("wait",)         # the only core tool a program may call
SOURCES = ("outside", "private")

_lock = threading.Lock()         # one program at a time in this process (and code.lock across processes)


# ---------------------------------------------------------------- offered?

def python() -> str:
    """The base interpreter: a venv's python.exe is a launcher that starts another process,
    which a one-process job refuses. "" when this is no plain Python (a frozen build)."""
    exe = getattr(sys, "_base_executable", "") or sys.executable
    return exe if exe and Path(exe).name.lower().startswith("python") and Path(exe).is_file() else ""


def available() -> tuple[bool, str]:
    from . import sandbox
    ok, why = sandbox.available()
    if not ok:
        return False, why
    if not python():
        return False, "no plain Python interpreter to run programs with"
    return True, ""


def offered(config, profile: dict) -> bool:
    """[limits] run_code (1 by default since 24 Nov), a large-tier driver, and the sandbox
    available. Never unsandboxed."""
    try:
        from . import limits as catalogue
        on = int(catalogue.value(config, "run_code") or 0)
    except (TypeError, ValueError):
        on = 0
    if not on or (profile or {}).get("tier", "large") != "large":
        return False
    return available()[0]


# ---------------------------------------------------------------- taint

def _where(where: str) -> str:
    return str(where or "")[:120]


def _add(taint: dict, source: str, where: str) -> None:
    """One more thing read. The first place stays, but a private one tells whether all that is
    private came from one MCP server: only that server may then be read again without a question."""
    if source == "private":
        taint[source] = provenance.joined(taint.get(source, ""), _where(where))
    else:
        taint.setdefault(source, _where(where))


def start_taint(ctx, code: str) -> dict[str, str]:
    """The taint a program starts with: the sources of earlier results its text copies (the
    person's own words win, as in provenance.Store.origin), and what earlier tainted programs
    wrote into the working folder, which this one can read directly."""
    taint: dict[str, str] = {}
    store = (ctx.state or {}).get("provenance")
    if store is not None:
        try:
            from .gate import person_texts
            for t in person_texts(ctx):
                store.saw("person", t)
            for f in store.trace(code):
                _add(taint, f["source"], f["where"] or f["source"])
        except Exception:
            pass
    for sources in taint_files(ctx).values():
        for s, w in sources.items():
            _add(taint, s, w)
    return {s: taint[s] for s in SOURCES if s in taint}


def taint_files(ctx) -> dict:
    """{path key or "*": {source: where}}: what tainted programs wrote. Kept on the run's
    provenance store, which a sub-agent shares, so a child's program inherits it too."""
    state = getattr(ctx, "state", None)
    if not isinstance(state, dict):
        return {}
    store = state.get("provenance")
    if store is not None:
        if not hasattr(store, "code_files"):
            store.code_files = {}
        return store.code_files
    return state.setdefault("code_taint_files", {})


def written_taint(ctx, args: dict) -> dict[str, str]:
    """For a local read (Run.sources_of): the taint of what a tainted program wrote there. "*"
    (a write whose target the tool did not say, or a shell command) covers every local read."""
    files = taint_files(ctx)
    if not files:
        return {}
    out: dict[str, str] = {}
    path = str((args or {}).get("path") or "")
    key = _key(ctx, path) if path else ""
    for k, sources in files.items():
        if k == "*" or (key and k == key):
            for s, w in sources.items():
                _add(out, s, provenance.through("a file written by a run_code program that read", w))
    return out


def _key(ctx, path: str) -> str:
    try:
        return os.path.normcase(str(platform_paths.resolved(os.path.join(str(ctx.workdir), path))))
    except (OSError, ValueError):
        return "*"


def _mark_written(run, name: str, args: dict, taint: dict) -> None:
    """A call that may change something, made while the program carried taint: what it wrote now
    carries that taint (its path when the tool names one, else the whole working folder)."""
    tool = run.tools.get(name)
    if not taint or tool is None or tool.effect == "read":
        return
    keys = []
    try:
        f = (tool.facts(args, run.ctx) if tool.facts else None) or {}
    except Exception:
        f = {}
    for _, pf in f.get("parts") or [(args, f)]:
        pf = pf or {}
        if tool.toolset == "files" and pf.get("path") and not pf.get("command"):
            keys.append(_key(run.ctx, str(pf["path"])))
        else:
            keys.append("*")
    files = taint_files(run.ctx)
    for k in keys or ["*"]:
        have = files.setdefault(k, {})
        for s, w in taint.items():
            _add(have, s, w)


# ---------------------------------------------------------------- the folders

class _Box:
    """The program's container for one run: its read grant on the working folder (kept for the
    run, revoked in close), and a fresh temp folder per program (granted, revoked, removed)."""

    def __init__(self, ctx):
        from . import sandbox
        self.sb = sandbox.code_box()
        self.ctx = ctx
        base = getattr(ctx.session, "dir", None)
        self.root = Path(base) / "code-tmp" if base else Path(os.environ.get("TEMP", ".")) / "cuse-code"
        self.root.mkdir(parents=True, exist_ok=True)
        st = ctx.state.setdefault("code_box", {"granted": []})
        workdir = Path(ctx.workdir)
        if str(workdir) not in st["granted"]:
            self.sb.grant(workdir, "RX", ctx.config)
            st["granted"].append(str(workdir))

    def wipe(self) -> None:
        """The container's own storage (AC folder, registry key) is deleted and made anew: same
        name, same SID, nothing left from an earlier program."""
        from .sandbox import windows
        hr = windows.userenv.DeleteAppContainerProfile(self.sb.name)
        folder = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages" / self.sb.name
        if hr != 0 or folder.exists():             # fails closed: no program runs on old storage
            raise OSError(f"the program's container storage could not be wiped (HRESULT {hr & 0xFFFFFFFF:#x})")
        windows.container_sid(self.sb.name)

    def folder(self) -> Path:
        tmp = self.root / uuid.uuid4().hex[:12]
        tmp.mkdir()
        self.sb.grant(tmp, "M", getattr(self.ctx, "config", None))
        return tmp

    def drop(self, tmp: Path) -> None:
        try:
            self.sb.revoke(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def close(ctx) -> None:
    """Take back the run's read grant on the working folder."""
    st = (getattr(ctx, "state", None) or {}).pop("code_box", None)
    if not st or not st.get("granted"):
        return
    from . import sandbox
    sb = sandbox.code_box()
    for p in st["granted"]:
        try:
            sb.revoke(Path(p))
        except Exception:
            pass


SCAN_MAX = 300_000               # entries of the working folder checked for credential files ([limits] gate.scan_entries)


def secret_in(workdir, most: int | None | bool = False) -> str:
    """A credential file or folder inside the working folder (what the gate refuses to read
    anywhere: key folders, saved logins, password databases), or "". A program could open it
    directly under its read grant, so run_code does not run while one is there. `most`: entries
    checked before it gives up (refusing); left out, [limits] gate.scan_entries; None checks all."""
    from .gate import CRED_NAME_CODE, cred_path
    if most is False:
        from . import limits
        most = limits.get(None, "gate.scan_entries")
    root = str(workdir)
    n = 0
    for here, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            n += 1
            if most is not None and n > most:
                return f"more than {most} entries (too many to check for credential files)"
            full = os.path.join(here, name)
            if cred_path(full) or CRED_NAME_CODE.search(full):
                return os.path.relpath(full, root)
    return ""


class _PcLock:
    """One program at a time on this PC: the container's storage is shared by its SID."""

    def __init__(self, cancel, interrupted=lambda: False):
        from .config import ROOT
        self.interrupted = interrupted
        self.path = Path(ROOT) / "code.lock"
        self.cancel = cancel
        self.f = None

    def __enter__(self):
        import msvcrt
        while not _lock.acquire(timeout=.05):
            if self.cancel.is_set() or self.interrupted():
                raise InterruptedError("stopped while waiting for another program to end")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.f = open(self.path, "a+b")
            while True:
                try:
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                    return self
                except OSError:
                    if self.cancel.wait(0.05) or self.interrupted():
                        raise InterruptedError("stopped while waiting for another program to end")
        except BaseException:
            if self.f:
                self.f.close()
            _lock.release()
            raise

    def __exit__(self, *exc):
        import msvcrt
        try:
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            self.f.close()
            _lock.release()


# ---------------------------------------------------------------- the program's output

class _Output:
    """stdout split into the program's text and its requests. Bounded: the first `keep` bytes
    and a `tail` are kept, the rest only counted ([limits] code.keep_bytes, code.tail_bytes)."""

    def __init__(self, keep: int = KEEP, tail: int = TAIL):
        self.keep, self.tail_max = keep, tail
        self.head = bytearray()
        self.tail = bytearray()
        self.dropped = 0
        self.total = 0

    def add(self, b: bytes) -> None:
        if not b:
            return
        self.total += len(b)
        room = self.keep - len(self.head)
        if room > 0:
            self.head += b[:room]
            b = b[room:]
        if b:
            self.tail += b
            if len(self.tail) > self.tail_max:
                cut = len(self.tail) - self.tail_max
                self.dropped += cut
                del self.tail[:cut]

    def text(self) -> str:
        head = self.head.decode("utf-8", "replace")
        if self.tail:
            gap = f"\n[... {self.dropped} bytes not kept ...]\n" if self.dropped else ""
            head += gap + self.tail.decode("utf-8", "replace")
        return head.replace("\r\n", "\n")


def _reader(stream, q: "queue.Queue", out: _Output) -> None:
    """stdout: ordinary text goes to `out`; a FRAME starts a request that ends at the newline."""
    pending = bytearray()
    framing = False
    try:
        for chunk in iter(lambda: stream.read1(65536), b""):
            pending += chunk
            while True:
                if not framing:
                    at = pending.find(FRAME)
                    if at < 0:
                        # keep a partial line short: everything before the last newline is text
                        nl = pending.rfind(b"\n")
                        if nl >= 0 or len(pending) > 65536:
                            upto = nl + 1 if nl >= 0 else len(pending)
                            out.add(bytes(pending[:upto]))
                            del pending[:upto]
                        break
                    out.add(bytes(pending[:at]))
                    del pending[:at + 1]
                    framing = True
                nl = pending.find(b"\n")
                if nl < 0:
                    if len(pending) > FRAME_MAX:
                        q.put(("bad", f"a request over {FRAME_MAX // 1024 ** 2} MB"))
                        return
                    break
                q.put(("req", bytes(pending[:nl])))
                del pending[:nl + 1]
                framing = False
        if pending and not framing:
            out.add(bytes(pending))
    except (OSError, ValueError):
        pass
    finally:
        q.put(("eof", None))


def _drain(stream, keep: list, chars: int = STDERR) -> None:
    """stderr: only its last part is kept (a traceback ends there)."""
    buf = bytearray()
    try:
        for chunk in iter(lambda: stream.read1(65536), b""):
            buf += chunk
            if len(buf) > 16 * chars:
                del buf[:len(buf) - 8 * chars]
    except (OSError, ValueError):
        pass
    keep.append(bytes(buf))


# ---------------------------------------------------------------- one program

TAKEN = "the person took the PC"         # why a program was ended, as Steps.cut says it


def run(run_, args: dict, outer: str) -> ToolResult:
    """Run one program; its inner calls go through Steps.inner under the loop's own path."""
    ctx = run_.ctx
    code = args.get("code")
    purpose = str(args.get("purpose") or "")
    if not isinstance(code, str) or not code.strip():
        return ToolResult("code must be a Python program (standard library only).", ok=False)
    ok, why = available()
    if not ok:
        return ToolResult(f"run_code is not available here: {why}.", ok=False)
    steps = ctx.state.get("steps")
    if steps is None:
        return ToolResult("run_code is not available in this run.", ok=False)
    from . import limits as catalogue
    max_calls = max(1, int(catalogue.value(ctx.config, "code_calls") or 200))
    max_seconds = max(1, int(catalogue.value(ctx.config, "code_seconds") or 300))
    cap = {k: catalogue.get(ctx.config, f"code.{k}") for k in
           ("memory_bytes", "processes", "lines", "line_chars", "stderr_chars", "keep_bytes", "tail_bytes",
            "reply_chars")}
    from .loop import PARENT_ONLY
    # The run_plan filter, less what only the agent itself may do: start other agents (the agents
    # set, like delegate) and write the person's long-term memory and skills (PARENT_ONLY).
    callable_ = {t for t in run_.offered if t in run_.tools
                 and (run_.tools[t].toolset != "core" or t in IN_A_PROGRAM) and t not in NOT_CALLABLE
                 and t not in PARENT_ONLY and run_.tools[t].toolset != "agents"}

    held = secret_in(ctx.workdir, catalogue.get(ctx.config, "gate.scan_entries"))
    if held:
        return ToolResult(f"run_code does not run here: the working folder holds {held}, which a program could "
                          "read; use the other tools for this work.", ok=False)
    taint = start_taint(ctx, f"{code}\n{purpose}")
    lines: list[str] = []
    uncertain = False
    counts = {"calls": 0, "refused": 0, "failed": 0}
    stop_reason = ""            # a limit or the person; "" when the program ended by itself
    stopped_by_program = ""
    out = _Output(cap["keep_bytes"], cap["tail_bytes"])
    errs: list[bytes] = []
    waited = [0.0, None]        # seconds not counted (the gate and the person, a pause); since when

    def elapsed() -> float:
        now = awake.clock()
        extra = now - waited[1] if waited[1] is not None else 0.0
        return now - began - waited[0] - extra

    try:
        with _PcLock(ctx.cancel, run_.interrupted):
            if ctx.cancel.is_set() or run_.interrupted():
                return ToolResult("Stopped before starting the program.", cancelled=True)
            box = _Box(ctx)
            box.wipe()
            tmp = box.folder()
            proc = drain = None
            done = threading.Event()
            try:
                (tmp / "program.py").write_text(code, encoding="utf-8")
                from . import sandbox
                client = Path(sandbox.SITE) / "cuse_tools.py"
                env = box.sb.env(tmp)
                line = subprocess_line([python(), "-I", "-S", "-X", "utf8", "-B", str(client), str(tmp / "program.py")])
                if ctx.cancel.is_set() or run_.interrupted():
                    return ToolResult("Stopped before starting the program.", cancelled=True)
                # Time queued behind another program and preparing the sandbox
                # belongs to the harness. Count the full process lifetime from launch.
                began = awake.clock()
                proc = box.sb.start(line, str(ctx.workdir), env=env, network=False, live=True,
                                    keep_stderr=True, processes=cap["processes"], memory=cap["memory_bytes"])
                q: queue.Queue = queue.Queue(maxsize=4)   # a program that floods requests waits on its pipe
                threading.Thread(target=_reader, args=(proc.stdout, q, out), daemon=True).start()
                drain = threading.Thread(target=_drain, args=(proc.stderr, errs, cap["stderr_chars"]), daemon=True)
                drain.start()

                def watchdog():
                    nonlocal stop_reason
                    while not done.wait(0.05):
                        if ctx.cancel.is_set():
                            stop_reason = stop_reason or "stopped by the person"
                        elif run_.interrupted():        # what it would do was written before their change
                            stop_reason = stop_reason or TAKEN
                        elif elapsed() > max_seconds:
                            stop_reason = stop_reason or f"the time limit ({max_seconds} s, [limits] code_seconds)"
                        else:
                            continue
                        proc.kill()
                        return
                threading.Thread(target=watchdog, daemon=True).start()
                ctx.state["code_taint"] = dict(taint)
                ctx.state["fast_steps"] = True
                while True:
                    kind, item = q.get()
                    if kind == "eof":
                        break
                    if kind == "bad":
                        stop_reason = stop_reason or str(item)
                        proc.kill()
                        continue
                    if stop_reason:
                        continue                    # killed: read what is left, run nothing more
                    try:
                        req = json.loads(item)
                    except ValueError:
                        _reply(proc, {"ok": False, "text": "the request was not JSON"})
                        continue
                    if not isinstance(req, dict):
                        _reply(proc, {"ok": False, "text": "a request is a JSON object"})
                        continue
                    if "stop" in req:
                        stopped_by_program = str(req.get("stop") or "")[:400]
                        continue
                    name, a = req.get("call"), req.get("args")
                    if not isinstance(name, str) or not isinstance(a, dict):
                        _reply(proc, {"ok": False, "text": "a request is {\"call\": name, \"args\": {...}}"})
                        continue
                    if counts["calls"] >= max_calls:
                        stop_reason = f"the call limit ({max_calls} calls, [limits] code_calls)"
                        _reply(proc, {"end": True, "text": stop_reason})
                        proc.kill()
                        continue
                    waited[1] = awake.clock()       # a pause is not program time
                    waited[0] += _hold(run_, ctx)
                    waited[1] = None
                    if ctx.cancel.is_set():
                        continue                    # the watchdog kills it
                    if run_.interrupted():          # not left to the watchdog: a short program ends before it looks
                        stop_reason = stop_reason or TAKEN
                        proc.kill()
                        continue
                    counts["calls"] += 1
                    n = counts["calls"]
                    if name not in callable_:
                        result = ToolResult(f"{name} is not callable from a program" +
                                            ("" if name in run_.tools else " (no such tool)"), ok=False,
                                            data={"refused": True})
                    else:
                        waited[1] = awake.clock()
                        result, _ = _inner(steps, outer, f"{outer}.{n}", name, a, waited)
                    uncertain |= result.uncertain
                    refused = bool((result.data or {}).get("refused")) if isinstance(result.data, dict) else False
                    if refused:
                        counts["refused"] += 1
                    elif not result.ok:
                        counts["failed"] += 1
                    if not refused and name in callable_:
                        from .types import ToolCall
                        for s, w in run_.sources_of(ToolCall(f"{outer}.{n}", name, a), result).items():
                            if s in SOURCES:
                                _add(taint, s, w)
                        _mark_written(run_, name, a, taint)
                        ctx.state["code_taint"] = dict(taint)
                    if len(lines) < cap["lines"]:
                        lines.append(f"{n}. {name}: {'refused' if refused else 'ok' if result.ok else 'failed'}: "
                                     f"{' '.join(result.text.split())[:cap['line_chars']]}")
                    if refused and run_.interrupted():      # taken while the call was judged: it did not run
                        stop_reason = stop_reason or TAKEN
                        proc.kill()
                        continue
                    data = result.data
                    try:
                        json.dumps(data)
                    except (TypeError, ValueError):
                        data = json.loads(json.dumps(data, default=str))
                    text = result.text[:cap["reply_chars"]]
                    if result.structured is not None:
                        data = _with_structured(data, result.structured, cap["reply_chars"] - len(text))
                    if result.uncertain:
                        stop_reason = "uncertain tool outcome: check the effect before retrying"
                        proc.kill()
                        continue
                    _reply(proc, {"ok": result.ok, "text": text, "data": data})
                try:
                    proc.wait(10)
                except Exception:
                    proc.kill()
            finally:
                done.set()
                ctx.state.pop("code_taint", None)
                ctx.state.pop("fast_steps", None)
                if proc is not None:
                    proc.kill()
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass
                box.drop(tmp)
                try:
                    box.wipe()
                except Exception:
                    pass
    except InterruptedError as e:
        return ToolResult(f"The program was not run: {e}.", ok=False)
    except (OSError, PermissionError) as e:
        return ToolResult(f"The program could not be started in its sandbox: {e}", ok=False)

    seconds = round(elapsed(), 1)
    code_exit = proc.returncode if proc is not None else None
    if drain is not None:
        drain.join(5)                               # the pipe closed with the job
    stderr = (errs[0] if errs else b"").decode("utf-8", "replace")
    failed_program = bool(stop_reason) or (code_exit not in (0, None) and not stopped_by_program)
    head = (f"Ran {counts['calls']} tool calls ({counts['refused']} refused, {counts['failed']} failed) "
            f"in {seconds:g} s.")
    if stop_reason:
        head += f" Stopped: {stop_reason}."
    elif stopped_by_program:
        head += f" The program stopped itself: {stopped_by_program}"
    elif code_exit not in (0, None):
        head += f" The program failed (exit {code_exit})."
    body = [head]
    if lines:
        more = counts["calls"] - len(lines)
        body += ["Calls" + (f" (first {cap['lines']} of {counts['calls']}):" if more > 0 else ":"), *lines]
    if failed_program and stderr.strip():
        err = stderr.strip()
        body += ["", "Its errors (stderr):", err[len(err) - cap["stderr_chars"]:] if len(err) > cap["stderr_chars"] else err]
    printed = out.text()
    room = max(2000, run_.result_chars - sum(len(b) + 1 for b in body) - 400)
    saved = None
    if len(printed) > room:
        saved = ctx.session.save_output(printed)
        h, t = printed[: room * 2 // 3], printed[-(room // 4):]
        printed = h + prompts.CUT.format(cut=len(printed) - len(h) - len(t), path=saved) + t
    body += ["", "Its output:" if printed.strip() else "It printed nothing."]
    if printed.strip():
        body.append(prompts.wrap(printed) if "outside" in taint else printed)
    data = {"calls": counts["calls"], "refused": counts["refused"], "failed": counts["failed"],
            "seconds": seconds, "taint": dict(taint), "exit": code_exit, "stopped": stop_reason,
            "output_bytes": out.total, **({"saved": str(saved)} if saved else {})}
    return ToolResult("\n".join(body), ok=not failed_program, changed=counts["calls"] > 0,
                      uncertain=uncertain, data=data)


def subprocess_line(argv: list[str]) -> str:
    import subprocess
    return subprocess.list2cmdline(argv)


def _with_structured(data, structured, room: int) -> dict:
    """What a program gets as .data when an MCP server also answered as data: that answer under
    "structured", in a copy (the log keeps `data` as it was), or why it is left out."""
    data = dict(data) if isinstance(data, dict) else {}
    try:
        size = len(json.dumps(structured, ensure_ascii=False))
    except (TypeError, ValueError, RecursionError):
        return {**data, "structured_left_out": "it is not plain JSON"}
    if size > room:
        return {**data, "structured_left_out": f"{size} characters, with .text over the limit ([limits] code.reply_chars)"}
    return {**data, "structured": structured}


def _reply(proc, obj: dict) -> None:
    try:
        proc.stdin.write((json.dumps(obj, ensure_ascii=True) + "\n").encode("ascii"))
        proc.stdin.flush()
    except (OSError, ValueError):
        pass                                        # it ended or was killed: the reader sees eof


def _hold(run_, ctx) -> float:
    """A pause holds the program at its next call; the seconds held are not program time."""
    pause = ctx.state.get("pause")
    if pause is None or not pause.is_set():
        return 0.0
    at = awake.clock()
    while pause.is_set() and not ctx.cancel.wait(0.1):
        pass
    return awake.clock() - at


def _inner(steps, outer: str, call_id: str, name: str, a: dict, waited: list):
    """Steps.inner, with the seconds spent in the gate and with the person taken off the clock."""
    try:
        result, gate_seconds = steps.inner(outer, call_id, name, a)
    finally:
        waited[1] = None            # while a call ran the watchdog waited; from now it counts again
    waited[0] += gate_seconds
    return result, gate_seconds
