"""Scheduled runs: the file, the system task's command lines, run-scheduled, the CLI, doctor."""
import datetime as dt
import json
from cuse.compat import tomllib
from types import SimpleNamespace

import pytest

from cuse import cli, doctor, schedule
from cuse.session import Session


@pytest.fixture
def home(tmp_path, monkeypatch):
    calls = {"install": [], "uninstall": []}
    monkeypatch.setattr(schedule, "install", lambda s: calls["install"].append(dict(s)))
    monkeypatch.setattr(schedule, "uninstall", lambda sid: calls["uninstall"].append(sid))
    monkeypatch.setattr(schedule, "installed", lambda: set())
    CALLS.clear()
    CALLS.update(calls)
    return tmp_path


CALLS: dict = {}


def test_round_trip_hard_goal(home):
    goal = 'say "hi" \\ C:\\temp\nnext line\ttab â€” naÃ¯ve æ—¥æœ¬ \x01'
    sid = schedule.add(home, goal, every="day", at="08:00", workdir=home)
    s = schedule.get(home, sid)
    assert s["goal"] == goal.strip()
    assert tomllib.loads(schedule.path(home).read_text(encoding="utf-8"))["schedule"][0]["goal"] == goal.strip()
    assert schedule.ID.match(sid) and CALLS["install"][0]["id"] == sid


def test_validation(home):
    with pytest.raises(schedule.ScheduleError, match="needs a goal"):
        schedule.add(home, "  ", at="08:00")
    with pytest.raises(schedule.ScheduleError, match="goal mode"):
        schedule.add(home, "x", at="08:00", mode="goal")
    with pytest.raises(schedule.ScheduleError, match="--at"):
        schedule.add(home, "x", every="day", at="8am")
    with pytest.raises(schedule.ScheduleError, match="--yes"):
        schedule.validate({"goal": "x", "at": "08:00", "yes": True})
    sid = schedule.add(home, "x", every="hour", at="08:00")
    assert schedule.get(home, sid).get("at") is None
    assert CALLS["install"] and not schedule.path(home).read_text().count("goal mode")


def test_remove_and_enable(home):
    a = schedule.add(home, "a", at="08:00")
    b = schedule.add(home, "b", at="09:00", toolsets=["core", "files"], active_from="09:00", active_to="17:00")
    schedule.set_enabled(home, a, False)
    assert schedule.get(home, a)["enabled"] is False
    schedule.remove(home, a)
    assert CALLS["uninstall"] == [a]
    assert [s["id"] for s in schedule.load(home)] == [b]
    assert schedule.get(home, b)["toolsets"] == ["core", "files"]
    with pytest.raises(schedule.ScheduleError):
        schedule.remove(home, a)


def test_windows_command_lines(monkeypatch):
    monkeypatch.setattr(schedule, "launcher", lambda: [r"C:\py\pythonw.exe", "-m", "cuse"])
    cmd = schedule.command("abc123")
    assert cmd == '"C:\\py\\pythonw.exe" -m cuse run-scheduled abc123'
    s = {"id": "abc123", "every": "weekday", "at": "07:30"}
    args = schedule.windows_create(s, cmd)
    assert args[:4] == ["schtasks", "/create", "/tn", "cuse-abc123"]
    assert "/d" in args and "MON,TUE,WED,THU,FRI" in args and args[args.index("/st") + 1] == "07:30"
    assert args[-1] == "/f" and not {"/ru", "/rp", "/rl", "HIGHEST", "SYSTEM"} & set(args)
    assert schedule.windows_create({"id": "abc123", "every": "hour", "at": None}, cmd)[4:8] == ["/sc", "HOURLY", "/mo", "1"]
    assert schedule.windows_delete("abc123") == ["schtasks", "/delete", "/tn", "cuse-abc123", "/f"]
    with pytest.raises(schedule.ScheduleError):
        schedule.command("../evil")


def test_linux_units_and_cron():
    s = {"id": "abc123", "every": "day", "at": "08:05"}
    units = schedule.systemd_units(s, "/usr/bin/python3 -m cuse run-scheduled abc123")
    assert "OnCalendar=*-*-* 08:05:00" in units["cuse-abc123.timer"]
    assert "ExecStart=/usr/bin/python3 -m cuse run-scheduled abc123" in units["cuse-abc123.service"]
    assert schedule.on_calendar({"every": "weekday", "at": "08:05"}) == "Mon..Fri *-*-* 08:05:00"
    assert schedule.cron_line(s, "cmd") == "5 8 * * * cmd # cuse-abc123"
    assert schedule.cron_line({"id": "abc123", "every": "hour"}, "cmd") == "0 * * * * cmd # cuse-abc123"


def test_active_hours():
    s = {"active_from": "22:00", "active_to": "06:00"}
    assert schedule.in_active_hours(s, dt.datetime(2026, 1, 1, 23, 0))
    assert not schedule.in_active_hours(s, dt.datetime(2026, 1, 1, 12, 0))
    assert schedule.in_active_hours({"active_from": "09:00", "active_to": "18:00"}, dt.datetime(2026, 1, 1, 9, 0))
    assert schedule.in_active_hours({}, dt.datetime(2026, 1, 1, 3, 0))


