"""Scheduler transactions. No test creates or removes an operating-system task."""
import datetime as dt
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from cuse import schedule


def test_synchronized_additions_survive(tmp_path, monkeypatch):
    # Audit regression: the old read before locking let two writers use the same snapshot.
    original = schedule.load
    barrier = Barrier(2)

    def competing_load(root):
        result = original(root)
        barrier.wait(5)
        return result

    monkeypatch.setattr(schedule, "load", competing_load)
    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(lambda goal: schedule.add(tmp_path, goal, every="hour", system=False),
                            ["one", "two"]))
    assert len(set(ids)) == 2
    assert {s["id"] for s in original(tmp_path)} == set(ids)


def _write_series(root, worker):
    return [schedule.add(root, f"job {worker} {i}", every="hour", system=False) for i in range(5)]


def test_processes_keep_each_others_changes(tmp_path):
    with ProcessPoolExecutor(3) as pool:
        ids = [sid for batch in pool.map(_write_series, [tmp_path] * 3, range(3)) for sid in batch]
    assert len(set(ids)) == 15
    assert {s["id"] for s in schedule.load(tmp_path)} == set(ids)


def test_pause_and_changes_during_next_run(tmp_path):
    parent = schedule.add(tmp_path, "parent", every="hour", mode="plan", system=False)
    other = schedule.add(tmp_path, "remove", every="hour", system=False)
    start = Barrier(6)

    def change(f, *args, **kwargs):
        start.wait(5)
        return f(tmp_path, *args, **kwargs)

    with ThreadPoolExecutor(6) as pool:
        child = pool.submit(change, schedule.add_next, parent, "later", dt.datetime(2030, 1, 3), system=False)
        jobs = [
            pool.submit(change, schedule.set_enabled, parent, False),
            pool.submit(change, schedule.update, parent, {"goal": "changed"}, system=False),
            pool.submit(change, schedule.update, parent, {"skip_on_battery": True}, system=False),
            pool.submit(change, schedule.add, "also", every="hour", system=False),
            pool.submit(change, schedule.remove, other, system=False),
        ]
        for job in jobs:
            job.result()
    row = schedule.get(tmp_path, parent)
    assert row["goal"] == "changed" and row["skip_on_battery"] and not row["enabled"]
    assert schedule.get(tmp_path, child.result())["mode"] == "plan"
    assert {s["goal"] for s in schedule.load(tmp_path)} == {"changed", "later", "also"}
    schedule.pause(tmp_path)
    with pytest.raises(schedule.ScheduleError, match="paused"):
        schedule.add_next(tmp_path, parent, "too late", dt.datetime(2030, 1, 4), system=False)


@pytest.fixture
def registrations(monkeypatch):
    table = {}
    monkeypatch.setattr(schedule, "install", lambda row: table.update({row["id"]: dict(row)}))
    monkeypatch.setattr(schedule, "uninstall", lambda sid: table.pop(sid, None))
    monkeypatch.setattr(schedule, "installed", lambda: set(table))
    monkeypatch.setattr(schedule, "_run", lambda *a, **k: pytest.fail("real registration command"))
    return table


@pytest.mark.parametrize("change", ["add", "update", "remove"])
def test_failed_publish_restores_system_task(tmp_path, monkeypatch, registrations, change):
    sid = schedule.add(tmp_path, "kept", at="09:00")
    publish = schedule.write_bytes
    before = schedule.load(tmp_path)
    failed = False

    def fail_once(path, data):
        nonlocal failed
        if not failed and (len(registrations) != 1 or registrations[sid]["at"] != "09:00"):
            failed = True
            raise OSError("disk busy")
        publish(path, data)

    monkeypatch.setattr(schedule, "write_bytes", fail_once)
    with pytest.raises((OSError, schedule.ScheduleError), match="disk busy"):
        if change == "add":
            schedule.add(tmp_path, "lost", at="10:00")
        elif change == "update":
            schedule.update(tmp_path, sid, {"at": "10:00"})
        else:
            schedule.remove(tmp_path, sid)
    assert failed and schedule.load(tmp_path) == before
    assert list(registrations) == [sid] and registrations[sid]["at"] == "09:00"


