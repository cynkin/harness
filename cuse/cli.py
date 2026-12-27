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
    python -m cuse tree [id] | export [id] [--out FILE] | timeline [id]   a session's forks; as HTML; its call timing
    python -m cuse share [id] [--file]    the page, keys and personal paths out, as a secret gist (share.md)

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
    if kind in ("strategy", "criteria", "workflow_progress", "procedure", "route"):
        from .summary import progress_line
        print("  .. " + progress_line(event))
    elif kind == "end" and event.get("completion"):
        print("  == " + event["completion"].replace("_", " "))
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
    elif kind in ("policy", "unpriced"):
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


SUBCOMMANDS = ("window", "sessions", "search", "doctor", "schedule", "run-scheduled", "stats", "policy", "trust", "config", "profiles", "mcp", "plugin", "hooks", "skills", "key", "keys", "tree", "export", "share", "timeline", "automation", "providers", "channel", "rpc")


def rpc_command() -> int:
    """`cuse rpc`: JSON lines on stdin and stdout (docs/designs/part-rows.md, section 2). The real
    stdout is kept for the protocol; anything else that prints goes to stderr."""
    from . import rpc
    protocol, sys.stdout = sys.stdout, sys.stderr
    try:
        rpc.serve(sys.stdin, protocol)
    finally:
        sys.stdout = protocol
    return 0


def _share(session, cfg, file_only: bool) -> int:
    """cuse share: clean the page, show what goes, and upload only on a typed y (share.md)."""
    from . import limits as catalogue, share
    info = share.write_clean(session, cfg, Path(session.dir) / "share.html",
                             int(catalogue.value(cfg, "export.result_chars") or 0))
    print(share.summary(info))
    if file_only:
        return 0
    if not sys.stdin or not sys.stdin.isatty():
        print("Not uploaded: there is no terminal to ask in.")
        return 1
    if share.full_auto(cfg):
        print("Full auto: uploading without asking.")
    elif input(share.QUESTION).strip().lower() not in ("y", "yes"):
        print("Not uploaded.")
        return 0
    ok, said = share.upload(Path(info["path"]), session.id)
    print(said if ok else f"Not uploaded: {said}")
    return 0 if ok else 1


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    from . import runjob
    runjob.enter()          # what this cuse starts is tagged as a run's (run-job.md)
    if argv[:1] == ["adaptive"]:
        return adaptive_command(argv[1:])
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
                        help="no effect in this edition: CAPTCHAs and bot checks always go to you")
    parser.add_argument("--sign-ins", action="store_true",
                        help="handle saved sign-ins and codes in this run, in a visible browser (the new-task tick)")
    parser.add_argument("--admin", action="store_true",
                        help="allow administrator commands in this run (the new-task tick; Windows still asks)")
    parser.add_argument("--effort", choices=config_module.EFFORTS + ("default",),
                        help="how hard the driver model thinks in this run")
    parser.add_argument("--driver", metavar="PROVIDER:MODEL")
    parser.add_argument("--browser", choices=("own", "everyday", "headless"))
    parser.add_argument("--headless", action=argparse.BooleanOptionalAction,
                        help="work out of sight, never with the real mouse or keyboard; --no-headless: on the screen, with them first")
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--rounds", type=int, metavar="N",
                        help="up to N rounds toward the goal when one runs out (one dollar cap for all)")
    parser.add_argument("--fresh", action="store_true",
                        help="with --rounds: each later round starts a new session, handed the last answer")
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
    if args.browser and args.headless is not None and args.headless != (args.browser == "headless"):
        parser.error(f"--{'' if args.headless else 'no-'}headless does not go with --browser {args.browser}")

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
    cfg.choose_headless(args.headless)
    if args.no_memory:
        cfg.memory = False
    if args.steps:
        cfg.limits["steps"] = args.steps
    if args.rounds:                                 # goal-rounds.md: up to N rounds, one dollar cap
        cfg.limits["goal.rounds"] = args.rounds
    if args.fresh:                                  # agents-next.md 3: ralph-style fresh rounds
        cfg.limits["goal.fresh"] = 1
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
    from . import update_notice
    if update_notice.at_start(cfg.root):          # a required update: no new task, as in the app
        return 3
    if drawn(args):
        return terminal(args, cfg, carried)
    if args.resume == "":
        parser.error("-r with no session id needs a terminal; `cuse sessions` lists the ids")
    if why := runjob.run_refusal():                 # a job cuse cannot trust: no run (run-job.md)
        print(f"cuse: {why}", file=sys.stderr)
        return 2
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
        from .tui import attach as attach_module      # multimodal.md 6: @path attaches, as the app does
        goal = attach_module.suffix(goal, attach_module.mentions(goal, workdir))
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
    if getattr(args, "yes", False):      # --yes answers every question itself: never the admin helper
        out["no_admin"] = True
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


