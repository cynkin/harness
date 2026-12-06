"""Run a goal from the command line.

    python -m cuse "goal"                    run it
    python -m cuse --resume <session id>     carry on a stopped run
    python -m cuse -c ["next request"]       continue the newest session of this working folder
    python -m cuse --fork <id> ["request"]   copy a session and continue the copy
    python -m cuse --mode goal "goal"        the goal's own words are the yes
    python -m cuse --yes "goal"              answer every approval with yes (benches, sandboxes)
    python -m cuse --driver ollama:qwen3:14b "goal"
    python -m cuse --no-memory --toolsets files,web "goal"   no memory read; only these tools

    python -m cuse                           the conversation (in a terminal)
    python -m cuse window                    the same in a new Windows Terminal window
    python -m cuse -r                        open with the list of past tasks
    python -m cuse sessions | search "words" | doctor [--security]

In a terminal the run is drawn by cuse/tui (docs/designs/terminal.md). With --plain, --json,
--quiet, NO_COLOR, or output that is not a terminal, progress is one line per event, read off the
session log as it is written: exactly what scripts have always parsed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import config as config_module
from . import loop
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
    elif kind == "policy":
        print(f"  !! {event.get('note', '')}")
    elif kind == "approval" and event.get("relaxed") and event.get("answer", "once") != "no":
        print(f"  ++ {event.get('tool')}: {_short(event.get('reason', ''), 140)}")
    elif kind == "approval" and event.get("verdict") != "allow":
        print(f"  ?? {event.get('tool')} [{event.get('kind')}] {event.get('verdict')} -> {event.get('answer', '')}: {_short(event.get('reason', ''), 120)}")
    elif kind == "verify":
        print(f"  == check: {'goal met' if event.get('ok') else 'not met'} ({_short(event.get('reason', ''), 160)})")
    elif kind == "compaction":
        print(f"  ~~ history shortened (stage {event.get('stage')})")


def ask_user(question: str, options: list[str] | None = None, multi: bool = False) -> str:
    """The person's answer, from the terminal. No terminal: no answer."""
    if not sys.stdin.isatty():
        return ""
    if options:
        from .tools.core import options_text
        question = f"{question}\n{options_text(options, multi)}"
    try:
        return input(f"\n  The agent asks: {question}\n  > ")
    except EOFError:
        return ""


