"""Scheduled runs (docs/designs/next-features.md, section 5).

Schedules live in <home>/schedules.toml as [[schedule]] tables. Each has one system task:
Windows Task Scheduler `cuse-<id>` (the current user, only when logged on, never elevated), or on
Linux a `systemd --user` timer `cuse-<id>` (a crontab line tagged `# cuse-<id>` without systemd).
The task runs `cuse run-scheduled <id>`: no approver (whatever the gate would ask is refused and
reported), the schedule's mode and working folder, its lines in <home>/runs/schedule.log.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from . import limits
from .compat import local_time, tomllib
from .replacing import write_bytes
from .locking import file_lock, lock_byte
from .session import log_lines

EVERY = ("day", "weekday", "week", "hour")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")   # the day of a weekly schedule (6 Dec)
SCHEDULE_MODES = ("plan", "ask", "edits")          # never "goal": nobody is there to read the goal's yes
ID = re.compile(r"^[0-9a-f]{6}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
FIELDS = ("id", "goal", "every", "at", "mode", "workdir", "toolsets", "active_from", "active_to",
          "skip_on_battery", "enabled", "run_at", "chain", "parent", "day", "starts", "last_started", "system")
MAX_CHAIN = 24                  # self-set runs (schedule_next) in a row; the 25th is refused
PAUSE_FILE = "schedules.paused"
IN_SCHEDULED_RUN = False        # True inside `cuse run-scheduled` (its own process)


class ScheduleError(ValueError):
    """A schedule that cannot be made or found; the message is a plain sentence for the person."""


def path(root) -> Path:
    return Path(root) / "schedules.toml"


# ---- the global pause switch ------------------------------------------------------------------------

def paused(root) -> bool:
    """While <home>/schedules.paused exists, no scheduled run starts and none can be self-set."""
    return (Path(root) / PAUSE_FILE).exists()


def pause(root) -> None:
    with _changing(root):
        (Path(root) / PAUSE_FILE).write_text("cuse schedule resume removes this file", encoding="utf-8")


def resume(root) -> None:
    with _changing(root):
        (Path(root) / PAUSE_FILE).unlink(missing_ok=True)


# ---- the file -------------------------------------------------------------------------------------

def _changing(root):
    # A stable sibling, never the TOML inode that atomic publication replaces.
    return file_lock(path(root).with_suffix(".lock"), timeout=10)


def _read(root) -> tuple[list[dict], str | None]:
    try:
        data = tomllib.loads(path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], None
    rows = data.get("schedule", [])
    if not isinstance(rows, list) or not all(isinstance(s, dict) for s in rows):
        raise ScheduleError("The schedule list is damaged.")
    return rows, data.get("pending_task")


def load(root) -> list[dict]:
    """Read only committed rows. A listing never registers a system task."""
    try:
        return _read(root)[0]
    except PermissionError:
        # Windows can briefly deny an open during replacement. Retry once under the writer lock.
        with _changing(root):
            return _read(root)[0]


def _find(rows, sid):
    for s in rows:
        if s.get("id") == sid:
            return s
    raise ScheduleError(f"There is no schedule {sid}.")


def get(root, sid: str) -> dict:
    return _find(load(root), sid)


def _quote(text: str) -> str:
    """A TOML basic string: quotes, backslashes and control characters escaped; the rest as is."""
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_quote(str(x)) for x in v) + "]"
    return _quote(str(v))


def dumps(schedules: list[dict]) -> str:
    """The file for this one shape: [[schedule]] tables of strings, booleans and string lists."""
    parts = ["# cuse schedules: `cuse schedule add|list|remove`. Edited by hand at your own risk.\n"]
    for s in schedules:
        lines = ["[[schedule]]"]
        for key in FIELDS:
            if s.get(key) is not None:
                lines.append(f"{key} = {_value(s[key])}")
        parts.append("\n".join(lines) + "\n")
    return "\n".join(parts)


def _publish(root, rows, pending=None):
    marker = f'pending_task = "{pending}"\n' if pending else ""
    content = (marker + dumps(rows)).encode("utf-8")
    p = path(root)
    write_bytes(p, content)
    if p.read_bytes() != content:
        raise ScheduleError("Could not verify the saved schedules.")


def _register(sid, row):
    if row is None or row.get("system") is False:
        uninstall(sid)
    else:
        install(row)


def _current(root, *, system=True):
    """Called under the writer lock. Reconcile a crashed writer to its last committed rows."""
    rows, pending = _read(root)
    if pending is not None:
        if not isinstance(pending, str) or not ID.fullmatch(pending):
            raise ScheduleError("Invalid pending schedule task.")
        if not system:
            raise ScheduleError("Recover the pending system task before changing schedules offline.")
        old = next((s for s in rows if s.get("id") == pending), None)
        try:
            _register(pending, validate(old) if old and old.get("system") is not False else None)
            _publish(root, rows)
        except Exception as e:
            raise ScheduleError(f"Could not recover task {pending}. The repair is still pending ({e}).") from e
    return rows


def recover(root) -> None:
    """Repair an interrupted registration without waiting for the next edit or timer."""
    with _changing(root):
        _current(root)


def save(root, schedules: list[dict]) -> None:
    """Replace the whole file. Individual edits use the locked snapshot instead."""
    with _changing(root):
        _current(root, system=False)
        _publish(root, schedules)


def _commit(root, before, after, sid, system):
    # The previous configuration and a small intent survive together in the protected
    # TOML. Clearing the intent and publishing the new configuration are one replacement.
    if not system:
        _publish(root, after)
        return
    if not ID.fullmatch(sid):
        raise ScheduleError(f"{sid} is not a schedule id.")
    _publish(root, before, pending=sid)
    try:
        _register(sid, next((s for s in after if s.get("id") == sid), None))
        _publish(root, after)
    except Exception as e:
        # A late error may follow a successful replace. Recover from disk, never
        # compensate a commit which is already durable.
        restored = _current(root)
        if dumps(restored) != dumps(after):
            raise ScheduleError(f"Schedule {sid} was not changed ({e}).") from e


def validate(s: dict) -> dict:
    """The schedule as stored, or ScheduleError with the reason in one sentence."""
    goal = str(s.get("goal") or "").strip()
    if not goal:
        raise ScheduleError("A schedule needs a goal.")
    if s.get("yes"):
        raise ScheduleError("Scheduled runs have no --yes: whatever needs an approval is refused and reported.")
    mode = s.get("mode") or "ask"
    if mode == "goal":
        raise ScheduleError("A schedule cannot use goal mode: nobody is there when it runs, so it may "
                            "use plan, ask or edits, and whatever needs a yes is refused.")
    if mode not in SCHEDULE_MODES:
        raise ScheduleError(f"The mode must be one of {', '.join(SCHEDULE_MODES)}.")
    every = s.get("every") or "day"
    if every not in EVERY + ("once",):
        raise ScheduleError(f"--every must be one of {', '.join(EVERY)}.")
    at = s.get("at")
    run_at = None
    if every == "once":
        try:
            run_at = local_time(str(s.get("run_at"))).replace(second=0, microsecond=0)
        except ValueError:
            raise ScheduleError("A one-time schedule needs a local time like 2026-11-26T09:30.") from None
        at = run_at.strftime("%H:%M")
        run_at = run_at.isoformat(timespec="minutes")
    elif every == "hour":
        at = None
    elif not at or not HHMM.match(str(at)):
        raise ScheduleError("--at must be a time like 08:00.")
    for key in ("active_from", "active_to"):
        if s.get(key) and not HHMM.match(str(s[key])):
            raise ScheduleError("Active hours must look like 09:00-18:00.")
    if bool(s.get("active_from")) != bool(s.get("active_to")):
        raise ScheduleError("Active hours need both a start and an end.")
    workdir = str(Path(s.get("workdir") or Path.cwd()).resolve())
    out = {"id": s.get("id"), "goal": goal, "every": every, "at": at, "mode": mode, "workdir": workdir,
           "toolsets": [t for t in (s.get("toolsets") or []) if t] or None,
           "active_from": s.get("active_from") or None, "active_to": s.get("active_to") or None,
           "skip_on_battery": bool(s.get("skip_on_battery")), "enabled": s.get("enabled", True) is not False}
    if every == "week":
        day = str(s.get("day") or "mon").lower()[:3]
        if day not in DAYS:
            raise ScheduleError("The day must be one of " + ", ".join(DAYS) + ".")
        out["day"] = day
    if every != "once" and s.get("starts"):      # the day and time picked in the app: no run before it
        try:
            out["starts"] = local_time(str(s["starts"])).replace(
                second=0, microsecond=0).isoformat(timespec="minutes")
        except ValueError:
            raise ScheduleError("The start must be a local time like 2026-11-26T09:30.") from None
    if every == "once":
        out["run_at"] = run_at
        out["chain"] = int(s.get("chain") or 0)
        out["parent"] = s.get("parent") or None
    return out


def add(root, goal: str, *, every: str = "day", at: str | None = None, mode: str = "ask",
        workdir=None, toolsets=None, active_from=None, active_to=None,
        skip_on_battery: bool = False, enabled: bool = True, run_at=None, day=None, starts=None,
        system: bool = True) -> str:
    """Store a schedule and make its system task; returns its id. The task first: no entry without it.
    `run_at` (local ISO time) with every="once"; `day` (mon..sun) with every="week";
    `starts` (local ISO time) with a repeating one: its first possible start, and every="hour"'s minute."""
    s = validate({"goal": goal, "every": every, "at": at, "mode": mode, "workdir": workdir,
                  "toolsets": toolsets, "active_from": active_from, "active_to": active_to,
                  "skip_on_battery": skip_on_battery, "enabled": enabled, "run_at": run_at, "day": day,
                  "starts": starts})
    with _changing(root):
        return _insert(root, _current(root, system=system), s, system)


