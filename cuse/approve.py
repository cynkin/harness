"""Who answers the gate's "ask": the person at the terminal now, the panel later.

An answer is once | session | always | no. No answer in time, no terminal, or an approver that
fails is "no": a question nobody saw is never a yes.
"""
from __future__ import annotations

import json
import queue
import sys
import threading
from typing import Callable

from . import policy, undo
from .types import Decision

ANSWERS = ("once", "session", "always", "no")
_SAID = {"y": "once", "yes": "once", "o": "once", "once": "once", "s": "session", "session": "session",
         "a": "always", "always": "always"}


def normalise(answer) -> str:
    text = str(answer or "").strip().lower()
    return _SAID.get(text, text if text in ANSWERS else "no")


class Approver:
    """Answers one question about one tool call. attended: a person can answer (False for an
    approver that only ever says no because nobody is there)."""

    attended = True

    def ask(self, tool, args: dict, decision: Decision) -> str:
        return "no"


class DenyApprover(Approver):
    """Every question is a no: unattended runs (unless policy.toml [run] unattended = "allow")."""

    attended = False


class AutoApprover(Approver):
    """A fixed answer, one per kind ({"message": "once", "*": "no"}), or a callable
    (tool, args, decision) -> answer. For tests and benches; every question is kept in `asked`."""

    def __init__(self, answers: str | dict | Callable = "no"):
        self.answers = answers
        self.asked: list[tuple] = []

    def ask(self, tool, args, decision):
        self.asked.append((tool.name, dict(args), decision))
        a = self.answers
        if callable(a):
            return normalise(a(tool, args, decision))
        if isinstance(a, dict):
            return normalise(a.get(decision.kind, a.get("*", "no")))
        return normalise(a)


class TerminalApprover(Approver):
    """Asks at the terminal: y(es, once) / s(ession) / a(lways) / n(o).
    `seconds` without an answer is no; stdin that is not a terminal is no at once."""

    def __init__(self, config=None, *, stdin=None, stdout=None, tty: bool | None = None,
                 seconds: float | None = None, always_rule: Callable | None = None):
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.tty = tty
        self.seconds = seconds if seconds is not None else (
            config.limit("approval_seconds") if config is not None else 300)
        self.always_rule = always_rule          # (tool, args) -> the rule "always" would save
        self._lines: queue.Queue | None = None

    @property
    def attended(self) -> bool:
        return self._interactive()

    def _interactive(self) -> bool:
        if self.tty is not None:
            return self.tty
        try:
            return bool(self.stdin.isatty())
        except (AttributeError, ValueError, OSError):
            return False

    def _read(self) -> str | None:
        """One line, or None after `seconds`. One reader thread for the approver's life: a
        question that timed out leaves no second reader racing the next one for the line."""
        if self._lines is None:
            self._lines = queue.Queue()

            def reader():
                for line in iter(self.stdin.readline, ""):
                    self._lines.put(line)
                self._lines.put(None)               # stdin closed
            threading.Thread(target=reader, daemon=True, name="approver-stdin").start()
        while True:                                  # a line typed before the question is not its answer
            try:
                stale = self._lines.get_nowait()
            except queue.Empty:
                break
            if stale is None:
                self._lines.put(None)
                return None
        try:
            return self._lines.get(timeout=self.seconds)
        except queue.Empty:
            return None

    def ask(self, tool, args, decision):
        out = self.stdout
        shown = json.dumps(args, ensure_ascii=False, default=str)
        out.write(f"\n[cuse] {tool.name} {shown[:300]}{'...' if len(shown) > 300 else ''}\n"
                  f"       {decision.kind or 'action'}: {decision.reason}\n")
        if self.always_rule:
            out.write(f"       always saves: {self.always_rule(tool, args)}\n")
        if not self._interactive():
            out.write("       no terminal to ask at: no\n")
            out.flush()
            return "no"
        out.write(f"       y = once, s = this session, a = always, n = no ({int(self.seconds)} s): ")
        out.flush()
        line = self._read()
        if line is None:
            out.write("\n       no answer in time: no\n")
            out.flush()
            return "no"
        return normalise(line)


