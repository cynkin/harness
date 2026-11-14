"""What one Jev request costs, on the bench's own pages, with no model asked.

    python scripts/measure_requests.py            every browser task of the bench
    python scripts/measure_requests.py --json out.json

Each browser task of scripts/bench.py is opened in a headless Chrome and run
until its first request to the decider; the request is kept and the run
stopped there (the stand-in answers nothing). Printed per task: the state's
size, the questions' size, how many questions, the page text's size, and a
token estimate (characters / 4; Jev's own count, in runs/ledger.jsonl, is the
real one). Run it before and after a change to what is sent each step.

Needs Chrome (tests/web_chrome.py finds it); touches no screen and no network.
"""
import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "legacy" / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "legacy" / "tests"))

import os  # noqa: E402

os.environ.setdefault("CUSE_ADVISOR", "off")
os.environ.setdefault("CUSE_LEDGER", "0")
os.environ.setdefault("CUSE_PANEL", "0")

from agent import config, decide
from legacy.agent_engine import engine  # noqa: E402
from agent.web.page import Page  # noqa: E402

import bench  # noqa: E402
import web_chrome  # noqa: E402


def size(x):
    return len(json.dumps(x, ensure_ascii=False))


BIG_GOAL = ("search for hotels in Los Angeles near the airport for 12 to 14 October, "
            "tick the Hilton brand filter, then sort by lowest price")


# The same page, with a goal that names gestures, as the owner's image download
# (30 Sept) did once the planner wrote "right-click ... Save image as".
BIG_GESTURES = ("hover over the Hilton filter, then right-click the first hotel link "
                "and choose 'Open link in new tab'")


def big_page(folder):
    """A made-up results page the size of a live one (booking.com's, bing.com's):
    a search form, 40 filters, 120 result links and a page of text. The
    fixtures are small; the live runs that sent ~40k tokens a call were not."""
    rows = "".join(f'<div class="r"><a href="#h{i}">Hotel {i} Los Angeles Airport</a> '
                   f'<span>{3 + i % 7} km from centre, {7 + i % 3}.{i % 10} rating, '
                   f'${80 + i} a night, free cancellation, breakfast included</span> '
                   f'<button>See availability</button></div>' for i in range(120))
    filters = "".join(f'<label><input type="checkbox"> Brand {i}</label>' for i in range(30)) + \
        "".join(f'<label><input type="checkbox"> {w}</label>' for w in
                ("Hilton", "Marriott", "Free WiFi", "Pool", "Parking", "Spa", "Gym", "Pets allowed",
                 "Airport shuttle", "Restaurant"))
    html = (f'<!doctype html><title>{bench.MARK}Hotels in Los Angeles</title>'
            f'<form><input aria-label="Where are you going?" value="Los Angeles">'
            f'<input type="date" aria-label="Check-in"><input type="date" aria-label="Check-out">'
            f'<select aria-label="Sort by"><option>Our top picks</option><option>Lowest price</option>'
            f'<option>Best rated</option></select><button>Search</button></form>'
            f'<aside>{filters}</aside><main>{rows}</main>'
            + "<p>" + " ".join(["Prices shown include taxes and fees for the whole stay."] * 60) + "</p>")
    path = Path(folder) / "big.html"
    path.write_text(html, encoding="utf-8")
    return path


def first_request(browser, task, url=None):
    """(state, questions, every request's (state, questions)) of the task's first decision."""
    seen = []

    def ask(state, questions):
        seen.append((state, questions))
        if "operation" not in questions:            # what the goal is: answered "no" to all
            return {k: {"type": "noul", "noul": 0.0} for k in questions}, {"seconds": 0.0}
        raise decide.DecisionError("measured")

    page = Page(browser, url or (bench.FIXTURES / task.page).as_uri(), visible=False)
    old = decide.ask
    decide.ask = ask
    try:
        engine.run(page, task.goal, max_steps=1, log=lambda *_: None)
    finally:
        decide.ask = old
        page.close()
    return seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="write the rows here too")
    args = ap.parse_args()
    config.UNATTENDED = True
    engine.primitives.person_input_at = lambda: None
    rows = []
    import tempfile
    folder = tempfile.mkdtemp(prefix="cuse-measure-")
    big = [bench.Task("BIG (made up)", "", BIG_GOAL, "", "", 20),
           bench.Task("BIG, gestures", "", BIG_GESTURES, "", "", 20)]
    with web_chrome.headless() as browser:
        for task in [*bench.TASKS, *big]:
            if task.page and bench.is_app(task):
                continue
            seen = first_request(browser, task, None if task.page else big_page(folder).as_uri())
            if not seen:
                continue
            main_at = max((n for n, (_, q) in enumerate(seen) if "operation" in q), default=len(seen) - 1)
            state, questions = seen[main_at]
            extra = [r for n, r in enumerate(seen) if n != main_at]
            row = {"task": task.name, "state": size(state), "questions": size(questions),
                   "heads": len(questions), "page_text": len(state.get("page", {}).get("text", "")),
                   "controls": len(state.get("controls", [])),
                   "other_requests": len(extra), "other_chars": sum(size(s) + size(q) for s, q in extra)}
            row["tokens"] = (row["state"] + row["questions"] + row["other_chars"]) // 4
            rows.append(row)
    cols = ("task", "state", "questions", "heads", "page_text", "controls", "other_requests", "tokens")
    print(" ".join(f"{c:>14}" for c in cols))
    for r in rows:
        print(" ".join(f"{r[c]:>14}" for c in cols))
    for c in ("state", "questions", "heads", "tokens"):
        vals = [r[c] for r in rows if not r["task"].startswith("BIG")]
        print(f"fixtures {c}: median {statistics.median(vals):.0f}, mean {statistics.mean(vals):.0f}, "
              f"max {max(vals)}, total {sum(vals)}")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
