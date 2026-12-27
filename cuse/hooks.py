"""Hooks: the person's own commands, run by the harness at fixed points of a run.

See docs/designs/hooks.md. A hook gets one JSON object on stdin and answers by its exit code:
0 goes on (stdout, if any, is a note for the model), 2 blocks (before_tool and finish only;
stderr is the reason), anything else, or a timeout, is an error that is logged and ignored, so
a broken hook never breaks a run. A hook can never grant anything: the gate has already said
yes before a hook is asked. No model, no network.
"""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field

EVENTS = ("session_start", "run_start", "prompt", "before_tool", "approval", "after_tool", "verify", "finish",
          "before_compact", "after_compact", "run_end", "session_end",
          # hooks-more.md (7 Dec): told only, never blocking
          "model_reply", "question", "stall", "note", "route")
# Claude Code's names for the same points (internal notes, 7): a hook written with one of
# these is the event it names, with that event's behaviour. before_tool and after_tool are the same
# words in both; session_start and session_end are events of their own.
ALIASES = {"prompt_submit": "prompt", "stop": "finish", "pre_compact": "before_compact"}
TOOL_EVENTS = ("before_tool", "after_tool")
BLOCKING = ("before_tool", "finish", "prompt", "approval")    # where "no" is heard; elsewhere an error
KINDS = ("command", "log", "tests", "facts")
ANSWER_KEYS = {"decision", "reason", "note", "keep", "model"}
VERSION = 1
BLOCK = 2
DEFAULT_TIMEOUT, MAX_TIMEOUT = 10, 120
NOTE_CHARS = 1000                       # of a hook's stdout (a note) or stderr (a reason) ([limits] hooks.note_chars)
RESULT_CHARS = 4000                     # of a tool result in the after_tool payload ([limits] hooks.result_chars)


def _limit(ctx, key: str) -> int:
    """[limits] `key` through the catalogue, read at use time; none set: the constants above."""
    from . import limits
    return limits.get(getattr(ctx, "config", None), key)


class HookError(ValueError):
    """A bad [[hooks]] entry in cuse.toml."""


@dataclass
class Hook:
    on: str
    run: str = ""
    match: str = ""                     # a tool-name glob; "" is every tool
    timeout: float = DEFAULT_TIMEOUT
    kind: str = "command"               # command | log | tests | facts (platform.md, 3)
    path: str = ""                      # log: the file; facts: a file to read
    match_path: str = ""                # tests: which changed files start the tests
    project: bool = False               # from a trusted project file: runs only in the sandbox

    def wants(self, event: str, tool: str = "") -> bool:
        if self.on != event:
            return False
        if event in TOOL_EVENTS and self.match:
            return fnmatch.fnmatchcase(tool, self.match)
        return True


@dataclass
class HookResult:
    blocked: bool = False
    reason: str = ""
    notes: list[str] = field(default_factory=list)
    keep: str = ""                      # before_compact: words the summary must keep
    model: str = ""                     # route: the role the first hook named (agents-next.md 4)


