"""Claude Code with cuse's arms: this session only gets the cuse-hands gate.

    python scripts/claude_cuse.py                 # in the folder you are in
    python scripts/claude_cuse.py D:\\some\\project

Every other Claude Code session is untouched: the hook lives in a settings file
passed with --settings, never in ~/.claude/settings.json, so your own projects
pay nothing for it (no hook runs, no tokens).
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHON = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
SETTINGS = os.path.join(ROOT, "runs", "hands", "claude-settings.json")


def settings():
    return {"hooks": {"PreToolUse": [{
        "matcher": "Bash|PowerShell|Write|Edit|MultiEdit|NotebookEdit",
        "hooks": [{"type": "command", "command": f'"{PYTHON}" -m agent.hands.hook', "timeout": 900}]}]}}


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(settings(), f, indent=2)
    print(f"Claude Code with cuse-hands in {folder} (the gate is on for this session only)")
    sys.exit(subprocess.call(["claude", "--settings", SETTINGS], cwd=folder, shell=True))


if __name__ == "__main__":
    main()
