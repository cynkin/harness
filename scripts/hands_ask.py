"""The cuse-hands gate on one command, end to end, running nothing.

    python scripts/hands_ask.py "Rename-Item a.txt b.txt"
    python scripts/hands_ask.py "Remove-Item -Recurse build"

Prints the verdict (rules, then Jev); for risky or high it asks you: the panel
card with the edges running red, and for high Windows Hello after your yes.
Prints what you answered. The command itself is never run.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
if os.path.exists(VENV) and os.path.normcase(sys.executable) != os.path.normcase(VENV):
    import subprocess                   # run under the project's own Python (the system one lacks requests)
    sys.exit(subprocess.call([VENV, os.path.abspath(__file__), *sys.argv[1:]]))
sys.path.insert(0, ROOT)

from agent.hands import consent, risk  # noqa: E402


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    command, cwd = sys.argv[1], os.getcwd()
    v = risk.judge(command, cwd)
    print(f"{v.level}: {'; '.join(v.why) or 'it only reads'}  (Jev: {v.jev or 'not asked'})")
    if v.level == risk.READ:
        print("read: would run unasked (not run: this is a check)")
        return
    allowed, how = consent.ask(v.level, command, cwd, v.why)
    print(f"{'allowed' if allowed else 'not allowed'}: {how}  (not run: this is a check)")


if __name__ == "__main__":
    main()
