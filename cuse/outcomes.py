"""Independent completion checks on current-turn receipts, never on model instructions."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import replacing, resources


@dataclass
class Assessment:
    met: int
    total: int
    contradiction: bool
    supported: bool


def current(events):
    start = next((i for i in range(len(events) - 1, -1, -1)
                  if events[i].get("type") == "user" and events[i].get("follow_up")), -1)
    return [e for e in events[start + 1:] if e.get("type") in {"tool", "substep"}
            and e.get("name") not in {"finish", "note", "update_plan", "wait"}]


def _live(name, expected, root):
    # Only recheck artifacts of authorized local file tools, in this workspace.
    # Compare identity before opening, then contents and identity again.
    try:
        path = Path(name)
        if not path.is_absolute() or not path.is_relative_to(root) or path.resolve() != path:
            return False
        if expected is None:
            return replacing.stamp(path) is None
        metadata = {k: v for k, v in expected.items() if k != "sha256"}
        return replacing.stamp(path) == metadata and replacing.fingerprint(path) == expected
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        return False


def assess(run, answer):
    rows = current(run.session.events())
    root = run.ctx.workdir.resolve()
    receipts, files = [], {}
    incomplete = False
    for row in rows:
        name = row.get("name")
        tool = run.tools.get(name)
        if not tool:
            continue
        data = row.get("data") or {}
        if not row.get("dispatched") or not row.get("ok") or row.get("uncertain"):
            incomplete |= bool(row.get("uncertain") or data.get("partial"))
            continue
        if row.get("confidence") != "verified":
            incomplete |= resources.mutates(tool) and name not in resources.STEP_LISTS
            continue
        receipts.append(row)
        if tool.toolset == "files" and name in ("write_file", "move_file", "edit_file"):
            files.update(data.get("file_evidence") or {})
    fresh = {p: _live(p, v, root) for p, v in files.items()}
    bad = not all(fresh.values())
    required = run.ctx.state.get("success_criteria")
    if required is not None:
        # Contracts come only from trusted callers. A clause can compare the final answer
        # or require a verified action and, optionally, its exact published artifact.
        def check(clause):
            if not isinstance(clause, dict):
                return False
            if set(clause) == {"answer"}:
                return isinstance(clause["answer"], str) and clause["answer"] == answer
            if set(clause) not in ({"tool"}, {"tool", "path"}):
                return False
            for row in receipts:
                if row.get("name") != clause["tool"]:
                    continue
                if "path" not in clause:
                    return True
                if not isinstance(clause["path"], str):
                    return False
                p = str(root / clause["path"])
                if fresh.get(p) and files[p] and files[p] == (row["data"].get("file_evidence") or {}).get(p):
                    return True
            return False
        if not isinstance(required, list) or not 0 < len(required) <= 64:
            return Assessment(0, 1, True, False)
        met = sum(check(c) for c in required)
        return Assessment(met, len(required), bad or met != len(required), not incomplete)
    from . import procedures
    proven = procedures.proven(run, answer)
    return Assessment(sum(fresh.values()) + int(proven), len(files) + 1, bad, proven and not incomplete)


def completion(run, status):
    if status == "stopped" or run.ctx.cancel.is_set():
        return "cancelled"
    rows = current(run.session.events())
    if any(e.get("uncertain") for e in rows) or "outstanding effects" in str(run.verified):
        return "uncertain"
    if status == "done" and run.verified == "yes":
        return "verified"
    if status == "plan" or rows and rows[-1].get("name") == "ask_user" and not rows[-1].get("ok"):
        return "awaiting_user"
    if any((e.get("data") or {}).get("partial") or
           e.get("confidence") == "verified" and e.get("ok") for e in rows):
        return "partial"
    return "unverified" if status == "done" else "failed"