def test_lost_registration_ack_and_failed_rollback_recover_on_restart(tmp_path, monkeypatch, registrations):
    sid = schedule.add(tmp_path, "kept", at="09:00")
    install = schedule.install

    def fail(row):
        if row["at"] == "10:00":
            install(row)
            raise OSError("lost ack")
        raise OSError("offline")

    monkeypatch.setattr(schedule, "install", fail)
    with pytest.raises(schedule.ScheduleError, match="recover"):
        schedule.update(tmp_path, sid, {"at": "10:00"})
    assert registrations[sid]["at"] == "10:00"
    assert schedule.get(tmp_path, sid)["at"] == "09:00"
    monkeypatch.setattr(schedule, "install", install)
    schedule.add(tmp_path, "other", at="11:00")
    assert registrations[sid]["at"] == "09:00"
    assert len(registrations) == 2


def _crash(root, sid, edge):
    if edge == "registration":
        schedule.install = lambda row: os._exit(17)
        schedule.update(root, sid, {"at": "11:00"})
    else:
        schedule._run_goal = lambda *a: os._exit(17)
        schedule.run_scheduled(root, sid, now=dt.datetime(2030, 1, 2, 9), battery=False)


@pytest.mark.parametrize("edge", ["registration", "dispatch"])
def test_real_process_death_releases_lock_without_replaying(tmp_path, monkeypatch, registrations, edge):
    from multiprocessing import get_context
    sid = schedule.add(tmp_path, "kept", at="09:00")
    child = get_context("spawn").Process(target=_crash, args=(tmp_path, sid, edge))
    child.start()
    child.join(20)
    assert child.exitcode == 17
    if edge == "registration":
        registrations.clear()
        schedule.recover(tmp_path)
        assert registrations[sid]["at"] == "09:00"
    else:
        monkeypatch.setattr(schedule, "_run_goal", lambda *a: pytest.fail("dispatched twice"))
        assert schedule.run_scheduled(tmp_path, sid, now=dt.datetime(2030, 1, 2, 9, 1), battery=False) == 0


@pytest.mark.parametrize("every", ["hour", "day", "weekday", "week"])
def test_timers_deduplicate_local_occurrence_but_manual_runs_are_explicit(tmp_path, monkeypatch, every):
    calls = []
    monkeypatch.setattr(schedule, "_run_goal", lambda *a: calls.append(1) or 0)
    now = dt.datetime(2030, 1, 7, 9, 30)  # Monday
    sid = schedule.add(tmp_path, "job", at="09:30", every=every, starts=now.isoformat(), system=False)
    for when in (now - dt.timedelta(seconds=1), now.astimezone(dt.timezone.utc), now + dt.timedelta(minutes=2)):
        assert schedule.run_scheduled(tmp_path, sid, now=when) == 0
    assert calls == [1]
    assert schedule.run_scheduled(tmp_path, sid, now=now, by_hand=True) == 0
    assert len(calls) == 2
    later = dt.datetime.fromisoformat(schedule.next_run(schedule.get(tmp_path, sid), now))
    assert schedule.run_scheduled(tmp_path, sid, now=later) == 0
    assert len(calls) == 3


def test_manual_timer_overlap_and_one_shot_rescheduling(tmp_path, monkeypatch, registrations):
    sid = schedule.add(tmp_path, "job", every="once", run_at="2030-02-01T09:00")
    entered, release = Event(), Event()
    calls = []

    def run(*args):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return 0

    monkeypatch.setattr(schedule, "_run_goal", run)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(schedule.run_scheduled, tmp_path, sid, now=dt.datetime(2030, 2, 1, 9))
        try:
            assert entered.wait(5)
            assert schedule.run_scheduled(tmp_path, sid, by_hand=True) == 0
            schedule.update(tmp_path, sid, {"run_at": "2030-02-02T10:30"})
        finally:
            release.set()
        assert first.result() == 0
    assert calls == [1]
    assert schedule.get(tmp_path, sid)["run_at"] == registrations[sid]["run_at"] == "2030-02-02T10:30"


def test_os_ack_is_insufficient_without_registered_task(monkeypatch, tmp_path):
    # Exercise the real adapter, with all native commands replaced.
    monkeypatch.setattr(schedule, "_systemd", lambda: False)
    monkeypatch.setattr(schedule.shutil, "which", lambda name: name)
    monkeypatch.setattr(schedule, "_run", lambda *a, **kw: SimpleNamespace(stdout="", stderr="", returncode=0))
    with pytest.raises(schedule.ScheduleError):
        schedule.install({"id": "cafefe", "every": "day", "at": "13:00"})



def test_matching_task_needs_the_right_command_and_time():
    from cuse.schedule_checks import windows_task_matches
    xml = r"""<?xml version="1.0" encoding="UTF-16"?>
    <Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
      <Triggers><CalendarTrigger><StartBoundary>2030-01-07T09:00:00</StartBoundary>
        <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
      </CalendarTrigger></Triggers>
      <Actions><Exec><Command>C:\Program Files\pythonw.exe</Command>
      <Arguments>start.py run-scheduled abc123</Arguments></Exec></Actions>
    </Task>"""
    command = r'"C:\Program Files\pythonw.exe" start.py run-scheduled abc123'
    row = {"id": "abc123", "every": "day", "at": "09:00"}
    assert windows_task_matches(row, command, xml.encode("utf-16"))
    assert windows_task_matches(row, command, xml)
    assert not windows_task_matches(row, command, xml.replace("09:00", "08:00"))
    assert not windows_task_matches(row, command, xml.replace("abc123", "def456"))
    assert not windows_task_matches(row, command, xml.replace("pythonw", "other"))
    assert not windows_task_matches(row, command, xml[:88])


def test_crontab_access_failure_cannot_be_mistaken_for_an_empty_table(monkeypatch):
    failure = SimpleNamespace(returncode=1, stdout="", stderr="permission denied")
    monkeypatch.setattr(schedule, "_run", lambda *a, **kw: failure)
    with pytest.raises(schedule.ScheduleError):
        schedule._crontab()


def test_late_publication_error_does_not_undo_a_committed_registration(tmp_path, monkeypatch, registrations):
    publish = schedule.write_bytes

    def lost_ack(path, data):
        publish(path, data)
        if registrations:
            raise OSError("late error")

    monkeypatch.setattr(schedule, "write_bytes", lost_ack)
    sid = schedule.add(tmp_path, "kept", at="09:00")
    assert schedule.get(tmp_path, sid)["at"] == registrations[sid]["at"] == "09:00"



