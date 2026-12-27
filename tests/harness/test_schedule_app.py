"""In-app scheduling (docs/designs/scheduled-app.md): weekly days, edit in place, the next start,
and the app's routes. No real system task is made here."""
import datetime as dt

import pytest

from cuse import schedule
from cuse.app import phone_router
from cuse.app import server as server_module
from tests.harness.test_app_server import make  # noqa: F401


def test_weekly_names_its_day_everywhere(tmp_path):
    sid = schedule.add(tmp_path, "tidy", every="week", at="09:30", day="Thu", workdir=tmp_path, system=False)
    s = schedule.get(tmp_path, sid)
    assert s["day"] == "thu" and schedule.when(s) == "every Thursday at 09:30"
    assert schedule.windows_create(s, "x")[4:8] == ["/sc", "WEEKLY", "/d", "THU"]
    assert schedule.on_calendar(s) == "Thu *-*-* 09:30:00"
    assert schedule.cron_line(s, "x").startswith("30 9 * * 4 ")
    assert schedule.cron_line({**s, "day": "sun"}, "x").startswith("30 9 * * 0 ")
    with pytest.raises(schedule.ScheduleError):
        schedule.add(tmp_path, "tidy", every="week", at="09:30", day="xyz", system=False)


def test_once_from_the_app(tmp_path):
    sid = schedule.add(tmp_path, "remind", every="once", run_at="2030-01-02T07:05", workdir=tmp_path, system=False)
    s = schedule.get(tmp_path, sid)
    assert s["run_at"] == "2030-01-02T07:05" and s["at"] == "07:05"