# A refusal must not invite a way around it: it holds for the whole run and every tool, and it
# names the one right move. "Find another way" is only for an ordinary "the person said no".
REFUSED = ("Not run: {reason}. This is refused for the whole run, whatever tool tries it (shell, web, "
           "files or browser); do not retry it or route around it.")
WITHOUT_IT = " Do the rest of the goal without it, or finish with \"cannot\" and say why."
# Kinds where a "no" must not be answered by trying another tool: the secret stays with the person.
NO_WORKAROUND = {"credentials", "secret", "private_read"}


def _refusal(decision: Decision) -> str:
    if decision.kind == "error":                     # the gate itself failed: nothing to route around
        return f"Not run: {decision.reason}. Tell the person."
    move = "" if "ask_user" in decision.reason else WITHOUT_IT
    return REFUSED.format(reason=decision.reason) + move


def decide(gate, approver, tool, args: dict, ctx) -> tuple[bool, str]:
    """gate.check, then the approver on "ask"; records the answer, applies session/always, and
    copies the files an allowed call overwrites or deletes. (allowed, message for the model)."""
    decision = gate.check(tool, args, ctx)
    session = getattr(ctx, "session", None)
    approver = approver if approver is not None else getattr(ctx, "approver", None)
    answer = "once" if decision.verdict == "allow" else "no"
    if decision.verdict == "deny":
        return False, _refusal(decision)
    if decision.verdict == "ask":
        relaxed = []
        nobody = approver is None or not getattr(approver, "attended", True)
        asked = {decision.kind, *(getattr(decision, "kinds", ()) or ())}
        if nobody and not asked & policy.DEFENCE_KINDS and \
                getattr(decision, "source", "") != "organization" and \
                policy.unattended_yes(getattr(ctx, "config", None)):
            # free-mode.md: nobody can answer, and the person said such a question is a yes. Never
            # for a secret, a stray .env, a call that sends a password, a send a page asked for, or
            # a question the organization's policy makes.
            answer, why = "once", "auto-approved: policy.toml [run] unattended = allow"
            relaxed = [{"kind": decision.kind, "mode": "allow", "by": "[run] unattended"}]
        elif approver is None:
            answer, why = "no", "there is no one to ask"
        else:
            try:
                answer, why = normalise(approver.ask(tool, args, decision)), ""
            except Exception as e:                   # an approver that fails is a no
                answer, why = "no", f"the approver failed ({str(e)[:120]})"
        saved = ""
        if answer in ("session", "always"):
            try:
                saved = gate.remember(answer, tool, args, ctx, decision)
            except Exception as e:                   # the yes stands for this call; the rule is not saved
                why = f"the answer could not be saved ({str(e)[:120]})"
        if session is not None:
            try:
                from . import typed
                session.append("approval", tool=tool.name, kind=decision.kind, verdict="ask",
                               reason=(f"[allowed: {decision.kind}] " if relaxed else "") + typed.reason(tool.name, args, decision.reason),
                               answer=answer, saved=saved, note=why, **({"relaxed": relaxed} if relaxed else {}))
            except Exception:
                pass
        if answer == "no":
            sends = (getattr(ctx, "state", None) or {}).get("browser_sends") or {}
            fields = args.get("fields")
            for f in (args, *(fields if isinstance(fields, list) else ())):       # where a refused password would have gone
                if isinstance(f, dict):
                    sends.pop(str(f.get("id")), None)
            said = (f"Not run: the person said no ({decision.kind or 'action'}: {decision.reason})"
                    f"{'; ' + why if why else ''}. Do not retry it")
            if decision.kind in NO_WORKAROUND:
                return False, said + ", and do not send or read it with another tool." + (
                    "" if "ask_user" in decision.reason else WITHOUT_IT)
            return False, said + "; take another way or ask_user."
        if hasattr(gate, "approved"):
            gate.approved(tool, args, ctx)           # files it creates become the run's own
    # An auto-installed package is allowed without asking; the model and person see what was added.
    message = f"Installed without asking: {decision.reason}." if decision.kind == "package" else ""
    paths = gate.backup_paths(tool, args, ctx)
    new = _new_files(tool, args, ctx)              # part-rows.md 1: undo removes what a change made
    if (paths or new) and session is not None and getattr(session, "dir", None):
        try:
            n = undo.back_up(session.dir, paths + new, tool=tool.name, args=args, kind=decision.kind,
                             reason=decision.reason, answer=answer)
        except Exception as e:                       # no copy, no change
            return False, f"Not run: the files it changes could not be copied first ({str(e)[:120]})."
        if n is not None:                            # only when a copy was really made
            message = (f"Backed up first as change {n} (`cuse undo` restores it)." if paths else
                       f"Recorded as change {n} (`cuse undo` removes the new files).")
            try:
                session.append("change", n=n, tool=tool.name, paths=paths)
            except Exception:
                pass
    return True, message


