"""Slash commands of the conversation, and completion for `/` and `@`.

Each command prints with the conversation's console. The same listings back `cuse sessions`,
`cuse search` and `cuse doctor` (without the conversation).
"""
from __future__ import annotations

import json
import shutil
import sys
import threading
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.padding import Padding
from rich.table import Table
from rich.text import Text


ROLES = ("driver", "strong", "helper", "checker", "vision")
from ..config import MODES                      # plan, ask, edits, goal: strictest first
from ..session import log_lines
DURING_RUN = {"help", "verbose", "plan", "cost", "changes", "tasks", "theme", "compact", "btw", "queue", "now"}
PANE = {"usage", "cost", "context", "help", "commands"}   # open the tabbed screen in the full screen


# ---- reading past sessions (shared with `cuse sessions`) -----------------------------------------

def _start_end_cost(path: Path) -> tuple[dict, dict | None, float | None]:
    """The start event, the last end event and what every run of the log cost (None: none ended).
    Only the lines that can count are parsed."""
    from .. import usage
    lines = log_lines(path.read_text(encoding="utf-8", errors="replace"))
    events = []
    for i, line in enumerate(lines):
        if i == 0 or any(f'"type": "{kind}"' in line for kind in ("end", "usage", "fork")):
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    start = events[0] if events and events[0].get("type") == "start" else {}
    end = next((e for e in reversed(events) if e.get("type") == "end"), None)
    return start, end, usage.session_total(events)["cost"] if end else None


def recent(root: Path, limit: int = 12) -> list[dict]:
    """The latest sessions, newest first: id, goal, status, when, steps, cost."""
    root = Path(root)
    if not root.is_dir():
        return []
    rows = []
    for path in sorted((p for p in root.iterdir() if (p / "events.jsonl").is_file()), reverse=True):
        try:
            start, end, cost = _start_end_cost(path / "events.jsonl")
        except OSError:
            continue
        rows.append({"id": path.name, "goal": start.get("goal", ""),
                     "status": (end or {}).get("status", "stopped"), "started": start.get("t"),
                     "steps": (end or {}).get("steps"), "cost": cost})
        if len(rows) >= limit:
            break
    return rows


def _when(t) -> str:
    import time
    try:
        return time.strftime("%d %b %H:%M", time.localtime(float(t)))
    except (TypeError, ValueError, OverflowError):
        return ""


def sessions_table(rows: list[dict], marks: dict, numbered: bool = True) -> Table:
    g = Table.grid(padding=(0, 2))
    if numbered:
        g.add_column(justify="right", style="accent", no_wrap=True)
    g.add_column(style="muted", no_wrap=True)
    g.add_column(no_wrap=True)
    g.add_column(ratio=1, overflow="ellipsis", no_wrap=True)
    for i, r in enumerate(rows, 1):
        st = r["status"]
        mark, style = ((marks["done"], "ok") if st == "done" else (marks["same"], "warn") if st == "stopped"
                       else (marks["fail"], "fail"))
        cells = [_when(r.get("started")), Text(f"{mark} {st.replace('_', ' ')}", style=style),
                 Text(" ".join(str(r["goal"]).split()))]
        g.add_row(*([str(i)] if numbered else []), *cells)
    return g


def search_results(console: Console, root: Path, query: str, marks: dict) -> bool:
    try:
        from .. import search
    except Exception:
        console.print(Padding(Text("Session search is not available yet.", style="muted"), (0, 0, 0, 2)))
        return False
    try:
        found = search.find(root, query, limit=5)
    except Exception as e:
        console.print(Padding(Text(f"Search failed: {e}", style="fail"), (0, 0, 0, 2)))
        return False
    if not found:
        console.print(Padding(Text("Nothing found.", style="muted"), (0, 0, 0, 2)))
        return True
    for r in found:
        head = Text()
        head.append(r.get("id", ""), style="accent")
        head.append(f"  {_when(r.get('started'))}  {r.get('status', '')}", style="muted")
        console.print(Padding(head, (1, 0, 0, 2)))
        console.print(Padding(Text(" ".join(str(r.get("goal", "")).split()), style="bold"), (0, 0, 0, 4)))
        for s in (r.get("snippets") or [])[:2]:
            console.print(Padding(Text(" ".join(str(s).split()), style="muted"), (0, 0, 0, 4)))
    console.print("")
    return True


# ---- doctor (shared with `cuse doctor`) ----------------------------------------------------------

def _soon(fn, seconds: float = 4.0):
    """fn() or None when it takes longer than `seconds` (a host that does not answer)."""
    box = {}

    def work():
        try:
            box["v"] = fn()
        except Exception as e:
            box["e"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    if "e" in box:
        raise box["e"]
    return box.get("v")


def sandbox_row(cfg) -> tuple[str, bool | None, str]:
    """What runs `shell_run` here (docs/designs/sandbox.md): the setting, and whether it can
    start. Active on purpose (it makes the profile, or probes bubblewrap), as the first command
    would; `off` says what that costs without starting anything."""
    shell = str((getattr(cfg, "sandbox", None) or {}).get("shell") or "off").lower()
    if shell in ("", "off"):
        return ("sandbox", None, "off: shell commands run as you, held only by the gate "
                                 "(Settings › Permissions)")
    try:
        from .. import sandbox
        ok, why = sandbox.available()
        mode = sandbox.mode(cfg) or shell
    except Exception as e:  # noqa: BLE001 - a check that cannot run is a finding, not a crash
        return ("sandbox", False, f"{shell}: cannot check ({type(e).__name__}: {str(e)[:120]})")
    if ok:
        return ("sandbox", True, f"{shell} ({mode})")
    return ("sandbox", False, f"{shell} is on but cannot start here: {why}. Shell commands do not run")


def doctor_rows(cfg) -> list[tuple[str, bool | None, str]]:
    """(what, ok, detail). ok None = not set up (not an error)."""
    rows = []
    toml = Path(cfg.root) / "cuse.toml"
    rows.append(("settings", toml.is_file(), str(toml) if toml.is_file() else f"no cuse.toml in {cfg.root}"))
    for role in ROLES:
        chain = cfg.chain(role)
        if not chain:
            rows.append((f"model {role}", None, "not set"))
            continue
        provider = chain[0].split(":", 1)[0]
        p = cfg.providers.get(provider)
        if p is None:
            rows.append((f"model {role}", False, f"{chain[0]}: no provider {provider!r} in cuse.toml"))
            continue
        env = p.get("key_env") or ""
        if not env:
            rows.append((f"model {role}", True, f"{chain[0]} (no key needed)"))
            continue
        from .. import keylock
        if keylock.env_key(env):
            rows.append((f"model {role}", True, f"{chain[0]} (key from {env})"))
            continue
        stored = None
        try:
            from ..llm import _stored_key
            stored = _stored_key(provider)
        except Exception:
            stored = None
        if not stored:
            try:
                from .. import keybroker
                stored = keybroker.available() and keybroker.has(provider)
            except Exception:
                stored = None
        rows.append((f"model {role}", bool(stored),
                     f"{chain[0]} (key {'stored by the app' if stored else f'missing: set {env}'})"))
    try:
        from agent import browser as programs
        path = _soon(lambda: programs.find(programs.pick() or "chrome"))
        rows.append(("browser", bool(path), str(path) if path else "no Chrome or Edge found"))
    except Exception as e:
        rows.append(("browser", False, f"cannot look for a browser: {type(e).__name__}: {str(e)[:120]}"))
    rows.append(sandbox_row(cfg))
    uses_ollama = any(m.startswith("ollama:") for r in ROLES for m in cfg.chain(r))
    if uses_ollama:
        try:
            from agent import ollama
            base = _soon(ollama.base, 6.0)
            rows.append(("Ollama", bool(base), base or "no Ollama host answered (HOSTS in .env)"))
        except Exception as e:
            rows.append(("Ollama", False, f"{type(e).__name__}: {str(e)[:120]}"))
    else:
        rows.append(("Ollama", None, "not used by any role"))
    try:
        from .. import policy
        writers = policy.org_writers()
        if writers is None:
            rows.append(("organization policy", None, f"no file at {policy.org_path()}"))
        elif writers:
            rows.append(("organization policy", False, f"{', '.join(writers)} can change {policy.org_path()}: "
                         "only administrators should"))
        else:
            rows.append(("organization policy", True, f"{policy.org_path()}: only administrators can change it"))
    except Exception as e:
        rows.append(("organization policy", False, f"cannot check: {type(e).__name__}"))
    size = shutil.get_terminal_size((80, 24))
    rows.append(("terminal", True, f"{size.columns}x{size.lines}, output {getattr(sys.stdout, 'encoding', '?')}"))
    return rows


def doctor_table(rows, marks: dict) -> Table:
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True)
    g.add_column(no_wrap=True, style="label")
    g.add_column(ratio=1, overflow="fold")
    for what, ok, detail in rows:
        mark = (Text(marks["done"], style="ok") if ok else Text(marks["todo"], style="muted") if ok is None
                else Text(marks["fail"], style="fail"))
        g.add_row(mark, Text(what), Text(str(detail)))
    return g


