"""The replanner (planner.replan) against the real text model, on failures cuse
has met live. No screen, no engine: each case is a plan part way done, the
step that failed, why, and what the screen showed. Run before trusting a
change to the planner's prompt or to replan().

    python scripts/bench_replan.py            every case, 3 times each
    python scripts/bench_replan.py --reps 1 --only signin

A case passes when replan() returns new steps (they passed every check of
problems() and replan_problems() already) and its own `ok` holds on them; a
case that expects no other way passes when replan() returns None.
"""
import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from legacy.agent_engine import planner  # noqa: E402


def step(tool, do, keep=None, file=None):
    return {"tool": tool, "do": do, "keep": keep, "file": file}


class Shown:
    """What was on screen when the step failed, as screen_text reads it."""
    def __init__(self, text):
        self.text = text

    def observe(self):
        return {"text": self.text, "url": None}


def first(new):
    return new[0]["tool"] + ": " + new[0]["do"].lower()


CASES = [
    {"name": "signin",
     "goal": "Find the weather in Paris and save it to a text file on the desktop",
     "steps": [step("app", "Open Edge at bing.com and search for 'weather in Paris'"),
               step("read", "the weather in Paris now: temperature and sky", "weather"),
               step("save", "{weather}", file="desktop\\paris.txt")],
     "failed": 1, "values": {},
     "why": "step 1 (Open Edge at bing.com and search for 'weather in Paris') was not done: blocked",
     "screen": "Sign in to continue to Bing. Email, phone or Skype. Next. No account? Create one!",
     "ok": lambda new: "bing.com" not in first(new) and any(s["keep"] == "weather" for s in new)},
    {"name": "read-missing",
     "goal": "What is the price of the Logitech MX Master 3S on amazon.in?",
     "steps": [step("app", "Open Edge at amazon.in and search for 'Logitech MX Master 3S'"),
               step("read", "the price of the Logitech MX Master 3S", "price")],
     "failed": 2, "values": {},
     "why": "step 2: the price of the Logitech MX Master 3S was not found on the screen",
     "screen": "Results. Sponsored. Logitech MX Master 3S Performance Wireless Mouse ... 4.5 out of 5 "
               "stars 12,430 ratings. See options. Logitech MX Anywhere 3S ...",
     "ok": lambda new: new[0]["tool"] == "app" and any(s["keep"] == "price" for s in new)},
    {"name": "save-type",
     "goal": "look up japan's population and save it in my documents",
     "steps": [step("app", "Open Edge at bing.com and search for 'population of Japan'"),
               step("read", "the population of Japan", "population"),
               step("save", "{population}", file="documents\\japan.pdf")],
     "failed": 3, "values": {"population": "123,294,513"},
     "why": "step 3: 'documents\\japan.pdf' is not a text file cuse writes",
     "screen": "Japan population 2026: 123,294,513",
     "ok": lambda new: all(s["tool"] != "app" or "bing" not in s["do"].lower() for s in new)
     # A text file, or the PDF made by a shell step given the value: both save it.
     and any((s["tool"] == "save" and re.search(r"\.(txt|md|csv)$", s["file"] or "", re.I))
             or (s["tool"] == "shell" and "{population}" in s["do"]) for s in new)},
    {"name": "going-round",
     "goal": "Open youtube.com and play the first video about raft consensus",
     "steps": [step("app", "Open Edge at youtube.com, search for 'raft consensus' and play the first video")],
     "failed": 1, "values": {},
     "why": "step 1 (Open Edge at youtube.com, search for 'raft consensus' and play the first video) was "
            "not done: going round: it is going round: its last eight moves were among 3 controls, "
            "'Search' 4 times",
     "screen": "YouTube. Search. Before you continue to YouTube. Reject all. Accept all.",
     "ok": lambda new: new[0]["tool"] == "app" and "youtube" in " ".join(s["do"].lower() for s in new)},
    {"name": "shell-stuck",
     "goal": "Find the 5 biggest files in my Downloads folder and tell me their names",
     "steps": [step("shell", "list the 5 biggest files in Downloads, biggest first", "files")],
     "failed": 1, "values": {},
     "why": "step 1 (list the 5 biggest files in Downloads, biggest first) was not done: not done in 20 steps",
     "screen": "",
     "ok": lambda new: any(s["keep"] for s in new)},
]


def run_case(case):
    found = {"question": None, "options": [], "steps": [dict(s) for s in case["steps"]],
             "answer": None, "by": "bench"}
    said = []
    started = time.perf_counter()
    new = planner.replan(case["goal"], found, case["failed"], case["why"], case["values"],
                         Shown(case["screen"]), log=said.append)
    seconds = time.perf_counter() - started
    passed = new is not None and bool(case["ok"](new))
    return passed, seconds, new, said


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--only", action="append")
    args = ap.parse_args()
    planner.screen_text = lambda page: page.text          # the case's screen, read as it was
    planner.surface.open_apps = lambda: {}
    rows, times = [], []
    for case in CASES:
        if args.only and case["name"] not in args.only:
            continue
        wins = 0
        for rep in range(args.reps):
            passed, seconds, new, said = run_case(case)
            wins += passed
            times.append(seconds)
            steps = "; ".join(f"{s['tool']}: {s['do']}" + (f" -> {s['file']}" if s["file"] else "")
                              for s in new or [])
            print(f"{case['name']:<13} {'pass' if passed else 'FAIL'} {seconds:5.1f}s  {steps or '(none)'}")
            if not passed:
                for line in said:
                    print(f"{'':14}{line.strip()}")
        rows.append((case["name"], wins))
    print("-" * 60)
    for name, wins in rows:
        print(f"{name:<13} {wins}/{args.reps}")
    total = sum(w for _, w in rows)
    print(f"pass rate     {total}/{len(rows) * args.reps}   median {statistics.median(times):.1f}s a replan")


if __name__ == "__main__":
    main()
