"""Investigate a bug you just reproduced: evidence for Agent Y, round after round.

    python scripts/investigate.py "Save in my app shows 'Access denied' and nothing is written"

Reproduce the bug first, leave it on screen, then run this. The investigator
reads (screen, windows, terminals, event log, processes, files Agent Y asks
for) and never changes anything: no commands, no clicks, no typing. Agent Y
(DeepSeek, for now) asks for more until it can say what is wrong. It asks you
only for what it cannot read: reproducing the bug again, opening a window.

--path  a folder the bug belongs to (a project, an app's data folder): its
        recently changed files are part of the first sweep.
--window words of the window the bug is in, when it is not the one in front.
--countdown seconds to wait first, to bring the bug's window to the front.

Everything lands in runs/investigations/<time>/ (CUSE_INVESTIGATIONS moves it):
report.md, evidence/, requests/, responses/, conversation.json.
docs/designs/investigator.md.
"""
import argparse
import sys
import time

from agent import investigate

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("description", help="the bug in your words: what you did, what you expected, what happened")
    ap.add_argument("--path", help="a folder the bug belongs to")
    ap.add_argument("--window", help="words of the window the bug is in")
    ap.add_argument("--rounds", type=int, help="the most rounds Agent Y may ask for more")
    ap.add_argument("--countdown", type=int, default=0, help="seconds to wait before the first sweep")
    a = ap.parse_args()
    for n in range(a.countdown, 0, -1):
        print(f"  first sweep in {n}...", end="\r", flush=True)
        time.sleep(1)
    result = investigate.investigate(a.description, path=a.path, window=a.window, rounds=a.rounds)
    print()
    print(f"STATUS: {result['status']}  (confidence {result['confidence']}, {result['rounds']} rounds, "
          f"{result['seconds']} s)")
    print(f"\nDIAGNOSIS:\n{result['diagnosis']}\n\nSUGGESTED FIX:\n{result['solution']}")
    print(f"\nreport: {result['workspace']}\\report.md")


if __name__ == "__main__":
    main()