# ---- the commands --------------------------------------------------------------------------------

def _out(conv, renderable, indent: int = 2) -> None:
    conv.console.print(Padding(renderable, (0, 0, 0, indent)))


def c_help(conv, arg):
    g = Table.grid(padding=(0, 3))
    g.add_column(style="accent", no_wrap=True)
    g.add_column()
    for name, (hint, text, _) in COMMANDS.items():
        if name in ALIASES:
            continue
        g.add_row(Text(f"/{name}" + (f" {hint}" if hint else "")), Text(text))
    keys = Table.grid(padding=(0, 3))
    keys.add_column(style="accent", no_wrap=True)
    keys.add_column()
    for k, v in (("Enter", "send"), ("Alt+Enter, or \\ at the end", "a new line"),
                 ("Up, Ctrl+R", "history"), ("@", "complete a file path in the working folder"),
                 ("Right, End", "take the grey suggestion; Ctrl+Right takes one word"),
                 ("Ctrl+Left, Ctrl+Right", "jump a word"),
                 ("Ctrl+Backspace, Ctrl+Delete", "delete a word back, forward (Ctrl+W, Ctrl+U, Ctrl+K too)"),
                 ("Tab", "complete / or @, take the suggestion, or indent"),
                 ("Ctrl+Z, Ctrl+Y", "undo, redo"),
                 ("Shift+arrows, Shift+Home/End", "select; Ctrl+C copies and Ctrl+X cuts a selection"),
                 ("while a run goes", "type a note the agent reads before its next step"),
                 ("1 2 3 4", "answer an approval: once, this run, always, no"),
                 ("Esc, Ctrl+C", "stop the run (the session is kept)"),
                 ("Ctrl+C twice, Ctrl+D", "leave")):
        keys.add_row(Text(k), Text(v))
    conv.console.print("")
    _out(conv, Text("Commands", style="accent.b"))
    _out(conv, g)
    conv.console.print("")
    _out(conv, Text("Keys", style="accent.b"))
    _out(conv, keys)
    conv.console.print("")


def c_new(conv, arg):
    conv.session = None
    conv.renderer.plan = None
    conv.say("A fresh session: the next message starts it.")


def c_clear(conv, arg):
    conv.console.clear()
    conv.session = None
    conv.renderer.plan = None
    if getattr(conv, "screen", None) is not None:
        return                                  # full screen: the header is pinned, the log is empty
    if getattr(conv, "window", False):
        from .banner import window_header
        conv.console.print(window_header(conv.info(), conv.theme, conv.console.width))
    else:
        conv.print_banner(full=False)


def c_sessions(conv, arg):
    rows = recent(conv.root, 12)
    conv.picked = [r["id"] for r in rows]
    if not rows:
        conv.say("No sessions yet.")
        return
    conv.console.print("")
    _out(conv, sessions_table(rows, conv.theme.marks))
    conv.console.print("")
    conv.say("/resume n carries one on.")


def c_history(conv, arg):
    """/history: the past tasks, numbered; /history n carries task n on (cli-site-design.md)."""
    if arg.strip():
        if not conv.picked:
            conv.picked = [r["id"] for r in recent(conv.root, 12)]
        c_resume(conv, arg)
        return
    rows = recent(conv.root, 30)
    conv.picked = [r["id"] for r in rows]
    if not rows:
        conv.say("No past tasks yet.")
        return
    from .picker import pick
    marks = conv.theme.marks
    items = [" ".join(str(r["goal"]).split())[:70] or "(no goal)" for r in rows]
    metas = [f"{_when(r.get('started'))}  {marks['done'] if r['status'] == 'done' else marks['same']} "
             f"{str(r['status']).replace('_', ' ')}" for r in rows]
    n = pick(conv, "Carry a past task on", items, metas)
    if n is None:
        return
    c_resume(conv, str(n + 1))


def _pick(conv, arg: str) -> str | None:
    arg = arg.strip()
    if not arg:
        rows = [r for r in recent(conv.root, 2) if not conv.session or r["id"] != conv.session.id]
        return rows[0]["id"] if rows else None
    if arg.isdigit() and conv.picked and 1 <= int(arg) <= len(conv.picked):
        return conv.picked[int(arg) - 1]
    if (conv.root / arg / "events.jsonl").is_file():
        return arg
    matches = [p.name for p in conv.root.iterdir() if p.name.startswith(arg)] if conv.root.is_dir() else []
    return matches[0] if len(matches) == 1 else None


def c_resume(conv, arg):
    from ..session import Session
    from .render import Renderer
    sid = _pick(conv, arg)
    if not sid:
        conv.say("No such session. /sessions lists them; /resume n or /resume <id>.", "warn")
        return
    session = Session.load(sid, root=conv.root)
    conv.console.print("")
    conv.say(Text.assemble(("Resumed ", "muted"), (sid, "accent")))
    conv.echo(session.goal)
    Renderer(conv.console, conv.theme, verbose=conv.verbose, live=False).replay(session.events())
    conv.renderer.plan = None
    ends = [e for e in session.events() if e["type"] == "end"]
    if not ends or ends[-1].get("status") == "stopped":
        conv.say("It stopped before it ended: carrying it on.")
        conv.run(None, session=session)
        return
    conv.session = session
    if conv.follow_ups:
        conv.say("Your next message continues this session.")
    else:
        conv.say("This loop cannot carry a finished session on yet; a message starts a new one.")


def c_search(conv, arg):
    if not arg.strip():
        conv.say("/search words", "warn")
        return
    search_results(conv.console, conv.root, arg, conv.theme.marks)


def c_model(conv, arg):
    parts = arg.split()
    cfg = conv.cfg
    if not parts:
        specs = known_models(cfg)
        if specs:
            from .picker import OTHER, pick
            now = (cfg.models.get("driver") or [""])[0]
            roles = {spec: ", ".join(r for r in ROLES if spec in (cfg.models.get(r) or [])) for spec in specs}
            n = pick(conv, "Model for the driver", specs, [roles[s] for s in specs],
                     specs.index(now) if now in specs else 0, other="Type another model")
            if n == OTHER:              # the caret line, ready for provider:model
                conv.say(Text.assemble(("Type ", "muted"), ("provider:model", "accent"),
                                       (f" after /model ({', '.join(cfg.providers)}) and press Enter.", "muted")))
                if hasattr(conv, "prefill"):
                    conv.prefill("/model ")
                return
            if n is not None:
                cfg.models["driver"] = [specs[n]]
                conv.say(Text.assemble(("driver ", "muted"), (specs[n], "accent"), (" for this conversation", "muted")))
            return
        g = Table.grid(padding=(0, 3))
        g.add_column(style="label", no_wrap=True)
        g.add_column()
        for role in ROLES:
            chain = cfg.models.get(role) or []
            g.add_row(Text(role), Text(", then ".join(chain), style="accent" if role == "driver" else "") if chain
                      else Text("as driver", style="muted"))
        _out(conv, g)
        return
    role, spec = ("driver", parts[0]) if len(parts) == 1 else (parts[0], parts[1])
    if role not in ROLES:
        conv.say(f"No role {role!r}: {', '.join(ROLES)}.", "warn")
        return
    provider, _, model = spec.partition(":")
    if provider not in cfg.providers or not model:
        conv.say(f"Give provider:model with a provider of cuse.toml ({', '.join(cfg.providers)}).", "warn")
        return
    cfg.models[role] = [spec]
    conv.say(Text.assemble((f"{role} ", "muted"), (spec, "accent"), (" for this conversation", "muted")))


def known_models(cfg) -> list[str]:
    """Every provider:model the configuration names (the roles' chains, then a provider's own
    `models` list), in that order, once each."""
    out: list[str] = []
    for role in ROLES:
        out += [s for s in (cfg.models.get(role) or []) if s not in out]
    for name, prov in (getattr(cfg, "providers", None) or {}).items():
        for m in (prov.get("models") or []) if isinstance(prov, dict) else []:
            spec = f"{name}:{m}"
            if spec not in out:
                out.append(spec)
    return out


MODE_WORDS = {"plan": "read-only tools only", "ask": "asks before anything risky (default)",
              "edits": "file edits inside the working folder go ahead unasked",
              "goal": "the goal's own words are the yes (never for money, credentials, deletes)"}


YOLO_WORDS = "full auto, and `cuse keys install` answers its own y (saved; yolo-mode.md)"