def _insert(root, existing, s, system):
    taken = {x.get("id") for x in existing}
    s["id"] = next(i for i in (secrets.token_hex(3) for _ in range(100)) if i not in taken)
    if not system:
        s["system"] = False
    _commit(root, existing, existing + [s], s["id"], system)
    return s["id"]


def add_next(root, parent_id: str, goal: str, run_at: dt.datetime, *, system: bool = True) -> str:
    """The next run a scheduled run sets for itself: a one-time entry that carries exactly the
    parent's mode, working folder, tool sets, active hours and battery rule (never more), and the
    chain count + 1. Refused past MAX_CHAIN self-set runs, or while paused."""
    with _changing(root):
        if paused(root):
            raise ScheduleError("Scheduled runs are paused (cuse schedule resume), so no next run is set.")
        existing = _current(root, system=system)
        parent = _find(existing, parent_id)
        chain = int(parent.get("chain") or 0) + 1
        if chain > limits.get(None, "schedule.max_chain"):
            raise ScheduleError(f"A chain stops after {limits.get(None, 'schedule.max_chain')} self-set runs.")
        s = validate({"goal": goal, "every": "once", "run_at": run_at.isoformat(), "mode": parent.get("mode"),
                      "workdir": parent.get("workdir"), "toolsets": parent.get("toolsets"),
                      "active_from": parent.get("active_from"), "active_to": parent.get("active_to"),
                      "skip_on_battery": parent.get("skip_on_battery"), "chain": chain, "parent": parent_id})
        return _insert(root, existing, s, system)


