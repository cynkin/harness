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