def c_mode(conv, arg):
    arg = arg.strip()
    choices = list(MODES) + ["yolo"]
    if not arg:
        from .picker import pick
        now = "yolo" if getattr(conv.cfg, "yolo", False) and conv.cfg.mode == "goal" else conv.cfg.mode
        n = pick(conv, "Mode", choices, [MODE_WORDS.get(m, "") for m in MODES] + [YOLO_WORDS],
                 choices.index(now) if now in choices else 0)
        if n is None:
            return
        arg = choices[n]
    if arg not in choices:
        conv.say(", ".join(choices) + " (strictest first).", "warn")
        return
    from .. import policy
    if why := policy.mode_refusal(conv.cfg.mode, "goal" if arg == "yolo" else arg):     # it counts at once, in a going run too
        conv.say(why, "warn")
        return
    if arg == "yolo" or getattr(conv.cfg, "yolo", False):
        why = _yolo_refusal()
        if why:
            conv.say(why, "warn")
            return
        if arg == "yolo":
            conv.say("Windows will ask you now (the prompt shows Python): Yes turns YOLO on.", "muted")
        try:
            _save_yolo(conv.cfg, arg == "yolo")
        except (OSError, ValueError) as e:
            conv.say(f"YOLO not saved: {e}", "warn")
            return
        conv.say("YOLO is on (saved): the key install answers its own y." if arg == "yolo"
                 else "YOLO is off (saved).", "muted")
    conv.cfg.mode = "goal" if arg == "yolo" else arg
    conv.say(Text.assemble(("mode ", "muted"), (arg, "accent")))


def _yolo_refusal() -> str:
    """yolo-mode.md: only the person, in a real terminal, in a cuse no run started."""
    from .. import runjob
    if runjob.started_in_run_job():
        return "YOLO is the person's to set, from their own terminal or the app: this cuse was started by a run."
    if not (sys.stdin and sys.stdin.isatty()):
        return "YOLO is set only from a real terminal or the app."
    return ""


def _save_yolo(cfg, on: bool) -> None:
    """Write YOLO to the home cuse.toml (the key install reads it from there): on = goal + yolo."""
    from ..app import store
    from ..config import home_file
    store.save_settings({"mode": "goal", "yolo": True} if on else {"yolo": False}, cfg, home_file())
    cfg.yolo = on


def c_fork(conv, arg):
    """Copy a session (this one, or n / id) and go on in the copy; the source is not changed."""
    from ..session import Session
    sid = _pick(conv, arg) if arg.strip() else (conv.session.id if conv.session else _pick(conv, ""))
    if not sid:
        conv.say("No session to fork. /sessions lists them; /fork n or /fork <id>.", "warn")
        return
    fork = Session.load(sid, root=conv.root).fork_last()
    conv.session = fork
    conv.say(Text.assemble(("Forked ", "muted"), (sid, "accent"), (" into ", "muted"), (fork.id, "accent"),
                           (": your next message continues the copy.", "muted")))


def c_tree(conv, arg):
    """/tree: the family of a session (session-tree.md): its forks, /rewind copies, and theirs."""
    from .. import tree
    sid = _pick(conv, arg) if arg.strip() else (conv.session.id if conv.session else _pick(conv, ""))
    if not sid:
        conv.say("No session yet. /sessions lists them; /tree n or /tree <id>.", "warn")
        return
    nodes = tree.family(conv.root, sid)
    conv.family_picked = [n.id for n in nodes]          # /switch n reads these numbers
    width = len(str(len(nodes)))
    lines = tree.render(nodes, current=sid).splitlines()
    conv.say(Text("\n".join(f"{i:>{width}}. {line}" for i, line in enumerate(lines, 1))))
    conv.say("/switch n opens one of these.", "muted")


def c_switch(conv, arg):
    """/switch n|id: open another session of this family (the numbers /tree prints) as the current one."""
    from .. import tree
    from ..session import Session
    from .render import Renderer
    word = arg.strip()
    if not word:
        conv.say("/switch n or /switch <id>: /tree lists the family with numbers.", "warn")
        return
    if getattr(conv, "running", False):
        conv.say("/switch waits until the run ends (Esc stops it).", "warn")
        return
    picked = []
    if conv.session:                    # always this session's own family, never a list left from before
        try:
            picked = [n.id for n in tree.family(conv.root, conv.session.id)]
        except ValueError:
            picked = []
    if word.isdigit() and 1 <= int(word) <= len(picked):
        sid = picked[int(word) - 1]
    elif word in picked:
        sid = word
    else:
        conv.say(f"No session {word!r} in this family. /tree lists it with numbers.", "warn")
        return
    session = Session.load(sid, root=conv.root)
    conv.session = session
    conv.console.print("")
    conv.say(Text.assemble(("Switched to ", "muted"), (sid, "accent")))
    conv.echo(session.goal)
    Renderer(conv.console, conv.theme, verbose=conv.verbose, live=False).replay(session.events())
    conv.renderer.plan = None
    conv.say("Your next message continues this session.", "muted")


def c_btw(conv, arg):
    """/btw <question>: a side question answered from this conversation with no tools, written
    beside the log (its cost is counted: compaction-next.md 2); works while a run goes. Bare, the
    session's earlier asides."""
    from .. import aside
    question = arg.strip()
    if not question:
        rows = aside.list_asides(conv.session.dir) if conv.session else []
        if not rows:
            conv.say("No side chats yet. /btw <question> asks one.", "muted")
            return
        for r in rows:
            conv.say(Text.assemble(("Q ", "accent"), (str(r.get("question", "")), "")))
            conv.say(Text(str(r.get("text", "")), style="muted"), indent=4)
        return
    if conv.session is None:
        conv.say("No conversation yet: send a message first.", "warn")
        return
    session = conv.session
    run = _live_run(conv)

    def work():
        try:
            row = aside.ask(session, conv.cfg, question, run=run)
        except aside.SpendLimit as e:
            conv.say(str(e), "warn")
            return
        except Exception as e:
            conv.say(f"Side chat failed: {type(e).__name__}: {str(e)[:200]}", "warn")
            return
        conv.say(Text.assemble(("side chat ", "accent"), (f"${row['cost']:.4f}", "muted")))
        conv.say(Text(row["text"], style="muted"), indent=4)

    if conv.running:
        conv.say("Asking on the side; the run goes on.", "muted")
        threading.Thread(target=work, daemon=True, name="cuse-aside").start()
    else:
        work()


def _follow_up(conv, text: str):
    """Send `text` to the driver: as a note while a run goes, else as the next message."""
    run = getattr(conv, "_run", None)
    if conv.running and run and run.get("inbox") is not None:
        run["inbox"].put(text)
        conv.say("Sent: the agent reads it before its next step.", "muted")
        return None
    conv.say(text[:200], "muted")
    return conv.run(text)


def _toolsets_ask(kind: str) -> str:
    """delegate refuses a call without toolsets; said here, the first call goes through."""
    from ..tools.agents import TOOLSETS
    return (f"Give, beside {kind}, toolsets: the fewest the work needs of {', '.join(TOOLSETS)} "
            "(files when it needs none). ")


def c_chain(conv, arg):
    """/chain a || b || c: ask the driver to run these as sub-agents one after another."""
    steps = [s.strip() for s in arg.split("||") if s.strip()]
    if len(steps) < 2:
        conv.say("/chain step one || step two || step three (at least two steps).", "warn")
        return None
    spec = json.dumps([{"task": s} for s in steps])
    return _follow_up(conv, (
        f"Call the delegate tool once with chain: {spec}. {_toolsets_ask('chain')}The steps run one "
        "after another as fresh sub-agents; `{prev}` in a step's task is the answer of the step before "
        "it. Then tell me the result of each step."))


def c_loop(conv, arg):
    """/loop <task> until <condition> [max N]: ask the driver to repeat a sub-agent until it holds."""
    import re
    text = arg.strip()
    m = re.match(r"(?is)^(.*?)\s+until\s+(.*?)(?:\s+max\s+(\d+))?$", text)
    if not m or not m.group(1).strip() or not m.group(2).strip():
        conv.say("/loop <task> until <condition> [max N]", "warn")
        return None
    task, until, rounds = m.group(1).strip(), m.group(2).strip(), m.group(3)
    spec = {"task": task, "until": until, **({"max_rounds": int(rounds)} if rounds else {})}
    return _follow_up(conv, (
        f"Call the delegate tool once with loop: {json.dumps(spec)}. {_toolsets_ask('loop')}The same "
        "sub-agent task runs again, with `{prev}` as the last answer, until the condition holds or "
        "the rounds run out. Then tell me why it stopped and the final answer."))


def c_queue(conv, arg):
    """/queue <request>: the next request, sent when the current one ends (steering.md)."""
    text = arg.strip()
    if not text:
        waiting = getattr(conv, "queued", [])
        conv.say("\n".join(f"{i + 1}. {q}" for i, q in enumerate(waiting)) or "Nothing is queued.")
        return
    if not getattr(conv, "_run", None):
        conv.say("Nothing is running: send it as your message.", "warn")
        return
    conv.queued.append(text)
    conv.say(f"Queued ({len(conv.queued)}): it is sent when this request ends.", "muted")


def c_reload(conv, arg):
    """/reload: take in changes to cuse.toml, plugins, hooks, MCP, skills and commands (reload.md)."""
    from .. import reload as reload_module
    base = getattr(conv, "cfg_base", None) or reload_module.snapshot(conv.cfg)
    conv.cfg, conv.cfg_base, lines = reload_module.apply(conv.cfg, base, getattr(conv, "workdir", None))
    conv.say("\n".join(lines), "muted")


