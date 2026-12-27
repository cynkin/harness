"""Questions to the person through the app: approvals for the gate, and the agent's ask_user.

A request is published on the stream and the asking thread waits until the interface answers
(POST /api/requests/{rid}), the run is stopped, or limits.approval_seconds pass. No answer is
a "no" (for a question: no text). The person sees WHAT the call would do in plain words and
WHY it is asked, both from the gate's Decision.
"""
from __future__ import annotations

import itertools
import json
import secrets
import threading
from dataclasses import dataclass, field

from ..approve import Approver, normalise
from ..tools.core import NotAnswered

ARG_CHARS = 400         # one argument's value, as shown
WHAT_CHARS = 300


@dataclass
class Request:
    id: str
    session: str
    body: dict                              # what the stream carries as "request"
    done: threading.Event = field(default_factory=threading.Event)
    answer: dict | None = None
    n: int = field(default_factory=itertools.count().__next__)      # in the order they were made


class Requests:
    """The pending requests of every session. `on_change(session, kind, request)` is told when
    one opens ("request") and when it is settled ("settled")."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.open: dict[str, Request] = {}
        self.offers: dict[str, Request] = {}        # choices of the person's that nothing waits for, never settled by answer()
        self.lock = threading.Lock()

    def ask(self, session: str, body: dict, seconds: float) -> dict | None:
        """Publish a request and wait for its answer; None when nobody answered in time."""
        rid = secrets.token_hex(6)
        request = Request(rid, session, {"id": rid, **body})
        with self.lock:
            self.open[rid] = request
        self.on_change(session, "request", request)
        request.done.wait(max(0.0, seconds))
        with self.lock:
            self.open.pop(rid, None)
        self.on_change(session, "settled", request)
        return request.answer

    def answer(self, rid: str, answer: dict) -> bool:
        """Settle a request; False when there is no such open request."""
        with self.lock:
            request = self.open.get(rid)
            if request is None or request.done.is_set():
                return False
            request.answer = answer
            request.done.set()
        return True

    def settle(self, rid: str, why: str) -> bool:
        """End a question without an answer of the person's; the model is told `why`, in cuse's voice."""
        return self.answer(rid, {"not_answered": why})

    def cancel(self, session: str) -> None:
        """Settle every open request of a session with no answer (the run is stopping)."""
        with self.lock:
            requests = [r for r in self.open.values() if r.session == session]
        for r in requests:
            r.done.set()

    def body(self, rid: str) -> dict | None:
        """What an open request asks (as the gate described it), or None. The remote listener
        decides from this, never from what a phone says about the request."""
        with self.lock:
            request = self.open.get(rid) or self.offers.get(rid)
            return dict(request.body) if request is not None and not request.done.is_set() else None

    def offer(self, session: str, body: dict) -> str:
        """A choice the person may make at the PC (server.answer, behind the same guard as an answer). In place of the session's last one."""
        rid = secrets.token_hex(6)
        with self.lock:
            self._drop_offers(session)
            self.offers[rid] = Request(rid, session, {"id": rid, **body})
        return rid

    def _drop_offers(self, session: str) -> bool:
        gone = [k for k, r in self.offers.items() if r.session == session]
        for k in gone:
            del self.offers[k]
        return bool(gone)

    def withdraw(self, session: str) -> bool:
        """The session's offer is over; False when it had none."""
        with self.lock:
            return self._drop_offers(session)

    def offered(self, rid: str) -> Request | None:
        with self.lock:
            return self.offers.get(rid)

    def has_offer(self, session: str) -> bool:
        with self.lock:
            return any(r.session == session for r in self.offers.values())

    def questions(self, session: str) -> list[Request]:
        """The agent's own questions still open."""
        with self.lock:
            return [r for r in self.open.values() if r.session == session and r.body.get("kind") == "question" and not r.done.is_set()]

    def pending(self, session: str | None = None) -> list[dict]:
        with self.lock:
            return [r.body for r in self.open.values() if session is None or r.session == session]

    def sessions_waiting(self) -> set[str]:
        with self.lock:
            return {r.session for r in self.open.values()}


def _short(value, n: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def shown_args(args: dict, decision=None) -> dict:
    """The arguments as the card shows them: every value cut to ARG_CHARS. With them the whole name of a
    control that `why` shows only the two ends of."""
    shown = {str(k): _short(v, ARG_CHARS) for k, v in (args or {}).items()}
    if label := getattr(decision, "label", ""):
        shown["the control's whole name"] = label
    return shown


SUBJECT_KEYS = ("command", "path", "url", "label", "name", "app", "query", "text", "to")


def what(tool, args: dict) -> str:
    """The call in plain words: the tool's name as words, then its main argument."""
    words = tool.name.replace("_", " ")
    subject = next((args[k] for k in SUBJECT_KEYS if args.get(k) not in (None, "")), None)
    if subject is None and args:
        subject = args
    return _short(f"{words}: {subject if isinstance(subject, str) else _short(subject, WHAT_CHARS)}"
                  if subject is not None else words, WHAT_CHARS)


def why(decision) -> str:
    """The gate's reason is already a short sentence for the person (cuse/gate.py, plain)."""
    return _short(decision.reason or (decision.kind or "action").replace("_", " "), WHAT_CHARS)


def rule_line(decision) -> str:
    """Which rule decided, and where it was written (policy.provenance), or ""."""
    from .. import policy
    try:
        return _short(policy.provenance(decision), WHAT_CHARS)
    except Exception:
        return ""


def always_allowed(decision) -> bool:
    """Is "Always" worth offering? Not when the gate would not save it (Gate.can_always: an
    organization's or a project's ask, a kind no rule may allow)."""
    from ..gate import Gate
    try:
        return bool(Gate.can_always(Gate.__new__(Gate), decision))
    except Exception:
        return False


class AppApprover(Approver):
    """The gate's "ask" for one session, answered in the app."""

    def __init__(self, requests: Requests, session: str, seconds: float):
        self.requests, self.session, self.seconds = requests, session, seconds

    def ask(self, tool, args, decision) -> str:
        body = {"kind": "approval", "tool": tool.name, "args": shown_args(args, decision),
                "what": what(tool, args), "why": why(decision), "decision": decision.kind or "",
                "rule": rule_line(decision), "always": always_allowed(decision)}
        answer = self.requests.ask(self.session, body, self.seconds)
        return normalise((answer or {}).get("answer"))

    def ask_user(self, question: str, options: list[str] | None = None, multi: bool = False) -> str:
        """The agent's ask_user: the person's text, or "" when nobody answered. With options the
        app shows them as buttons (checkboxes when multi) and an "other" box; it answers with the
        option's words, or the person's own."""
        body = {"kind": "question", "question": _short(question, 2000)}
        if options:
            body["options"], body["multi"] = list(options), bool(multi)
        answer = self.requests.ask(self.session, body, self.seconds) or {}
        if answer.get("not_answered"):          # Requests.settle: cuse's words, never the person's
            return NotAnswered(answer["not_answered"])
        return str(answer.get("text") or "").strip()