SUBCOMMANDS = ("window", "sessions", "search", "doctor", "schedule", "run-scheduled", "stats", "policy", "trust", "config", "profiles", "mcp", "plugin", "hooks", "skills", "key")


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in SUBCOMMANDS:             # only as a word of its own: "search the web" is a goal
        return subcommand(argv[0], argv[1:])
    parser = argparse.ArgumentParser(prog="cuse", description="Give this PC a goal.")
    parser.add_argument("goal", nargs="*")
    parser.add_argument("-r", "--resume", metavar="SESSION", nargs="?", const="",
                        help="carry a session on; with no id, open with the list of past tasks")
    parser.add_argument("-c", "--continue", dest="cont", action="store_true",
                        help="continue the newest session of this working folder")
    parser.add_argument("--fork", metavar="SESSION", help="continue a copy of this session")
    parser.add_argument("--mode", choices=config_module.MODES)
    parser.add_argument("--profile", metavar="NAME", help="a run profile from profiles/ (cuse profiles lists them)")
    parser.add_argument("--plan", action="store_true",
                        help="plan mode: only read tools until the plan is finished (status plan)")
    parser.add_argument("--yes", action="store_true", help="answer every approval with yes")
    parser.add_argument("--bot-checks", action="store_true",
                        help="solve CAPTCHAs and bot checks in this run (the new-task tick; captcha.md)")
    parser.add_argument("--sign-ins", action="store_true",
                        help="handle saved sign-ins and codes in this run, in a visible browser (the new-task tick)")
    parser.add_argument("--admin", action="store_true",
                        help="allow administrator commands in this run (the new-task tick; Windows still asks)")
    parser.add_argument("--effort", choices=config_module.EFFORTS + ("default",),
                        help="how hard the driver model thinks in this run")
    parser.add_argument("--driver", metavar="PROVIDER:MODEL")
    parser.add_argument("--browser", choices=("own", "everyday", "headless"))
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--toolsets", metavar="A,B", help="only these toolsets (core is always there)")
    parser.add_argument("--no-memory", action="store_true", help="do not read memory/MEMORY.md")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--json", action="store_true", help="print the outcome as one JSON line")
    parser.add_argument("--plain", action="store_true", help="one line per event, no drawing")
    parser.add_argument("--no-banner", action="store_true", help="no start screen")
    parser.add_argument("--theme", choices=("cuse", "amber", "ink", "red", "purple", "neon-red", "neon-purple", "neon-green", "mono"))
    parser.add_argument("--verbose", action="store_true", help="show tool arguments, results and reasoning")
    args = parser.parse_args(argv)
    if args.yes and (args.sign_ins or args.admin):
        parser.error("--yes is for sandboxes: it cannot go with --sign-ins or --admin")

    workdir = (args.workdir or Path.cwd()).resolve()
    cfg = config_module.load(workdir=workdir)       # the home file, then the project's (narrows only)
    if args.profile:
        from . import profiles
        try:
            profiles.apply(cfg, args.profile, workdir)
        except profiles.ProfileError as e:
            parser.error(str(e))
    if args.mode:
        cfg.mode = args.mode
    if args.driver:
        cfg.models["driver"] = [args.driver]
    if args.browser:
        cfg.browser["use"] = args.browser
    if args.no_memory:
        cfg.memory = False
    if args.steps:
        cfg.limits["steps"] = args.steps
    if args.effort == "default":
        cfg.effort.pop("driver", None)
    elif args.effort:
        cfg.effort["driver"] = args.effort
    if args.toolsets:
        cfg.toolsets = [s.strip() for s in args.toolsets.split(",") if s.strip()]

    root = cfg.root / "runs" / "sessions"
    try:
        carried = carried_on(args, root, workdir)
    except (OSError, ValueError) as e:
        parser.error(str(e))
    if drawn(args):
        return terminal(args, cfg, carried)
    if args.resume == "":
        parser.error("-r with no session id needs a terminal; `cuse sessions` lists the ids")
    from .tui import firstrun
    if firstrun.needs_key(cfg):                     # no prompt here: a script may be reading
        print(firstrun.NO_KEY_LINE, file=sys.stderr)
        return 1

    follow_up = None
    if carried is not None:
        session, goal = carried, carried.goal
        follow_up = " ".join(args.goal).strip() or None
        if follow_up is None and session.ended():
            parser.error(f"session {session.id} has ended: give the next request to carry it on")
    elif args.resume:
        session = Session.load(args.resume, root=root)
        goal = session.goal
    else:
        goal = " ".join(args.goal).strip()
        if not goal:
            parser.error("give a goal, or --resume a session")
        session = Session.new(goal, root=root, workdir=workdir)
    if not args.quiet:
        session.listener = show
        print(f"session {session.id}\ngoal: {goal}")
        if line := config_module.ignored_line(cfg):
            print(f"  !! {line}")

    from .approve import AutoApprover, TerminalApprover
    approver = AutoApprover("once") if args.yes else TerminalApprover(cfg)
    # loop.run puts memory (unless cfg.memory is off), then the skills index, in the first message.
    outcome = loop.run(goal, config=cfg, approver=approver, session=session,
                       state=run_state(args, cfg), workdir=workdir, follow_up=follow_up,
                       plan=True if args.plan and follow_up is None else None)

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
    return 0 if outcome.status in ("done", "plan") else 1


def ticks(args, cfg) -> dict:
    """The new-task ticks this run was started with, as the app's run sets them in the loop state
    (app/runs.py): sign-ins (A), administrator commands (B), bot checks (D). Each is off unless
    its flag is given; vault.may_use and elevated.may_start still check the rest (the
    organization's locks, a visible browser, the main agent only)."""
    out = {}
    if getattr(args, "sign_ins", False):
        out["security_auto"] = True
    if getattr(args, "admin", False):
        out["admin_auto"] = True
    if getattr(args, "bot_checks", False):
        out["bot_checks_auto"] = True
    if out:
        out["visible"] = (cfg.browser or {}).get("use") != "headless"
    return out