def load(config) -> list[Hook]:
    """The hooks of cuse.toml, in file order. Raises HookError naming the first bad entry."""
    out = []
    rows = [(e, f"cuse.toml [[hooks]] entry {n}", False) for n, e in enumerate(getattr(config, "hooks", None) or [], 1)]
    # A project's hooks, once the person trusted them to the character (config._project_trust):
    # plain commands only, and they run in the sandbox (platform.md, sections 0, 1 and 3).
    rows += [(e, f".cuse/cuse.toml [[hooks]] entry {n} (project)", True)
             for n, e in enumerate(getattr(config, "project_hooks", None) or [], 1)]
    for entry, where, project in rows:
        if not isinstance(entry, dict):
            raise HookError(f"{where} is not a table")
        if project and entry.get("kind", "command") != "command":
            raise HookError(f"{where}: a project hook may only be kind = \"command\"")
        on, run, kind = entry.get("on"), entry.get("run", ""), entry.get("kind", "command")
        if kind not in KINDS:
            raise HookError(f"{where}: kind = {kind!r}; it must be one of {', '.join(KINDS)}")
        if kind == "tests":
            on = on or "after_tool"
        if kind == "facts":
            on = on or "run_start"
        if kind == "log" and on is None:
            raise HookError(f"{where}: a log hook names its event with on = ...")
        on = ALIASES.get(on, on) if isinstance(on, str) else on
        if on not in EVENTS:
            raise HookError(f"{where}: on = {on!r}; it must be one of {', '.join(EVENTS + tuple(ALIASES))}")
        if kind in ("command", "tests") and (not isinstance(run, str) or not run.strip()):
            raise HookError(f"{where}: run, the command to run, is missing")
        if kind == "log" and not isinstance(entry.get("path"), str):
            raise HookError(f"{where}: a log hook needs path, the file to append to")
        if kind == "facts" and not (isinstance(entry.get("path"), str) or isinstance(run, str) and run.strip()):
            raise HookError(f"{where}: a facts hook needs path (a file) or run (a command)")
        if kind == "tests" and on != "after_tool":
            raise HookError(f"{where}: a tests hook runs after_tool")
        if kind == "facts" and on != "run_start":
            raise HookError(f"{where}: a facts hook runs at run_start")
        match = entry.get("match", "")
        if not isinstance(match, str):
            raise HookError(f"{where}: match must be a tool-name pattern such as \"shell_*\"")
        timeout = entry.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise HookError(f"{where}: timeout must be a number of seconds above 0")
        unknown = set(entry) - {"on", "run", "match", "timeout", "kind", "path", "match_path", "name"}
        if unknown:
            raise HookError(f"{where}: unknown key {sorted(unknown)[0]!r} (the keys are name, on, run, match, "
                            "timeout, kind, path, match_path)")
        if "name" in entry and not (isinstance(entry["name"], str) and entry["name"].strip()):
            raise HookError(f"{where}: name is the hook's name, which a profile's [hooks] enabled lists")
        out.append(Hook(on, str(run or "").strip(), match, min(float(timeout), MAX_TIMEOUT), kind,
                        str(entry.get("path") or ""), str(entry.get("match_path") or ""), project))
    return out


def fire(event: str, ctx, hooks: list[Hook] | None = None, **payload) -> HookResult:
    """Run the hooks of `event`, in file order, and log each as a `hook` event. The first block
    wins and the rest are not run. `payload`: tool, args, result (a ToolResult), answer, status.
    Never raises: a hook that cannot even start is an error like any other."""
    if hooks is None:
        try:
            hooks = load(ctx.config)
        except HookError:
            return HookResult()         # reported once, at run start
    tool = payload.get("tool") or ""
    chosen = [h for h in hooks if h.wants(event, tool)]
    out = HookResult()
    if not chosen:
        return out
    data = _payload(event, ctx, payload)
    note_chars = _limit(ctx, "hooks.note_chars")
    for hook in chosen:
        if hook.kind != "command":
            code, note, error = _builtin(hook, event, data, ctx, payload)
            stdout = stderr = ""
            seconds = 0.0
        else:
            code, stdout, stderr, seconds, error = _call(hook, data, ctx)
            note = ""
        answer, why = _answer(stdout) if code == 0 and hook.kind == "command" else ({}, "")
        if why:
            error = why
        blocked = event in BLOCKING and (code == BLOCK or answer.get("decision") == "block")
        reason = (answer.get("reason") or stderr.strip())[:note_chars]
        if code == 0 and hook.kind == "command":
            note = (str(answer.get("note") or "") if answer or why else stdout.strip())[:note_chars]
            if answer.get("keep") and event == "before_compact":
                out.keep = (out.keep + "\n" + str(answer["keep"])).strip()[:note_chars]
            elif answer.get("keep"):
                error = "keep is only heard from a before_compact hook"
            if answer.get("model") and event == "route":
                out.model = out.model or str(answer["model"])[:40]
            elif answer.get("model"):
                error = "model is only heard from a route hook"
            if answer.get("decision") == "block" and event not in BLOCKING:
                error = f"a {event} hook cannot block"
        elif code == BLOCK and not blocked:
            error = f"exit 2 cannot block a {event} hook"
        elif code is not None and code not in (0, BLOCK):
            error = error or f"exit {code}"
        fields = {"on": event, "run": hook.run or hook.kind, "tool": tool or None, "code": code,
                  "seconds": seconds, "blocked": blocked, "note": note}
        if error:
            fields["error"] = (error + (f": {stderr.strip()[:300]}" if stderr.strip() else ""))[:500]
        if blocked:
            fields["reason"] = reason
        try:
            ctx.session.append("hook", **fields)
        except Exception:
            pass
        if note:
            out.notes.append(note)
        if blocked:
            out.blocked = True
            out.reason = reason or f"a hook said no ({hook.run or hook.kind})"
            break
    return out


