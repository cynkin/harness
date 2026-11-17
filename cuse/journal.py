"""The journal of things that cannot be repeated (docs/designs/bridge.md, section 2).

An action with an effect outside this PC (a message sent, a form submitted, a payment, a post,
a delete outside the working folder) is written here before it runs and marked after. A run
that is resumed, retried or replayed asks the journal first:

  * done already            -> it is not run again; the model is told when it was done;
  * begun, never marked     -> it may have happened (a crash in between). It is never repeated
                               silently: the person is told and decides;
  * unknown                 -> it runs.

The key is the tool and its arguments in a canonical form, so the same action is recognised
whatever order its arguments were written in. The file is append-only JSON lines in the
session folder; a line that cannot be read is skipped, never trusted.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

FILE = "journal.jsonl"
# Gate kinds whose effect is outside this PC or cannot be taken back.
OUTSIDE = {"message", "purchase", "account", "credentials", "goal_secret"}
_lock = threading.Lock()


def needs(kinds, effect: str = "", outside_delete: bool = False) -> bool:
    """Does a call with these gate kinds belong in the journal?"""
    return bool(OUTSIDE & set(kinds)) or effect == "external" and "download" not in set(kinds) or outside_delete


def key(tool: str, args: dict) -> str:
    """One key for one action: the tool and its arguments, keys sorted, spaces in text folded."""
    def fold(v):
        if isinstance(v, dict):
            return {str(k): fold(x) for k, x in sorted(v.items(), key=lambda kv: str(kv[0]))}
        if isinstance(v, (list, tuple)):
            return [fold(x) for x in v]
        if isinstance(v, str):
            return " ".join(v.split())
        return v
    text = json.dumps([tool, fold(args or {})], sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


class Journal:
    """The journal of one session. `run` names this process's go at the session: an entry begun
    under another `run` and never marked is one that may have happened."""

    def __init__(self, folder, run: str | None = None):
        self.path = Path(folder) / FILE
        self.run = run or f"{os.getpid()}-{int(time.time() * 1000)}"

    # -- reading

    def entries(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and isinstance(e.get("key"), str) and e.get("state") in ("begun", "done", "unconfirmed", "cleared"):
                out.append(e)
        return out

    def state(self, k: str) -> dict | None:
        """The latest word on `k`: its last entry, with the step and time it began; None if unknown."""
        first = last = None
        for e in self.entries():
            if e["key"] == k:
                first = first or e
                last = e
        if last is None or last["state"] == "cleared":
            return None
        return {**last, "step": first.get("step"), "began": first.get("t"), "began_run": first.get("run")}

    def guard(self, k: str) -> tuple[str, str]:
        """("run" | "done" | "maybe", what to tell the model)."""
        s = self.state(k)
        if s is None:
            return "run", ""
        when = f"at step {s['step']}" if s.get("step") is not None else "earlier"
        what = s.get("what") or "this action"
        if s["state"] == "done":
            return "done", (f"Not run again: {what} was already done {when} in this task. "
                            f"If it truly must happen a second time, ask the person with ask_user.")
        if s["state"] == "unconfirmed":
            return "maybe", (f"Not run again: {what} was sent {when} but its effect was not seen. Check whether "
                             f"it happened before anything else; ask the person if you cannot tell.")
        if s.get("began_run") == self.run:
            return "run", ""                         # begun a moment ago by this same go: the call itself
        return "maybe", (f"Not run again: {what} was started {when} and the run stopped before it was marked "
                         f"done, so it may have happened. Check first; ask the person if you cannot tell.")

    def unsettled(self) -> list[dict]:
        """Entries begun under an earlier go and never marked: what to tell the person on resume."""
        latest: dict[str, dict] = {}
        for e in self.entries():
            latest[e["key"]] = e
        return [e for e in latest.values() if e["state"] == "begun" and e.get("run") != self.run]

    # -- writing

    def _append(self, entry: dict) -> None:
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())                 # on disk before the action is allowed to run

    def begin(self, k: str, tool: str, what: str, step: int | None = None) -> None:
        """Before the action. `what` is a short plain description with secrets already masked."""
        self._append({"key": k, "state": "begun", "tool": tool, "what": str(what)[:200], "step": step,
                      "run": self.run, "t": round(time.time(), 3)})

    def done(self, k: str, confirmed: bool = True, note: str = "") -> None:
        """After the action: confirmed when its effect was seen, else "unconfirmed"."""
        self._append({"key": k, "state": "done" if confirmed else "unconfirmed", "note": str(note)[:200],
                      "run": self.run, "t": round(time.time(), 3)})

    def failed(self, k: str) -> None:
        """The action did not happen (refused, or the tool failed before sending): forget it."""
        self._append({"key": k, "state": "cleared", "run": self.run, "t": round(time.time(), 3)})

    def clear(self, k: str) -> None:
        """The person said it may happen again."""
        self.failed(k)
