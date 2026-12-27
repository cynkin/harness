"""cuse's settings as plain functions (docs/designs/settings-mcp.md): the `settings` toolset and
`python -m cuse.mcp_settings` call these. Each calls the same module function the CLI subcommand
calls, so the two never drift, and returns plain data. No function here asks anyone: the gate
asks before a change (kind `settings_change`, and `settings_from_content`). The CLI's own trust
prompts answer only a person at a real terminal (`person_at_terminal`)."""
from __future__ import annotations

import sys
from pathlib import Path


class SettingsError(Exception):
    """A change that could not be made, in plain words."""


def person_at_terminal() -> bool:
    """A typed yes here is the person's (owner, 8 Dec, issue 63): stdin and stdout are a console,
    and no run started this cuse (run-job.md). A piped `y`, or one a run types into its own
    terminal, is not."""
    from . import runjob
    try:
        tty = sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        tty = False
    return tty and not runjob.started_in_run_job()


def _root(cfg) -> Path:
    return Path(getattr(cfg, "root", None) or __import__("cuse.config", fromlist=["ROOT"]).ROOT)


# ---------------------------------------------------------------- reads

LISTS = ("schedules", "automations", "trust", "plugins", "mcp", "skills_held", "providers", "limits")


def listing(cfg, what: str, word: str = "") -> list[dict]:
    """What is set now. `what`: one of LISTS. `word` narrows providers and limits."""
    root = _root(cfg)
    if what == "schedules":
        from . import schedule
        return [{"id": s["id"], "when": schedule.when(s), "mode": s.get("mode", "ask"),
                 "enabled": s.get("enabled", True), "workdir": s.get("workdir"), "goal": s.get("goal")}
                for s in schedule.load(root)]
    if what == "automations":
        from . import automations as auto
        keep = ("id", "trigger", "goal", "watch", "pattern", "port", "imap_host", "imap_user", "folder",
                "from", "subject", "mode", "workdir", "enabled")
        return [{k: x.get(k) for k in keep if k in x} for x in auto.load(root)]
    if what == "trust":
        from . import trust
        return [{"kind": e["kind"], "path": e["path"], "sha256": e["sha256"][:12]} for e in trust.entries(root)]
    if what == "plugins":
        from . import plugins
        return [{"name": r["name"], "version": r["version"], "problem": r["problem"],
                 "caps": {c: ("on" if s == "trusted" else "off") for c, s in r["caps"].items()}}
                for r in plugins.installed(root)]
    if what == "mcp":
        m, _ = _mcp(cfg)
        try:
            return [{"server": n, "tools_on": len(m.exposed.get(n) or []), "error": m.errors.get(n, ""),
                     "held": sorted((m.held.get(n) or {}).keys())} for n in sorted(cfg.mcp or {})]
        finally:
            m.stop()
    if what == "skills_held":
        from . import skills
        return [{"name": h["name"], "findings": h["findings"]} for h in skills.held(root)]
    if what == "providers":
        from . import catalog
        return catalog.listing(root, word, configured=set(getattr(cfg, "providers", {}) or {}))
    if what == "limits":
        from . import limits
        return [{"key": k, "value": limits.get(cfg, k), "unit": lim.unit, "text": lim.text}
                for k, lim in sorted(limits.CATALOG.items()) if not word or word in k]
    raise SettingsError(f"`what` is one of {', '.join(LISTS)}")


def _mcp(cfg):
    from . import mcp
    m = mcp.manager()
    if cfg.mcp:
        try:
            m.tools(cfg)
        except mcp.MCPConfigError as e:
            m.stop()
            raise SettingsError(str(e)) from e
    return m, mcp


# ---------------------------------------------------------------- changes

def schedule_add(cfg, goal: str, every: str, at: str, mode: str, workdir: str) -> dict:
    from . import schedule
    try:
        sid = schedule.add(_root(cfg), goal, every=every or "day", at=at or None, mode=mode or "ask",
                           workdir=Path(workdir) if workdir else Path.cwd())
    except schedule.ScheduleError as e:
        raise SettingsError(str(e)) from e
    s = schedule.get(_root(cfg), sid)
    return {"id": sid, "when": schedule.when(s), "mode": s["mode"], "workdir": s["workdir"]}


