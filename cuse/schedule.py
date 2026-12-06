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
import tomllib
from pathlib import Path

from . import limits

EVERY = ("day", "weekday", "week", "hour")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")   # the day of a weekly schedule (6 Dec)
SCHEDULE_MODES = ("plan", "ask", "edits")          # never "goal": nobody is there to read the goal's yes
ID = re.compile(r"^[0-9a-f]{6}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
FIELDS = ("id", "goal", "every", "at", "mode", "workdir", "toolsets", "active_from", "active_to",
          "skip_on_battery", "enabled", "run_at", "chain", "parent", "day")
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
    Path(root).mkdir(parents=True, exist_ok=True)
    (Path(root) / PAUSE_FILE).write_text("cuse schedule resume removes this file", encoding="utf-8")


def resume(root) -> None:
    (Path(root) / PAUSE_FILE).unlink(missing_ok=True)


# ---- the file -------------------------------------------------------------------------------------

def load(root) -> list[dict]:
    """Every schedule in the file, in order ([] when there is none)."""
    p = path(root)
    if not p.is_file():
        return []
    data = tomllib.loads(p.read_text(encoding="utf-8"))
    return [dict(s) for s in data.get("schedule") or [] if isinstance(s, dict)]


def get(root, sid: str) -> dict:
    for s in load(root):
        if s.get("id") == sid:
            return s
    raise ScheduleError(f"There is no schedule {sid}.")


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


def save(root, schedules: list[dict]) -> None:
    p = path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".toml.tmp")
    tmp.write_text(dumps(schedules), encoding="utf-8")
    os.replace(tmp, p)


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
            run_at = dt.datetime.fromisoformat(str(s.get("run_at"))).replace(second=0, microsecond=0)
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
    if every == "once":
        out["run_at"] = run_at
        out["chain"] = int(s.get("chain") or 0)
        out["parent"] = s.get("parent") or None
    return out


def add(root, goal: str, *, every: str = "day", at: str | None = None, mode: str = "ask",
        workdir=None, toolsets=None, active_from=None, active_to=None,
        skip_on_battery: bool = False, enabled: bool = True, run_at=None, day=None,
        system: bool = True) -> str:
    """Store a schedule and make its system task; returns its id. The task first: no entry without it.
    `run_at` (local ISO time) with every="once"; `day` (mon..sun) with every="week"."""
    s = validate({"goal": goal, "every": every, "at": at, "mode": mode, "workdir": workdir,
                  "toolsets": toolsets, "active_from": active_from, "active_to": active_to,
                  "skip_on_battery": skip_on_battery, "enabled": enabled, "run_at": run_at, "day": day})
    existing = load(root)
    taken = {x.get("id") for x in existing}
    s["id"] = next(i for i in (secrets.token_hex(3) for _ in range(100)) if i not in taken)
    if system:
        install(s)
    save(root, existing + [s])
    return s["id"]


def add_next(root, parent_id: str, goal: str, run_at: dt.datetime, *, system: bool = True) -> str:
    """The next run a scheduled run sets for itself: a one-time entry that carries exactly the
    parent's mode, working folder, tool sets, active hours and battery rule (never more), and the
    chain count + 1. Refused past MAX_CHAIN self-set runs, or while paused."""
    if paused(root):
        raise ScheduleError("Scheduled runs are paused (cuse schedule resume), so no next run is set.")
    parent = get(root, parent_id)
    chain = int(parent.get("chain") or 0) + 1
    if chain > limits.get(None, "schedule.max_chain"):
        raise ScheduleError(f"A chain stops after {limits.get(None, 'schedule.max_chain')} self-set runs.")
    s = validate({"goal": goal, "every": "once", "run_at": run_at.isoformat(), "mode": parent.get("mode"),
                  "workdir": parent.get("workdir"), "toolsets": parent.get("toolsets"),
                  "active_from": parent.get("active_from"), "active_to": parent.get("active_to"),
                  "skip_on_battery": parent.get("skip_on_battery"), "chain": chain, "parent": parent_id})
    existing = load(root)
    taken = {x.get("id") for x in existing}
    s["id"] = next(i for i in (secrets.token_hex(3) for _ in range(100)) if i not in taken)
    if system:
        install(s)
    save(root, existing + [s])
    return s["id"]


def remove(root, sid: str, *, system: bool = True) -> None:
    """Delete the schedule and exactly its own system task."""
    schedules = load(root)
    if not any(s.get("id") == sid for s in schedules):
        raise ScheduleError(f"There is no schedule {sid}.")
    if system and ID.match(sid):
        uninstall(sid)
    save(root, [s for s in schedules if s.get("id") != sid])


EDITABLE = ("goal", "every", "at", "mode", "workdir", "toolsets", "active_from", "active_to",
            "skip_on_battery", "enabled", "run_at", "day")


