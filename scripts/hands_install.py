"""Put the cuse-hands gate in front of every Claude Code session on this PC, or take it out.

    python scripts/hands_install.py            # add the PreToolUse hook to ~/.claude/settings.json
    python scripts/hands_install.py --remove

A copy of the settings is kept next to them first (settings.json.before-cuse-hands).
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
COMMAND = f'"{os.path.join(ROOT, ".venv", "Scripts", "python.exe")}" -m agent.hands.hook'
ENTRY = {"matcher": "Bash|PowerShell|Write|Edit|MultiEdit|NotebookEdit",
         "hooks": [{"type": "command", "command": COMMAND, "timeout": 900}]}


def ours(entry):
    return any("agent.hands.hook" in h.get("command", "") for h in entry.get("hooks", []))


def main():
    settings = {}
    if os.path.exists(SETTINGS):
        with open(SETTINGS, encoding="utf-8") as f:
            settings = json.load(f)
        shutil.copy2(SETTINGS, SETTINGS + ".before-cuse-hands")
    pre = settings.setdefault("hooks", {}).setdefault("PreToolUse", [])
    pre[:] = [e for e in pre if not ours(e)]
    if "--remove" not in sys.argv:
        pre.append(ENTRY)
    if not pre:
        del settings["hooks"]["PreToolUse"]
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
    print(("removed from " if "--remove" in sys.argv else "added to ") + SETTINGS +
          "; new Claude Code sessions pick it up")


if __name__ == "__main__":
    main()