def test_update_keeps_the_id_and_checks_again(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(schedule, "install", made.append)
    sid = schedule.add(tmp_path, "a", every="day", at="08:00", workdir=tmp_path)
    s = schedule.update(tmp_path, sid, {"goal": "b", "every": "weekday", "at": "07:00", "id": "ffffff"})
    assert s["id"] == sid and s["goal"] == "b" and s["every"] == "weekday"
    assert [x["id"] for x in made] == [sid, sid]                       # the task replaced, same name
    with pytest.raises(schedule.ScheduleError):
        schedule.update(tmp_path, sid, {"mode": "goal"})
    assert schedule.get(tmp_path, sid)["goal"] == "b"                  # a refused edit changes nothing
    with pytest.raises(schedule.ScheduleError):
        schedule.update(tmp_path, "000000", {"goal": "c"})


def test_a_repeating_schedule_waits_for_the_day_that_was_picked(tmp_path):
    sid = schedule.add(tmp_path, "tidy", every="day", at="08:00", starts="2027-01-10T08:00", workdir=tmp_path, system=False)
    s = schedule.get(tmp_path, sid)
    assert s["starts"] == "2027-01-10T08:00"
    now = dt.datetime(2026, 12, 25, 7, 0)
    assert schedule.next_run(s, now) == "2027-01-10T08:00"
    assert schedule.next_run(s, dt.datetime(2027, 1, 10, 8, 0)) == "2027-01-11T08:00"
    # a Saturday picked for weekdays: the Monday after it
    assert schedule.next_run({"every": "weekday", "at": "08:00", "starts": "2027-01-09T08:00"}, now) == "2027-01-11T08:00"


def test_every_hour_keeps_the_minute_that_was_picked(tmp_path):
    sid = schedule.add(tmp_path, "look", every="hour", starts="2026-12-26T14:30", workdir=tmp_path, system=False)
    s = schedule.get(tmp_path, sid)
    assert schedule.next_run(s, dt.datetime(2026, 12, 25, 7, 0)) == "2026-12-26T14:30"
    assert schedule.next_run(s, dt.datetime(2026, 12, 26, 14, 30)) == "2026-12-26T15:30"
    assert schedule.next_run(s, dt.datetime(2026, 12, 26, 15, 10)) == "2026-12-26T15:30"
    assert schedule.when(s) == "every hour at :30"
    assert schedule.on_calendar(s) == "*-*-* *:30:00"
    assert schedule.cron_line(s, "x").startswith("30 * * * * ")


def test_windows_is_told_the_start_day(monkeypatch):
    monkeypatch.setattr(schedule, "short_date_format", lambda: "dd-MM-yyyy")
    s = {"id": "abc123", "every": "day", "at": "08:00", "starts": "2027-01-10T08:00"}
    assert schedule.windows_create(s, "x")[4:10] == ["/sc", "DAILY", "/sd", "10-01-2027", "/st", "08:00"]
    s = {"id": "abc123", "every": "hour", "at": None, "starts": "2027-01-10T14:30"}
    assert schedule.windows_create(s, "x")[4:12] == ["/sc", "HOURLY", "/mo", "1", "/sd", "10-01-2027", "/st", "14:30"]


def test_a_timer_that_fires_before_the_start_day_does_nothing(tmp_path):
    """systemd and cron cannot hold a start day, so the run itself waits, without a line per day."""
    sid = schedule.add(tmp_path, "x", every="day", at="08:00", starts="2027-01-10T08:00", workdir=tmp_path, system=False)
    ran = []
    assert schedule.run_scheduled(tmp_path, sid, now=dt.datetime(2027, 1, 9, 8, 0), battery=False,
                                  runner=lambda *a, **k: ran.append(1)) == 0
    assert not ran and not (tmp_path / "runs" / "schedule.log").exists()
    s = schedule.get(tmp_path, sid)
    assert schedule.not_started(s, dt.datetime(2027, 1, 9, 8, 0))
    assert not schedule.not_started(s, dt.datetime(2027, 1, 10, 7, 59, 59))     # a timer a moment early still runs
    assert not schedule.not_started({"every": "day", "at": "08:00"}, dt.datetime(2020, 1, 1))


def test_a_start_that_is_not_a_time_is_refused_and_once_drops_it(tmp_path):
    with pytest.raises(schedule.ScheduleError):
        schedule.add(tmp_path, "x", every="day", at="08:00", starts="soon", workdir=tmp_path, system=False)
    sid = schedule.add(tmp_path, "x", every="day", at="08:00", starts="2027-01-10T08:00", workdir=tmp_path, system=False)
    s = schedule.update(tmp_path, sid, {"every": "once", "run_at": "2027-01-12T09:00"}, system=False)
    assert "starts" not in s and s["run_at"] == "2027-01-12T09:00"


def test_the_task_starts_the_checkout_that_made_it(tmp_path):
    """Windows starts a task in another folder, where `-m cuse` can find another checkout (issue 118)."""
    import subprocess
    import sys
    from pathlib import Path
    entry = schedule.launcher()[1]
    code = ("import runpy, sys; sys.argv = [sys.argv[1], 'schedule', 'no-such-action']\n"
            "try: runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit: pass\n"
            "print(sys.modules['cuse'].__file__)")
    out = subprocess.run([sys.executable, "-c", code, entry], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert Path(out.stdout.strip().splitlines()[-1]) == Path(schedule.__file__).parent / "__init__.py"


def test_a_checkout_path_with_a_space_is_quoted(monkeypatch):
    monkeypatch.setattr(schedule, "launcher", lambda: ["C:/py/pythonw.exe", "C:/my code/cuse/start.py"])
    assert schedule.command("abc123") == '"C:/py/pythonw.exe" "C:/my code/cuse/start.py" run-scheduled abc123'


def test_next_run():
    now = dt.datetime(2026, 12, 7, 10, 0)                              # a Monday
    assert schedule.next_run({"every": "day", "at": "08:00"}, now) == "2026-12-08T08:00"
    assert schedule.next_run({"every": "day", "at": "11:00"}, now) == "2026-12-07T11:00"
    assert schedule.next_run({"every": "weekday", "at": "08:00"}, dt.datetime(2026, 12, 11, 9)) == "2026-12-14T08:00"
    assert schedule.next_run({"every": "week", "day": "wed", "at": "08:00"}, now) == "2026-12-09T08:00"
    assert schedule.next_run({"every": "hour"}, now) == "2026-12-07T11:00"
    assert schedule.next_run({"every": "once", "run_at": "2026-12-01T08:00"}, now) is None
    assert schedule.next_run({"every": "day", "at": "08:00", "enabled": False}, now) is None


def test_the_routes(make, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server_module, "SCHEDULE_SYSTEM", False)
    c = make()
    status, body, _ = c.call("POST", "/api/schedules", {"goal": "check the news", "every": "week", "day": "fri",
                                                        "at": "09:00", "mode": "plan"})
    assert status == 201
    sid = body["id"]
    row = c.call("GET", "/api/schedules")[1][0]
    assert row["id"] == sid and row["when"] == "every Friday at 09:00" and row["next"] and row["last"] is None
    assert row["workdir"].endswith("work")                             # the app's folder by default
    status, err, _ = c.call("POST", "/api/schedules", {"goal": "x", "mode": "goal", "at": "08:00"})
    assert status == 400 and "goal mode" in err["error"]
    assert c.call("PUT", f"/api/schedules/{sid}", {"at": "10:15"})[1]["at"] == "10:15"
    assert c.call("POST", f"/api/schedules/{sid}/enabled", {"on": False})[0] == 200
    assert c.call("GET", "/api/schedules")[1][0]["next"] is None
    assert c.call("PUT", "/api/schedule-pause", {"paused": True})[1] == {"paused": True}
    assert c.call("GET", "/api/schedule-pause")[1] == {"paused": True}
    assert c.call("PUT", "/api/schedule-pause", {"paused": False})[1] == {"paused": False}
    assert c.call("DELETE", f"/api/schedules/{sid}")[1] == {"ok": True}
    assert c.call("DELETE", f"/api/schedules/{sid}")[0] == 404
    assert c.call("GET", "/api/schedules")[1] == []


def test_a_phone_only_reads_schedules():
    assert phone_router.CLASSES[("GET", "/api/schedules")] == phone_router.OPEN
    for key in (("POST", "/api/schedules"), ("PUT", "/api/schedules/{sid}"), ("DELETE", "/api/schedules/{sid}"),
                ("POST", "/api/schedules/{sid}/enabled"), ("PUT", "/api/schedule-pause")):
        assert phone_router.CLASSES[key] == phone_router.LAPTOP_ONLY
