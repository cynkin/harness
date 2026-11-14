"""Run a goal from the command line.

    python -m cuse "goal"                    run it
    python -m cuse --resume <session id>     carry on a stopped run
    python -m cuse --mode goal "goal"        the goal's own words are the yes
    python -m cuse --yes "goal"              answer every approval with yes (benches, sandboxes)
    python -m cuse --driver ollama:qwen3:14b "goal"
    python -m cuse --no-memory --toolsets files,web "goal"   no memory read; only these tools

Progress is one line per event, read off the session log as it is written.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config as config_module
from . import loop, skills
from .session import Session


def _short(value, n: int = 110) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


def show(event: dict) -> None:
    """One event as one line. Model text and tool results are cut short; the log has them whole."""
    kind = event["type"]
    if kind == "assistant":
        content = (event["message"].get("content") or "").strip()
        if content:
            print(f"  .. {_short(content, 200)}")
    elif kind == "tool":
        mark = "ok" if event.get("ok") else "FAILED"
        if event.get("changed") is False:
            mark = "no change"
        print(f"  -> {event['name']} {_short(event.get('args', {}))}  [{mark}, {event.get('seconds', 0):.1f}s]")
        if event["name"] == "update_plan" and event.get("ok"):
            for step in event["args"].get("steps", []):
                print(f"       {'[x]' if step['status'] == 'done' else '[>]' if step['status'] == 'in_progress' else '[ ]'} {step['text']}")
        elif not event.get("ok"):
            print(f"       {_short(event.get('content', ''), 220)}")
    elif kind == "reminder":
        print(f"  !! {_short(event.get('content', ''), 200)}")
    elif kind == "approval" and event.get("verdict") != "allow":
        print(f"  ?? {event.get('tool')} [{event.get('kind')}] {event.get('verdict')} -> {event.get('answer', '')}: {_short(event.get('reason', ''), 120)}")
    elif kind == "verify":
        print(f"  == check: {'goal met' if event.get('ok') else 'not met'} ({_short(event.get('reason', ''), 160)})")
    elif kind == "compaction":
        print(f"  ~~ history shortened (stage {event.get('stage')})")


def ask_user(question: str) -> str:
    """The person's answer, from the terminal. No terminal: no answer."""
    if not sys.stdin.isatty():
        return ""
    try:
        return input(f"\n  The agent asks: {question}\n  > ")
    except EOFError:
        return ""


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="cuse", description="Give this PC a goal.")
    parser.add_argument("goal", nargs="*")
    parser.add_argument("--resume", metavar="SESSION")
    parser.add_argument("--mode", choices=("ask", "goal", "plan"))
    parser.add_argument("--yes", action="store_true", help="answer every approval with yes")
    parser.add_argument("--driver", metavar="PROVIDER:MODEL")
    parser.add_argument("--browser", choices=("own", "everyday", "headless"))
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--toolsets", metavar="A,B", help="only these toolsets (core is always there)")
    parser.add_argument("--no-memory", action="store_true", help="do not read memory/MEMORY.md")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--json", action="store_true", help="print the outcome as one JSON line")
    args = parser.parse_args(argv)

    cfg = config_module.load()
    if args.mode:
        cfg.mode = args.mode
    if args.driver:
        cfg.models["driver"] = [args.driver]
    if args.browser:
        cfg.browser["use"] = args.browser
    if args.steps:
        cfg.limits["steps"] = args.steps
    if args.toolsets:
        cfg.toolsets = [s.strip() for s in args.toolsets.split(",") if s.strip()]

    root = cfg.root / "runs" / "sessions"
    if args.resume:
        session = Session.load(args.resume, root=root)
        goal = session.goal
    else:
        goal = " ".join(args.goal).strip()
        if not goal:
            parser.error("give a goal, or --resume a session")
        session = Session.new(goal, root=root)
    if not args.quiet:
        session.listener = show
        print(f"session {session.id}\ngoal: {goal}")

    from .approve import AutoApprover, TerminalApprover
    approver = AutoApprover("once") if args.yes else TerminalApprover(cfg)
    # The first message carries memory, then the skills index, read once here and never again
    # in the run, so the prefix of the history stays the same and caches.
    extra = skills.extra(cfg.root, memory=not args.no_memory)
    outcome = loop.run(goal, config=cfg, approver=approver, session=session,
                       state={"ask_user": ask_user}, extra=extra,
                       workdir=args.workdir.resolve() if args.workdir else None)

    if args.json:
        print(json.dumps(outcome.__dict__, ensure_ascii=False))
    else:
        u = outcome.usage
        print(f"\n{outcome.status.upper()}"
              + (f" (check: {outcome.verified})" if outcome.verified else "")
              + f"  {outcome.steps} steps, {outcome.seconds:.0f}s, "
                f"{u.get('prompt', 0) + u.get('completion', 0):,} tokens, "
                f"{u.get('cache_hit', 0):.0%} cached, ${u.get('cost', 0):.4f}")
        print(outcome.answer)
    return 0 if outcome.status == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
