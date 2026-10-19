"""The gate in front of Claude Code's own arms: a PreToolUse hook (docs/designs/hands.md).

Claude Code already runs commands and writes files; this decides, before each
one, whether it may. Read: nothing said, Claude Code's own permissions apply.
Risky: the panel card, the edges running red. High: the card, then Windows
Hello. A yes is "allow" (the files it names are copied first); anything else
is "deny", with why, which Claude reads.

    {"hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell|Write|Edit|MultiEdit|NotebookEdit",
      "hooks": [{"type": "command", "timeout": 900,
                 "command": "E:\\\\PROJECTS\\\\cuse\\\\.venv\\\\Scripts\\\\python.exe -m agent.hands.hook"}]}]}}
"""
import json
import shutil
import sys
import time
from pathlib import Path

from .. import config
from . import risk

BACKUPS = config.RUNS_DIR / "hands"
BIGGEST = 50 * 1024 * 1024          # bytes: a bigger file is not copied (said in the record)
COMMANDS = {"Bash", "PowerShell"}
WRITES = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def verdict(tool, given, cwd):
    """(verdict, what runs, detail) for one tool call, or None for a tool not gated."""
    if tool in COMMANDS:
        command = given.get("command", "")
        return risk.judge(command, cwd), command, f"in {cwd}"
    if tool in WRITES:
        path = given.get("file_path") or given.get("notebook_path") or ""
        p = Path(cwd, path)
        detail = (given.get("old_string", "")[:300] + "\n->\n" + given.get("new_string", "")[:300]
                  if "old_string" in given else f"{len(given.get('content', ''))} characters")
        return risk.for_write(p), f"{tool.lower()} {p}", detail
    return None


def back_up(tool, given, cwd, v, how):
    """Copies of the existing files the call names, and the change's record."""
    change = time.strftime("%Y%m%d-%H%M%S")
    folder = BACKUPS / change
    folder.mkdir(parents=True, exist_ok=True)
    if tool in WRITES:
        names = [given.get("file_path") or given.get("notebook_path") or ""]
    else:
        names = list(risk.paths(given.get("command", ""), cwd))
    kept, skipped = {}, []
    for i, name in enumerate(names):
        p = Path(cwd, name).resolve()
        if p.is_file() and p.stat().st_size <= BIGGEST:
            copy = folder / f"{i}_{p.name}"
            shutil.copy2(p, copy)
            kept[str(p)] = copy.name
        elif p.exists():
            skipped.append(str(p))                  # a folder, or too big
    (folder / "change.json").write_text(json.dumps(
        {"tool": tool, "input": given, "cwd": cwd, "level": v.level, "why": v.why, "jev": v.jev,
         "allowed": how, "kept": kept, "not_kept": skipped}, indent=1), encoding="utf-8")
    return change


def decide(event, ask=None):
    """The hook's answer to one PreToolUse event: a dict to print, or None (say nothing)."""
    from . import consent
    tool, given = event.get("tool_name", ""), event.get("tool_input") or {}
    cwd = event.get("cwd") or str(Path.cwd())
    found = verdict(tool, given, cwd)
    if not found:
        return None
    v, title, detail = found
    if v.level == risk.READ:
        if tool in WRITES and not Path(cwd, title.split(" ", 1)[1]).exists():
            size = len((given.get("content") or "").encode("utf-8"))
            return {"systemMessage": f"cuse-hands: new file {title.split(' ', 1)[1]}, {size / 1024:.1f} KB"}
        return None
    allowed, how = (ask or consent.ask)(v.level, title, detail, v.why)
    if allowed:
        change = back_up(tool, given, cwd, v, how)
        why = f"cuse-hands: {v.level}, {how}; backed up as {change} (scripts/hands_undo.py {change})"
    else:
        why = f"cuse-hands: {v.level} ({'; '.join(v.why)}), {how}. Do not retry it; ask the person."
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "allow" if allowed else "deny",
                                   "permissionDecisionReason": why}}


def main():
    try:
        event = json.loads(sys.stdin.read() or "{}")
        from .consent import log            # issue 57: is the hook run more than once for one call?
        log(f"hook {event.get('tool_name')} {event.get('tool_use_id', '')} "
            f"{str((event.get('tool_input') or {}).get('command', ''))[:60]!r}")
        answer = decide(event)
    except Exception as e:               # the gate failing is a no, never a silent yes
        answer = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": f"cuse-hands failed ({str(e)[:200]}): not run"}}
    if answer:
        print(json.dumps(answer))


if __name__ == "__main__":
    main()
