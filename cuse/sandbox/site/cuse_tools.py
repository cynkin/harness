"""The run_code client (docs/designs/run-code.md, section 3). Standard library only.

Started by the harness as `python -I -S -X utf8 cuse_tools.py <program.py>` inside the run_code
AppContainer. It runs the program with `tools` already defined:

    r = tools.web_fetch(url="https://example.com")       # or tools.call("web_fetch", {...})
    if r.ok: print(r.text[:200])
    tools.stop("found it")                                # ends the program at once

Each call is one framed JSON line on stdout (FRAME, then the request); the harness runs it through
its own gate and writes one JSON line back on stdin. A refused or failed call comes back as
Result(ok=False, text=why); nothing here raises for it. What the program prints is its output.

Nothing in this file is trusted by the harness: the program can replace any of it. It is only
the convenient way to speak the protocol; every request is judged by the harness as it arrives.
"""
import json
import os
import sys

FRAME = "\x1e"                      # record separator: a line that starts with it is a request

# The same mkdir fix as sitecustomize.py (not loaded under -S): mkdtemp folders inherit the
# temp folder's access list, which holds the container's grant.
try:
    if sys.platform == "win32" and sys.version_info >= (3, 13):
        _mkdir = os.mkdir

        def _mkdir_inheriting(path, mode=0o777, *, dir_fd=None):
            return _mkdir(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)

        os.mkdir = _mkdir_inheriting
except Exception:
    pass


class Result:
    """One tool call's result: ok, text, data (JSON, or None)."""

    __slots__ = ("ok", "text", "data")

    def __init__(self, ok, text, data=None):
        self.ok, self.text, self.data = bool(ok), str(text), data

    def __bool__(self):
        return self.ok

    def __repr__(self):
        return f"Result(ok={self.ok}, text={self.text[:80]!r})"

    def __str__(self):
        return self.text


class Stop(BaseException):
    """Raised by tools.stop(): ends the program (not an Exception, so `except Exception` keeps it)."""


class _Tools:
    def __init__(self, out, inp):
        self._out, self._in = out, inp

    def call(self, name, args=None):
        """Call tool `name` with `args` (a dict). Returns a Result; never raises for a refusal."""
        if args is None:
            args = {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return Result(False, "tools.call(name, args): name is a string and args a dict")
        try:
            line = json.dumps({"call": name, "args": args}, ensure_ascii=True, default=str)
        except (TypeError, ValueError) as e:
            return Result(False, f"the arguments could not be sent as JSON: {e}")
        try:
            sys.stdout.flush()
        except Exception:
            pass
        self._out.write((FRAME + line + "\n").encode("ascii"))
        self._out.flush()
        reply = self._in.readline()
        if not reply:
            raise Stop("the harness ended the program")
        try:
            r = json.loads(reply)
        except ValueError:
            return Result(False, "the harness's reply could not be read")
        if r.get("end"):
            raise Stop(str(r.get("text") or "the harness ended the program"))
        return Result(r.get("ok"), r.get("text", ""), r.get("data"))

    def stop(self, why=""):
        """End the program now; `why` is shown with its output."""
        try:
            sys.stdout.flush()
        except Exception:
            pass
        self._out.write((FRAME + json.dumps({"stop": str(why)}, ensure_ascii=True) + "\n").encode("ascii"))
        self._out.flush()
        raise Stop(str(why))

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda **args: self.call(name, args)


def main():
    path = sys.argv[1]
    out, inp = sys.stdout.buffer, sys.stdin.buffer
    # The program's own prints stay on stdout as text; reading stdin is the bridge's alone.
    sys.stdin = open(os.devnull, "r")
    tools = _Tools(out, inp)
    module = type(sys)("cuse_tools")
    module.tools, module.Result, module.Stop = tools, Result, Stop
    sys.modules["cuse_tools"] = module
    with open(path, encoding="utf-8") as f:
        source = f.read()
    code = compile(source, "program.py", "exec")
    scope = {"__name__": "__main__", "__builtins__": __builtins__, "tools": tools, "Result": Result}
    try:
        exec(code, scope)
    except Stop:
        pass
    finally:
        try:
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    main()