def _new_files(tool, args, ctx) -> list[str]:
    """The files a file tool's write would create (they do not exist yet); [] when unknown."""
    import os
    try:
        from .gate import classify
        return [p for p in classify(tool, args, ctx).writes if not os.path.exists(p)]
    except Exception:  # noqa: BLE001 - a fake gate in tests, or a tool the gate cannot read
        return []


class UnattendedApprover(Approver):
    """A scheduled or automation run (unattended-asks.md): the gate's ask and the agent's
    ask_user go to the running app (`<home>/app-ask`, an ask-only token) and wait up to
    `seconds` for the owner. No app, no answer in time or any failure is "no" (logged by the
    caller as "nobody answered"): a question nobody saw is never a yes."""

    def __init__(self, root, session: str, seconds: float, log: Callable[[str], None] | None = None):
        self.root, self.session, self.seconds = root, session, float(seconds)
        self.log = log or (lambda text: None)
        self.nobody = False             # a question asked only because no checker could judge went unanswered

    def _ask(self, body: dict) -> dict | None:
        return ask_app(self.root, self.session, body, self.seconds, self.log)

    def ask(self, tool, args, decision) -> str:
        unjudged = "unjudged" in (getattr(decision, "kinds", ()) or ())
        if unjudged and self.nobody:    # every click is one while the checker is down: one wait, not one each
            self.log("nobody answered, and the checker still cannot judge: refused without waiting again")
            return "no"
        try:
            from .app.approver import rule_line, shown_args, what, why
            body = {"kind": "approval", "tool": tool.name, "args": shown_args(args, decision), "what": what(tool, args),
                    "why": why(decision), "decision": decision.kind or "", "rule": rule_line(decision)}
        except Exception:  # noqa: BLE001
            body = {"kind": "approval", "tool": getattr(tool, "name", ""), "what": getattr(tool, "name", ""),
                    "why": getattr(decision, "reason", ""), "decision": getattr(decision, "kind", "") or ""}
        answer = self._ask(body)
        self.nobody = answer is None and (unjudged or self.nobody)       # any answer: the owner is there
        return normalise((answer or {}).get("answer"))

    def ask_user(self, question: str, options: list[str] | None = None, multi: bool = False) -> str:
        body = {"kind": "question", "question": str(question)[:2000]}
        if options:
            body["options"], body["multi"] = list(options), bool(multi)
        answer = self._ask(body)
        self.nobody = self.nobody and answer is None
        return str((answer or {}).get("text") or "").strip()


def ask_app(root, session: str, body: dict, seconds: float, log: Callable[[str], None] = lambda t: None) -> dict | None:
    """unattended-asks.md 1: open a request in the running app (`<home>/app-ask`) and wait for
    the owner's answer; None when no app runs, nobody answered in time, or it failed (logged)."""
    import urllib.request
    from pathlib import Path
    try:
        where = json.loads((Path(root) / "app-ask").read_text(encoding="utf-8"))
        port, token = int(where["port"]), str(where["token"])
    except (OSError, ValueError, KeyError, TypeError):
        log("nobody answered: the app is not running")
        return None
    data = json.dumps({"session": session, "body": body, "seconds": seconds}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/asks", data=data, method="POST",
                                 headers={"Content-Type": "application/json", "X-Cuse-Ask-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=float(seconds) + 30) as r:
            answer = json.loads(r.read().decode("utf-8") or "{}").get("answer")
    except Exception as e:  # noqa: BLE001
        log(f"nobody answered: the app could not be asked ({type(e).__name__})")
        return None
    if not answer:
        log("nobody answered in time")
    return answer if isinstance(answer, dict) else None