def _fake_runner(refuse=False):
    def run(goal, cfg, session, workdir, approver):
        run.seen = (goal, cfg.mode, list(cfg.toolsets), workdir, type(approver).__name__)
        if refuse:
            session.append("approval", tool="shell_run", kind="system", verdict="ask",
                           reason="changes system settings", answer="no", saved="", note="")
        session.append("end", status="done", answer="wrote it", steps=1)
        return SimpleNamespace(status="done", answer="wrote it")
    return run


def test_run_scheduled_runs_and_marks(home):
    sid = schedule.add(home, "write today.txt", at="08:00", mode="edits", workdir=home, toolsets=["core", "files"])
    runner = _fake_runner()
    assert schedule.run_scheduled(home, sid, battery=False, runner=runner) == 0
    assert runner.seen[1:3] == ("edits", ["core", "files"]) and runner.seen[4] == "UnattendedApprover"     # unattended-asks.md: asks the owner
    root = home / "runs" / "sessions"
    (sdir,) = list(root.iterdir())
    start = json.loads((sdir / "events.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert start["scheduled"] == sid
    logtext = (home / "runs" / "schedule.log").read_text(encoding="utf-8")
    assert f"{sid} done: wrote it" in logtext
    assert schedule.last_runs(root)[sid]["status"] == "done"
    assert not (home / "runs" / f"schedule-{sid}.lock").exists()


def test_refusal_outcome_says_needs_you(home):
    sid = schedule.add(home, "change a setting", at="08:00", workdir=home)
    schedule.run_scheduled(home, sid, battery=False, runner=_fake_runner(refuse=True))
    logtext = (home / "runs" / "schedule.log").read_text(encoding="utf-8")
    assert f"{sid} needs you: refused shell_run (system: changes system settings)" in logtext


def test_skips(home):
    sid = schedule.add(home, "x", at="08:00", workdir=home, skip_on_battery=True,
                       active_from="09:00", active_to="17:00")
    ran = _fake_runner()
    noon, night = dt.datetime(2026, 1, 1, 12), dt.datetime(2026, 1, 1, 20)
    assert schedule.run_scheduled(home, sid, now=night, battery=False, runner=ran) == 0
    assert schedule.run_scheduled(home, sid, now=noon, battery=True, runner=ran) == 0
    import os, psutil
    lock = home / "runs" / f"schedule-{sid}.lock"
    lock.write_text(f"{os.getpid()} {psutil.Process().create_time()}")
    assert schedule.run_scheduled(home, sid, now=noon, battery=False, runner=ran) == 0
    lock.write_text("999999 1")                                   # a dead run's lock does not block
    schedule.set_enabled(home, sid, False)
    assert schedule.run_scheduled(home, sid, now=noon, battery=False, runner=ran) == 0
    log = (home / "runs" / "schedule.log").read_text(encoding="utf-8")
    for why in ("outside active hours", "on battery", "still going", "disabled"):
        assert why in log
    assert not hasattr(ran, "seen")


def test_goal_mode_by_hand_is_refused_and_flagged(home):
    sid = schedule.add(home, "x", at="08:00", workdir=home)
    p = schedule.path(home)
    p.write_text(p.read_text(encoding="utf-8").replace('mode = "ask"', 'mode = "goal"'), encoding="utf-8")
    assert schedule.run_scheduled(home, sid, runner=_fake_runner()) == 2
    findings = doctor.schedule_yes(SimpleNamespace(root=home))
    assert any("goal mode" in f.what for f in findings)


def test_session_new_extra(tmp_path):
    s = Session.new("g", root=tmp_path, workdir=tmp_path, scheduled="abc123")
    assert s.events()[0]["scheduled"] == "abc123"


def test_cli(home, capsys):
    assert cli.schedule_command("schedule", ["add", "do it", "--every", "day", "--at", "08:00", "--mode", "goal"], root=home) == 2
    assert "goal mode" in capsys.readouterr().out
    assert cli.schedule_command("schedule", ["add", "do it", "--at", "08:00", "--active", "09:00-18:00",
                                             "--toolsets", "core,files", "--workdir", str(home)], root=home) == 0
    sid = schedule.load(home)[0]["id"]
    assert schedule.load(home)[0]["active_to"] == "18:00"
    assert cli.schedule_command("schedule", ["list"], root=home) == 0
    out = capsys.readouterr().out
    assert sid in out and "NO TASK" in out and "not run yet" in out
    assert cli.schedule_command("schedule", ["disable", sid], root=home) == 0
    assert cli.schedule_command("schedule", ["remove", sid], root=home) == 0
    assert schedule.load(home) == []


def test_server_marks_scheduled(tmp_path):
    from cuse.app import server
    s = Session.new("g", root=tmp_path, scheduled="abc123")
    t = Session.new("h", root=tmp_path)
    rows = server._marked([{"folder": str(s.dir)}, {"folder": str(t.dir)}])
    assert [r["scheduled"] for r in rows] == ["abc123", None]


def test_the_installed_app_schedules_through_its_own_exe(monkeypatch):
    import sys
    from cuse import schedule
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\cuse\cuse-server.exe")
    assert schedule.command("abc123") == r'"C:\Program Files\cuse\cuse-server.exe" run-scheduled abc123'


def test_the_frozen_entry_routes_run_scheduled_and_the_helper():
    from pathlib import Path
    text = (Path(__file__).parents[2] / "packaging" / "server_entry.py").read_text(encoding="utf-8")
    assert '["run-scheduled"]' in text and '["--elevated-helper"]' in text
