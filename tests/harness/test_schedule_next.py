"""schedule_next: scheduled runs only, permissions copied, a chain stops at 24, pause blocks."""
import datetime as dt
from types import SimpleNamespace

import pytest

from cuse import cli, schedule
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry, tasks
from cuse.types import Context


@pytest.fixture
def home(tmp_path, monkeypatch):
    installed = []
    monkeypatch.setattr(schedule, "install", lambda s: installed.append(dict(s)))
    monkeypatch.setattr(schedule, "uninstall", lambda sid: None)
    monkeypatch.setattr(schedule, "installed", lambda: set())

    def no_schtasks(*a, **k):
        raise AssertionError("a system task command was run")
    monkeypatch.setattr(schedule, "_run", no_schtasks)
    return tmp_path, installed


def ctx_for(home, sid=None, depth=0):
    cfg = Config(root=home)
    s = Session.new("g", root=home / "runs" / "sessions", workdir=home)
    c = Context(goal="g", session=s, workdir=home, config=cfg, depth=depth)
    if sid:
        c.state.update(scheduled=sid, schedule_root=str(home))
    return c


def parent(home, **kw):
    kw.setdefault("workdir", home)
    return schedule.add(home, "daily check", at="08:00", system=False, **kw)


def test_offered_only_in_scheduled_runs(monkeypatch):
    registry.load()
    tool = registry.get("schedule_next")
    assert tool is not None and not tool.available()
    monkeypatch.setattr(schedule, "IN_SCHEDULED_RUN", True)
    assert tool.available()


def test_refused_outside_a_scheduled_run(home):
    root, _ = home
    r = tasks.schedule_next({"when": "in 5 minutes", "goal": "x"}, ctx_for(root))
    assert not r.ok and "only in a scheduled run" in r.text
    assert schedule.load(root) == []


def test_permissions_copied_not_widened(home):
    root, installed = home
    sid = parent(root, mode="plan", toolsets=["core", "files"], active_from="09:00", active_to="17:00",
                 skip_on_battery=True)
    c = ctx_for(root, sid)
    r = tasks.schedule_next({"when": "in 2 hours", "goal": "check again"}, c)
    assert r.ok, r.text
    new, old = schedule.get(root, r.data["id"]), schedule.get(root, sid)
    for k in ("mode", "workdir", "toolsets", "active_from", "active_to", "skip_on_battery"):
        assert new[k] == old[k]
    assert new["mode"] == "plan"
    assert new["every"] == "once" and new["chain"] == 1 and new["parent"] == sid and new["goal"] == "check again"
    assert installed[-1]["id"] == new["id"]
    again = tasks.schedule_next({"when": "in 3 hours", "goal": "more"}, c)
    assert not again.ok and "one call per run" in again.text


def test_when_forms():
    now = dt.datetime(2026, 11, 25, 10, 0, 30)
    assert tasks.parse_when("in 30 minutes", now) == dt.datetime(2026, 11, 25, 10, 30)
    assert tasks.parse_when("in 2 hours", now) == dt.datetime(2026, 11, 25, 12, 0)
    assert tasks.parse_when("2026-11-26T09:30", now) == dt.datetime(2026, 11, 26, 9, 30)
    for bad in ("tomorrow", "2026-11-24T09:30", "in 0 minutes"):
        with pytest.raises(ValueError):
            tasks.parse_when(bad, now)


def test_chain_stops_after_24(home):
    root, _ = home
    sid = parent(root)
    for n in range(1, 25):
        r = tasks.schedule_next({"when": "in 1 hour", "goal": f"run {n}"}, ctx_for(root, sid))
        assert r.ok, (n, r.text)
        sid = r.data["id"]
        assert schedule.get(root, sid)["chain"] == n
    r = tasks.schedule_next({"when": "in 1 hour", "goal": "run 25"}, ctx_for(root, sid))
    assert not r.ok and "chain stops after 24 self-set runs" in r.text


def test_pause_blocks(home):
    root, _ = home
    sid = parent(root)
    assert cli.schedule_command("schedule", ["pause"], root=root) == 0
    assert schedule.paused(root)
    r = tasks.schedule_next({"when": "in 1 hour", "goal": "x"}, ctx_for(root, sid))
    assert not r.ok and "paused" in r.text
    assert schedule.why_skip(root, schedule.get(root, sid), dt.datetime.now(), False) == "scheduled runs are paused"
    cli.schedule_command("schedule", ["resume"], root=root)
    assert not schedule.paused(root)
    assert schedule.why_skip(root, schedule.get(root, sid), dt.datetime.now(), False) is None


def test_short_date_mapping():
    d = dt.date(2026, 3, 7)
    assert schedule.format_short_date(d, "dd-MM-yyyy") == "07-03-2026"
    assert schedule.format_short_date(d, "M/d/yyyy") == "3/7/2026"
    assert schedule.format_short_date(d, "yyyy-MM-dd") == "2026-03-07"
    assert schedule.format_short_date(d, "dd.MM.yy") == "07.03.26"
    assert schedule.format_short_date(d, None) == "03/07/2026"
    assert schedule.format_short_date(d, "garbage") == "03/07/2026"


def test_once_entry_command_lines(monkeypatch):
    monkeypatch.setattr(schedule, "short_date_format", lambda: None)
    s = {"id": "abc123", "every": "once", "run_at": "2026-11-26T09:30", "at": "09:30"}
    assert schedule.windows_create(s, "cmd")[5:10] == ["ONCE", "/sd", "11/26/2026", "/st", "09:30"]
    assert schedule.on_calendar(s) == "2026-11-26 09:30:00"
    assert schedule.cron_line(s, "cmd").startswith("30 9 26 11 *")


def test_a_once_run_removes_itself(home):
    root, _ = home
    sid = parent(root)
    n = schedule.add_next(root, sid, "later", dt.datetime.now() + dt.timedelta(hours=1), system=False)

    def runner(goal, cfg, session, workdir, approver):
        session.append("end", status="done", answer="ok", steps=1)
        return SimpleNamespace(status="done", answer="ok")
    assert schedule.run_scheduled(root, n, now=dt.datetime.now() + dt.timedelta(hours=1), battery=False, runner=runner) == 0
    assert all(s["id"] != n for s in schedule.load(root))
    assert not schedule.IN_SCHEDULED_RUN