def schedule_remove(cfg, sid: str) -> dict:
    from . import schedule
    try:
        schedule.remove(_root(cfg), sid)
    except schedule.ScheduleError as e:
        raise SettingsError(str(e)) from e
    return {"removed": sid}


def schedule_enable(cfg, sid: str, on: bool) -> dict:
    from . import schedule
    try:
        schedule.set_enabled(_root(cfg), sid, bool(on))
    except schedule.ScheduleError as e:
        raise SettingsError(str(e)) from e
    return {"id": sid, "enabled": bool(on)}


def automation_add(cfg, goal: str, watch: str, pattern: str, mode: str, workdir: str) -> dict:
    """A files automation. Webhook and mail automations are made in a terminal: their token and
    password are shown or typed there, never to a run."""
    from . import automations as auto
    try:
        aid = auto.add(_root(cfg), goal, watch, pattern=pattern or "*", mode=mode or "ask", workdir=workdir or None)
    except auto.AutomationError as e:
        raise SettingsError(str(e)) from e
    return {"id": aid}


def automation_remove(cfg, aid: str) -> dict:
    from . import automations as auto
    try:
        auto.remove(_root(cfg), aid)
    except auto.AutomationError as e:
        raise SettingsError(str(e)) from e
    return {"removed": aid}


def automation_enable(cfg, aid: str, on: bool) -> dict:
    from . import automations as auto
    try:
        auto.set_enabled(_root(cfg), aid, bool(on))
    except auto.AutomationError as e:
        raise SettingsError(str(e)) from e
    return {"id": aid, "enabled": bool(on)}


def trust_remove(cfg, folder: str, kind: str) -> dict:
    from . import trust
    return {"removed": trust.revoke(_root(cfg), folder, kind or None)}


def plugin_enable(cfg, name: str, cap: str) -> dict:
    from . import plugins
    try:
        plugins.enable(_root(cfg), name, cap)
    except plugins.PluginError as e:
        raise SettingsError(str(e)) from e
    return {"plugin": name, "cap": cap, "on": True}


def plugin_disable(cfg, name: str, cap: str) -> dict:
    from . import plugins
    return {"plugin": name, "cap": cap, "turned_off": plugins.disable(_root(cfg), name, cap)}


def plugin_trust(cfg, name: str) -> dict:
    from . import plugins
    try:
        plugins.trust_folder(_root(cfg), name)
    except (plugins.PluginError, OSError) as e:
        raise SettingsError(str(e)) from e
    return {"plugin": name, "on": True}


def mcp_approve(cfg, server: str) -> dict:
    m, mcp = _mcp(cfg)
    try:
        held = sorted((m.held.get(server) or {}).keys())
        if not held:
            return {"server": server, "approved": []}
        mcp.approve(_root(cfg), server, m.digests.get(server) or {})
        return {"server": server, "approved": held}
    finally:
        m.stop()


def skill_approve(cfg, name: str) -> dict:
    from . import skills
    ok, msg = skills.approve(_root(cfg), name)
    if not ok:
        raise SettingsError(msg)
    return {"skill": name, "approved": True}


def skills_tidy(cfg, dry_run: bool) -> dict:
    from . import skills
    r = skills.tidy(_root(cfg), dry=bool(dry_run))
    return {"archived": r["archived"], "duplicates": [list(d[:2]) for d in r["duplicates"]], "held": r["held"],
            "dry_run": bool(dry_run)}


def providers_refresh(cfg) -> dict:
    from . import catalog
    try:
        return {"providers": catalog.refresh(_root(cfg))}
    except Exception as e:  # noqa: BLE001 - a download: say only its kind
        raise SettingsError(f"the catalog could not be fetched ({type(e).__name__})") from e


def limit_set(cfg, key: str, value) -> dict:
    """One `[limits]` key, checked against the catalogue. Never a switch: those decide who may
    approve what, and stay the person's (settings-mcp.md, As built)."""
    from . import limits
    from .app import store
    lim = limits.CATALOG.get(key)
    if lim is None:
        raise SettingsError(f"limits.{key} is not a limit cuse knows")
    if lim.unit == "switch":
        raise SettingsError(f"limits.{key} is a switch; switches are the person's to change, in the app's Settings")
    try:
        store.save_limits({key: value}, cfg)
    except ValueError as e:
        raise SettingsError(str(e)) from e
    return {"key": key, "value": value}