def run_state(args, cfg=None) -> dict:
    """The run's starting state: the terminal question, and the task's ticks."""
    return {"ask_user": ask_user, **ticks(args, cfg if cfg is not None else config_module.Config())}


def drawn(args) -> bool:
    """The terminal interface, or the plain lines? Plain whenever a script may be reading."""
    if args.plain or args.json or args.quiet or getattr(args, "plan", False) or os.getenv("NO_COLOR"):   # --plan: plain lines only
        return False
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        import prompt_toolkit  # noqa: F401
        import rich  # noqa: F401
    except (ImportError, AttributeError, ValueError):
        return False
    return True


def carried_on(args, root: Path, workdir: Path) -> Session | None:
    """The session `-c` or `--fork` continues: the newest of this working folder, or a fork of
    the one named (its log copied up to its last event; the source is not changed)."""
    if args.fork:
        fork = Session.load(args.fork, root=root).fork_last()
        print(f"forked {args.fork} into {fork.id}")
        return fork
    if args.cont:
        sid = Session.newest(root, workdir)
        if sid is None:
            raise ValueError(f"no session was started in {workdir} yet")
        return Session.load(sid, root=root)
    return None


def terminal(args, cfg, carried: Session | None = None) -> int:
    from .tui.app import Conversation
    conv = Conversation(cfg, workdir=args.workdir or Path.cwd(), theme=args.theme,
                        verbose=args.verbose, show_banner=False if args.no_banner else None,
                        yes=args.yes, ticks=ticks(args, cfg))
    from .tui import firstrun
    if firstrun.needs_key(cfg):                     # first run: paste the key, then straight on
        if not firstrun.flow(conv, change_driver=not args.driver):
            return 1 if (args.goal or args.resume or carried) else 0
    if carried is not None:
        goal = " ".join(args.goal).strip()
        if not carried.ended() and not goal:
            return conv.once(None, session=carried)  # stopped midway: carry it on
        conv.session = carried                      # the next message continues it
        return conv.once(goal) if goal else conv.converse(window=True)
    if args.resume:
        return conv.once(None, session=Session.load(args.resume, root=cfg.root / "runs" / "sessions"))
    goal = " ".join(args.goal).strip()
    if goal:
        return conv.once(goal)
    return conv.converse(window=True, history=args.resume == "")   # the window (cli-site-design.md)


def subcommand(name: str, rest: list[str]) -> int:
    """`cuse sessions`, `cuse search "words"`, `cuse doctor`: the conversation's listings."""
    if name in ("schedule", "run-scheduled"):
        return schedule_command(name, rest)
    if name == "window":                            # cuse in a new Windows Terminal window
        from .tui import window
        return window.open_window(rest)
    if name == "stats":
        return stats_command(rest)
    if name == "key":
        return key_command(rest)
    if name == "policy":
        return policy_command(rest)
    if name == "trust":
        return trust_command(rest)
    if name == "skills":
        return skills_command(rest)
    if name == "config":
        return config_command(rest)
    if name == "mcp":
        return mcp_command(rest)
    if name == "plugin":
        return plugin_command(rest)
    if name == "hooks":
        return hooks_command(rest)
    if name == "profiles":
        from . import profiles
        for p in profiles.listing(config_module.load().root, Path.cwd()):
            print(f"{p['name']:<18} {p['level']:<8} {p['description']}")
        return 0
    from rich.console import Console
    from rich.padding import Padding
    from .tui import commands, theme
    cfg = config_module.load()
    th = theme.make(None, getattr(sys.stdout, "encoding", "utf-8"))
    console = Console(highlight=False, legacy_windows=False, theme=th.rich())
    root = cfg.root / "runs" / "sessions"
    if name == "sessions":
        rows = commands.recent(root, int(rest[0]) if rest and rest[0].isdigit() else 20)
        if not rows:
            console.print("No sessions yet.")
            return 0
        for r in rows:
            console.print(f"{r['id']}  {r['status']:<13} {' '.join(str(r['goal']).split())}",
                          highlight=False, markup=False, no_wrap=True, overflow="ellipsis")
        return 0
    if name == "search":
        query = " ".join(rest).strip()
        if not query:
            console.print("usage: cuse search \"words\"")
            return 2
        return 0 if commands.search_results(console, root, query, th.marks) else 1
    if "--security" in rest:
        from .doctor import security
        findings = security(cfg)
        console.print(Padding(commands.security_table(findings), (1, 0, 1, 2)))
        return 1 if any(f.severity == "high" for f in findings) else 0
    rows = commands.doctor_rows(cfg)
    console.print(Padding(commands.doctor_table(rows, th.marks), (1, 0, 1, 2)))
    return 0 if all(ok is not False for _, ok, _ in rows) else 1


