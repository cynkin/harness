"""Cheap observations. None means there is no independent proof either way."""
from pathlib import Path
from urllib.parse import urlsplit


def field(args, ctx, result):
    result.evidence = "field readback"
    return result.data.get("value_matches")


def navigation(args, ctx, result):
    from .tools.browser import address
    seen = ctx.state.get("browser_seen") or {}
    url = seen.get("url")
    if not url or url.startswith(("chrome-error:", "about:blank")):
        return False
    wanted, got = urlsplit(address(args["url"])), urlsplit(url)
    result.evidence = "observed final browser address"
    if wanted._replace(path=wanted.path or "/") == got._replace(path=got.path or "/"):
        return True
    # A redirect is evidence of navigation, not proof of the requested destination.
    return None if result.changed else False


def opened(args, ctx, result):
    from .tools.app import DESKTOP
    hwnd = result.data.get("hwnd")
    result.evidence = "window exists"
    return bool(hwnd and DESKTOP.exists(hwnd))


def download(args, ctx, result):
    p = Path(result.data["path"])
    from .tools.files import postcondition
    result.evidence = "published download identity and byte count"
    return p.is_file() and p.stat().st_size == result.data["bytes"] and postcondition(args, ctx, result)


def command(args, ctx, result):
    if result.data.get("id"):
        result.evidence = "background launch only"
        return None
    result.evidence = "process exit status"
    if result.data.get("exit") != 0:
        return False
    # Only trusted callers can specify output checks; never grant a model a path probe.
    expected = args.get("expected_files") or ()
    if not expected:
        result.confidence = "observed"
        return None
    from .tools.files import _harness_keys, _never_read
    root = ctx.workdir.resolve()
    keys = _harness_keys(ctx)
    for name in expected:
        if Path(name).is_absolute() or ".." in Path(name).parts:
            return False
        path = (root / name).resolve()
        if not path.is_relative_to(root) or _never_read(path, keys) or not path.is_file():
            return False
    result.evidence = "exit zero and expected files present"
    return True


def schedule_next(args, ctx, result):
    from . import schedule
    root = ctx.state.get("schedule_root") or ctx.config.root
    saved = schedule.get(root, result.data["id"])
    result.evidence = "committed child schedule and parent"
    return saved.get("parent") == ctx.state["scheduled"] and saved["goal"] == args["goal"].strip()


def schedule_change(args, ctx, result):
    from . import schedule, settings_api
    sid = result.data["schedule_id"]
    if not sid or args.get("id", sid) != sid:
        return False
    row = next((s for s in schedule.load(settings_api._root(ctx.config)) if s["id"] == sid), None)
    result.evidence = "committed schedule state after registration check"
    if "goal" in args:
        return bool(row and row["goal"] == args["goal"].strip() and row.get("enabled", True))
    if "on" in args:
        return bool(row and row.get("enabled", True) == args["on"])
    return row is None


CHECKS = {"schedule_add": schedule_change, "schedule_enable": schedule_change, "schedule_remove": schedule_change,
          "app_fill": field, "browser_fill": field, "browser_fill_form": field,
          "browser_open": navigation, "app_open": opened, "download": download,
          "shell_run": command, "bash_run": command, "schedule_next": schedule_next}
