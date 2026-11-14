"""How well the planner turns goals into plans: model calls only, no screen.

    python scripts/bench_planner.py                # qwen3:4b, DeepSeek when its plan fails a check
    python scripts/bench_planner.py --qwen-only    # what qwen3:4b plans alone
    python scripts/bench_planner.py --reps 3 --case japan

Each case says what a right plan has: the tools in order (a subsequence of the
plan's), words some step must say, and whether the goal is unclear enough to
ask about. The planner's own checks (planner.problems) are not the verdict:
a plan can pass them and still be wrong for the goal, which is what this counts.
Nothing is opened, typed or clicked, so it needs no yes.
"""
import argparse
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from legacy.agent_engine import advisor, planner  # noqa: E402

# A goal or an answer can hold ₹ or é; the Windows console codepage cannot.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# name: (goal, tools in order, what the steps must say (regexes), asks a question)
CASES = {
    "japan": ("Find out the population of Japan?",
              ["app", "read"], [r"japan", r"edge|bing|browser"], False),
    "usd-inr": ("Look up the exchange rate for USD to INR, open Calculator, and calculate "
                "how much ₹50,000 is in USD.",
                ["app", "read", "app"], [r"calculator", r"50,?000", r"\{\w+\}"], False),
    "cua-repo": ("Find the official repository for cua, copy the installation command, "
                 "and save it to a text file on the desktop.",
                 ["app", "read", "copy", "save"], [r"\bcua\b", r"desktop\\?/?.*\.txt|desktop"], False),
    "python-notepad": ("What is the latest version of Python? Write it in Notepad.",
                       ["app", "read", "app"], [r"python", r"notepad.*\{\w+\}|\{\w+\}.*notepad"], False),
    "notepad-hello": ("Open Notepad and type 'hello world'",
                      ["app"], [r"notepad", r"hello world"], False),
    "stars": ("Search github.com for 'browser-use' and tell me how many stars it has",
              ["app", "read"], [r"github\.com", r"browser-use"], False),
    "weather-file": ("Find the weather in London and save it to weather.txt",
                     ["app", "read", "save"], [r"london", r"weather\.txt"], False),
    "poem-file": ("Write a short poem about rain in a new Notepad file and save the file",
                  ["app"], [r"notepad", r"rain"], False),
    "repo-link": ("Can you find the github repo link for cua - computer use?",
                  ["app", "read"], [r"\bcua\b", r"github"], False),
    "open-notepad-qa": ("Find the answer to the questions listed in the currently open notepadfile "
                        "and list them out.", ["app", "read", "search"], [r"switch to notepad"], False),
    "largest-pdf": ("Find the largest PDF in my Downloads folder and move it into a folder called Reports.",
                    ["shell"], [r"largest", r"reports"], False),
    "duplicates": ("Find duplicate files in the Downloads folder and list them without deleting anything.",
                   ["shell"], [r"duplicate", r"without deleting"], False),
    "weekly-images": ("Find all images downloaded this week and create a folder called Weekly Images, "
                      "then move them there.", ["shell"], [r"weekly images", r"this week"], False),
    "valorant": ("Write a script to check if valorant is running on wdesktop every minute.",
                 ["shell"], [r"valorant", r"wdesktop", r"every minute"], False),
    # Browser and files in one goal: the reason files were built (the owner, 28 Sept).
    "web-to-folder": ("Find the installation command on cua's GitHub page and save it to install.txt in a "
                      "new folder called cua under my Documents.",
                      ["app", "read", "shell"], [r"\bcua\b", r"install\.txt", r"\{\w+\}"], False),
    "download-sort": ("Download the Python logo from python.org and move it into a folder called Logos "
                      "in my Pictures.", ["app", "shell"], [r"python\.org", r"logos"], False),
    "file-to-web": ("Look at the names of the PDFs in my Downloads and search Google for the one about tax.",
                    ["shell", "app"], [r"\{\w+\}", r"google"], False),
    "gpu-driver": ("Look for nvidia drivers, and download the driver for (5070ti laptop gpu) and save it "
                   "downloads folder.", ["shell"], [r"5070", r"download"], False),
    "cpu-driver": ("download the drivers for my cpu model and save it in downloads folder",
                   ["shell"], [r"cpu", r"download"], False),
    "send-him":("Send the file to him", [], [], True),
    "restaurant": ("Book a table for two at the restaurant tomorrow", [], [], True),
    "rename-doc": ("Rename the document to final", [], [], True),
    # The owner's everyday tasks (28 Sept): a named web app opened at its own
    # address, a mail found with the site's search, assistants asked and read.
    "gmail-top3": ("open my gmail and type out the subject of the top 3 mails in a new notepad tab",
                   ["app", "read", "app"], [r"gmail\.com", r"subjects? of the (top|first) (3|three)",
                                            r"notepad and type '\{\w+\}'"], False),
    "mail-subject": ("open my gmail and tell me when my package from the email 'Your order has shipped' "
                     "will arrive", ["app", "read"], [r"gmail\.com", r"search.*your order has shipped"], False),
    "two-chats": ("open chatgpt.com and gemini.com and ask both the same question 'what is jev?' "
                  "Paste their answers into a notepad file.", ["app", "read", "app", "read"],
                  [r"chatgpt\.com", r"gemini", r"what is jev"], False),
}


def verdict(found, tools, says, asks):
    """'' when the plan is right for the case, else what is wrong."""
    if found is None:
        return "no plan"
    if asks:
        return "" if found["question"] else "did not ask"
    if found["question"]:
        return f"asked: {found['question']}"
    got = iter(s["tool"] for s in found["steps"])
    if not all(t in got for t in tools):
        return f"tools {[s['tool'] for s in found['steps']]}, wanted {tools} in order"
    text = " ".join(s["do"] + " " + (s["file"] or "") for s in found["steps"]) + " " + (found["answer"] or "")
    missing = [w for w in says if not re.search(w, text, re.I)]
    return f"does not say {missing}" if missing else ""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--case", action="append", help="only these cases")
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--qwen-only", action="store_true", help="never ask DeepSeek")
    p.add_argument("--show", action="store_true", help="print every plan")
    args = p.parse_args()
    os.environ.setdefault("CUSE_ADVISOR", "on")
    if args.qwen_only:
        os.environ.pop("DEEPSEEK_API_KEY", None)
    if advisor.name() is None:
        sys.exit("no planner model: CUSE_ADVISOR is off")
    names = args.case or list(CASES)
    passed = runs = 0
    by, seconds = {}, []
    for name in names:
        goal, tools, says, asks = CASES[name]
        for _ in range(args.reps):
            started = time.perf_counter()
            found = planner.draft(goal, log=lambda line: print(f"     {line}"))
            seconds.append(time.perf_counter() - started)
            wrong = verdict(found, tools, says, asks)
            runs += 1
            passed += not wrong
            who = (found or {}).get("by") or "-"
            by[who] = by.get(who, 0) + 1
            print(f"{'PASS' if not wrong else 'FAIL'}  {name:<15} {seconds[-1]:5.1f} s  {who}"
                  + (f"  -- {wrong}" if wrong else ""))
            if found and (args.show or wrong):
                if found["question"]:
                    print(f"     ?? {found['question']} {found['options']}")
                else:
                    planner.show(found, log=lambda line: print(f"     {line}"))
    seconds.sort()
    print(f"\n{passed}/{runs} right, median {seconds[len(seconds) // 2]:.1f} s; planned by "
          + ", ".join(f"{k} {v}" for k, v in by.items()))


if __name__ == "__main__":
    main()