def adaptive_command(rest):
    """Inspect local metadata without starting a model or loading a project."""
    from . import procedures, strategy
    parser = argparse.ArgumentParser(prog="cuse adaptive")
    parser.add_argument("store", choices=("procedures", "strategies"))
    parser.add_argument("action", nargs="?", default="list",
                        choices=("list", "invalidate", "rollback", "remove", "reset"))
    parser.add_argument("key", nargs="?", default="")
    args = parser.parse_args(rest)
    try:
        if args.store == "procedures":
            data = procedures.manage(args.action, args.key)
        else:
            data = strategy.manage(config_module.home(), args.action, args.key)
    except (ValueError, OSError) as exc:
        print(f"Could not manage {args.store} ({exc}).", file=sys.stderr)
        return 1
    print(json.dumps(data, indent=2))
    return 0


def subcommand(name: str, rest: list[str]) -> int:
    """`cuse sessions`, `cuse search "words"`, `cuse doctor`: the conversation's listings."""
    if name in ("schedule", "run-scheduled"):
        return schedule_command(name, rest)
    if name == "rpc":
        return rpc_command()
    if name == "automation":
        return automation_command(rest)
    if name == "channel":
        return channel_command(rest)
    if name == "providers":
        return providers_command(rest)
    if name == "window":                            # cuse in a new Windows Terminal window
        from .tui import window
        return window.open_window(rest)
    if name == "stats":
        return stats_command(rest)
    if name == "key":
        return key_command(rest)
    if name == "keys":
        return keys_command(rest)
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
    if name in ("tree", "export", "timeline", "share"):         # session-tree.md, share.md
        sid = next((r for r in rest if not r.startswith("-")), None) or Session.newest(root, Path.cwd())
        if not sid or not (root / sid / "events.jsonl").is_file():
            console.print(f"No session {sid or 'in this folder'}: `cuse sessions` lists them.")
            return 2
        if name == "tree":
            from . import tree
            console.print(tree.render(tree.family(root, sid), current=sid), highlight=False, markup=False)
            return 0
        if name == "timeline":
            from . import export
            console.print(export.timeline_text(Session.load(sid, root=root)), highlight=False, markup=False)
            return 0
        if name == "share":
            return _share(Session.load(sid, root=root), cfg, "--file" in rest)
        from . import export, limits as catalogue
        out = Path(rest[rest.index("--out") + 1]) if "--out" in rest and rest.index("--out") + 1 < len(rest) else None
        path = export.write(Session.load(sid, root=root), out,
                            int(catalogue.value(cfg, "export.result_chars") or 0))
        console.print(f"wrote {path}", highlight=False, markup=False)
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
    if rest and rest[0] == "allow":
        return key_allow(rest[1:])
    if rest and rest[0] == "delete":
        return key_delete(rest[1:])
    if rest and rest[0] == "set":
        rest = rest[1:]
    if _broker_installed():                         # the key service holds the keys: no key goes to keys.dat
        return key_set_broker(rest)
    forced = rest[0].lower() if rest else None
    if forced and forced not in firstrun.PROVIDERS:
        print(f"usage: cuse key [{'|'.join(firstrun.CHOICE)}]", file=sys.stderr)
        return 2
    from .tui.app import Conversation
    cfg = config_module.load()
    conv = Conversation(cfg, show_banner=False)
    return 0 if firstrun.flow(conv, forced=forced, replace=True) else 1


