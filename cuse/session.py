"""A run's history as an append-only log of events, one JSON line each.

The log is the truth: everything the model sees is an event first, and messages() is a
pure function of the log. So a run can be replayed, resumed and tested from a recorded
log, and the history is only ever appended (which is what lets the prompt cache).
See docs/designs/harness.md, "Context".

Event types (every event also has "seq", its line number from 0, and "t", the time):
  start       goal                         the run's goal; not a message
  system      content                      the system prompt
  user        content                      the goal message (and anything the person adds)
  assistant   message, model, seconds, usage   the model's reply, kept verbatim
  tool        call_id, name, args, content, ok, changed, signature, seconds, saved, data
                                           one tool result; content is exactly what the model reads
  reminder    kinds, content               a note from the harness, sent as a user message
  approval    tool, args, verdict, kind, reason, answer
  verify      ok, reason                   the finish check
  compaction  stage, stubs, covers, summary   stage 1: stubs {seq: one line} replace tool results;
                                           stage 2: summary replaces events covers[0]..covers[1]
  end         status, answer, steps, seconds, usage, verified
  pause       on                           the app paused (on true) or resumed (on false) the run
  checkpoint  label, backup                a named point; backup is undo.mark() at that moment
  fork        source, at                   this log is session `source` up to seq `at` (a rewind)
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path

MESSAGE_TYPES = ("system", "user", "assistant", "tool", "reminder")
NOT_RUN = "Not run: the run stopped before this call."
_last_stamp = 0
_stamp_lock = threading.Lock()


class Session:
    def __init__(self, id: str, dir: Path, events: list[dict] | None = None):
        self.id = id
        self.dir = Path(dir)
        self._events: list[dict] = list(events or [])
        self._lock = threading.Lock()
        self.listener = None            # called with each new event (the CLI shows progress with it)
        # Secrets of the person's request, placeholder -> value (cuse/held.py). Only in memory:
        # every event is written with them replaced, so no log line or model request has one.
        self.held: dict[str, str] = {}
        # The placeholders the person supplied. Only these count as the person's secret at the
        # gate; a value a model wrote (a sub-agent's task, a forked task) is held but not given.
        self.given: set[str] = set()

    @classmethod
    def new(cls, goal: str, root: Path = Path("runs/sessions"), workdir: Path | str | None = None,
            held: dict[str, str] | None = None, given=None, context: str = "", **extra) -> "Session":
        """A fresh session. Ids sort by the time they were made. `workdir` goes in the start
        event, so `cuse -c` can find the newest session of a working folder. `extra` fields go in
        the start event too (`scheduled="<id>"` for a scheduled run).

        `held` and `given`: a parent's held secrets and which of them the person supplied
        (cuse/held.py), for a sub-agent's session. With `held`, the goal is a model's words: a
        secret in it is held (kept out of the log) but never given. `context`: the
        parent's request, which may name the site the task is for."""
        global _last_stamp
        with _stamp_lock:               # strictly increasing within this process, even in one microsecond
            micros = _last_stamp = max(time.time_ns() // 1000, _last_stamp + 1)
        sid = (time.strftime("%Y%m%d-%H%M%S", time.localtime(micros / 1e6))
               + f"-{micros % 1_000_000:06d}-{secrets.token_hex(2)}")
        session = cls(sid, Path(root) / sid)
        session.dir.mkdir(parents=True, exist_ok=False)
        from .held import hold
        if held is None:                # the person's request
            goal, session.held = hold(goal)
            session.given = set(session.held)
        else:                           # a model's words, with the parent's secrets
            goal, session.held = hold(goal, held, context=context)
            session.given = set(given or ()) & set(held)
        session.append("start", goal=goal, **({"workdir": str(Path(workdir).resolve())} if workdir else {}), **extra)
        return session

    @staticmethod
    def newest(root: Path, workdir: Path | str) -> str | None:
        """The id of the newest session started in `workdir` (by its start event), or None."""
        root, want = Path(root), os.path.normcase(str(Path(workdir).resolve()))
        if not root.is_dir():
            return None
        for path in sorted((p for p in root.iterdir() if (p / "events.jsonl").is_file()), reverse=True):
            try:
                with open(path / "events.jsonl", encoding="utf-8") as f:
                    start = json.loads(f.readline() or "{}")
            except (OSError, ValueError):
                continue
            if start.get("workdir") and os.path.normcase(start["workdir"]) == want:
                return path.name
        return None

    def fork_last(self) -> "Session":
        """A fork of the whole log (cuse --fork, /fork): the conversation goes on in the copy."""
        if not self._events:
            raise ValueError(f"session {self.id} is empty")
        return self.fork(self._events[-1]["seq"])

    def ended(self) -> bool:
        """Did the run end (finished, gave up, ran out), rather than stop or crash midway?"""
        ends = [e for e in self._events if e["type"] == "end"]
        return bool(ends) and ends[-1].get("status") != "stopped"

    @classmethod
    def load(cls, session_id: str, root: Path = Path("runs/sessions")) -> "Session":
        """A recorded session, to resume or replay. A last line cut short by a crash is dropped."""
        dir = Path(root) / session_id
        events = []
        for line in (dir / "events.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                break
        return cls(session_id, dir, events)

    def fork(self, seq: int, **start) -> "Session":
        """A new session beside this one whose log is this one's events up to and including
        `seq`, then a `fork` event naming where it came from. This session is not changed.
        The fork can be carried on with loop.run(..., session=fork, follow_up=text). `start`
        fields are added to the copied start event (a forked sub-agent's parent, parent_n, kind:
        cache-forks.md, B2); they are not messages, so the model's history is unchanged."""
        keep = [e for e in self._events if e["seq"] <= seq]
        if not keep or keep[-1]["seq"] != seq:
            raise ValueError(f"no event {seq} in session {self.id}")
        if start and keep[0].get("type") == "start":
            keep[0] = {**keep[0], **start}
        fork = Session.new(self.goal, root=self.dir.parent)
        fork.held, fork.given = dict(self.held), set(self.given)
        lines = [json.dumps(e, ensure_ascii=False, default=str) for e in keep]
        (fork.dir / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        fork._events = [json.loads(line) for line in lines]
        fork.append("fork", source=self.id, at=seq)
        return fork

    @property
    def goal(self) -> str:
        return next((e["goal"] for e in self._events if e["type"] == "start"), "")

    def hold_person(self, text: str) -> str:
        """`text`, the person's own words, with its secrets held (cuse/held.py) and given: they
        count as the person's at the gate."""
        from .held import hold
        before = set(self.held)
        text, self.held = hold(text, self.held, context=self.goal)
        self.given |= set(self.held) - before
        return text

    def hold_model(self, text: str) -> str:
        """`text`, a model's words (a forked sub-agent's task): its secrets are kept out of the
        log, but never count as the person's."""
        from .held import hold
        text, self.held = hold(text, self.held, context=self.goal)
        return text

    def append(self, type: str, **fields) -> dict:
        """Write one event as one JSON line and return it as it will read back."""
        if fields.get("from_person") and isinstance(fields.get("content"), str):
            fields["content"] = self.hold_person(fields["content"])   # a note the person sends
        if self.held:
            from .held import scrub
            fields = scrub(fields, self.held)
        with self._lock:
            event = {"seq": len(self._events), "t": round(time.time(), 3), "type": type, **fields}
            line = json.dumps(event, ensure_ascii=False, default=str)
            with open(self.dir / "events.jsonl", "a", encoding="utf-8") as f:
                f.write(line + "\n")
            event = json.loads(line)        # what a reload will see, so messages() agree
            self._events.append(event)
        if self.listener:
            try:
                self.listener(event)
            except Exception:           # a display that fails never stops the run
                pass
        return event

    def events(self) -> list[dict]:
        return list(self._events)

    def messages(self) -> list[dict]:
        """The model-visible history, derived from the log."""
        return [m for _, m in self.entries()]

    def entries(self) -> list[tuple[int, dict]]:
        """The history as (seq, message) pairs; a summary carries the seq of the first event it covers.

        Compaction is applied here, never by rewriting the log: stubs replace the text of the
        tool results they name, and the newest summary stands in for the events it covers.
        A tool call left without a result (a crash or Ctrl+C mid-reply) gets a "not run" result
        so the history stays valid for the API.
        """
        stubs: dict[int, str] = {}
        unreasoned: set[int] = set()    # replies of earlier turns whose reasoning a compaction dropped
        ranges: list[tuple[int, int, str]] = []
        for e in self._events:
            if e["type"] == "compaction":
                stubs.update({int(k): v for k, v in (e.get("stubs") or {}).items()})
                unreasoned.update(int(s) for s in e.get("reasoning") or [])
                if e.get("summary") and e.get("covers"):
                    lo, hi = e["covers"]
                    ranges = [r for r in ranges if not (lo <= r[0] and r[1] <= hi)]
                    ranges.append((lo, hi, e["summary"]))

        out: list[tuple[int, dict]] = []
        waiting: list[str] = []         # call ids of the last assistant message still without a result

        def close_calls(seq: int) -> None:
            for call_id in waiting:
                out.append((seq, {"role": "tool", "tool_call_id": call_id, "content": NOT_RUN}))
            waiting.clear()

        for e in self._events:
            seq, kind = e["seq"], e["type"]
            if kind not in MESSAGE_TYPES:
                continue
            covering = next((r for r in ranges if r[0] <= seq <= r[1]), None)
            if covering:
                if seq == covering[0]:
                    close_calls(seq)
                    out.append((seq, {"role": "user", "content": covering[2]}))
                continue
            if kind == "tool":
                if e.get("call_id") not in waiting:
                    continue            # its call was summarised away
                waiting.remove(e["call_id"])
                out.append((seq, {"role": "tool", "tool_call_id": e["call_id"],
                                  "content": stubs.get(seq, e.get("content", ""))}))
                continue
            close_calls(seq)
            if kind == "assistant":
                message = dict(e["message"])
                message.setdefault("role", "assistant")
                if seq in unreasoned:
                    message.pop("reasoning_content", None)
                out.append((seq, message))
                waiting = [c["id"] for c in message.get("tool_calls") or []]
            elif kind == "system":
                out.append((seq, {"role": "system", "content": e["content"]}))
            else:                       # user, reminder
                out.append((seq, {"role": "user", "content": e["content"]}))
        close_calls(len(self._events))
        return out

    def save_output(self, text: str) -> Path:
        """Keep a long tool output in <dir>/out/ so the model can page through it with read_file."""
        out = self.dir / "out"
        out.mkdir(exist_ok=True)
        with self._lock:
            path = out / f"{len(list(out.iterdir())) + 1:04d}.txt"
            path.write_text(text, encoding="utf-8")
        return path.resolve()