def remove(root, sid: str, *, system: bool = True) -> None:
    """Delete the schedule and exactly its own system task."""
    with _changing(root):
        existing = _current(root, system=system)
        row = _find(existing, sid)
        _commit(root, existing, [s for s in existing if s is not row], sid, system and row.get("system", True))


EDITABLE = ("goal", "every", "at", "mode", "workdir", "toolsets", "active_from", "active_to",
            "skip_on_battery", "enabled", "run_at", "day", "starts")


def update(root, sid: str, fields: dict, *, system: bool = True) -> dict:
    """Change a schedule in place (the app's Edit): the same checks as add, the id kept, its system
    task replaced. Fields not given keep their value; a one-time run keeps its chain and parent."""
    with _changing(root):
        rows = _current(root, system=system)
        old = _find(rows, sid)
        merged = {**old, **{k: v for k, v in fields.items() if k in EDITABLE}}
        s = validate(merged)
        if "last_started" in old:
            s["last_started"] = old["last_started"]
        if not system and old.get("system") is False:
            s["system"] = False
        _commit(root, rows, [s if row is old else row for row in rows], sid, system)
        return s


def _starts(s: dict) -> dt.datetime | None:
    """The picked first start of a repeating schedule, or None (made in the terminal, or before 25 Dec)."""
    try:
        return local_time(str(s["starts"])) if s.get("starts") else None
    except ValueError:
        return None


def not_started(s: dict, now: dt.datetime) -> bool:
    """Whether `now` is before the picked start; a timer that fires up to a minute early still counts."""
    # A cron line has no year, so even a one-shot can fire a year too early.
    first = local_time(s["run_at"]) if s.get("every") == "once" else _starts(s)
    return first is not None and local_time(now) + dt.timedelta(minutes=1) < first


def _hour_minute(s: dict) -> int:
    """The minute an hourly schedule runs at."""
    first = _starts(s)
    return first.minute if first else 0


def next_run(s: dict, now: dt.datetime | None = None) -> str | None:
    """The next time the system task starts this schedule (local, minutes), or None when it is off
    or a one-time run is past. Active hours are left to the run itself (it skips outside them)."""
    now = local_time(now or dt.datetime.now()).replace(second=0, microsecond=0)
    if s.get("enabled") is False:
        return None
    if s.get("last_started"):
        try:
            now = max(now, local_time(s["last_started"]))
        except (ValueError, TypeError):
            return None
    every = s.get("every") or "day"
    if every == "once":
        try:
            t = local_time(str(s.get("run_at")))
        except ValueError:
            return None
        return t.isoformat(timespec="minutes") if t > now else None
    first = _starts(s)
    if first and first > now:
        now = first - dt.timedelta(minutes=1)
    if every == "hour":
        t = now.replace(minute=_hour_minute(s))
        return (t if t > now else t + dt.timedelta(hours=1)).isoformat(timespec="minutes")
    try:
        h, m = (int(x) for x in str(s.get("at")).split(":"))
    except ValueError:
        return None
    days = {"day": range(7), "weekday": range(5),
            "week": [DAYS.index(s.get("day") or "mon") if (s.get("day") or "mon") in DAYS else 0]}[every]
    for ahead in range(8):
        t = (now + dt.timedelta(days=ahead)).replace(hour=h, minute=m)
        if t > now and t.weekday() in days:
            return t.isoformat(timespec="minutes")
    return None


def set_enabled(root, sid: str, on: bool) -> None:
    # Timers remain installed. Dispatch always rechecks this flag under the same lock.
    with _changing(root):
        rows = _current(root)
        _find(rows, sid)["enabled"] = bool(on)
        _publish(root, rows)