def key_allow(rest: list[str]) -> int:
    """`cuse key allow <provider>`: tie the provider's key to the address cuse.toml gives it
    (key-lock.md). Terminal only (key_command checked): a run cannot answer the question."""
    from . import keylock
    from .app import store as app_store
    path = ""
    if "--path" in rest:                            # cuse key allow <provider> --path /x (the key service's path list)
        i = rest.index("--path")
        path, rest = (rest[i + 1] if i + 1 < len(rest) else ""), rest[:i] + rest[i + 2:]
        if not path or len(rest) != 1:
            print("usage: cuse key allow <provider> [--path /x]", file=sys.stderr)
            return 2
        if not _broker_installed():
            print("--path needs the key service (cuse keys install).", file=sys.stderr)
            return 1
    if len(rest) != 1:
        print("usage: cuse key allow <provider>", file=sys.stderr)
        return 2
    cfg = config_module.load()
    p = cfg.providers.get(rest[0])
    url = str((p or {}).get("url", ""))
    where = "" if "{" in url else keylock.origin(url)
    if not where and not path:
        print(f"no provider {rest[0]!r} with a fixed address in cuse.toml", file=sys.stderr)
        return 1
    env = (p or {}).get("key_env") or ""
    broker = _broker_installed()
    if path:
        if input(f"Let the key for {rest[0]} be sent on the path {path}? Only say yes if you chose this path yourself. [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing changed.")
            return 1
        return _broker_change({"do": "allow", "provider": rest[0], "path": path}, f"Path {path} allowed.")
    print(f"Provider {rest[0]} in cuse.toml points at {where}.")
    owner = keylock.builtin_vars().get(env.upper())
    if owner and owner != rest[0]:
        print(f"Warning: {env} is {owner}'s key. A run may have pointed this provider at it.")
    what = f"the stored key for {rest[0]}" + (f" and {env}" if env else "")
    if input(f"Send {what} to {where}? Only say yes if you set this address yourself. [y/N] ").strip().lower() not in ("y", "yes"):
        print("Nothing changed.")
        return 1
    if broker:
        if not _local_yes(where):
            return 1
        return _broker_change({"do": "allow", "provider": rest[0], "origin": where}, f"Tied to {where}.")
    app_store.tie(rest[0], where, cfg.root)
    if env:
        app_store.tie("$" + env, where, cfg.root)
    print(f"Tied to {where}.")
    return 0


def _broker_installed() -> bool:
    """The key service exists on this PC (key-broker.md): key changes then go through it."""
    try:
        from . import keybroker
        return bool(keybroker.installed())
    except Exception:                               # noqa: BLE001
        return False


def _local_yes(where: str) -> bool:
    """The separate question before the key service ties a key to a local or plain-http address
    (key-broker.md section 4; the owner, 8 Dec). True when it is not local."""
    from . import keys_install
    if not keys_install.is_local(where, keys_install.resolve_host):
        return True
    print(f"{where} is a local or plain-http address. The key service sends the key to whatever answers there: "
          "if the program on that port is not running, a run's code could take the port and catch the key.")
    if input("Tie the key to it anyway? [y/N] ").strip().lower() in ("y", "yes"):
        return True
    print("Nothing changed.")
    return False


def _broker_change(frame: dict, done: str) -> int:
    """One change through the key service: one Windows prompt. Prints the outcome, never a key."""
    from . import keys_install
    got = keys_install.change(frame)
    if got.get("error"):
        print(f"Not changed: {got['error']}", file=sys.stderr)
        return 1
    print(done)
    return 0


def key_set_broker(rest: list[str]) -> int:
    """`cuse key set <provider>` with the key service installed: the key is typed here with the
    screen hidden and goes to the service only, behind the Windows prompt."""
    from . import keylock, keys_install
    from .tui import firstrun
    if len(rest) != 1:
        print("usage: cuse key set <provider>", file=sys.stderr)
        return 2
    provider = rest[0].lower() if rest[0].lower() in firstrun.PROVIDERS else rest[0]
    cfg = config_module.load()
    spec = cfg.providers.get(provider) or firstrun.PROVIDERS.get(provider)
    url = str((spec or {}).get("url", ""))
    where = keylock.builtin_origins().get(provider) or ("" if "{" in url else keylock.origin(url))
    if not spec or not where:
        print(f"no provider {provider!r} with a fixed address in cuse.toml", file=sys.stderr)
        return 1
    paths = keys_install.paths_for(spec)
    print(f"The key for {provider} will be tied to {where}" + (f", on the paths {', '.join(paths)}." if paths else "."))
    if input("Only say yes if you chose this address yourself. Read the key and ask Windows now? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Nothing changed.")
        return 1
    if not _local_yes(where):
        return 1
    key = firstrun.clean(firstrun.read_secret(f"{provider} API key (hidden): "))
    if not key:
        print("No key saved.")
        return 1
    return _broker_change(keys_install.set_frame(provider, key, spec, where), f"Saved {provider}'s key in the key service.")


