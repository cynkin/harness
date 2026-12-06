"""Slash commands of the conversation, and completion for `/` and `@`.

Each command prints with the conversation's console. The same listings back `cuse sessions`,
`cuse search` and `cuse doctor` (without the conversation).
"""
from __future__ import annotations

import json
import os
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
DURING_RUN = {"help", "verbose", "plan", "cost", "changes", "tasks", "theme", "compact"}


# ---- reading past sessions (shared with `cuse sessions`) -----------------------------------------

def _head_tail(path: Path) -> tuple[dict, dict | None]:
    """The start event and the last end event of a log, without reading all of a long one."""
    start, end = {}, None
    with open(path, "rb") as f:
        first = f.readline()
        try:
            start = json.loads(first)
        except ValueError:
            pass
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - 65536))
        tail = f.read().decode("utf-8", errors="replace").splitlines()
    for line in reversed(tail):
        if '"type": "end"' in line:
            try:
                end = json.loads(line)
                break
            except ValueError:
                continue
    return start, end


def recent(root: Path, limit: int = 12) -> list[dict]:
    """The latest sessions, newest first: id, goal, status, when, steps, cost."""
    root = Path(root)
    if not root.is_dir():
        return []
    rows = []
    for path in sorted((p for p in root.iterdir() if (p / "events.jsonl").is_file()), reverse=True):
        try:
            start, end = _head_tail(path / "events.jsonl")
        except OSError:
            continue
        rows.append({"id": path.name, "goal": start.get("goal", ""),
                     "status": (end or {}).get("status", "stopped"), "started": start.get("t"),
                     "steps": (end or {}).get("steps"), "cost": ((end or {}).get("usage") or {}).get("cost")})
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
        if os.getenv(env):
            rows.append((f"model {role}", True, f"{chain[0]} (key from {env})"))
            continue
        stored = None
        try:
            from ..llm import _stored_key
            stored = _stored_key(provider)
        except Exception:
            stored = None
        rows.append((f"model {role}", bool(stored),
                     f"{chain[0]} (key {'stored by the app' if stored else f'missing: set {env}'})"))
    try:
        from agent import browser as chrome
        path = _soon(lambda: chrome.find("chrome"))
        rows.append(("browser", bool(path), str(path) if path else "no Chrome or Chromium found"))
    except Exception as e:
        rows.append(("browser", False, f"cannot look for Chrome: {type(e).__name__}: {str(e)[:120]}"))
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
            from .picker import pick
            now = (cfg.models.get("driver") or [""])[0]
            roles = {spec: ", ".join(r for r in ROLES if spec in (cfg.models.get(r) or [])) for spec in specs}
            n = pick(conv, "Model for the driver", specs, [roles[s] for s in specs],
                     specs.index(now) if now in specs else 0)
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


def c_mode(conv, arg):
    arg = arg.strip()
    if not arg:
        from .picker import pick
        n = pick(conv, "Mode", list(MODES), [MODE_WORDS.get(m, "") for m in MODES],
                 MODES.index(conv.cfg.mode) if conv.cfg.mode in MODES else 0)
        if n is None:
            return
        arg = MODES[n]
    if arg not in MODES:
        conv.say(", ".join(MODES) + " (strictest first).", "warn")
        return
    conv.cfg.mode = arg
    conv.say(Text.assemble(("mode ", "muted"), (arg, "accent")))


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
        put = undo.undo(conv.session.dir, int(arg) if arg.strip() else None)
    except ValueError as e:
        conv.say(str(e).replace(str(conv.session.dir), "this session"), "warn")
        return
    if not put:
        conv.say("Nothing to undo.")
    for p in put:
        conv.say(Text.assemble((f"{conv.theme.marks['done']} ", "ok"), ("put back ", ""), (p, "muted")))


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
    """The background tasks of this session (platform.md 5): one row each, latest state."""
    from ..tools import tasks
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
    t = conv.totals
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


def c_context(conv, arg):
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
    c = r["compactions"]
    g.add_row(Text("compactions"), Text(str(c["count"])), Text(f"saved {tokens(c['saved'])}"))
    for row in r["largest"]:
        g.add_row(Text(f"  step {row['step']} {row['tool']}", style="muted"), Text(tokens(row["tokens"])),
                  Text(f"#{row['seq']}"))
    g.add_row(Text("effort"), Text(getattr(conv, "effort", None) or r.get("effort") or "default"),
              Text(r.get("effort_style") or ""))
    _out(conv, g)


def c_compact(conv, arg):
    if conv.running:                           # the live run's control dict: Loop.compact_asked takes it
        control = (getattr(conv, "_run", None) or {}).get("control")
        if control is None:
            conv.say("No run is live to compact.")
            return
        control["compact"] = arg.strip()
        conv.say("Compaction asked: it happens at the start of the next step.", "muted")
        return
    if conv.session is None:
        conv.say("No session to compact yet.")
        return
    from .. import loop
    from .render import tokens
    r = loop.compact_now(conv.session, conv.cfg, keep=arg)
    if not r["stage"]:
        conv.say(f"Nothing to compact ({tokens(r['before'])} tokens).")
        return
    conv.say(Text.assemble(("compacted ", "muted"), (f"{tokens(r['before'])} -> {tokens(r['after'])} tokens", "accent")))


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
    from .banner import SCALES
    word = arg.strip()
    if not word:
        conv.say(Text.assemble(("scale ", "muted"), (str(conv.settings.get("scale", 1)), "accent"),
                               ("  (1 small mark, 2 wordmark, 3 double)", "muted")))
        return
    if not word.isdigit() or int(word) not in SCALES:
        conv.say("Scale is 1, 2 or 3.", "warn")
        return
    conv.settings.set("scale", int(word))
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
    "tools": ("[+set|-set]", "tool sets on and off", c_tools),
    "plan": ("", "the current plan", c_plan),
    "undo": ("[n]", "undo the last change, or change n", c_undo),
    "rewind": ("[n]", "list checkpoints, or go back to checkpoint n (files and conversation)", c_rewind),
    "changes": ("", "the files this session changed", c_changes),
    "tasks": ("", "the background tasks and their state", c_tasks),
    "commands": ("", "the custom commands", c_commands),
    "memory": ("", "what the agent remembers", c_memory),
    "skills": ("[show|keep|discard name]", "the skills, and those a run proposed", c_skills),
    "mcp": ("", "MCP servers and whether each started", c_mcp),
    "hooks": ("", "the hooks", c_hooks),
    "cost": ("", "tokens, cache rate and cost so far", c_cost),
    "context": ("", "what fills the context window", c_context),
    "compact": ("[what to keep]", "shorten the history now", c_compact),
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


class Completer(_Base):
    """`/` at the start completes commands; `@` completes paths under the working folder."""

    def __init__(self, conv):
        self.conv = conv

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if text.startswith("/") and " " not in text:
            word = text[1:].lower()
            for name, (hint, desc, _) in COMMANDS.items():
                if name.startswith(word) and name not in ALIASES:
                    yield Completion("/" + name, start_position=-len(text), display_meta=desc)
            return
        word = text.split()[-1] if text and not text[-1].isspace() else ""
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
            yield Completion("@" + shown, start_position=-len(word), display=shown)
            n += 1
            if n >= 60:
                return