def when(s: dict) -> str:
    if s.get("every") == "once":
        return f"once, {str(s.get('run_at', '')).replace('T', ' ')}"
    text = {"day": "every day", "weekday": "weekdays", "week": "weekly", "hour": "every hour"}[s.get("every", "day")]
    if s.get("every") == "week":
        text = "every " + {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
                           "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}.get(s.get("day") or "mon", "Monday")
    text += f" at {s['at']}" if s.get("at") else ""
    if s.get("every") == "hour" and _hour_minute(s):
        text += f" at :{_hour_minute(s):02d}"
    if s.get("active_from"):
        text += f", {s['active_from']}-{s['active_to']}"
    return text


# ---- the system task --------------------------------------------------------------------------------

def launcher() -> list[str]:
    """How the system task starts cuse: this Python with this cuse's own start.py (pythonw on Windows when there,
    so no console window opens). The frozen app's exe is the app server, not the CLI: refused."""
    if getattr(sys, "frozen", False):
        # The installed server exe takes `run-scheduled <id>` itself (packaging/server_entry.py).
        return [str(Path(sys.executable))]
    exe = Path(sys.executable)
    if os.name == "nt" and exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").is_file():
        exe = exe.parent / "pythonw.exe"
    return [str(exe), str(Path(__file__).resolve().parent / "start.py")]


def command(sid: str) -> str:
    """The command line the task runs: `"<python>" <cuse>/start.py run-scheduled <id>`."""
    if not ID.fullmatch(sid):
        raise ScheduleError(f"{sid} is not a schedule id.")
    exe, *rest = launcher()
    return " ".join([f'"{exe}"', *(f'"{r}"' if " " in r else r for r in rest), "run-scheduled", sid])


def short_date_format() -> str | None:
    """The user's short-date pattern (e.g. "dd-MM-yyyy") from Windows, or None when it cannot be read."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(80)
        if ctypes.windll.kernel32.GetLocaleInfoEx(None, 0x1F, buf, 80):   # NULL = user default; 0x1F = LOCALE_SSHORTDATE
            return buf.value
    except Exception:
        pass
    return None


def format_short_date(d: dt.date, pattern: str | None) -> str:
    """`d` in a Windows short-date pattern (d/dd, M/MM, yy/yyyy and its separators); MM/DD/YYYY if
    the pattern is missing or has anything else in it."""
    import re as _re
    if pattern:
        parts = _re.findall(r"d+|M+|y+|[^dMy]+", pattern)
        out = []
        for p in parts:
            if p in ("d", "dd"):
                out.append(f"{d.day:0{len(p)}d}")
            elif p in ("M", "MM"):
                out.append(f"{d.month:0{len(p)}d}")
            elif p in ("yy", "yyyy"):
                out.append(f"{d.year:04d}"[-len(p):])
            elif p[0] in "dMy":
                out = None
                break
            else:
                out.append(p)
        if out and any(p[0] in "dMy" for p in parts):
            return "".join(out)
    return d.strftime("%m/%d/%Y")


def windows_create(s: dict, cmd: str) -> list[str]:
    """schtasks /create for this schedule: the current user, only when logged on (no /ru, no /rp,
    no /rl HIGHEST), replacing a task of the same name."""
    if s["every"] == "once":
        d = local_time(s["run_at"])
        return ["schtasks", "/create", "/tn", f"cuse-{s['id']}", "/sc", "ONCE", "/sd", format_short_date(d.date(), short_date_format()),
                "/st", d.strftime("%H:%M"), "/tr", cmd, "/f"]
    sc = {"day": ["/sc", "DAILY"], "weekday": ["/sc", "WEEKLY", "/d", "MON,TUE,WED,THU,FRI"],
          "week": ["/sc", "WEEKLY", "/d", (s.get("day") or "mon").upper()], "hour": ["/sc", "HOURLY", "/mo", "1"]}[s["every"]]
    first = _starts(s)
    at = s.get("at") or (first.strftime("%H:%M") if first else "00:00")
    st = ["/st", at] if at else []
    if first:
        st = ["/sd", format_short_date(first.date(), short_date_format()), *st]
    return ["schtasks", "/create", "/tn", f"cuse-{s['id']}", *sc, *st, "/tr", cmd, "/f"]


def windows_delete(sid: str) -> list[str]:
    return ["schtasks", "/delete", "/tn", f"cuse-{sid}", "/f"]


def on_calendar(s: dict) -> str:
    if s["every"] == "once":
        return local_time(s["run_at"]).strftime("%Y-%m-%d %H:%M:00")
    if s["every"] == "hour":
        return f"*-*-* *:{_hour_minute(s):02d}:00" if _hour_minute(s) else "hourly"
    days = {"day": "", "weekday": "Mon..Fri ", "week": (s.get("day") or "mon").capitalize() + " "}[s["every"]]
    return f"{days}*-*-* {s['at']}:00"


def systemd_units(s: dict, cmd: str) -> dict[str, str]:
    name = f"cuse-{s['id']}"
    return {
        f"{name}.service": f"[Unit]\nDescription=cuse scheduled run {s['id']}\n\n"
                           f"[Service]\nType=oneshot\nExecStart={cmd}\n",
        f"{name}.timer": f"[Unit]\nDescription=cuse schedule {s['id']}\n\n"
                         f"[Timer]\nOnCalendar={on_calendar(s)}\nPersistent=false\n\n"
                         f"[Install]\nWantedBy=timers.target\n",
    }


def cron_line(s: dict, cmd: str) -> str:
    if s["every"] == "once":
        d = local_time(s["run_at"])
        spec = f"{d.minute} {d.hour} {d.day} {d.month} *"
    elif s["every"] == "hour":
        spec = f"{_hour_minute(s)} * * * *"
    else:
        h, m = (int(x) for x in s["at"].split(":"))
        spec = f"{m} {h} * * " + {"day": "*", "weekday": "1-5", "week": str((DAYS.index(s.get("day") or "mon") + 1) % 7)}[s["every"]]
    return f"{spec} {cmd} # cuse-{s['id']}"


def _run(args: list[str], input: str | None = None) -> subprocess.CompletedProcess:
    # Keep XML in its original encoding. Cron diagnostics distinguish no table from an access error.
    env = {**os.environ, "LC_ALL": "C"} if args == ["crontab", "-l"] else None
    return subprocess.run(args, input=input, capture_output=True, text="/xml" not in args, env=env, timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # no console flash under the app


def _units_dir() -> Path:
    return Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"


def _systemd() -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        return _run(["systemctl", "--user", "show-environment"]).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _crontab() -> list[str]:
    r = _run(["crontab", "-l"])
    if r.returncode == 0:
        return r.stdout.splitlines()
    if r.returncode == 1 and "no crontab for" in r.stderr.lower():
        return []
    raise ScheduleError("Could not read the existing crontab. Nothing was overwritten.")


def _systemctl(*args):
    r = _run(["systemctl", "--user", *args])
    if r.returncode:
        raise ScheduleError(f"systemd {args[0]} failed: {(r.stderr or r.stdout).strip()}")


def install(s: dict) -> None:
    """Make (or replace) the system task of schedule `s`."""
    cmd = command(s["id"])
    if os.name == "nt":
        r = _run(windows_create(s, cmd))
        if r.returncode != 0:
            raise ScheduleError(f"Task Scheduler refused the task: {(r.stderr or r.stdout).strip()}")
        from .schedule_checks import windows_task_matches
        check = _run(["schtasks", "/query", "/tn", f"cuse-{s['id']}", "/xml"])
        if check.returncode or not windows_task_matches(s, cmd, check.stdout):
            raise ScheduleError("Could not verify the registered task's command and timer.")
    elif _systemd():
        d = _units_dir()
        d.mkdir(parents=True, exist_ok=True)
        units = systemd_units(s, cmd)
        for name, text in units.items():
            write_bytes(d / name, text.encode("utf-8"))
        timer = f"cuse-{s['id']}.timer"
        _systemctl("daemon-reload")
        _systemctl("enable", timer)
        _systemctl("restart", timer)
        _systemctl("is-enabled", timer)
        _systemctl("is-active", timer)
        if any((d / name).read_text(encoding="utf-8") != text for name, text in units.items()):
            raise ScheduleError("Could not verify the installed systemd units.")
    else:
        if not shutil.which("crontab"):
            raise ScheduleError("Neither systemd --user nor crontab is available to run schedules.")
        lines = [ln for ln in _crontab() if not ln.endswith(f"# cuse-{s['id']}")] + [cron_line(s, cmd)]
        r = _run(["crontab", "-"], input="\n".join(lines) + "\n")
        if r.returncode != 0:
            raise ScheduleError(f"crontab refused the line: {(r.stderr or r.stdout).strip()}")
        if [ln for ln in _crontab() if ln.endswith(f"# cuse-{s['id']}")] != [cron_line(s, cmd)]:
            raise ScheduleError("Could not verify the installed crontab entry.")


def uninstall(sid: str) -> None:
    """Delete exactly the system task named for this id; nothing else."""
    if not ID.fullmatch(sid):
        raise ScheduleError(f"{sid} is not a schedule id.")
    name = f"cuse-{sid}"
    if os.name == "nt":
        _run(windows_delete(sid))
        if sid in installed():
            raise ScheduleError(f"Task Scheduler still has {name}.")
        return
    d = _units_dir()
    timer = d / f"{name}.timer"
    service = d / f"{name}.service"
    if timer.exists() or service.exists():
        if timer.exists():
            _systemctl("disable", "--now", timer.name)
        timer.unlink(missing_ok=True)
        service.unlink(missing_ok=True)
        _systemctl("daemon-reload")
    if shutil.which("crontab"):
        lines = _crontab()
        keep = [ln for ln in lines if not ln.endswith(f"# {name}")]
        if keep != lines:
            r = _run(["crontab", "-"], input="\n".join(keep) + ("\n" if keep else ""))
            if r.returncode or any(ln.endswith(f"# {name}") for ln in _crontab()):
                raise ScheduleError("Could not remove the crontab entry.")


def installed() -> set[str]:
    """The ids whose system task exists (only names `cuse-<id>` this code makes)."""
    found: set[str] = set()
    if os.name == "nt":
        r = _run(["schtasks", "/query", "/fo", "csv", "/nh"])
        if r.returncode:
            raise ScheduleError("Could not query Task Scheduler.")
        for m in re.finditer(r'^"\\cuse-([0-9a-f]{6})"', r.stdout or "", re.M):
            found.add(m.group(1))
        return found
    d = _units_dir()
    if d.is_dir():
        found |= {m.group(1) for p in d.glob("cuse-*.timer") if (m := re.match(r"cuse-([0-9a-f]{6})\.timer$", p.name))}
    if shutil.which("crontab"):
        found |= {m.group(1) for ln in _crontab() if (m := re.search(r"# cuse-([0-9a-f]{6})$", ln))}
    return found


# ---- a run --------------------------------------------------------------------------------------------

def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def in_active_hours(s: dict, now: dt.datetime) -> bool:
    if not s.get("active_from") or not s.get("active_to"):
        return True
    now = local_time(now)
    t, a, b = now.hour * 60 + now.minute, _minutes(s["active_from"]), _minutes(s["active_to"])
    return a <= t < b if a <= b else (t >= a or t < b)       # 22:00-06:00 crosses midnight


def on_battery() -> bool:
    try:
        import psutil
        b = psutil.sensors_battery()
    except Exception:
        return False
    return b is not None and b.power_plugged is False


def _alive(text: str) -> bool:
    """Is the process a lock file names (pid and create time) still running?"""
    try:
        import psutil
        pid, created = text.split()
        p = psutil.Process(int(pid))
        return abs(p.create_time() - float(created)) < 1
    except Exception:
        return False


def log(root, line: str) -> None:
    p = Path(root) / "runs" / "schedule.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {line}\n")


def why_skip(root, s: dict, now: dt.datetime, battery: bool | None = None) -> str | None:
    """The reason this run is skipped, or None."""
    if s.get("enabled") is False:
        return "disabled"
    if paused(root):
        return "scheduled runs are paused"
    if not in_active_hours(s, now):
        return f"outside active hours {s['active_from']}-{s['active_to']}"
    if s.get("skip_on_battery") and (on_battery() if battery is None else battery):
        return "on battery"
    lock = Path(root) / "runs" / f"schedule-{s['id']}.lock"
    if lock.is_file() and _alive(lock.read_text(encoding="utf-8", errors="replace")):
        return "the previous run is still going"
    return None


def refusals(events: list[dict]) -> list[str]:
    """What the gate asked about and the empty approver refused, one phrase each."""
    out = []
    for e in events:
        if e.get("type") == "approval" and e.get("verdict") == "ask" and e.get("answer") == "no":
            out.append(f"{e.get('tool')} ({e.get('kind') or 'action'}: {e.get('reason', '')})")
    return out


def outcome_line(outcome, events: list[dict]) -> str:
    refused = refusals(events)
    answer = " ".join(str(outcome.answer or "").split())[:200]
    if refused:
        return f"needs you: refused {'; '.join(refused)}. {outcome.status}: {answer}"
    return f"{outcome.status}: {answer}"


def run_scheduled(root, sid: str, *, now: dt.datetime | None = None, battery: bool | None = None,
                  runner=None, by_hand: bool = False) -> int:
    """`cuse run-scheduled <id>`: skip (and say why in the log) or run the goal unattended.
    `runner(goal, cfg, session, workdir, approver)` replaces loop.run in tests. `by_hand`: a person
    typed `cuse schedule run`, so the picked start day does not hold it back."""
    root = Path(root)
    if not ID.fullmatch(sid):
        log(root, f"{sid} not run: invalid schedule id")
        return 2
    # Keep a stable inode: unlinking the guard can let a second owner lock a new file.
    guard = root / "runs" / f"schedule-{sid}.guard"
    guard.parent.mkdir(parents=True, exist_ok=True)
    with guard.open("a+b") as handle:
        if not lock_byte(handle):
            log(root, f"{sid} skipped: the previous run is still going")
            return 0
        return _run_locked(root, sid, now, battery, runner, by_hand)


def _occurrence(s, now):
    """Local wall time of the latest timer slot, including the usual one-minute early tolerance."""
    every = s.get("every") or "day"
    if every == "once":
        return local_time(s["run_at"]).isoformat(timespec="minutes")
    end = now + dt.timedelta(minutes=1)
    if every == "hour":
        slot = end.replace(minute=_hour_minute(s), second=0, microsecond=0)
        if slot > end:
            slot -= dt.timedelta(hours=1)
    else:
        h, m = map(int, s["at"].split(":"))
        slot = end.replace(hour=h, minute=m, second=0, microsecond=0)
        if slot > end:
            slot -= dt.timedelta(days=1)
        if every == "week":
            slot -= dt.timedelta(days=(slot.weekday() - DAYS.index(s.get("day") or "mon")) % 7)
        elif every == "weekday" and slot.weekday() >= 5:
            slot -= dt.timedelta(days=slot.weekday() - 4)
    return slot.isoformat(timespec="minutes")


def _reserve(root, sid, now, battery, by_hand):
    # Always job guard -> store lock. No store lock is held over the goal, which may
    # schedule another run itself. Failed or interrupted dispatches need a manual retry.
    with _changing(root):
        rows = _current(root)
        s = _find(rows, sid)
        if s.get("mode") == "goal":
            raise ScheduleError("the file asks for goal mode, which schedules may not use")
        if not by_hand and not_started(s, now):
            return None
        reason = why_skip(root, s, now, battery)
        if reason:
            log(root, f"{sid} skipped: {reason}")
            return None
        if not by_hand or s.get("every") == "once":
            slot = _occurrence(s, now)
            previous = s.get("last_started")
            if previous and not by_hand and local_time(previous) >= local_time(slot):
                log(root, f"{sid} skipped: already reserved {slot}. Check the earlier run before a manual retry.")
                return None
            s["last_started"] = slot
            _publish(root, rows)
        return s


def _run_locked(root, sid, now, battery, runner, by_hand):
    try:
        s = _reserve(root, sid, local_time(now or dt.datetime.now()), battery, by_hand)
    except (OSError, ValueError, TypeError, KeyError) as e:
        log(root, f"{sid} not run: {e}")
        return 2
    if s is None:
        return 0
    lock = root / "runs" / f"schedule-{sid}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        import psutil
        me = psutil.Process()
        lock.write_text(f"{me.pid} {me.create_time()}", encoding="utf-8")
    except Exception:
        lock.write_text(f"{os.getpid()} 0", encoding="utf-8")
    global IN_SCHEDULED_RUN
    IN_SCHEDULED_RUN = True         # tools.tasks offers schedule_next only while this is set
    try:
        return _run_goal(root, s, runner)
    finally:
        IN_SCHEDULED_RUN = False
        lock.unlink(missing_ok=True)
        if s.get("every") == "once":            # a one-time entry and its system task end with the run
            try:
                with _changing(root):
                    rows = _current(root)
                    # Someone may have scheduled a new date under the same id while we ran.
                    if s in rows:
                        _commit(root, rows, [row for row in rows if row != s], sid, s.get("system", True))
            except (ValueError, OSError) as e:
                log(root, f"{sid} one-time cleanup failed: {e}")


def unattended_approver(root: Path, s: dict, session, cfg):
    """unattended-asks.md 2: ask the owner in the running app ([limits] schedule.ask, on), or
    refuse at once (off, as before)."""
    from . import limits as catalogue
    from .approve import DenyApprover, UnattendedApprover
    if not catalogue.value(cfg, "schedule.ask"):
        return DenyApprover()
    seconds = float(catalogue.value(cfg, "schedule.ask_seconds") or 3600)
    return UnattendedApprover(root, session.id, seconds, log=lambda text: log(root, f"{s['id']} {text}"))


def _run_goal(root: Path, s: dict, runner) -> int:
    from . import config as config_module
    from .session import Session
    workdir = Path(s.get("workdir") or root).resolve()
    if not workdir.is_dir():
        log(root, f"{s['id']} not run: the working folder {workdir} is not there")
        return 2
    cfg = config_module.load(workdir=workdir)
    mode = s.get("mode") or "ask"
    cap = getattr(cfg, "project_mode", None)
    if cap in config_module.MODES:              # the project file sets one: keep the stricter
        mode = min(mode, cap, key=config_module.MODES.index)
    cfg.mode = mode
    if s.get("toolsets"):
        cfg.toolsets = list(s["toolsets"])
    session = Session.new(s["goal"], root=root / "runs" / "sessions", workdir=workdir, scheduled=s["id"])
    log(root, f"{s['id']} started session {session.id} (mode {mode})")
    logfile = root / "runs" / "schedule.log"
    with open(logfile, "a", encoding="utf-8") as out, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        from .cli import show
        session.listener = show
        print(f"session {session.id}\ngoal: {s['goal']}")
        try:
            # An automation's webhook body or mail (automations.md, step 2): outside data, given to
            # the run as a reminder and labelled outside for provenance, never part of the goal.
            trigger = s.get("trigger_data")
            approver = unattended_approver(root, s, session, cfg)
            if runner is None:
                from . import loop
                state = {"ask_user": getattr(approver, "ask_user", lambda q, *a, **k: ""),
                         "scheduled": s["id"], "schedule_root": str(root)}
                if trigger:
                    state["trigger_data"] = str(trigger)
                outcome = loop.run(s["goal"], config=cfg, approver=approver, session=session,
                                   state=state, workdir=workdir)
            elif trigger:
                outcome = runner(s["goal"], cfg, session, workdir, approver, trigger=str(trigger))
            else:
                outcome = runner(s["goal"], cfg, session, workdir, approver)
        except Exception as e:
            print(f"  !! the run failed: {type(e).__name__}: {e}")
            outcome = None
        out.flush()
    if outcome is None:
        log(root, f"{s['id']} error: the run failed (see above)")
        return 1
    log(root, f"{s['id']} {outcome_line(outcome, session.events())}")
    return 0 if outcome.status == "done" else 1


def last_runs(sessions_root) -> dict[str, dict]:
    """schedule id -> {id, status} of its newest session (by the start event's `scheduled`)."""
    root, out = Path(sessions_root), {}
    if not root.is_dir():
        return out
    for p in sorted(root.iterdir(), reverse=True):
        f = p / "events.jsonl"
        if not f.is_file():
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                start = json.loads(fh.readline() or "{}")
        except (OSError, ValueError):
            continue
        sid = start.get("scheduled")
        if not sid or sid in out:
            continue
        status = "stopped"
        try:
            for line in reversed(log_lines(f.read_text(encoding="utf-8"))):
                e = json.loads(line)
                if e.get("type") == "end":
                    status = e.get("status") or status
                    break
        except (OSError, ValueError):
            pass
        out[sid] = {"id": p.name, "status": status, "refused": bool(refusals(_events(f)))}
    return out


def _events(f: Path) -> list[dict]:
    out = []
    try:
        for line in log_lines(f.read_text(encoding="utf-8")):
            out.append(json.loads(line))
    except (OSError, ValueError):
        pass
    return out


# --- the history of scheduled runs (docs/designs/scheduled-history.md) ---

_LINE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d) ((?:auto-)?[0-9a-f]{4,16}) (.*)$")
_STARTED = re.compile(r"^started session (\S+) \(mode (\w+)\)$")
_REFUSED = re.compile(r"^needs you: refused (.*?\))\. ([a-z_]+): ?(.*)$")
_RESULT = re.compile(r"^([a-z_]+): ?(.*)$")
_FIRED = re.compile(r"^set off by (\d+) changed file")
HISTORY_TAIL = 2_000_000        # bytes of schedule.log read; run output makes it long


def _log_tail(root: Path) -> list[str]:
    p = root / "runs" / "schedule.log"
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - HISTORY_TAIL))
            return f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _session_view(folder: Path) -> dict | None:
    """goal, start time, schedule id and end status of a session folder, or None."""
    events = _events(folder / "events.jsonl")
    if not events:
        return None
    start = events[0]
    end = next((e for e in reversed(events) if e.get("type") == "end"), None)
    return {"goal": start.get("goal", ""), "scheduled": start.get("scheduled"), "t": start.get("t"),
            "status": (end or {}).get("status"), "ended": (end or {}).get("t"),
            "refused": refusals(events)}