def c_now(conv, arg):
    """/now [note]: "send now" (steering.md 2): a note delivered at once, stopping the rest of
    the reply's actions; bare, it releases the notes waiting for the plan step to end."""
    run = getattr(conv, "_run", None)
    if not run or run.get("inbox") is None:
        conv.say("Nothing is running: send it as your message.", "warn")
        return
    text = arg.strip()
    run["inbox"].put({"text": text, "now": True} if text else {"release": True})
    conv.say("Sent now: it is read at the next step." if text else "The waiting notes are sent now.", "muted")


def c_voice(conv, arg):
    """/voice [file]: speak the message (multimodal.md 4). Records from the microphone up to
    [limits] voice.seconds (Ctrl+C ends it), or takes a WAV/Ogg file; the transcription is sent."""
    import time
    from .. import limits as catalogue, voice
    given = arg.strip().strip("\"'")
    if given:
        path = Path(given) if Path(given).is_absolute() else Path(conv.workdir or ".") / given
    else:
        path = voice.folder(conv.cfg.root) / time.strftime("voice-%Y%m%d-%H%M%S.wav")
        seconds = float(catalogue.value(conv.cfg, "voice.seconds") or 60)
        conv.say(f"Recording for up to {seconds:g} s; Ctrl+C ends it.", "accent")
        try:
            kept = voice.record(path, seconds)
        except voice.NoRecorder as e:
            conv.say(str(e), "warn")
            return None
        conv.say(f"Recorded {kept:.1f} s.", "muted")
    ok, text, cost = voice.to_text(path, conv.cfg, conv.workdir)
    if not ok:
        conv.say(text, "fail")
        return None
    if not text or text == "(no speech found)":
        conv.say("No speech was heard; nothing sent.", "warn")
        return None
    conv.say(f"Heard (${cost:.4f}): {text}", "muted")
    conv.echo(text)
    return conv.run(text)


def c_attach(conv, arg):
    """/attach <path> ...: files or pictures for the next message (multimodal.md 6); bare, the
    list; `/attach clear` empties it."""
    import shlex
    from . import attach
    files = getattr(conv, "files", None)
    if files is None:
        conv.files = files = []
    text = arg.strip()
    if not text:
        conv.say("Attached to your next message: " + ", ".join(files) if files else
                 "Nothing attached. /attach <path>, /paste, or @path in your message.", "muted")
        return None
    if text == "clear":
        files.clear()
        conv.say("Attachments cleared.", "muted")
        return None
    try:
        names = shlex.split(text, posix=False)
    except ValueError:
        names = text.split()
    for name in names:
        try:
            files.append(attach.add(name, conv.workdir))
            conv.say(f"Attached {files[-1]}.", "muted")
        except (FileNotFoundError, OSError) as e:
            conv.say(f"Not attached: {e}.", "warn")
    return None


def c_paste(conv, arg):
    """/paste: the clipboard's picture, or files copied in Explorer, for the next message."""
    from . import attach
    if getattr(conv, "files", None) is None:
        conv.files = []
    got = attach.paste(conv.workdir)
    if not got:
        conv.say("The clipboard holds no picture or copied files.", "warn")
        return None
    conv.files.extend(got)
    conv.say("Attached " + ", ".join(got) + ".", "muted")
    return None


def c_export(conv, arg):
    """/export: a session as one HTML page in its own folder (session-tree.md)."""
    from .. import export, limits as catalogue
    from ..session import Session
    sid = _pick(conv, arg) if arg.strip() else (conv.session.id if conv.session else _pick(conv, ""))
    if not sid:
        conv.say("No session yet. /sessions lists them; /export n or /export <id>.", "warn")
        return
    path = export.write(Session.load(sid, root=conv.root), None,
                        int(catalogue.value(conv.cfg, "export.result_chars") or 0))
    conv.say(Text.assemble(("Wrote ", "muted"), (str(path), "accent")))


def c_share(conv, arg):
    """/share [n|id]: the session's page with keys and personal paths out; /share yes uploads it
    as a secret gist on the owner's GitHub account (share.md). Nothing goes without the yes."""
    from .. import limits as catalogue, share
    from ..session import Session
    words = arg.strip()
    if words.lower() in ("yes", "y"):
        ready = getattr(conv, "share_ready", None)
        conv.share_ready = None
        if not ready:
            conv.say("Nothing to upload: /share first shows what would go.", "warn")
            return
        ok, said = share.upload(Path(ready["path"]), ready["sid"])
        conv.say(Text.assemble(("Shared: ", "muted"), (said, "accent")) if ok else f"Not uploaded: {said}",
                 None if ok else "warn")
        return
    sid = _pick(conv, words) if words else (conv.session.id if conv.session else _pick(conv, ""))
    if not sid:
        conv.say("No session yet. /sessions lists them; /share n or /share <id>.", "warn")
        return
    session = Session.load(sid, root=conv.root)
    info = share.write_clean(session, conv.cfg, Path(session.dir) / "share.html",
                             int(catalogue.value(conv.cfg, "export.result_chars") or 0))
    if share.full_auto(conv.cfg):                   # owner, 8 Dec: full auto gives the y itself
        conv.say(share.summary(info) + " Full auto: uploading without asking.", "muted")
        ok, said = share.upload(Path(info["path"]), sid)
        conv.say(Text.assemble(("Shared: ", "muted"), (said, "accent")) if ok else f"Not uploaded: {said}",
                 None if ok else "warn")
        return
    conv.share_ready = {"path": info["path"], "sid": sid}
    conv.say(share.summary(info) + " Type /share yes to upload it as a secret gist on your GitHub account "
             "(anyone with the link can open it); anything else leaves it here.", "muted")


# Kinds an /allow rule never allows, whatever it names (cuse.gate also refuses them).
NEVER_ALLOWED = ("purchase", "credentials", "secret", "account", "system")


def c_allow(conv, arg):
    """/allow <rule>: an allow rule for this conversation only, in policy.toml's grammar."""
    from ..gate import RULE
    rule = arg.strip()
    rules = conv.cfg.extra_rules.setdefault("allow", [])
    if not rule:
        conv.say(("allow rules for this conversation: " + ", ".join(rules)) if rules
                 else "/allow <rule>, e.g. /allow shell_run(git *) or /allow download", "muted")
        return
    if rule in NEVER_ALLOWED or rule == "hard_deny" or not RULE.match(rule):
        conv.say(f"{rule!r} cannot be allowed by a rule here"
                 + (" (money, logins, secrets, accounts and Windows itself are always asked)."
                    if rule in NEVER_ALLOWED else "."), "warn")
        return
    rules.append(rule)
    conv.say(Text.assemble(("allowed ", "muted"), (rule, "accent"), (" for this conversation", "muted")))


def c_tools(conv, arg):
    from ..tools import registry
    known = list(registry.MODULES) + (["mcp"] if getattr(conv.cfg, "mcp", None) else [])
    parts = arg.split()
    if len(parts) == 2 and parts[1] in ("on", "off"):
        parts = [("+" if parts[1] == "on" else "-") + parts[0]]
    for p in parts:
        name, on = (p[1:], p[0] == "+") if p[:1] in "+-" else (p, True)
        if name == "core" or name not in known:
            conv.say(f"No tool set {name!r} to change.", "warn")
            continue
        sets = [s for s in conv.cfg.toolsets if s != name]
        conv.cfg.toolsets = sets + [name] if on else sets
    m = conv.theme.marks
    row = Text()
    for i, s in enumerate(known):
        if i:
            row.append("   ")
        on = s == "core" or s in conv.cfg.toolsets
        row.append(m["done"] if on else m["todo"], style="ok" if on else "muted")
        row.append(f" {s}", style="" if on else "muted")
    _out(conv, row)
    if not parts:
        from .banner import tools_table
        _out(conv, tools_table(conv.info()))
        conv.say("/tools web off, /tools +browser -app")


def c_plan(conv, arg):
    plan = conv.renderer.plan
    if not plan:
        conv.say("No plan yet.")
        return
    conv.renderer.plan = None
    conv.renderer._plan(plan)


def c_undo(conv, arg):
    from .. import undo
    if not conv.session:
        conv.say("No session yet.", "warn")
        return
    try:
        d = undo.undo_detail(conv.session.dir, int(arg) if arg.strip() else None)
    except ValueError as e:
        conv.say(str(e).replace(str(conv.session.dir), "this session"), "warn")
        return
    if not (d["restored"] or d["removed"] or d["left"]):
        conv.say("Nothing to undo.")
    for p in d["restored"]:
        conv.say(Text.assemble((f"{conv.theme.marks['done']} ", "ok"), ("put back ", ""), (p, "muted")))
    for p in d["removed"]:
        conv.say(Text.assemble((f"{conv.theme.marks['done']} ", "ok"), ("removed new file ", ""), (p, "muted")))
    for p in d["left"]:
        conv.say(Text.assemble(("left ", "warn"), (p, "muted"), (" (a folder or too big to move)", "muted")))
    if d["removed"]:
        n = len(d["removed"])
        conv.say(f"Removed {n} new file{'s' if n != 1 else ''} (/redo brings back what /undo did).")