def update(root, sid: str, fields: dict, *, system: bool = True) -> dict:
    """Change a schedule in place (the app's Edit): the same checks as add, the id kept, its system
    task replaced. Fields not given keep their value; a one-time run keeps its chain and parent."""
    schedules = load(root)
    for i, old in enumerate(schedules):
        if old.get("id") == sid:
            merged = {**old, **{k: v for k, v in fields.items() if k in EDITABLE}}
            if merged.get("every") != "once":
                merged.pop("run_at", None)
            s = validate(merged)
            s["id"] = sid
            if system and ID.match(sid):
                install(s)          # /f and the unit files replace the old task of the same name
            schedules[i] = s
            save(root, schedules)
            return s
    raise ScheduleError(f"There is no schedule {sid}.")


def next_run(s: dict, now: dt.datetime | None = None) -> str | None:
    """The next time the system task starts this schedule (local, minutes), or None when it is off
    or a one-time run is past. Active hours are left to the run itself (it skips outside them)."""
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    if s.get("enabled") is False:
        return None
    every = s.get("every") or "day"
    if every == "once":
        try:
            t = dt.datetime.fromisoformat(str(s.get("run_at")))
        except ValueError:
            return None
        return t.isoformat(timespec="minutes") if t > now else None
    if every == "hour":
        return (now.replace(minute=0) + dt.timedelta(hours=1)).isoformat(timespec="minutes")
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
    schedules = load(root)
    for s in schedules:
        if s.get("id") == sid:
            s["enabled"] = bool(on)
            save(root, schedules)
            return
    raise ScheduleError(f"There is no schedule {sid}.")


def when(s: dict) -> str:
    if s.get("every") == "once":
        return f"once, {str(s.get('run_at', '')).replace('T', ' ')}"
    text = {"day": "every day", "weekday": "weekdays", "week": "weekly", "hour": "every hour"}[s.get("every", "day")]
    if s.get("every") == "week":
        text = "every " + {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
                           "fri": "Friday", "sat": "Saturday", "sun": "Sunday"}.get(s.get("day") or "mon", "Monday")
    text += f" at {s['at']}" if s.get("at") else ""
    if s.get("active_from"):
        text += f", {s['active_from']}-{s['active_to']}"
    return text


# ---- the system task --------------------------------------------------------------------------------

def launcher() -> list[str]:
    """How the system task starts cuse: this Python with `-m cuse` (pythonw on Windows when there,
    so no console window opens). The frozen app's exe is the app server, not the CLI: refused."""
    if getattr(sys, "frozen", False):
        # The installed server exe takes `run-scheduled <id>` itself (packaging/server_entry.py).
        return [str(Path(sys.executable))]
    exe = Path(sys.executable)
    if os.name == "nt" and exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").is_file():
        exe = exe.parent / "pythonw.exe"
    return [str(exe), "-m", "cuse"]


def command(sid: str) -> str:
    """The command line the task runs: `"<python>" -m cuse run-scheduled <id>`."""
    if not ID.match(sid):
        raise ScheduleError(f"{sid} is not a schedule id.")
    exe, *rest = launcher()
    return " ".join([f'"{exe}"', *rest, "run-scheduled", sid])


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
        d = dt.datetime.fromisoformat(s["run_at"])
        return ["schtasks", "/create", "/tn", f"cuse-{s['id']}", "/sc", "ONCE", "/sd", format_short_date(d.date(), short_date_format()),
                "/st", s["at"], "/tr", cmd, "/f"]
    sc = {"day": ["/sc", "DAILY"], "weekday": ["/sc", "WEEKLY", "/d", "MON,TUE,WED,THU,FRI"],
          "week": ["/sc", "WEEKLY", "/d", (s.get("day") or "mon").upper()], "hour": ["/sc", "HOURLY", "/mo", "1"]}[s["every"]]
    st = ["/st", s["at"]] if s.get("at") else []
    return ["schtasks", "/create", "/tn", f"cuse-{s['id']}", *sc, *st, "/tr", cmd, "/f"]


def windows_delete(sid: str) -> list[str]:
    return ["schtasks", "/delete", "/tn", f"cuse-{sid}", "/f"]


def on_calendar(s: dict) -> str:
    if s["every"] == "once":
        return dt.datetime.fromisoformat(s["run_at"]).strftime("%Y-%m-%d %H:%M:00")
    if s["every"] == "hour":
        return "hourly"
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
        d = dt.datetime.fromisoformat(s["run_at"])
        spec = f"{d.minute} {d.hour} {d.day} {d.month} *"
    elif s["every"] == "hour":
        spec = "0 * * * *"
    else:
        h, m = (int(x) for x in s["at"].split(":"))
        spec = f"{m} {h} * * " + {"day": "*", "weekday": "1-5", "week": str((DAYS.index(s.get("day") or "mon") + 1) % 7)}[s["every"]]
    return f"{spec} {cmd} # cuse-{s['id']}"