def key_command(rest: list[str]) -> int:
    """`cuse key [provider]`: add or replace an API key (the first-run flow, docs/designs/terminal.md)."""
    from .tui import firstrun
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("cuse key needs a terminal: it asks for the key with the screen hidden.", file=sys.stderr)
        return 2
    forced = rest[0].lower() if rest else None
    if forced and forced not in firstrun.PROVIDERS:
        print(f"usage: cuse key [{'|'.join(firstrun.CHOICE)}]", file=sys.stderr)
        return 2
    from .tui.app import Conversation
    cfg = config_module.load()
    conv = Conversation(cfg, show_banner=False)
    return 0 if firstrun.flow(conv, forced=forced, replace=True) else 1


def stats_command(rest: list[str], root: Path | None = None) -> int:
    """`cuse stats <session>`: where that session's time went (bridge.md section 3)."""
    from . import stats
    if len(rest) != 1:
        print("usage: cuse stats <session>")
        return 2
    root = Path(root or config_module.load().root / "runs" / "sessions")
    try:
        session = Session.load(rest[0], root=root)
    except (OSError, ValueError) as e:
        print(f"no such session: {rest[0]} ({e})")
        return 1
    print(stats.report(session.id, session.events()))
    return 0


def schedule_command(name: str, rest: list[str], root: Path | None = None) -> int:
    """`cuse schedule add|list|remove|run|enable|disable`, and `cuse run-scheduled <id>` (what the
    system task runs). See docs/designs/next-features.md, section 5."""
    from . import schedule
    root = Path(root or config_module.load().root)
    if name == "run-scheduled":
        if len(rest) != 1:
            print("usage: cuse run-scheduled <id>")
            return 2
        return schedule.run_scheduled(root, rest[0])
    action, rest = (rest[0], rest[1:]) if rest else ("list", [])
    try:
        if action == "add":
            p = argparse.ArgumentParser(prog="cuse schedule add")
            p.add_argument("goal", nargs="+")
            p.add_argument("--every", choices=schedule.EVERY, default="day")
            p.add_argument("--at")
            p.add_argument("--mode", default="ask", help="plan, ask or edits")
            p.add_argument("--workdir", type=Path)
            p.add_argument("--toolsets", metavar="A,B")
            p.add_argument("--active", metavar="HH:MM-HH:MM")
            p.add_argument("--skip-on-battery", action="store_true")
            a = p.parse_args(rest)
            start, end = (a.active.split("-", 1) + [""])[:2] if a.active else (None, None)
            sid = schedule.add(root, " ".join(a.goal), every=a.every, at=a.at, mode=a.mode,
                               workdir=a.workdir or Path.cwd(),
                               toolsets=[t.strip() for t in (a.toolsets or "").split(",") if t.strip()] or None,
                               active_from=start, active_to=end, skip_on_battery=a.skip_on_battery)
            s = schedule.get(root, sid)
            print(f"scheduled {sid}: {schedule.when(s)}, mode {s['mode']}, in {s['workdir']}")
            return 0
        if action == "list":
            items = schedule.load(root)
            if not items:
                print("No schedules.")
                return 0
            try:
                tasks = schedule.installed()
            except Exception:
                tasks = set()
            last = schedule.last_runs(root / "runs" / "sessions")
            for s in items:
                run = last.get(s["id"])
                ran = (f"last {run['id']} {'needs you' if run['refused'] else run['status']}" if run
                       else "not run yet")
                flags = ("" if s.get("enabled", True) else " disabled") + ("" if s["id"] in tasks else " NO TASK")
                print(f"{s['id']}  {schedule.when(s):<28} {s.get('mode', 'ask'):<5} {ran}{flags}  "
                      f"{' '.join(str(s['goal']).split())}")
            return 0
        if action in ("pause", "resume"):
            (schedule.pause if action == "pause" else schedule.resume)(root)
            print("scheduled runs paused: none will start" if action == "pause" else "scheduled runs resumed")
            return 0
        if action in ("remove", "run", "enable", "disable"):
            if len(rest) != 1:
                print(f"usage: cuse schedule {action} <id>")
                return 2
            sid = rest[0]
            if action == "remove":
                schedule.remove(root, sid)
                print(f"removed {sid}")
                return 0
            if action == "run":
                return schedule.run_scheduled(root, sid)
            schedule.set_enabled(root, sid, action == "enable")
            print(f"{action}d {sid}")
            return 0
    except schedule.ScheduleError as e:
        print(e)
        return 2
    print("usage: cuse schedule add \"goal\" --every day --at 08:00 | list | remove <id> | run <id> | enable <id> | disable <id> | pause | resume")
    return 2