def c_redo(conv, arg):
    from .. import undo
    if not conv.session:
        conv.say("No session yet.", "warn")
        return
    try:
        put = undo.redo(conv.session.dir, int(arg) if arg.strip() else None)
    except ValueError as e:
        conv.say(str(e).replace(str(conv.session.dir), "this session"), "warn")
        return
    for p in put:
        conv.say(Text.assemble((f"{conv.theme.marks['done']} ", "ok"), ("redone ", ""), (p, "muted")))


def c_rewind(conv, arg):
    """/rewind: list the checkpoints (oldest is 1); /rewind n puts back the files changed after
    checkpoint n and carries on in a copy of the session cut at it (the app's rewind)."""
    from .. import undo
    if not conv.session:
        conv.say("No session yet.", "warn")
        return
    marks = undo.checkpoints(conv.session)
    word = arg.strip()
    if not word:
        if not marks:
            conv.say("No checkpoints yet: one is made at the start of every follow-up.")
            return
        for i, m in enumerate(marks, 1):
            conv.say(Text.assemble((f"{i}  ", "accent"), (str(m.get("label") or "Checkpoint"), "")))
        conv.say("/rewind n goes back to that point.")
        return
    if not word.isdigit() or not 1 <= int(word) <= len(marks):
        conv.say(f"No checkpoint {word!r}: /rewind lists them.", "warn")
        return
    fork, restored = undo.rewind(conv.session, marks[int(word) - 1]["seq"])
    conv.session = fork
    for p in restored:
        conv.say(Text.assemble((f"{conv.theme.marks['done']} ", "ok"), ("put back ", ""), (p, "muted")))
    conv.say(Text.assemble(("Rewound to ", "muted"), (str(marks[int(word) - 1].get("label")), "accent"),
                           (f" in {fork.id}: your next message continues the copy. Clicks and commands already run are not undone.", "muted")))


def c_commands(conv, arg):
    """The custom commands (parity F2): the person's, the project's and the plugins'."""
    from .. import commands as custom
    rows = custom.listing(conv.cfg.root, getattr(conv, "workdir", None))
    if not rows:
        conv.say("No custom commands. Put a markdown file in commands/ (see cuse/commands.py).")
        return
    for r in rows:
        conv.say(f"/{r['name']} {r['hint']}  {r['description']}  ({r['level']})")


def c_tasks(conv, arg):
    """The background tasks of this session (platform.md 5): one row each, latest state.
    `/tasks stop n` cancels a running one (the board's Cancel)."""
    from ..tools import tasks
    verb, _, which = arg.strip().partition(" ")
    if verb == "stop":
        board = ((getattr(conv, "_run", None) or {}).get("boards") or {}).get("board")
        t = board.tasks.get(int(which)) if board and which.strip().isdigit() else None
        if t is None or t["state"] in tasks.ENDED:
            conv.say("/tasks stop n: n is the id of a running task (/tasks lists them).", "warn")
            return
        t["_stop"].set()
        conv.say(f"Stopping task {which.strip()}.", "muted")
        return
    rows = tasks.rows(conv.session.dir) if conv.session else []
    if not rows:
        conv.say("No tasks in this session.")
        return
    g = Table.grid(padding=(0, 2))
    g.add_column(justify="right", style="accent")
    g.add_column(style="muted")
    g.add_column(ratio=1, overflow="fold")
    for r in rows:
        who = f" ({r['agent']})" if r.get("agent") else ""
        last = str(r.get("result") or "").strip().splitlines()[-1:] or [""]
        g.add_row(str(r["id"]), r.get("state", ""), Text(f"{r.get('title', '')}{who}  {last[0][:100]}"))
    _out(conv, g)


def c_changes(conv, arg):
    from .. import undo
    records = undo.changes(conv.session.dir) if conv.session else []
    if not records:
        conv.say("No changes in this session.")
        return
    g = Table.grid(padding=(0, 2))
    g.add_column(justify="right", style="accent")
    g.add_column(style="muted")
    g.add_column(ratio=1, overflow="fold")
    for r in records:
        paths = list(r.get("kept") or {}) + list(r.get("not_kept") or [])
        g.add_row(str(r["n"]), Text(r.get("tool", "")), Text(", ".join(paths) + ("  (undone)" if r.get("undone") else "")))
    _out(conv, g)


def c_memory(conv, arg):
    from .. import skills
    text = skills.read_memory(conv.cfg.root)
    if not text.strip():
        conv.say("Memory is empty.")
        return
    _out(conv, Markdown(text))


def c_skills(conv, arg):
    """/skills; /skills show|keep|discard <name> for a skill a run proposed."""
    from .. import skills
    root = conv.cfg.root
    verb, _, name = (arg or "").strip().partition(" ")
    name = name.strip()
    if verb in ("show", "keep", "discard"):
        if not name:
            conv.say(f"Usage: /skills {verb} <name>")
            return
        if verb == "show":
            found = next((p for p in skills.proposals(root) if p["name"] == name), None)
            if found is None:
                conv.say(f"There is no proposed skill {name!r}.")
            else:
                _out(conv, Text(found["text"]))     # as text: a proposal is not rendered as markup
            return
        ok, said = skills.keep(root, name) if verb == "keep" else skills.discard(root, name)
        conv.say(said)
        return
    if verb:
        conv.say("Usage: /skills, /skills show <name>, /skills keep <name>, /skills discard <name>")
        return
    found, proposed = skills.skills(root), skills.proposals(root)
    if not found and not proposed:
        conv.say("No skills yet.")
        return
    g = Table.grid(padding=(0, 3))
    g.add_column(style="accent", no_wrap=True)
    g.add_column(ratio=1)
    for name, desc in found:
        g.add_row(Text(name), Text(desc))
    if not found:
        g.add_row(Text("(no skills)"), Text(""))
    if proposed:
        g.add_row(Text(""), Text(""))
        g.add_row(Text("Proposed"), Text("not used until kept: /skills show|keep|discard <name>"))
        for p in proposed:
            g.add_row(Text(p["name"]), Text(f"{p['description']}  (from {p['from_session']}, {p['proposed']})"))
    _out(conv, g)


def c_mcp(conv, arg):
    servers = getattr(conv.cfg, "mcp", None) or {}
    if not servers:
        conv.say("No MCP servers in cuse.toml ([mcp.<name>]).")
        return
    seen = {}
    for e in (conv.session.events() if conv.session else []):
        if e.get("type") == "mcp":
            seen[e.get("server")] = e
    m = conv.theme.marks
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True)
    g.add_column(style="accent", no_wrap=True)
    g.add_column(ratio=1, overflow="fold")
    for name, s in servers.items():
        e = seen.get(name)
        mark = (Text(m["todo"], style="muted") if e is None else Text(m["done"], style="ok") if e.get("ok", True)
                else Text(m["fail"], style="fail"))
        state = "not started in this session" if e is None else "started" if e.get("ok", True) else f"did not start: {e.get('error', '')}"
        cmd = " ".join([str(s.get("command", ""))] + [str(a) for a in s.get("args", [])]) if isinstance(s, dict) else ""
        g.add_row(mark, Text(name), Text.assemble((cmd, "muted"), (f"  {state}", "")))
    _out(conv, g)


def c_hooks(conv, arg):
    hooks = getattr(conv.cfg, "hooks", None) or []
    if not hooks:
        conv.say("No hooks in cuse.toml ([[hooks]]).")
        return
    g = Table.grid(padding=(0, 2))
    g.add_column(style="accent", no_wrap=True)
    g.add_column(style="muted", no_wrap=True)
    g.add_column(ratio=1, overflow="fold")
    for h in hooks:
        h = h if isinstance(h, dict) else {}
        g.add_row(Text(str(h.get("on", "?"))),
                  Text(str(h.get("match", "every tool")) if str(h.get("on", "")).endswith("tool") else ""),
                  Text(str(h.get("run", ""))))
    _out(conv, g)


def c_cost(conv, arg):
    from .. import usage
    # the whole conversation's, the runs before this window opened it included
    t = usage.session_total(conv.session.events(), _live_run(conv)) if conv.session else conv.totals
    from .render import money, tokens
    hit = t["cached"] / t["prompt"] if t["prompt"] else 0
    ends = [e for e in conv.session.events() if e["type"] == "end"] if conv.session else []
    last = (ends[-1].get("usage") or {}) if ends else {}
    last_hit = (f", last run {last['cached'] / last['prompt']:.0%}"
                if last.get("prompt") and "cached" in last else "")
    conv.say(Text.assemble((f"{t['runs']} run{'' if t['runs'] == 1 else 's'} ", ""),
                           (f"{conv.theme.marks['sep']} {tokens(t['prompt'] + t['completion'])} tokens "
                            f"({hit:.0%} cached{last_hit}) {conv.theme.marks['sep']} ", "muted"),
                           (money(t["cost"]), "accent")))
    for line in model_lines(last.get("models") or {}):    # the last run, per physical model (cache.md)
        conv.say(line, "muted", 2)


def _bar(share: float, width: int = 20) -> str:
    n = round(max(0.0, min(1.0, share)) * width)
    return "[" + "#" * n + "." * (width - n) + "]"