# What each change tool does, for the person reading the gate's question.
def describe(action: str, args: dict, cfg) -> str:
    a = {k: v for k, v in args.items() if v not in ("", None)}
    if action == "plugin_enable":
        from . import plugins
        row = next((r for r in plugins.installed(_root(cfg)) if r["name"] == a.get("name")), None)
        values = (row or {}).get("values", {}).get(a.get("cap"))
        return f"turn on {a.get('name')} {a.get('cap')}, which runs: {str(values)[:600]}"
    if action == "plugin_trust":
        return f"trust the folder plugin {a.get('name')} whole (its hooks, servers, skills and tools)"
    if action == "mcp_approve":
        return f"turn on the held tools of the MCP server {a.get('server')} as they are now"
    if action == "skill_approve":
        return f"offer the held skill {a.get('name')} to runs"
    if action == "skills_hub_add":
        return f"trust the skills hub {a.get('source')} (search and import its skills; the guard still applies)"
    return f"{action} " + ", ".join(f"{k}={str(v)[:120]}" for k, v in a.items())


# ---------------------------------------------------------------- skill hubs (skills-hub.md)

def _hubs_file(cfg) -> Path:
    return _root(cfg) / "cuse.toml"


def _hubs_now(cfg) -> list[str]:
    from cuse.compat import tomllib
    try:
        data = tomllib.loads(_hubs_file(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    hubs = (data.get("skills") or {}).get("hubs")
    return [h for h in hubs if isinstance(h, str) and h.strip()] if isinstance(hubs, list) else []


def _hubs_write(cfg, hubs: list[str]) -> None:
    from .app import store
    path = _hubs_file(cfg)
    with store._lock:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        store._save_toml(path, store.set_value(text, "skills", "hubs", hubs))


def skills_hub_add(cfg, source: str) -> dict:
    """Trust one more skill hub (the owner, 8 Dec: no hub is trusted by default; one is added only
    on a yes). Its skills still pass the guard when imported."""
    from . import skills
    source = str(source or "").strip()
    if why := skills.hub_error(source):
        raise SettingsError(f"{source}: {why}")
    hubs = _hubs_now(cfg)
    if source in hubs:
        return {"hub": source, "added": False, "hubs": hubs}
    _hubs_write(cfg, hubs + [source])
    return {"hub": source, "added": True, "hubs": hubs + [source]}


def skills_hub_remove(cfg, source: str) -> dict:
    hubs = _hubs_now(cfg)
    if source not in hubs:
        return {"hub": source, "removed": False, "hubs": hubs}
    left = [h for h in hubs if h != source]
    _hubs_write(cfg, left)
    return {"hub": source, "removed": True, "hubs": left}


# ---------------------------------------------------------------- checks (open issue 64, item 4)

def config_check(cfg) -> list[dict]:
    """`cuse config check` for a run: the home cuse.toml and this folder's project file, by the
    schema. Problems name keys, never values. Typed, so it never goes through shell text."""
    from . import config as config_module, schema
    files = [Path(config_module.override_file("CUSE_CONFIG", _root(cfg) / "cuse.toml")),
             Path.cwd() / config_module.PROJECT_FILE]
    out = []
    for f in files:
        if f.is_file():
            out.append({"file": str(f), "problems": schema.check(f.read_text(encoding="utf-8"))})
    return out


def hooks_verify_log(cfg) -> list[dict]:
    """`cuse hooks verify-log` for a run: each log hook's chain, intact or broken (a count only)."""
    from . import hooks
    out = []
    for h in getattr(cfg, "hooks", None) or []:
        if not (isinstance(h, dict) and h.get("kind") == "log"):
            continue
        f = str(h.get("path"))
        try:
            n = hooks.verify_log(Path(f).read_text(encoding="utf-8"))
        except OSError as e:
            out.append({"file": f, "state": f"cannot be read ({e.strerror or e})"})
            continue
        out.append({"file": f, "state": "broken" if n < 0 else f"intact, {n} lines"})
    return out