def key_delete(rest: list[str]) -> int:
    """`cuse key delete <provider>`: through the key service when installed, else from keys.dat."""
    if len(rest) != 1:
        print("usage: cuse key delete <provider>", file=sys.stderr)
        return 2
    if input(f"Delete the stored key for {rest[0]}? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Nothing changed.")
        return 1
    if _broker_installed():
        return _broker_change({"do": "delete", "provider": rest[0]}, f"Deleted {rest[0]}'s key.")
    from .app import store as app_store
    if not app_store.delete_key(rest[0], config_module.load().root):
        print(f"No stored key for {rest[0]}.")
        return 1
    print(f"Deleted {rest[0]}'s key.")
    return 0


def keys_command(rest: list[str]) -> int:
    """`cuse keys install | uninstall | status` (docs/designs/key-broker.md, section 4)."""
    from . import keys_install
    verb = rest[0] if rest else ""
    if verb == "install":
        return keys_install.install()
    if verb == "uninstall":
        return keys_install.uninstall()
    if verb == "status":
        return keys_install.status()
    print("usage: cuse keys install | uninstall | status", file=sys.stderr)
    return 2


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


def providers_command(rest: list[str], root: Path | None = None) -> int:
    """`cuse providers [word] | refresh | show NAME | add NAME` (docs/designs/provider-catalog.md)."""
    from . import catalog
    from .app import store as app_store
    cfg = config_module.load()
    root = Path(root or cfg.root)
    verb = rest[0] if rest else ""
    if verb == "refresh":
        try:
            n = catalog.refresh(root)
        except Exception as e:                          # no detail beyond the kind: it is a download
            print(f"The catalog could not be fetched ({type(e).__name__}).")
            return 1
        print(f"{n} providers kept in {catalog.path(root)}.")
        return 0
    if not catalog.load(root):
        print("No catalog yet: `cuse providers refresh` fetches it from models.dev.")
        return 1
    if verb in ("show", "add"):
        if len(rest) < 2:
            print(f"usage: cuse providers {verb} NAME")
            return 2
        pid = rest[1]
        entry = catalog.load(root).get(pid)
        if not entry or not catalog.usable(entry):
            print(f"No usable provider {pid!r} in the catalog: `cuse providers` lists them.")
            return 2
        if verb == "show":
            print(f"{entry['name']} ({pid})  {entry['url']}  key: {entry['env'] or '-'}")
            for mid, m in sorted(entry["models"].items()):
                price = (f"${m['input']:g}/${m['output']:g} per 1M" if m["input"] is not None and m["output"] is not None
                         else "price unknown")
                marks = ",".join(k for k in ("tools", "reasoning", "images") if m[k]) or "-"
                ctx = f"{m['context'] // 1000}k" if m["context"] else "?"
                print(f"  {mid:<44} {ctx:>6}  {price:<24} {marks}{'  (' + m['status'] + ')' if m['status'] else ''}")
            return 0
        if pid in cfg.providers:
            print(f"{pid} is already in cuse.toml: it is left as it is.")
            return 1
        table = catalog.entry_for(pid, root)
        path = Path(config_module.override_file("CUSE_CONFIG", root / "cuse.toml"))   # run-job.md
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        for k, v in table.items():
            text = app_store.set_value(text, f"providers.{pid}", k, v)
        app_store._save_toml(path, text)
        print(f"Added [providers.{pid}] to {path}: requests and its key go to {table['url']}.")
        print(f"Give it a key in the app's Settings > Providers, or in the variable {table['key_env']}; then use "
              f"it for a role in [models.<role>] as {pid}:<model>.")
        return 0
    rows = catalog.listing(root, verb, configured=set(cfg.providers))
    for r in rows:
        print(f"{'*' if r['configured'] else ' '} {r['id']:<28} {r['models']:>4} models  {r['url']}")
    print(f"{len(rows)} providers. * is in cuse.toml. `cuse providers show NAME` lists its models.")
    return 0