if __name__ == "__main__":
    sys.exit(main())


def policy_command(rest: list[str]) -> int:
    """`cuse policy explain`: every rule in force, by layer, with where it was written, and the
    organization's locks (platform.md, W16)."""
    from . import policy
    if rest[:1] != ["explain"]:
        print("usage: cuse policy explain")
        return 2
    cfg = config_module.load(workdir=Path.cwd())
    lay = policy.layers(cfg)
    print(f"Organization file: {policy.org_path()}")
    if lay.problem:
        print(f"!! {lay.problem}")
        return 1
    any_rule = False
    for verdict in policy.VERDICTS:
        rules = lay.of(verdict) + [policy.Rule(r, verdict, "project") for r in
                                   (getattr(cfg, "extra_rules", {}) or {}).get(verdict, []) if isinstance(r, str)]
        for r in rules:
            any_rule = True
            print(f"{verdict:<5} {r.source:<12} {r.text}" + (f"   ({r.where})" if r.where else ""))
    if not any_rule:
        print("No rules: the mode's defaults decide.")
    for k, v in sorted(lay.locks.items()):
        print(f"lock  {k} = {v}")
    return 0


def trust_command(rest: list[str]) -> int:
    """`cuse trust list` and `cuse trust remove <folder> [kind]`: the project files this person
    has trusted. Granting is only ever done from the app's or the terminal's prompt."""
    from . import trust
    cfg = config_module.load()
    if rest[:1] == ["list"]:
        items = trust.entries(cfg.root)
        if not items:
            print("Nothing is trusted.")
        for e in items:
            print(f"{e['kind']:<8} {e['path']}  sha256 {e['sha256'][:12]}")
        return 0
    if rest[:1] == ["remove"] and len(rest) in (2, 3):
        n = trust.revoke(cfg.root, rest[1], rest[2] if len(rest) == 3 else None)
        print(f"Removed {n} trusted entr{'y' if n == 1 else 'ies'}.")
        return 0
    print("usage: cuse trust list | cuse trust remove <folder> [kind]")
    return 2


def skills_command(rest: list[str]) -> int:
    """`cuse skills tidy [--dry-run]`: archive skills unused for [limits] curator.unused_days (moved to
    skills/_archive/, never deleted) and list near-duplicate pairs to merge by hand.
    `cuse skills held` lists skills the guard holds; `cuse skills approve <name>` approves one by
    the hash of its text, on a yes typed here (never from a run)."""
    from . import skills
    cfg = config_module.load()
    if rest[:1] == ["tidy"]:
        r = skills.tidy(cfg.root, dry=rest[1:] == ["--dry-run"])
        verb = "would archive" if rest[1:] == ["--dry-run"] else "archived"
        if r["days"] is None:
            print("Archiving is off ([limits] curator.unused_days = 0).")
        for n in r["archived"]:
            print(f"{verb}: {n} (unused for {r['days']} days)")
        for a, b, score in r["duplicates"]:
            print(f"similar: {a} and {b} ({score:.0%} alike): merge them by hand")
        for n in r["held"]:
            print(f"held: {n} (cuse skills approve {n})")
        if not (r["archived"] or r["duplicates"] or r["held"]):
            print("Nothing to tidy.")
        return 0
    if rest[:1] == ["held"]:
        found = skills.held(cfg.root)
        for h in found:
            print(f"{h['name']}: {', '.join(h['findings'])}")
        if not found:
            print("No skill is held.")
        return 0
    if rest[:1] == ["approve"] and len(rest) == 2:
        h = next((x for x in skills.held(cfg.root) if x["name"] == rest[1]), None)
        if h is None:
            print(f"No held skill {rest[1]!r}.")
            return 1
        print(h["text"])
        print(f"\nHeld for: {', '.join(h['findings'])}")
        if not sys.stdin.isatty() or input("Offer this skill to runs, exactly as shown? [yes/no] ").strip().lower() != "yes":
            print("Not approved.")
            return 1
        print(skills.approve(cfg.root, rest[1])[1])
        return 0
    print("usage: cuse skills tidy [--dry-run] | held | approve <name>")
    return 2