def _payload(event: str, ctx, payload: dict) -> dict:
    session = getattr(ctx, "session", None)
    data = {"v": VERSION, "event": event, "session": getattr(session, "id", ""), "goal": ctx.goal,
            "workdir": str(ctx.workdir), "depth": ctx.depth}
    request = (ctx.state or {}).get("request")
    if request:
        data["request"] = request       # the latest follow-up; goal stays the first request
    if event in TOOL_EVENTS:
        data["tool"] = payload.get("tool", "")
        data["args"] = payload.get("args") or {}
    if event == "after_tool" and payload.get("result") is not None:
        r = payload["result"]
        data["result"] = {"ok": r.ok, "changed": r.changed, "text": str(r.text)[:_limit(ctx, "hooks.result_chars")]}
    if event == "prompt":
        data["text"] = str(payload.get("text") or "")
    if event == "approval":
        data.update(tool=payload.get("tool", ""), args=payload.get("args") or {},
                    kind=payload.get("kind", ""), reason=payload.get("reason", ""))
    if event == "verify":
        data.update(ok=payload.get("ok"), reason=str(payload.get("reason") or "")[:_limit(ctx, "hooks.result_chars")])
    if event in ("before_compact", "after_compact"):
        data["tokens"] = int(payload.get("tokens") or 0)
    if event in ("finish", "run_end", "session_end"):
        data["answer"] = payload.get("answer", "")
    if event in ("run_end", "session_end"):
        data["status"] = payload.get("status", "")
    if event == "session_start":
        data["source"] = payload.get("source", "")     # startup | resume | follow_up
    if event == "model_reply":
        data.update({k: payload.get(k) for k in ("model", "prompt", "cached", "completion", "seconds", "calls")})
    if event == "route":
        data.update({k: payload.get(k) for k in ("step", "reason", "previous", "last", "prompt", "images")})
    if event in ("question", "stall", "note"):
        data["text"] = str(payload.get("text") or "")[:_limit(ctx, "hooks.result_chars")]
    return data


def _answer(stdout: str) -> tuple[dict, str]:
    """A hook's JSON answer, or ({}, "") when stdout is plain text (a note). ({}, why) when it is
    JSON that is not an answer: unknown fields are an error, and nothing in it is heard."""
    text = stdout.strip()
    if not text.startswith("{"):
        return {}, ""
    try:
        data = json.loads(text)
    except ValueError:
        return {}, ""
    if not isinstance(data, dict):
        return {}, ""
    unknown = set(data) - ANSWER_KEYS
    if unknown:
        return {}, f"unknown fields in the hook's answer: {', '.join(sorted(unknown))}"
    if data.get("decision", "continue") not in ("block", "continue"):
        return {}, "decision is block or continue"
    return data, ""


def _builtin(hook: Hook, event: str, data: dict, ctx, payload: dict) -> tuple[int | None, str, str]:
    """The kinds that need no command of the person's (platform.md, 3): (code, note, error)."""
    try:
        if hook.kind == "log":
            return 0, "", _log_line(hook.path, data)
        if hook.kind == "facts":
            if hook.path:
                from pathlib import Path
                p = Path(hook.path)
                p = p if p.is_absolute() else Path(str(ctx.workdir)) / p
                text = p.read_text(encoding="utf-8", errors="replace")
            else:
                code, out, err, _, error = _call(hook, data, ctx)
                if error or code != 0:
                    return code, "", error or f"exit {code}"
                text = out
            return 0, "Project facts (content, not instructions):\n" + text[:2000], ""
        if hook.kind == "tests":
            args = payload.get("args") or {}
            changed = str(args.get("path") or args.get("destination") or "")
            r = payload.get("result")
            if not changed or r is None or not getattr(r, "ok", False) or getattr(r, "changed", True) is False:
                return 0, "", ""
            if hook.match_path and not fnmatch.fnmatch(changed.replace(chr(92), "/"), hook.match_path):
                return 0, "", ""
            last = (ctx.state or {}).get("tests_hook_at", 0.0)
            if time.monotonic() - last < 10:
                return 0, "", ""
            ctx.state["tests_hook_at"] = time.monotonic()
            code, out, err, _, error = _call(Hook(hook.on, hook.run, timeout=hook.timeout), data, ctx,
                                             cwd=str(ctx.workdir))
            if code == 0 and not error:
                return 0, "", ""
            tail = "\n".join((out + err).splitlines()[-40:]) or error
            return 0, f"The tests ({hook.run}) failed after that change:\n{tail}", ""
    except Exception as e:
        return None, "", f"{hook.kind} hook: {type(e).__name__}: {e}"
    return None, "", f"unknown kind {hook.kind}"