def _iso(t) -> str | None:
    if isinstance(t, (int, float)):
        return dt.datetime.fromtimestamp(t).isoformat(timespec="seconds")
    return t


def history(root, sessions_root=None, limit: int = 300) -> list[dict]:
    """Every scheduled or automation run, skip and not-run, newest first: the cuse lines of
    runs/schedule.log, with runs whose session names a schedule but that the log lost added."""
    root = Path(root)
    sessions_root = Path(sessions_root) if sessions_root else root / "runs" / "sessions"
    out: list[dict] = []
    open_runs: dict[str, dict] = {}
    trigger: dict[str, str] = {}
    for line in _log_tail(root):
        m = _LINE.match(line)
        if not m:
            continue
        at, sid, text = m.groups()
        if (s := _STARTED.match(text)):
            e = {"kind": "run", "id": sid, "at": at, "session": s[1], "mode": s[2], "status": "running",
                 "refused": [], "answer": "", "ended": None}
            if sid in trigger:
                e["trigger"] = trigger.pop(sid)
            open_runs[sid] = e
            out.append(e)
        elif (f := _FIRED.match(text)):
            n = int(f[1])
            trigger[sid] = f"Set off by {n} changed file{'s' if n != 1 else ''}"
        elif text.startswith(("skipped: ", "waits: ")):
            out.append({"kind": "skipped", "id": sid, "at": at, "reason": text.split(": ", 1)[1]})
        elif text.startswith("not run: ") or text.startswith("not watched: "):
            out.append({"kind": "not_run", "id": sid, "at": at, "reason": text.split(": ", 1)[1]})
        elif sid in open_runs:
            e = open_runs.pop(sid)
            e["ended"] = at
            if text.startswith("error: "):
                e["status"], e["answer"] = "error", text[7:]
            elif (r := _REFUSED.match(text)):
                e["refused"] = re.split(r"(?<=\)); ", r[1])
                e["status"], e["answer"] = r[2], r[3]
            elif (r := _RESULT.match(text)):
                e["status"], e["answer"] = r[1], r[2]
    seen = {e["session"] for e in out if e["kind"] == "run"}
    if sessions_root.is_dir():
        for p in sessions_root.iterdir():
            if p.name in seen and not any(e.get("session") == p.name and e["status"] == "running" for e in out):
                continue
            v = _session_view(p)
            if not v or not v["scheduled"]:
                continue
            if p.name in seen:          # a run the log left open: its session says how it ended
                e = next(e for e in out if e.get("session") == p.name)
                e["status"] = v["status"] or e["status"]
                e["refused"] = e["refused"] or v["refused"]
                e["ended"] = _iso(v["ended"])
                continue
            out.append({"kind": "run", "id": v["scheduled"], "at": _iso(v["t"]), "session": p.name,
                        "mode": None, "status": v["status"] or "stopped", "refused": v["refused"],
                        "answer": "", "ended": _iso(v["ended"])})
    out.sort(key=lambda e: e["at"] or "", reverse=True)
    return out[:limit]