def config_command(rest: list[str]) -> int:
    """`cuse config check [file]` (the home cuse.toml and this folder's .cuse/cuse.toml when no
    file is given) and `cuse config schema`."""
    import os
    from . import schema
    if rest[:1] == ["schema"]:
        print(schema.describe())
        return 0
    if rest[:1] != ["check"]:
        print("usage: cuse config check [file] | cuse config schema")
        return 2
    files = [Path(rest[1])] if len(rest) > 1 else [
        Path(os.getenv("CUSE_CONFIG") or config_module.ROOT / "cuse.toml"), Path.cwd() / config_module.PROJECT_FILE]
    bad = 0
    for f in files:
        if not f.is_file():
            if len(rest) > 1:
                print(f"{f}: no such file")
                bad += 1
            continue
        problems = schema.check(f.read_text(encoding="utf-8"))
        print(f"{f}: " + ("no problems" if not problems else f"{len(problems)} problem(s)"))
        for p in problems:
            print(f"  - {p}")
        bad += len(problems)
    return 1 if bad else 0


def hooks_command(rest: list[str]) -> int:
    """`cuse hooks verify-log [file]`: check the chain of a log hook's file (each line holds the
    SHA-256 of the one before). Without a file: every log hook in cuse.toml."""
    from . import hooks
    if rest[:1] != ["verify-log"]:
        print("usage: cuse hooks verify-log [file]")
        return 2
    if len(rest) > 1:
        files = [rest[1]]
    else:
        cfg = config_module.load()
        files = [str(h.get("path")) for h in (cfg.hooks or []) if isinstance(h, dict) and h.get("kind") == "log"]
        if not files:
            print("No log hooks in cuse.toml.")
            return 0
    bad = 0
    for f in files:
        try:
            n = hooks.verify_log(Path(f).read_text(encoding="utf-8"))
        except OSError as e:
            print(f"{f}: cannot be read ({e.strerror or e})")
            bad += 1
            continue
        if n < 0:
            print(f"{f}: BROKEN: a line was changed, removed or put in out of order")
            bad += 1
        else:
            print(f"{f}: intact, {n} lines")
    return 1 if bad else 0