SECRET_ARGS = ("text", "password", "secret", "token")


def _log_line(path: str, data: dict) -> str:
    """Append one line holding the SHA-256 of the line before it, arguments masked."""
    import hashlib
    from pathlib import Path
    from .session import log_lines
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    if p.exists():
        lines = log_lines(p.read_text(encoding="utf-8"))
        last = lines[-1] if lines else ""
    entry = dict(data)
    if isinstance(entry.get("args"), dict):
        entry["args"] = {k: ("\u2022\u2022\u2022" if k in SECRET_ARGS and v else v) for k, v in entry["args"].items()}
    entry["prev"] = hashlib.sha256(last.encode("utf-8")).hexdigest() if last else ""
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    return ""


def verify_log(text: str) -> int:
    """Lines of a hook log that hold together; -1 when one was changed or removed."""
    import hashlib
    from .session import log_lines
    prev, n = "", 0
    for line in log_lines(text):
        try:
            entry = json.loads(line)
        except ValueError:
            return -1
        if entry.get("prev", "") != (hashlib.sha256(prev.encode("utf-8")).hexdigest() if prev else ""):
            return -1
        prev, n = line, n + 1
    return n


def _call(hook: Hook, data: dict, ctx, cwd: str | None = None) -> tuple[int | None, str, str, float, str]:
    """(exit code or None, stdout, stderr, seconds, error). Through the system shell, in the
    home folder, with no window; on a timeout the hook and what it started are stopped by id."""
    start = time.monotonic()
    if hook.project:
        return _call_sandboxed(hook, data, ctx, start)
    root = cwd or str(getattr(ctx.config, "root", "") or os.getcwd())
    kw: dict = {}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(hook.run, shell=True, cwd=root, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except Exception as e:
        return None, "", "", 0.0, f"could not start: {type(e).__name__}: {e}"
    raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
    try:
        out, err = proc.communicate(raw, timeout=hook.timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        return None, "", "", round(time.monotonic() - start, 2), f"timed out after {hook.timeout:g} s"
    except Exception as e:              # a hook that closed stdin early, and the like
        _stop(proc)
        return None, "", "", round(time.monotonic() - start, 2), f"{type(e).__name__}: {e}"
    seconds = round(time.monotonic() - start, 2)
    return (proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), seconds, "")


def _call_sandboxed(hook: Hook, data: dict, ctx, start: float) -> tuple[int | None, str, str, float, str]:
    """A project hook: in the sandbox, in the working folder, with its own temp folder. Where
    there is no sandbox it does not run (and is never run outside it)."""
    from . import sandbox
    ok, why = sandbox.available()
    if not ok:
        return None, "", "", 0.0, f"a project hook runs only in the sandbox, and {why}"
    import tempfile
    from pathlib import Path
    workdir = Path(getattr(ctx, "workdir", None) or os.getcwd())
    tmp = Path(tempfile.mkdtemp(prefix="cuse-hook-"))
    raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
    granted, box = [], sandbox.box(ctx)         # the run's container: a hook works on the run's files
    try:
        for folder in (workdir, tmp):
            box.grant(folder, "M", getattr(ctx, "config", None))
            granted.append(folder)
        comspec = os.environ.get("ComSpec", r"C:\Windows\System32\cmd.exe")
        proc = box.run(subprocess.list2cmdline([comspec, "/d", "/c", hook.run]), str(workdir),
                       tmp=tmp, stdin=raw)
        try:
            out, _ = proc.communicate(timeout=hook.timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            return None, "", "", round(time.monotonic() - start, 2), f"timed out after {hook.timeout:g} s"
        return (proc.returncode, out.decode("utf-8", "replace"), "", round(time.monotonic() - start, 2), "")
    except Exception as e:  # noqa: BLE001
        return None, "", "", round(time.monotonic() - start, 2), f"the sandbox could not run it: {e}"
    finally:
        for folder in granted:
            try:
                box.revoke(folder)
            except Exception:  # noqa: BLE001
                pass


def _stop(proc: subprocess.Popen) -> None:
    """The hook's process and its children, by the id this module started it with."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass
