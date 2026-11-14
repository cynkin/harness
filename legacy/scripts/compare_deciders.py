"""Ask Jev and Laya the same questions about the same pages, and print both answers.

Nothing is clicked and nothing reaches the screen. Each bench fixture is opened
in a headless Chrome, the engine builds the view and the questions it would
really ask at the first step, and both models answer that one request. What is
compared is what a run actually turns on: which operation, which control, how
sure, and how long it took.

    python scripts/compare_deciders.py                 # every web task in the bench
    python scripts/compare_deciders.py search form     # only these

Jev needs TYPESAFE_API_KEY (or JEV_API_KEY); one request a page costs a fraction
of a cent. Laya needs its weights, which download on the first run (about 2.3 GB
for the English checkpoint) and take around half a minute to load.

The last column is the one to read before believing any of the others: Laya sees
512 tokens in all, the state goes in last and is cut from the end without a
word, so `cut` counts the questions that read a page which stops part way.
"""
import argparse
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "legacy" / "tests"))

import web_chrome                                    # noqa: E402

from agent import decide
from legacy.agent_engine import engine  # noqa: E402
from agent.web.page import Page  # noqa: E402

from bench import TASKS                              # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


def label(view, qid, target):
    """What the model picked, in the words on the page."""
    if qid in ("click_target", "type_text_target"):
        row = view.index.get(target)
        return row["label"] if row else str(target)
    return str(target)


def answers_of(view, questions, name):
    """One model's answers to this view, or why there are none."""
    started = time.perf_counter()
    try:
        answers, info = decide.backend(name).ask(view.model_state, questions)
    except decide.DecisionError as e:
        return {"error": str(e), "seconds": time.perf_counter() - started}
    op = answers["operation"]["choice"]
    head = {"CLICK": "click_target", "TYPE_TEXT": "type_text_target",
            "PASTE": "type_text_target", "SELECT": "select_target",
            "COPY": "copy_target", "OPEN_APP": "app_target"}.get(op)
    picked, sure = "", None
    if head and head in answers:
        target = answers[head]["choice"]
        picked = label(view, head, target)
        sure = answers[head]["probabilities"][target]
    return {"operation": op, "p": answers["operation"]["probabilities"][op],
            "target": picked, "target_p": sure,
            "finished": answers["finished"]["noul"], "seconds": info["seconds"],
            "cut": len(info.get("truncated") or ()), "asked": len(questions),
            "state_tokens": info.get("state_tokens"), "device": info.get("device"),
            "server_ms": info.get("server_ms"), "at_ceiling": info.get("at_ceiling")}


def show(name, a):
    if "error" in a:
        print(f"    {name:<6} {a['seconds'] * 1000:>6.0f}ms  -- {a['error'][:90]}")
        return
    target = f"  ->  {a['target']}" if a["target"] else ""
    sure = f" (p={a['target_p']:.2f})" if a["target_p"] is not None else ""
    cut = ""
    if a["state_tokens"] is not None:
        cut = f"   [state {a['state_tokens']} tokens"
        cut += f", cut for {a['cut']}/{a['asked']} questions]" if a["cut"] else ", all of it read]"
    elif a["at_ceiling"] is not None:
        cut = "   [batch at the token ceiling: state lost]" if a["at_ceiling"] else ""
    if a["device"]:
        cut += f"   on {a['device']}"
        if a["server_ms"]:
            cut += f" ({a['server_ms']:.0f}ms of it in the model)"
    print(f"    {name:<6} {a['seconds'] * 1000:>6.0f}ms  {a['operation']} (p={a['p']:.2f})"
          f"{target}{sure}   finished={a['finished']:.2f}{cut}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", nargs="*", help="task names; default is every web task")
    parser.add_argument("--models", default="jev,laya", help="which to ask, comma separated")
    args = parser.parse_args()

    wanted = set(args.tasks)
    tasks = [t for t in TASKS if t.page.endswith(".html")
             and (not wanted or t.name in wanted)]
    if not tasks:
        sys.exit(f"no such task: {', '.join(sorted(wanted))}")
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    if web_chrome.find() is None:
        sys.exit("Chrome is not installed")
    print(f"{len(tasks)} pages, asked of {' and '.join(models)}. "
          f"Nothing is clicked.\n")
    agreed = 0
    with web_chrome.headless() as cdp:
        for task in tasks:
            page = Page(cdp, (FIXTURES / task.page).as_uri(), visible=False)
            try:
                view = engine.View(page.observe(), task.goal, {}, {}, [])
                questions = view.questions(task.goal)
                print(f"  {task.name}  ({len(questions)} questions, "
                      f"{len(view.offered)} controls offered)")
                print(f"    goal: {task.goal[:88]}")
                got = {}
                for name in models:
                    got[name] = answers_of(view, questions, name)
                    show(name, got[name])
                ops = {a.get("operation") for a in got.values()}
                if len(models) > 1 and len(ops) == 1 and None not in ops:
                    agreed += 1
                print()
            finally:
                page.close()
    if len(models) > 1:
        print(f"Same operation chosen on {agreed} of {len(tasks)} pages.")


if __name__ == "__main__":
    main()