def plugin_command(rest: list[str]) -> int:
    """`cuse plugin add <folder|.zip>` (copies; runs nothing), `list`, `enable <name> <hooks|mcp|tools>`
    (shows exactly what will run, asks here), `disable <name> <cap>`, `remove <name>`."""
    from . import plugins
    root = config_module.load().root
    act, args = (rest[0] if rest else "list"), rest[1:]
    try:
        if act == "add" and len(args) == 1:
            e = plugins.add(root, args[0])
            print(f"Installed {e['name']} {e['version']}" + (f" (was {e['replaced']})" if e["replaced"] else "")
                  + ". Agents and profiles in it are on; hooks, servers and tools stay off until you enable each.")
            return 0
        if act == "new" and len(args) >= 1:
            e = plugins.create(root, args[0], " ".join(args[1:]))
            print(f"Made {e['name']} {e['version']} in {e['source']} and installed it. Edit it there, raise "
                  "its version, then: cuse plugin update " + e["source"])
            return 0
        if act == "defaults" and not args:
            names = plugins.install_defaults(root)
            print("Installed " + ", ".join(names) + "." if names else "The default plugins are installed already.")
            return 0
        if act == "update" and len(args) == 1:
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                folder = plugins.clone(args[0], Path(tmp))[0] if plugins._is_git(args[0]) else Path(args[0])
                diff = plugins.changes(root, folder)
            if not diff["from"]:
                print(f"{diff['name']} is not installed; use cuse plugin add.")
                return 1
            print(f"{diff['name']}: {diff['from']} -> {diff['to']}")
            for cap, what in diff["caps"].items():
                if what:
                    print(f"  {cap}: {what}" + (f"\n{json.dumps(diff['values'][cap], indent=1)[:3000]}"
                                               if what in ("new", "changed") else ""))
            print("Every capability is off again after the update until you enable it.")
            if input("Update? [y/N] ").strip().lower() != "y":
                print("Left as it was.")
                return 0
            e = plugins.update(root, args[0])
            print(f"Updated to {e['version']}.")
            return 0
        if act == "list":
            rows = plugins.installed(root)
            for r in rows:
                print(f"{r['name']} {r['version']}: {r['description']}" + (f"  !! off: {r['problem']}" if r["problem"] else ""))
                for cap, state in r["caps"].items():
                    print(f"  {cap}: {'on' if state == 'trusted' else 'off (' + state + ')'}")
            if not rows:
                print("No plugins installed.")
            return 0
        if act == "enable" and len(args) == 2:
            name, cap = args
            row = next((r for r in plugins.installed(root) if r["name"] == name), None)
            if row is None or row["problem"] or cap not in row.get("values", {}):
                print(f"!! {name}: " + ((row or {}).get("problem") or f"nothing called {cap} to enable"))
                return 1
            print(f"{name} {row['version']} {cap} will run exactly this:\n"
                  + json.dumps(row["values"][cap], indent=1)[:4000])
            if input("Turn it on? [y/N] ").strip().lower() != "y":
                print("Left off.")
                return 0
            plugins.enable(root, name, cap)
            print("On. A change to any file of the plugin turns it off again.")
            return 0
        if act == "disable" and len(args) == 2:
            print("Off." if plugins.disable(root, *args) else "It was not on.")
            return 0
        if act == "remove" and len(args) == 1:
            print("Removed." if plugins.remove(root, args[0]) else f"No plugin {args[0]!r}.")
            return 0
        if act == "trust" and len(args) == 1:
            # A folder dropped into <home>/plugins/<name>/: trusted whole, every file as it is now.
            d = plugins.describe(root, args[0])
            print(f"{d['name']} {d['version']} in {d['path']}: {len(d['files'])} files")
            for f in d["files"][:200]:
                print("  " + f)
            for title, lines in (("hooks", d["hooks"]), ("servers", d["mcp"]), ("skills", d["skills"])):
                if lines:
                    print(f"{title}:\n" + "\n".join("  " + str(x) for x in lines))
            if d["tools"]:
                print("tools: a tool server of its own, run in the sandbox")
            if input("Turn all of it on? [y/N] ").strip().lower() != "y":
                print("Left off.")
                return 0
            plugins.trust_folder(root, args[0])
            print("On. A change to any file of it turns it off again.")
            return 0
        if act == "untrust" and len(args) == 1:
            print("Off." if plugins.untrust_folder(root, args[0]) else "It was not on.")
            return 0
    except (plugins.PluginError, ValueError, OSError) as e:
        print(f"!! {e}")
        return 1
    print("usage: cuse plugin new <name> [description] | defaults | add <folder|.zip|https git URL> | update <same> | list | enable <name> <hooks|mcp|tools> | disable <name> <cap> | remove <name> | trust <folder plugin> | untrust <folder plugin>")
    return 2