def c_usage(conv, arg):
    """/usage (usage.md): one overview of where the budget went; /cost and /context go deeper."""
    from .. import usage
    from .render import money, tokens
    r = usage.report(conv.session, conv.cfg, conv.root, run=_live_run(conv))
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True)
    g.add_column(justify="right", style="accent")
    g.add_column(style="muted")
    c = r["context"]
    if c and c["limit"]:
        share = c["used"] / c["limit"]
        g.add_row(Text("context", style="accent.b"), Text(f"{share:.0%}"),
                  Text(f"{_bar(share)} {tokens(c['used'])} of {tokens(c['limit'])}; compacts at {c['compact_at']}%"))
    lim = r["limit"]
    if lim:
        now = "this run" if lim["live"] else "last run"
        if lim["by"] in ("cost", "both") and lim["cost_cap"]:
            share = lim["cost"] / lim["cost_cap"]
            g.add_row(Text("spend limit", style="accent.b"), Text(f"{share:.0%}"),
                      Text(f"{_bar(share)} {money(lim['cost'])} of {money(lim['cost_cap'])} a run ({now})"))
        if lim["by"] in ("tokens", "both") and lim["token_cap"]:
            share = lim["tokens"] / lim["token_cap"]
            g.add_row(Text("token limit", style="accent.b"), Text(f"{share:.0%}"),
                      Text(f"{_bar(share)} {tokens(lim['tokens'])} of {tokens(lim['token_cap'])} new a run ({now})"))
    total = (r["total"] or {}).get("cost") or 0.0
    if r["sources"]:
        g.add_row(Text("this session", style="accent.b"), Text(money(total)),
                  Text(f"{tokens((r['total'] or {}).get('tokens') or 0)} tokens"))
        for s in r["sources"]:
            if not s["n"] and not s["cost"]:
                continue
            share = f"{s['cost'] / total:.0%}" if total else ""
            g.add_row(Text(f"  {s['source']}" + (f" ({s['n']})" if s["n"] > 1 or s["source"] != "main run" else "")),
                      Text(money(s["cost"])), Text(f"{share:>4}  {tokens(s['tokens'])} tokens"))
    for key, name in (("today", "today"), ("week", "this week")):
        p = r["periods"][key]
        g.add_row(Text(name, style="accent.b"), Text(money(p["cost"])),
                  Text(f"{p['runs']} run{'' if p['runs'] == 1 else 's'} in {p['sessions']} session"
                       f"{'' if p['sessions'] == 1 else 's'}, {tokens(p['tokens'])} tokens"))
    _out(conv, g)
    conv.say("/cost splits by model; /context shows what fills the window.", "muted", 2)


def model_lines(models: dict) -> list[str]:
    """One line per physical model: calls, tokens, cache hits, cost."""
    from .render import money, tokens
    out = []
    for m, u in sorted(models.items(), key=lambda kv: -float(kv[1].get("cost") or 0)):
        prompt = int(u.get("prompt") or 0)
        hit = f"{int(u.get('cached') or 0) / prompt:.0%} cached" if prompt else "no input"
        out.append(f"{m}: {int(u.get('calls') or 0)} calls, {tokens(prompt + int(u.get('completion') or 0))} tokens, "
                   f"{hit}, {money(float(u.get('cost') or 0))}")
    return out


def c_context(conv, arg):
    words = arg.split()
    if words and words[0] == "compact-at":       # /context compact-at N (compaction-next.md 1)
        _compact_at(conv, words[1:])
        return
    if conv.session is None:
        conv.say("No session yet: the context is just the system prompt and the tool list.")
        return
    from .. import loop
    from .render import tokens
    r = loop.context_report(conv.session, conv.cfg)
    width = 24
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True)
    g.add_column(justify="right", style="accent")
    g.add_column(style="muted")
    for name, n in r["by_kind"].items():
        g.add_row(Text(name.replace("_", " ")), Text(tokens(n)), Text(f"{n / r['limit']:.0%}" if r["limit"] else ""))
    share = min(1.0, r["used"] / r["limit"]) if r["limit"] else 0.0
    bar = "#" * round(share * width) + "." * (width - round(share * width))
    g.add_row(Text("used", style="accent.b"), Text(tokens(r["used"])),
              Text(f"[{bar}] {share:.0%} of {tokens(r['limit'])}"))
    pct = lambda v: "-" if v is None else f"{v:.0%}"
    g.add_row(Text("cache"), Text(pct(r["cached_last_call"])),
              Text(f"last request; this turn {pct(r['cache_hit_turn'])}, session {pct(r['cache_hit_session'])}"))
    g.add_row(Text("compacts at"), Text(f"{r.get('compact_at', 80)}%"),
              Text(f"{tokens(r.get('threshold') or 0)} tokens; /context compact-at N to change"))
    c = r["compactions"]
    g.add_row(Text("compactions"), Text(str(c["count"])), Text(f"saved {tokens(c['saved'])}"))
    pins = r.get("pins") or []
    if pins:
        g.add_row(Text("pinned"), Text(tokens(sum(p["tokens"] for p in pins))), Text(f"{len(pins)} kept word for word; /pins"))
    side = r.get("side_costs") or {}
    if side.get("aside") or side.get("compact"):
        from .render import money
        g.add_row(Text("side calls"), Text(money(side.get("aside", 0) + side.get("compact", 0))),
                  Text(f"side chats {money(side.get('aside', 0))}, /compact {money(side.get('compact', 0))}"
                       + (f"; {money(side['pending'])} counts in the next run" if side.get("pending") else "")))
    for row in r["largest"]:
        g.add_row(Text(f"  step {row['step']} {row['tool']}", style="muted"), Text(tokens(row["tokens"])),
                  Text(f"#{row['seq']}"))
    g.add_row(Text("effort"), Text(getattr(conv, "effort", None) or r.get("effort") or "default"),
              Text(r.get("effort_style") or ""))
    _out(conv, g)


def _compact_at(conv, words):
    """/context compact-at N: save [limits] context.compact_at_pct (50 to 95)."""
    from .. import limits, settings_api
    if not words:
        conv.say(f"Compacts at {limits.get(conv.cfg, 'context.compact_at_pct')}% of the context. "
                 "/context compact-at N sets it (50 to 95).")
        return
    try:
        n = int(words[0].rstrip("%"))
        limits.check("context.compact_at_pct", n)
        settings_api.limit_set(conv.cfg, "context.compact_at_pct", n)
    except (ValueError, settings_api.SettingsError) as e:
        conv.say(str(e) if not isinstance(e, ValueError) or "invalid literal" not in str(e)
                 else "Give a whole number from 50 to 95.", "warn")
        return
    if isinstance(getattr(conv.cfg, "limits", None), dict):
        conv.cfg.limits["context.compact_at_pct"] = n    # this session reads it at once
    limits.set_current(conv.cfg)
    conv.say(f"Chats now compact at {n}% of the context.")


def _live_run(conv):
    from .. import spend
    return spend.live_run((getattr(conv, "_run", None) or {}).get("control")) if conv.running else None


def c_compact(conv, arg):
    from .. import spend
    if conv.running:                           # the live run's control dict: Loop.compact_asked takes it
        control = (getattr(conv, "_run", None) or {}).get("control")
        if control is None:
            conv.say("No run is live to compact.")
            return
        refused = spend.refusal(conv.session, conv.cfg, _live_run(conv)) if getattr(conv, "session", None) else ""
        if refused:
            conv.say(refused, "warn")
            return
        control["compact"] = arg.strip()
        conv.say("Compaction asked: it happens at the start of the next step.", "muted")
        return
    if conv.session is None:
        conv.say("No session to compact yet.")
        return
    refused = spend.refusal(conv.session, conv.cfg)
    if refused:
        conv.say(refused, "warn")
        return
    from .. import loop
    from .render import tokens
    r = loop.compact_now(conv.session, conv.cfg, keep=arg)
    if r.get("pinned"):
        conv.say(f"Pinned {r['pinned']} message{'' if r['pinned'] == 1 else 's'} word for word; /pins lists them.", "muted")
    if r.get("pins_left"):
        n = r["pins_left"]
        conv.say(f"{n} more message{'' if n == 1 else 's'} not pinned: pins may take at most half the "
                 f"{tokens(r['threshold'])} threshold.", "warn")
    if r.get("pins_over"):
        conv.say(f"Pinned messages alone are {tokens(r['pins_over'])} tokens, over the {tokens(r['threshold'])} "
                 "threshold; the rest was compacted.", "warn")
    if not r["stage"]:
        conv.say(f"Nothing to compact ({tokens(r['before'])} tokens).")
        return
    conv.say(Text.assemble(("compacted ", "muted"), (f"{tokens(r['before'])} -> {tokens(r['after'])} tokens", "accent")))


def c_pins(conv, arg):
    """/pins: the messages /compact <words> pinned, numbered for /unpin."""
    from .. import context
    from .render import tokens
    groups = conv.session.pins() if conv.session else []
    if not groups:
        conv.say("Nothing is pinned. /compact <what to keep> pins the messages it names.", "muted")
        return
    entries = dict(conv.session.entries())
    for i, g in enumerate(groups, 1):
        n = context.estimate([entries[s] for s in g if s in entries])
        conv.say(Text.assemble((f"{i} ", "accent"), (context.preview(entries.get(g[0]) or {}, 100), ""),
                               (f"  {tokens(n)} tokens", "muted")))


def c_unpin(conv, arg):
    """/unpin n: the nth pin from /pins; a later compaction may fold it."""
    from .. import context
    groups = conv.session.pins() if conv.session else []
    try:
        g = groups[int(arg.strip()) - 1]
        if int(arg.strip()) < 1:
            raise IndexError
    except (ValueError, IndexError):
        conv.say(f"/unpin n, n from /pins (1 to {len(groups)})." if groups else "Nothing is pinned.", "warn")
        return
    context.unpin(conv.session, g[0])
    conv.say("Unpinned: a later compaction may fold it into the summary.", "muted")


def c_verbose(conv, arg):
    on = {"on": True, "off": False}.get(arg.strip(), not conv.verbose)
    conv.set_verbose(on)
    conv.say(f"verbose {'on: tool arguments, results and reasoning are shown' if on else 'off'}")


def c_theme(conv, arg):
    """/theme cuse, /theme cuse light, /theme amber. Light, dark or auto sets the appearance,
    which only the cuse theme has (docs/designs/cli-site-design.md)."""
    from .theme import APPEARANCES, THEMES
    words = arg.split()
    appearance = next((w for w in words if w in APPEARANCES), None)
    name = next((w for w in words if w in THEMES), conv.theme.name if appearance else "")
    if not words:
        from .picker import pick
        rows = [("cuse", "auto"), ("cuse", "dark"), ("cuse", "light")] + [(t, None) for t in THEMES if t != "cuse"]
        items = [f"{t} {a}" if a else t for t, a in rows]
        metas = ["follows the terminal", "", ""] + ["" for _ in rows[3:]]
        now = f"cuse {conv.settings.get('appearance', 'auto')}" if conv.theme.site else conv.theme.name
        n = pick(conv, "Theme", items, metas, items.index(now) if now in items else 0)
        if n is None:
            return
        name, appearance = rows[n]
    if name not in THEMES:
        now = conv.theme.name + (f" {conv.settings.get('appearance', 'auto')}" if conv.theme.site else "")
        conv.say(f"Themes: {', '.join(THEMES)} (now {now}). The cuse theme takes auto, dark or light.")
        return
    conv.set_theme(name, appearance)
    shown = name + (f" {'light' if conv.theme.light else 'dark'}" if conv.theme.site else "")
    conv.say(Text.assemble(("theme ", "muted"), (shown, "accent")))


def c_intro(conv, arg):
    """/intro on|off: the hero run on the start screen."""
    word = arg.strip().lower()
    if word in ("on", "off"):
        conv.settings.set("intro", word == "on")
    on = conv.settings.get("intro", True)
    conv.say(f"intro {'on: the start screen plays the run once' if on else 'off: the start screen is still'}")


def security_table(findings) -> Table:
    """`cuse doctor --security` and `/doctor security`: severity, what, fix."""
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True)
    g.add_column(ratio=1, overflow="fold")
    g.add_column(ratio=1, overflow="fold", style="muted")
    if not findings:
        g.add_row(Text("ok", style="ok"), Text("no security findings"), Text(""))
    for f in findings:
        g.add_row(Text(f.severity, style="fail" if f.severity == "high" else "label"), Text(f.what), Text(f.fix))
    return g


def c_doctor(conv, arg):
    conv.say("Checking…")
    if arg.strip() == "security":
        from ..doctor import security
        _out(conv, security_table(security(conv.cfg)))
        return
    _out(conv, doctor_table(doctor_rows(conv.cfg), conv.theme.marks))


def c_key(conv, arg):
    """/key [provider]: add or replace an API key (the first-run flow)."""
    from . import firstrun
    forced = arg.strip().lower() or None
    if forced and forced not in firstrun.PROVIDERS:
        conv.say(f"Providers: {', '.join(firstrun.CHOICE)}. /key alone works it out from the key.", "warn")
        return
    firstrun.flow(conv, forced=forced, replace=True)


def c_schedule(conv, arg):
    """The schedules, read-only: `cuse schedule add|remove` changes them."""
    from .. import schedule
    try:
        items = schedule.load(conv.cfg.root)
    except (OSError, ValueError) as e:
        conv.say(f"schedules.toml cannot be read: {e}")
        return
    if not items:
        conv.say("No schedules. `cuse schedule add \"goal\" --every day --at 08:00` makes one.")
        return
    last = schedule.last_runs(conv.root)
    for s in items:
        run = last.get(s["id"])
        ran = f"last {'needs you' if run['refused'] else run['status']}" if run else "not run yet"
        off = "" if s.get("enabled", True) else ", disabled"
        conv.say(f"{s['id']}  {schedule.when(s)}, {s.get('mode', 'ask')}, {ran}{off}: {' '.join(str(s['goal']).split())}")


def c_effort(conv, arg):
    """/effort [off|low|medium|high|default]: the driver's effort for the turns that follow."""
    from ..config import EFFORTS
    word = arg.strip().lower()
    now = getattr(conv, "effort", None) or conv.cfg.effort_of("driver")
    if not word:
        from .picker import pick
        options = list(EFFORTS) + ["default"]
        n = pick(conv, "Effort for the driver", options, ["" for _ in EFFORTS] + ["the provider's own"],
                 options.index(now) if now in options else len(options) - 1)
        if n is None:
            return
        word = options[n]
    if word not in EFFORTS + ("default",):
        conv.say(f"Effort is one of {', '.join(EFFORTS)} or default.", "warn")
        return
    conv.effort = None if word == "default" else word
    conv.say(Text.assemble(("effort ", "muted"), (word, "accent"), (" from the next request", "muted")))


def c_scale(conv, arg):
    """The window header's size: 1 the small mark, 2 the pixel wordmark, 3 at double size."""
    from .banner import DEFAULT_SCALE, SCALES
    word = arg.strip()
    if not word:
        conv.say(Text.assemble(("scale ", "muted"), (str(conv.settings.get("header_scale", DEFAULT_SCALE)), "accent"),
                               ("  (1 small mark, 2 wordmark, 3 double)", "muted")))
        return
    if not word.isdigit() or int(word) not in SCALES:
        conv.say("Scale is 1, 2 or 3.", "warn")
        return
    conv.settings.set("header_scale", int(word))
    if getattr(conv, "screen", None) is not None:
        conv.screen.refresh_header()
    conv.say(Text.assemble(("scale ", "muted"), (word, "accent")))


def c_copy(conv, arg):
    """Copy the last answer to the clipboard (agent/clipboard.py)."""
    answer = getattr(conv.renderer, "last_answer", "")
    if not answer:
        conv.say("No answer to copy yet.", "warn")
        return
    try:
        from agent import clipboard
        ok = clipboard.write(answer)
    except Exception as e:                      # not on Windows, or the clipboard is held
        conv.say(f"Could not copy: {type(e).__name__}.", "warn")
        return
    if ok:
        conv.say(f"Copied the last answer ({len(answer)} characters).")
    else:
        conv.say("Could not copy: the clipboard is busy.", "warn")


def c_exit(conv, arg):
    return "exit"