def channel_command(rest: list[str]) -> int:
    """`cuse channel list|secret|forget` (docs/designs/channels.md, step 2): the secret of a watch-only
    notice channel (a Discord or Slack webhook address, the SMTP password) is set only here, in a
    terminal, asked hidden; the app's Settings takes the other settings."""
    from .app import channels
    from .app.channels import notify
    cfg = config_module.load()
    names = [n for n in channels.KINDS if n in ("discord", "slack", "email")]
    ap = argparse.ArgumentParser(prog="cuse channel", description="Discord, Slack and e-mail notices: their secrets.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for verb in ("secret", "forget"):
        sub.add_parser(verb).add_argument("name", choices=names)
    args = ap.parse_args(rest)

    def store(name):
        module, cls = channels.KINDS[name]
        import importlib
        return getattr(importlib.import_module(f"cuse.app.channels.{module}"), cls).Store(cfg.root)

    if args.cmd == "list":
        for name in names:
            s = store(name)
            print(f"{name:8} {'on ' if s.settings()['on'] else 'off'}  secret {'set' if s.token() else 'not set'}")
        return 0
    if args.cmd == "forget":
        store(args.name).set_token("")
        print(f"The {args.name} secret is removed and the channel is off.")
        return 0
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("`cuse channel secret` asks for the secret itself: run it in a terminal.")
        return 2
    import getpass
    s = store(args.name)
    if not s.crypt:
        print("Secrets are kept encrypted with Windows' DPAPI; this system has none, so nothing was kept.")
        return 2
    prompt = "SMTP password (hidden): " if args.name == "email" else "Webhook address (hidden): "
    module, cls = channels.KINDS[args.name]
    import importlib
    check = getattr(importlib.import_module(f"cuse.app.channels.{module}"), cls).check_secret
    try:
        secret = check(getpass.getpass(prompt).strip())
    except ValueError as e:
        print(e)
        return 2
    if not secret:
        print("Nothing given; nothing kept.")
        return 2
    s.set_token(secret)
    print(f"Kept for {args.name}, encrypted for this Windows user. Turn it on in the app: Settings > Channels.")
    return 0


def automation_command(rest: list[str]) -> int:
    """`cuse automation add|list|remove|on|off|watch` (docs/designs/automations.md)."""
    import threading
    from . import automations as auto
    cfg = config_module.load()
    root = cfg.root
    ap = argparse.ArgumentParser(prog="cuse automation",
                                 description="Runs when files change, a webhook is called or a mail arrives.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="run a goal when files change (--watch), a webhook is called (--webhook) "
                                   "or a mail arrives (--mail)")
    a.add_argument("goal", nargs="+")
    on = a.add_mutually_exclusive_group(required=True)
    on.add_argument("--watch", help="the folder to watch")
    on.add_argument("--webhook", type=int, metavar="PORT", help="listen on 127.0.0.1:PORT for POST /automation/<id>")
    on.add_argument("--mail", metavar="HOST", help="the IMAP server to look at, like imap.example.com")
    a.add_argument("--pattern", default="*", help="file names to watch, like *.pdf")
    a.add_argument("--user", help="the mailbox's user name (--mail)")
    a.add_argument("--imap-port", type=int, default=993, help="the IMAP port, TLS (--mail; default 993)")
    a.add_argument("--folder", default="INBOX", help="the mail folder to look at (--mail)")
    a.add_argument("--from", dest="sender", default="", help="only mail from this address, a glob like *@example.com")
    a.add_argument("--subject", default="", help="only mail whose subject contains this text")
    a.add_argument("--mode", default="ask", choices=list(auto.schedule.SCHEDULE_MODES))
    a.add_argument("--workdir", help="where the run works (default: the watched folder; for --webhook and "
                                     "--mail, this folder)")
    sub.add_parser("list")
    for verb in ("remove", "on", "off"):
        sub.add_parser(verb).add_argument("id")
    sub.add_parser("mail-password", help="keep a mail automation's password (asked here, hidden)").add_argument("id")
    sub.add_parser("watch", help="watch in this terminal until Ctrl+C")
    sub.add_parser("fire", help=argparse.SUPPRESS).add_argument("id")   # the app's watcher, names on stdin
    args = ap.parse_args(rest)
    try:
        if args.cmd == "add":
            goal = " ".join(args.goal)
            if args.webhook is not None:
                aid, token = auto.add_webhook(root, goal, args.webhook, mode=args.mode,
                                              workdir=args.workdir or os.getcwd())
                print(f"automation {aid} added. While `cuse automation watch` or the app is open, it runs on\n"
                      f"  POST http://127.0.0.1:{args.webhook}/automation/{aid}\n"
                      f"  with the header  Authorization: Bearer {token}\n"
                      "The token is shown only now; cuse keeps only its hash.")
            elif args.mail:
                if not args.user:
                    print("A mail automation needs --user, the mailbox's user name.")
                    return 2
                aid = auto.add_mail(root, goal, args.mail, args.user, port=args.imap_port, folder=args.folder,
                                    sender=args.sender, subject=args.subject, mode=args.mode,
                                    workdir=args.workdir or os.getcwd())
                print(f"automation {aid} added. Keep its password with `cuse automation mail-password {aid}` "
                      "in a terminal; it runs while `cuse automation watch` or the app is open.")
            else:
                aid = auto.add(root, goal, args.watch, pattern=args.pattern, mode=args.mode, workdir=args.workdir)
                print(f"automation {aid} added. It runs while `cuse automation watch` or the app is open.")
        elif args.cmd == "mail-password":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                print("`cuse automation mail-password` asks for the password itself: run it in a terminal.")
                return 2
            import getpass
            a = next((x for x in auto.load(root) if x.get("id") == args.id and x.get("trigger") == "mail"), None)
            if a is None:
                print(f"No mail automation {args.id}: `cuse automation list` shows them.")
                return 2
            box = auto.mailbox(a)       # what the person is shown is what it is kept for
            typed = getpass.getpass(f"Password of {box['user']} at {box['host']}:{box['port']} (hidden): ")
            auto.keep_mail_password(root, args.id, typed, given_for=box)
            print(f"Kept for automation {args.id}, encrypted for this Windows user.")
        elif args.cmd == "list":
            items = auto.load(root)
            if not items:
                print("No automations.")
            for x in items:
                state = "on " if x.get("enabled", True) is not False else "off"
                trig = x.get("trigger") or "files"
                where = (f"{x.get('watch')}  {x.get('pattern', '*')}" if trig == "files" else
                         f"webhook 127.0.0.1:{x.get('port')}" if trig == "webhook" else
                         f"mail {x.get('imap_user')}@{x.get('imap_host')} {x.get('folder', 'INBOX')}"
                         + (f" from {x.get('from')}" if x.get("from") else "")
                         + (f" subject ~{x.get('subject')!r}" if x.get("subject") else ""))
                print(f"{x.get('id')}  {state}  {x.get('mode', 'ask'):<5} {where}  "
                      + " ".join(str(x.get('goal', '')).split())[:80])
        elif args.cmd == "remove":
            auto.remove(root, args.id)
            print(f"automation {args.id} removed.")
        elif args.cmd == "fire":
            import json as _json
            try:
                names = _json.loads(sys.stdin.read() or "[]")
            except ValueError:
                names = []
            return auto.fire_one(root, args.id, names)
        elif args.cmd in ("on", "off"):
            auto.set_enabled(root, args.id, args.cmd == "on")
            print(f"automation {args.id} {args.cmd}.")
        else:
            w = auto.Watcher(root, cfg)
            if not w.claim():
                print("Another watcher (the app or a terminal) already watches these automations.")
                return 1
            print("Watching. Runs are logged in runs/schedule.log. Ctrl+C stops.")
            stop = threading.Event()
            try:
                w.run(stop)
            except KeyboardInterrupt:
                pass
            finally:
                w.release()
    except auto.AutomationError as e:
        print(e)
        return 2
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
                return schedule.run_scheduled(root, sid, by_hand=True)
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
    the hash of its text, on a yes typed here (never from a run).
    `cuse skills hub refresh` updates the [skills] hubs; `search <words>` lists hub skills holding every
    word; `import <hub/name | folder | SKILL.md> [--as NAME]` copies one into skills/ (the guard applies)."""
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
        if not _person_yes("Offer this skill to runs, exactly as shown? [yes/no] ", ("yes",)):
            print("Not approved.")
            return 1
        print(skills.approve(cfg.root, rest[1])[1])
        return 0
    if rest[:2] == ["hub", "list"]:
        print("\n".join(cfg.skill_hubs) if cfg.skill_hubs else "No hubs: none is trusted until you add one.")
        return 0
    if rest[:2] == ["hub", "add"] and len(rest) == 3:
        # The owner, 8 Dec: no hub is trusted by default; one is added only on the person's yes.
        from . import settings_api
        if why := skills.hub_error(rest[2]):
            print(f"!! {rest[2]}: {why}")
            return 2
        print(f"{rest[2]} becomes a hub you trust: `cuse skills search` lists its skills and `import` copies "
              "them. Each imported skill still passes the guard.")
        if not _person_yes("Add this hub? [y/N] "):
            print("Not added.")
            return 1
        got = settings_api.skills_hub_add(cfg, rest[2])
        print("Added." if got["added"] else "It was a hub already.")
        return 0
    if rest[:2] == ["hub", "remove"] and len(rest) == 3:
        from . import settings_api
        got = settings_api.skills_hub_remove(cfg, rest[2])
        print("Removed." if got["removed"] else f"{rest[2]} is not a hub.")
        return 0
    if rest[:2] == ["hub", "refresh"]:
        if not cfg.skill_hubs:
            print("No hubs: add one with `cuse skills hub add <https URL or folder>`.")
            return 0
        bad = 0
        for hub, ok, msg in skills.refresh(cfg.root, cfg.skill_hubs):
            print(f"{'ok' if ok else 'failed'}: {hub} ({msg})")
            bad += not ok
        return 1 if bad else 0
    if rest[:1] == ["search"] and len(rest) > 1:
        lines = skills.search(cfg.root, cfg.skill_hubs, rest[1:])
        print("\n".join(lines) if lines else "No hub skill matches.")
        return 0
    if rest[:1] == ["import"] and len(rest) in (2, 4) and (len(rest) == 2 or rest[2] == "--as"):
        ok, msg = skills.import_skill(cfg.root, cfg.skill_hubs, rest[1], rest[3] if len(rest) == 4 else None)
        print(msg)
        return 0 if ok else 1
    print("usage: cuse skills tidy [--dry-run] | held | approve <name> | hub list | hub add <src> | hub remove <src>"
          " | hub refresh | search <words> | import <src> [--as NAME]")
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
        Path(config_module.override_file("CUSE_CONFIG", config_module.ROOT / "cuse.toml")), Path.cwd() / config_module.PROJECT_FILE]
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


def _person_yes(question: str, yes: tuple = ("y", "yes")) -> bool:
    """A trust prompt's yes, only from the person at a real terminal (open issue 63; the owner, 8 Dec). A piped answer, or one a run types into its own terminal, is refused: a run asks
    through the settings tools, which go through the gate (settings-mcp.md)."""
    from .settings_api import person_at_terminal
    if not person_at_terminal():
        print("This asks the person, in their own terminal. A run asks for it through the settings "
              "tools instead (settings_list, plugin_enable, mcp_approve, ...).")
        return False
    return input(question).strip().lower() in yes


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
            if not _person_yes("Update? [y/N] "):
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
            if not _person_yes("Turn it on? [y/N] "):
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
            if not _person_yes("Turn all of it on? [y/N] "):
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
    them on the person's own yes, typed here. Never from a run, a hook or --yes.
    `cuse mcp serve [...]`: cuse's own tools as an MCP server (cuse.mcp_server, cuse-mcp.md)."""
    if rest[:1] == ["serve"]:
        from . import mcp_server
        return mcp_server.main(rest[1:])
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
        from . import monitor
        down = monitor.offered(cfg)[1]
        for name in sorted(cfg.mcp):
            print(f"{name}: {len(m.exposed.get(name) or [])} tools on" + (f"; error: {m.errors[name]}" if name in m.errors else "")
                  + (f"; off: {down}" if down and name == monitor.NAME else ""))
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
        if _person_yes(f"Turn these tools of {name} on as they are now? [y/N] "):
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
        if not _person_yes(f"Let cuse connect to {entry['url']}? [y/N] "):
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
