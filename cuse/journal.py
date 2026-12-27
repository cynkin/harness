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

from contextlib import contextmanager
import uuid
import hashlib
import json
import os
import time
from pathlib import Path

from .locking import file_lock
from .session import log_lines

FILE = "journal.jsonl"
# Gate kinds whose effect is outside this PC or cannot be taken back.
OUTSIDE = {"message", "purchase", "account", "credentials", "goal_secret"}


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
        self.run = run or uuid.uuid4().hex
        # Incremental index, accessed only under the file lock. Never cache a torn tail.
        self._latest = {}
        self._offset = 0
        self._identity = None

    # -- reading

    def entries(self) -> list[dict]:
        try:
            lines = log_lines(self.path.read_text(encoding="utf-8", errors="replace"))
        except FileNotFoundError:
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
                first = e if e["state"] == "begun" else first or e
                last = e
        if last is None or last["state"] == "cleared":
            return None
        return {**first, **last, "step": first.get("step"), "began": first.get("t"), "began_run": first.get("run")}

    def guard(self, k: str) -> tuple[str, str]:
        """("run" | "done" | "maybe", what to tell the model)."""
        return self._verdict(self.state(k))

    def _verdict(self, s: dict | None) -> tuple[str, str]:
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

    def unsettled(self, *, current=False) -> list[dict]:
        """Entries begun under an earlier go and never marked: what to tell the person on resume."""
        latest: dict[str, dict] = {}
        for e in self.entries():
            k = e["key"]
            latest[k] = {**latest.get(k, {}), **e} if e["state"] == "unconfirmed" else e
        return [e for e in latest.values()
                if e["state"] in ("begun", "unconfirmed") and (current or e.get("run") != self.run)]

    # -- writing

    @contextmanager
    def _locked(self):
        with file_lock(self.path.with_suffix(".lock"), timeout=5):
            yield

    def _lookup(self, k):
        try:
            f = self.path.open("rb")
        except FileNotFoundError:
            self._latest.clear()
            self._offset = 0
            return None
        with f:
            st = os.fstat(f.fileno())
            identity = (st.st_dev, st.st_ino)
            if self._identity != identity or st.st_size < self._offset:
                self._latest.clear()
                self._offset = 0
                self._identity = identity
            f.seek(self._offset)
            for line in f:
                if line.endswith(b"\n"):
                    self._offset += len(line)
                try:
                    e = json.loads(line)
                except ValueError:
                    # A damaged completion cannot erase an outstanding dispatch.
                    continue
                if not isinstance(e, dict) or not isinstance(e.get("key"), str):
                    continue
                key = e["key"]
                if e.get("state") == "begun":
                    self._latest[key] = dict(e, began_run=e.get("run"))
                elif e.get("state") == "cleared":
                    self._latest.pop(key, None)
                elif e.get("state") in ("done", "unconfirmed"):
                    self._latest[key] = {**self._latest.get(key, {}), **e}
        return self._latest.get(k)

    def _write(self, entry: dict) -> None:
        with self.path.open("ab") as f:
            # _offset covers only complete lines. Inspect a tail only when
            # appending without a lookup or after an interrupted write.
            if f.tell() and f.tell() != self._offset:
                with self.path.open("rb") as reader:
                    reader.seek(-1, os.SEEK_END)
                    if reader.read(1) != b"\n":
                        f.write(b"\n")
            f.write((json.dumps(entry, ensure_ascii=False) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())

    def _append(self, entry: dict) -> None:
        with self._locked():
            self._write(entry)

    def claim(self, k: str, tool: str, what: str, step: int, *, repeatable=False, alternate=None) -> tuple[str, str]:
        """Atomically admit only the first caller, including within one parallel batch."""
        with self._locked():
            existing = self._lookup(k)
            # A changed gate classification must not turn an unanswered once-only
            # dispatch into a fresh repeatable operation, or vice versa.
            other = self._latest.get(alternate)
            if other and (other["state"] != "done" or not other.get("repeatable")):
                if other["state"] == "begun":
                    return "maybe", "Not run again: this operation still needs reconciliation."
                return self._verdict(other)
            if existing and not (repeatable and existing["state"] == "done"):
                if existing["state"] == "begun" and existing.get("run") == self.run:
                    return "maybe", "Not run again: this action is already in progress. Check its effect first."
                return self._verdict(existing)
            self._write(dict(self._begin_entry(k, tool, what, step), repeatable=repeatable))
            return "run", ""

    def begin(self, k: str, tool: str, what: str, step: int | None = None) -> None:
        """Before the action. `what` is a short plain description with secrets already masked."""
        self._append(self._begin_entry(k, tool, what, step))

    def _begin_entry(self, k, tool, what, step):
        return {"key": k, "state": "begun", "tool": tool, "what": str(what)[:200], "step": step,
                "run": self.run, "t": round(time.time(), 3)}

    def done(self, k: str, confirmed: bool = True, note: str = "") -> None:
        """After the action: confirmed when its effect was seen, else "unconfirmed"."""
        self._finish(k, "done" if confirmed else "unconfirmed", note)

    def failed(self, k: str) -> None:
        """The action did not happen (refused, or the tool failed before sending): forget it."""
        self._finish(k, "cleared", "")

    def _finish(self, k, state, note):
        with self._locked():
            entry = self._lookup(k)
            if not entry or entry.get("run") != self.run or entry["state"] != "begun":
                raise OSError("The action reservation changed")
            self._write({"key": k, "state": state, "note": str(note)[:200],
                         "run": self.run, "t": round(time.time(), 3)})

    def clear(self, k: str) -> None:
        """The person said it may happen again."""
        self.reconcile(k, completed=False, evidence="person authorized retry")

    def reconcile(self, k: str, *, completed: bool, evidence: str) -> None:
        """An explicit operator decision or independent evidence. Never a model assertion."""
        if not evidence.strip():
            raise ValueError("Reconciliation needs evidence")
        with self._locked():
            previous = self._lookup(k)
            if not previous:
                raise ValueError("Unknown action")
            self._write({"key": k, "state": "done" if completed else "cleared",
                         "recovered": True, "note": evidence[:200],
                         "run": self.run, "t": round(time.time(), 3)})