def test_a_year_early_cron_one_shot_cannot_consume_a_future_job(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(schedule, "_run_goal", lambda *a: calls.append(1) or 0)
    due = dt.datetime(2030, 4, 9, 8, 15)
    sid = schedule.add(tmp_path, "future", every="once", run_at=due.astimezone(dt.timezone.utc), system=False)
    assert schedule.run_scheduled(tmp_path, sid, now=due.replace(year=2029)) == 0
    assert not calls and schedule.get(tmp_path, sid)["run_at"] == "2030-04-09T08:15"
    assert schedule.run_scheduled(tmp_path, sid, now=due) == 0
    assert calls == [1] and schedule.load(tmp_path) == []


def test_no_run_if_reservation_cannot_be_saved(tmp_path, monkeypatch):
    sid = schedule.add(tmp_path, "job", at="09:00", system=False)
    monkeypatch.setattr(schedule, "_run_goal", lambda *a: pytest.fail("unreserved dispatch"))

    def fail(*a):
        raise OSError("publication blocked")

    monkeypatch.setattr(schedule, "write_bytes", fail)
    assert schedule.run_scheduled(tmp_path, sid) == 2
    assert "last_started" not in schedule.get(tmp_path, sid)


def test_read_retries_only_if_an_atomic_replacement_was_busy(tmp_path, monkeypatch):
    sid = schedule.add(tmp_path, "job", at="09:00", system=False)
    read = schedule._read
    attempts = []

    def interrupted(root):
        attempts.append(1)
        if len(attempts) == 1:
            raise PermissionError("Windows replacement in progress")
        return read(root)

    monkeypatch.setattr(schedule, "_read", interrupted)
    assert schedule.get(tmp_path, sid)["goal"] == "job" and len(attempts) == 2


@pytest.mark.parametrize("systemd", [True, False])
def test_linux_registration_and_removal_use_only_the_own_entry(tmp_path, monkeypatch, systemd):
    table = ["0 9 * * * another-command # mine"]
    calls = []
    monkeypatch.setattr(schedule, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(schedule, "_systemd", lambda: systemd)
    monkeypatch.setattr(schedule, "_units_dir", lambda: tmp_path)
    monkeypatch.setattr(schedule.shutil, "which", lambda command: command)

    def command(argv, input=None):
        calls.append(argv)
        if argv == ["crontab", "-"]:
            table[:] = input.splitlines()
        return SimpleNamespace(returncode=0, stderr="", stdout="\n".join(table))

    monkeypatch.setattr(schedule, "_run", command)
    row = {"id": "abc123", "every": "weekday", "at": "11:30"}
    schedule.install(row)
    if systemd:
        assert ["systemctl", "--user", "is-active", "cuse-abc123.timer"] in calls
        assert "11:30" in (tmp_path / "cuse-abc123.timer").read_text()
    else:
        assert table[-1].endswith(" # cuse-abc123")
    assert schedule.installed() == {"abc123"}
    schedule.uninstall(row["id"])
    assert table == ["0 9 * * * another-command # mine"] and not schedule.installed()


def test_failed_windows_delete_preserves_the_store(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(schedule, "install", lambda row: None)
    sid = schedule.add(tmp_path, "do not lose", at="09:00")

    def command(args):
        return SimpleNamespace(returncode=int("/delete" in args), stderr="failed", stdout=f'"\\cuse-{sid}","future"')

    monkeypatch.setattr(schedule, "_run", command)
    with pytest.raises(schedule.ScheduleError, match="still has"):
        schedule.remove(tmp_path, sid)
    assert schedule.get(tmp_path, sid)["goal"] == "do not lose"



@pytest.mark.parametrize("every, trigger, details", [
    ("once", "TimeTrigger", ""),
    ("hour", "TimeTrigger", "<Repetition><Interval>PT1H</Interval></Repetition>"),
    ("week", "CalendarTrigger", "<ScheduleByWeek><DaysOfWeek><Monday/></DaysOfWeek></ScheduleByWeek>"),
    ("weekday", "CalendarTrigger", "<ScheduleByWeek><DaysOfWeek><Monday/><Tuesday/><Wednesday/>"
                                   "<Thursday/><Friday/></DaysOfWeek></ScheduleByWeek>"),
])
def test_windows_registered_dates_and_local_start_must_match(monkeypatch, every, trigger, details):
    from cuse.schedule_checks import windows_task_matches

    monkeypatch.setattr(schedule, "short_date_format", lambda: "dd-MM-yyyy")
    picked = dt.datetime(2030, 1, 7, 13, 45)
    utc = picked.astimezone(dt.timezone.utc).isoformat()
    row = schedule.validate(dict(id="abc123", goal="job", every=every, run_at=utc, starts=utc, at="13:45"))
    command = '"pythonw.exe" run-scheduled abc123'
    args = schedule.windows_create(row, command)
    assert args[args.index("/sd") + 1] == "07-01-2030" and args[args.index("/st") + 1] == "13:45"
    xml = (f"<Task><Triggers><{trigger}><StartBoundary>{picked.isoformat()}</StartBoundary>"
           f"{details}</{trigger}></Triggers>"
           "<Actions><Exec><Command>pythonw.exe</Command><Arguments>run-scheduled abc123</Arguments>"
           "</Exec></Actions></Task>")
    assert windows_task_matches(row, command, xml)
    assert not windows_task_matches(row, command, xml.replace("2030-01-07", "2030-07-01"))
    assert not windows_task_matches(row, command, xml.replace("13:45", "14:45"))


def test_disabled_registration_trigger_cannot_count_as_verified():
    from cuse.schedule_checks import windows_task_matches

    row = {"id": "abc123", "every": "day", "at": "09:00"}
    xml = ("<Task><Triggers><CalendarTrigger><StartBoundary>2030-01-07T09:00:00</StartBoundary>"
           "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay><Enabled>false</Enabled>"
           "</CalendarTrigger></Triggers><Actions><Exec><Command>pythonw.exe</Command>"
           "<Arguments>run-scheduled abc123</Arguments></Exec></Actions></Task>")
    assert not windows_task_matches(row, '"pythonw.exe" run-scheduled abc123', xml)