def _run(args: list[str], input: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=input, capture_output=True, text=True, timeout=60)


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
    return r.stdout.splitlines() if r.returncode == 0 else []


def install(s: dict) -> None:
    """Make (or replace) the system task of schedule `s`."""
    cmd = command(s["id"])
    if os.name == "nt":
        r = _run(windows_create(s, cmd))
        if r.returncode != 0:
            raise ScheduleError(f"Task Scheduler refused the task: {(r.stderr or r.stdout).strip()}")
    elif _systemd():
        d = _units_dir()
        d.mkdir(parents=True, exist_ok=True)
        for name, text in systemd_units(s, cmd).items():
            (d / name).write_text(text, encoding="utf-8")
        _run(["systemctl", "--user", "daemon-reload"])
        r = _run(["systemctl", "--user", "enable", "--now", f"cuse-{s['id']}.timer"])
        if r.returncode != 0:
            raise ScheduleError(f"systemd refused the timer: {(r.stderr or r.stdout).strip()}")
    else:
        if not shutil.which("crontab"):
            raise ScheduleError("Neither systemd --user nor crontab is available to run schedules.")
        lines = [ln for ln in _crontab() if not ln.endswith(f"# cuse-{s['id']}")] + [cron_line(s, cmd)]
        r = _run(["crontab", "-"], input="\n".join(lines) + "\n")
        if r.returncode != 0:
            raise ScheduleError(f"crontab refused the line: {(r.stderr or r.stdout).strip()}")


def uninstall(sid: str) -> None:
    """Delete exactly the system task named for this id; nothing else."""
    if not ID.match(sid):
        raise ScheduleError(f"{sid} is not a schedule id.")
    name = f"cuse-{sid}"
    if os.name == "nt":
        _run(windows_delete(sid))
        return
    d = _units_dir()
    if (d / f"{name}.timer").exists():
        _run(["systemctl", "--user", "disable", "--now", f"{name}.timer"])
        for suffix in (".timer", ".service"):
            (d / f"{name}{suffix}").unlink(missing_ok=True)
        _run(["systemctl", "--user", "daemon-reload"])
    if shutil.which("crontab"):
        lines = _crontab()
        keep = [ln for ln in lines if not ln.endswith(f"# {name}")]
        if keep != lines:
            _run(["crontab", "-"], input="\n".join(keep) + ("\n" if keep else ""))


def installed() -> set[str]:
    """The ids whose system task exists (only names `cuse-<id>` this code makes)."""
    found: set[str] = set()
    if os.name == "nt":
        r = _run(["schtasks", "/query", "/fo", "csv", "/nh"])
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
                  runner=None) -> int:
    """`cuse run-scheduled <id>`: skip (and say why in the log) or run the goal unattended.
    `runner(goal, cfg, session, workdir, approver)` replaces loop.run in tests."""
    root = Path(root)
    try:
        s = get(root, sid)
    except (ScheduleError, OSError, ValueError) as e:
        log(root, f"{sid} not run: {e}")
        return 2
    if s.get("mode") == "goal":
        log(root, f"{sid} not run: the file asks for goal mode, which schedules may not use")
        return 2
    reason = why_skip(root, s, now or dt.datetime.now(), battery)
    if reason:
        log(root, f"{sid} skipped: {reason}")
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
                remove(root, sid)
            except (ScheduleError, OSError):
                pass


def _run_goal(root: Path, s: dict, runner) -> int:
    from . import config as config_module
    from .approve import DenyApprover
    from .session import Session
    workdir = Path(s.get("workdir") or root).resolve()
    if not workdir.is_dir():
        log(root, f"{s['id']} not run: the working folder {workdir} is not there")
        return 2
    base = config_module.load().mode
    cfg = config_module.load(workdir=workdir)
    mode = s.get("mode") or "ask"
    if cfg.mode != base and cfg.mode in SCHEDULE_MODES:     # the project file narrowed it: keep the stricter
        mode = min(mode, cfg.mode, key=config_module.MODES.index)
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
            if runner is None:
                from . import loop
                outcome = loop.run(s["goal"], config=cfg, approver=DenyApprover(), session=session,
                                   state={"ask_user": lambda q: "", "scheduled": s["id"], "schedule_root": str(root)},
                                   workdir=workdir)
            else:
                outcome = runner(s["goal"], cfg, session, workdir, DenyApprover())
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
            for line in reversed(f.read_text(encoding="utf-8").splitlines()):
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
        for line in f.read_text(encoding="utf-8").splitlines():
            out.append(json.loads(line))
    except (OSError, ValueError):
        pass
    return out