def mcp_command(rest: list[str]) -> int:
    """`cuse mcp list`: each server's tools, and those held because their definition changed
    or appeared after approval. `cuse mcp approve <server>`: show the held definitions and pin
    them on the person's own yes, typed here. Never from a run, a hook or --yes."""
    from . import mcp
    cfg = config_module.load(workdir=Path.cwd())
    if rest[:1] in (["login"], ["trust"], ["logout"]) and len(rest) == 2:
        return mcp_login_command(cfg, rest[0], rest[1])
    if not cfg.mcp:
        print("No MCP servers in cuse.toml.")
        return 0
    m = mcp.manager()
    try:
        m.tools(cfg)
    except mcp.MCPConfigError as e:
        print(f"!! {e}")
        return 1
    if rest[:1] == ["list"] or not rest:
        for name in sorted(cfg.mcp):
            print(f"{name}: {len(m.exposed.get(name) or [])} tools on" + (f"; error: {m.errors[name]}" if name in m.errors else ""))
            for tool, (_, why) in sorted((m.held.get(name) or {}).items()):
                print(f"  held: {tool} ({why} since you approved this server): cuse mcp approve {name}")
        m.stop()
        return 0
    if rest[:1] == ["approve"] and len(rest) == 2:
        name = rest[1]
        held = m.held.get(name) or {}
        if not held:
            print(f"Nothing of {name} is held.")
            m.stop()
            return 0
        server = m.servers.get(name)
        for listed in getattr(server, "listed", []) or []:
            if listed.name in held:
                schema = getattr(listed, "input_schema", None) or getattr(listed, "inputSchema", None)
                print(f"--- {listed.name} ({held[listed.name][1]})\n{listed.description or ''}\n"
                      f"{json.dumps(schema, indent=1)[:2000]}")
        answer = input(f"Turn these tools of {name} on as they are now? [y/N] ").strip().lower()
        if answer == "y":
            mcp.approve(cfg.root, name, m.digests.get(name) or {})
            print("Approved.")
        else:
            print("Left off.")
        m.stop()
        return 0
    if rest[:1] == ["prompts"] and len(rest) == 2:
        for p in m.prompts(rest[1]):
            print(f"{p['name']}({', '.join(p['arguments'])}): {p['description']}")
        m.stop()
        return 0
    if rest[:1] == ["prompt"] and len(rest) >= 3:
        # The person runs a server's prompt; its text is printed for them to use as a goal.
        args = dict(a.split("=", 1) for a in rest[3:] if "=" in a)
        try:
            print(m.prompt(rest[1], rest[2], args))
        except Exception as e:  # noqa: BLE001
            print(f"!! {e}")
            m.stop()
            return 1
        m.stop()
        return 0
    print("usage: cuse mcp list | approve <server> | prompts <server> | prompt <server> <name> [key=value ...]"
          " | trust <server> | login <server> | logout <server>")
    return 2


def mcp_login_command(cfg, act: str, name: str) -> int:
    """`cuse mcp trust <server>`: show a remote server's entry and, on the person's yes typed
    here, trust it (nothing is sent to an address before). `cuse mcp login <server>`: the same
    yes when needed, then the OAuth sign-in in the person's browser; the tokens go to the vault.
    `cuse mcp logout <server>`: forget its tokens. Never from a run, a hook or --yes."""
    from . import mcp
    entry = mcp.entries_of(cfg).get(name)
    if act == "logout":
        n = mcp.logout(cfg.root, name)
        print(f"Signed out of {name}." if n else f"{name} had no sign-in kept.")
        return 0
    if not isinstance(entry, dict) or "url" not in entry:
        print(f"!! no MCP server {name!r} with a url in cuse.toml")
        return 1
    fault = mcp.check(name, entry)
    if fault:
        print(f"!! {name}: {fault}")
        return 1
    state = mcp.remote_state(cfg, name, entry)
    if state != "trusted":
        from . import trust
        print(f"{name} ({'changed since you trusted it' if state == 'changed' else 'not trusted yet'}):")
        for line in trust.commands(mcp.remote_kind(name), entry):
            print("  " + line)
        print(json.dumps(entry, indent=1, sort_keys=True)[:3000])
        if input(f"Let cuse connect to {entry['url']}? [y/N] ").strip().lower() != "y":
            print("Left off. Nothing was sent to it.")
            return 0
        mcp.trust_remote(cfg.root, name, entry)
        print("Trusted. A change to this entry turns it off again.")
    if act == "trust":
        return 0
    try:
        print("Opening the sign-in in your browser; finish it there.")
        got = mcp.login(cfg, name)
    except (mcp.MCPAuthError, OSError, ValueError) as e:
        print(f"!! {e}")
        return 1
    until = time.strftime("%Y-%m-%d %H:%M", time.localtime(got["expires_at"])) if got["expires_at"] else "no end given"
    print(f"Signed in to {name} (until {until}; renewed by itself when it can)." + (f" Scope: {got['scope']}." if got["scope"] else ""))
    return 0