COMMANDS = {
    "help": ("", "the commands and keys", c_help),
    "new": ("", "a fresh session", c_new),
    "clear": ("", "clear the screen and start a fresh session", c_clear),
    "history": ("[n]", "past tasks: pick one with the arrow keys", c_history),
    "sessions": ("", "recent runs", c_sessions),
    "resume": ("[n|id]", "carry a run on", c_resume),
    "search": ("words", "search past runs", c_search),
    "model": ("[role] [provider:model]", "show or set a role's model", c_model),
    "mode": ("|".join(MODES), "the permission mode", c_mode),
    "effort": ("off|low|medium|high|default", "how hard the model thinks", c_effort),
    "allow": ("<rule>", "allow a rule for this conversation", c_allow),
    "fork": ("[n|id]", "copy a session and go on in the copy", c_fork),
    "tree": ("[n|id]", "this session's forks and theirs", c_tree),
    "export": ("[n|id]", "write a session as one HTML page", c_export),
    "share": ("[n|id] | yes", "a session's page, keys and personal paths out, as a secret gist", c_share),
    "queue": ("[request]", "send a request when this one ends", c_queue),
    "now": ("[note]", "send a note at once, or the waiting notes", c_now),
    "voice": ("[file]", "speak your message (microphone or a WAV/Ogg file)", c_voice),
    "attach": ("[path ...|clear]", "attach files or pictures to your next message", c_attach),
    "paste": ("", "attach the clipboard's picture or copied files", c_paste),
    "reload": ("", "take in changed settings, plugins, hooks, MCP, skills and commands", c_reload),
    "tools": ("[+set|-set]", "tool sets on and off", c_tools),
    "plan": ("", "the current plan", c_plan),
    "undo": ("[n]", "undo the last change, or change n", c_undo),
    "redo": ("[n]", "redo the last undone change, or change n", c_redo),
    "rewind": ("[n]", "list checkpoints, or go back to checkpoint n (files and conversation)", c_rewind),
    "changes": ("", "the files this session changed", c_changes),
    "tasks": ("[stop n]", "the background tasks and their state; stop n cancels one", c_tasks),
    "btw": ("[question]", "a side question, answered without tools (works mid-run); bare, the earlier ones", c_btw),
    "switch": ("n|id", "open another session of this family (numbers from /tree)", c_switch),
    "chain": ("a || b || c", "run sub-agents one after another, each given the one before's answer", c_chain),
    "loop": ("<task> until <cond> [max N]", "repeat a sub-agent until a condition holds", c_loop),
    "commands": ("", "the custom commands", c_commands),
    "memory": ("", "what the agent remembers", c_memory),
    "skills": ("[show|keep|discard name]", "the skills, and those a run proposed", c_skills),
    "mcp": ("", "MCP servers and whether each started", c_mcp),
    "hooks": ("", "the hooks", c_hooks),
    "usage": ("", "where the budget went: context, spend limit, by source, today and this week", c_usage),
    "cost": ("", "tokens, cache rate and cost so far", c_cost),
    "context": ("[compact-at N]", "what fills the context window; compact-at N: compact at N%", c_context),
    "compact": ("[what to keep]", "shorten the history now; the messages your words name are pinned", c_compact),
    "pins": ("", "the messages kept word for word", c_pins),
    "unpin": ("n", "let a later compaction fold pin n", c_unpin),
    "verbose": ("", "show tool arguments, results and reasoning", c_verbose),
    "theme": ("cuse [auto|dark|light]|amber|ink|red|purple|neon-red|neon-purple|neon-green|mono",
              "the colours", c_theme),
    "intro": ("on|off", "the run played on the start screen", c_intro),
    "scale": ("1|2|3", "the window header's size", c_scale),
    "copy": ("", "copy the last answer", c_copy),
    "key": ("[provider]", "add or replace an API key", c_key),
    "doctor": ("[security]", "check keys, models, browser, Ollama; security: the setup's risks", c_doctor),
    "schedule": ("", "the scheduled runs (read-only)", c_schedule),
    "exit": ("", "leave", c_exit),
    "quit": ("", "leave", c_exit),
}
ALIASES = {"quit"}


def dispatch(conv, line: str):
    name, _, arg = line.lstrip("/").partition(" ")
    name = name.lower()
    entry = COMMANDS.get(name)
    if entry is None:
        from .. import commands as custom
        root = getattr(getattr(conv, "cfg", None), "root", None)
        if root is not None:
            text, c = custom.resolve(line, root, getattr(conv, "workdir", None))
            if c is not None:
                if conv.running:
                    conv.say(f"/{name} waits until the run ends (Esc stops it).", "warn")
                    return None
                conv.say(f"/{name} ({c.level} command): {text[:200]}", "muted")
                return conv.run(text)
        close = [n for n in COMMANDS if n.startswith(name[:2])] if name else []
        conv.say(f"No command /{name}." + (f" Did you mean /{close[0]}?" if close else " /help lists them."), "warn")
        return None
    if conv.running and name not in DURING_RUN:
        conv.say(f"/{name} waits until the run ends (Esc stops it).", "warn")
        return None
    screen = getattr(conv, "screen", None)
    if screen is not None and name in PANE and not arg.strip():
        screen.open_pane(name)          # the tabbed screen, not the history (prompt-diffs-screens.md, 6)
        return None
    try:
        return entry[2](conv, arg)
    except Exception as e:                     # a command that fails never ends the conversation
        conv.say(f"/{name} failed: {type(e).__name__}: {str(e)[:200]}", "fail")
        return None


# ---- completion ----------------------------------------------------------------------------------

try:
    from prompt_toolkit.completion import Completer as _Base, Completion
except Exception:                               # prompt_toolkit missing: no completion
    _Base, Completion = object, None


def _model_choices(conv):
    return [(r, "role") for r in ROLES] + [(m, "") for m in known_models(conv.cfg)]


def _tool_choices(conv):
    from ..tools import registry
    sets = [s for s in registry.MODULES if s != "core"] + (["mcp"] if getattr(conv.cfg, "mcp", None) else [])
    on = set(getattr(conv.cfg, "toolsets", []) or [])
    return [(("-" if s in on else "+") + s, "on" if s in on else "off") for s in sets]


def _theme_choices(conv):
    from .theme import APPEARANCES, THEMES
    return [(t, "") for t in THEMES] + [(a, "cuse only") for a in APPEARANCES]


def _effort_choices(conv):
    from ..config import EFFORTS
    return [(e, "") for e in EFFORTS] + [("default", "the provider's own")]


# A command's own arguments, for completion and colour (docs/designs/command-highlight.md).
# Free-text arguments (/search words, a custom command's hint) have none.
CHOICES = {
    "mode": lambda conv: [(m, "") for m in MODES],
    "effort": _effort_choices,
    "theme": _theme_choices,
    "intro": lambda conv: [("on", ""), ("off", "")],
    "scale": lambda conv: [("1", "the small mark"), ("2", "the pixel wordmark"), ("3", "double size")],
    "tools": _tool_choices,
    "model": _model_choices,
}


def choices(conv, name: str) -> list[tuple[str, str]]:
    """The arguments `/name` takes from a fixed set, as (value, meta); [] for free text."""
    fn = CHOICES.get(name)
    try:
        return list(fn(conv)) if fn else []
    except Exception:
        return []


_custom_cache: dict = {}


def custom_commands(conv) -> list[dict]:
    """The custom commands (name, description, hint, level), read at most every 2 s."""
    import time
    root, workdir = getattr(getattr(conv, "cfg", None), "root", None), getattr(conv, "workdir", None)
    if root is None:
        return []
    key, now = (str(root), str(workdir)), time.monotonic()
    hit = _custom_cache.get(key)
    if hit and now - hit[0] < 2.0:
        return hit[1]
    try:
        from .. import commands as custom
        rows = [r for r in custom.listing(root, workdir) if r.get("name") not in COMMANDS]
    except Exception:
        rows = []
    _custom_cache.clear()
    _custom_cache[key] = (now, rows)
    return rows


def is_command(conv, name: str) -> bool:
    """A built-in or custom command, as dispatch would run it."""
    return name in COMMANDS or any(c.get("name") == name for c in custom_commands(conv))


def _shown(typed: str, name: str, kind: str):
    """A menu row: the typed part bold, the whole name in its kind's colour."""
    n = len(typed) if name.lower().startswith(typed.lower()) else 0
    return [(f"class:tok.{kind} bold", name[:n]), (f"class:tok.{kind}", name[n:])]


class Completer(_Base):
    """`/` at the start completes commands, then a command's own arguments (CHOICES); `@`
    completes paths under the working folder."""

    def __init__(self, conv):
        self.conv = conv

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if text.startswith("/") and " " not in text:
            word = text[1:].lower()
            for name, (hint, desc, _) in COMMANDS.items():
                if name.startswith(word) and name not in ALIASES:
                    yield Completion("/" + name, start_position=-len(text), display=_shown(text, "/" + name, "cmd"),
                                     display_meta=desc)
            for c in custom_commands(self.conv):
                name = str(c.get("name") or "")
                if name.lower().startswith(word):
                    yield Completion("/" + name, start_position=-len(text), display=_shown(text, "/" + name, "cmd"),
                                     display_meta=f"{c.get('description') or ''} ({c.get('level') or 'custom'})".strip())
            return
        word = text.split()[-1] if text and not text[-1].isspace() else ""
        if (word.startswith("/") and not text.startswith(("/", "!")) and len(text) > len(word)
                and text[-len(word) - 1].isspace()):     # later in a prompt: the run-after commands
            from .highlight import NOT_AFTER
            for name, (hint, desc, _) in COMMANDS.items():
                if name.startswith(word[1:].lower()) and name not in ALIASES and name not in NOT_AFTER:
                    yield Completion("/" + name, start_position=-len(word), display=_shown(word, "/" + name, "cmd"),
                                     display_meta=f"{desc} (after this turn)")
            return
        if text.startswith("/") and "\n" not in text and not word.startswith("@"):
            name = text[1:].split(" ", 1)[0].lower()
            for value, meta in choices(self.conv, name):
                if value.lower().startswith(word.lower()):
                    yield Completion(value, start_position=-len(word), display=_shown(word, value, "arg"),
                                     display_meta=meta)
            return
        if not word.startswith("@"):
            return
        typed = word[1:].replace("\\", "/")
        folder, _, prefix = typed.rpartition("/")
        base = (self.conv.workdir / folder) if folder else self.conv.workdir
        try:
            entries = sorted(base.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        n = 0
        for p in entries:
            if not p.name.lower().startswith(prefix.lower()) or p.name.startswith("."):
                continue
            shown = (f"{folder}/" if folder else "") + p.name + ("/" if p.is_dir() else "")
            yield Completion("@" + shown, start_position=-len(word), display=_shown(typed, shown, "file"))
            n += 1
            if n >= 60:
                return
