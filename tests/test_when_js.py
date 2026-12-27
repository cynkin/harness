"""When a schedule runs (cuse/app/ui/ui/when.js), run under node.

pickedWhen turns the picked day, time and repeat into what /api/schedules takes; monthWeeks and
addDays are the calendar's; nextRuns previews the starts. Skipped when node is not installed.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WHEN = (Path(__file__).resolve().parents[1] / "cuse" / "app" / "ui" / "ui" / "when.js").as_uri()
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")

# Wednesday 9 December 2026, 10:15 local time.
NOW = "new Date(2026, 11, 9, 10, 15)"


def run(expr):
    code = f"import * as w from '{WHEN}'; const now = {NOW}; console.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("repeat, want", [
    ("once", {"every": "once", "run_at": "2026-12-24T08:05"}),
    ("day", {"every": "day", "at": "08:05", "starts": "2026-12-24T08:05"}),
    ("weekday", {"every": "weekday", "at": "08:05", "starts": "2026-12-24T08:05"}),
    ("week", {"every": "week", "day": "thu", "at": "08:05", "starts": "2026-12-24T08:05"}),   # the picked day's weekday
    ("hour", {"every": "hour", "starts": "2026-12-24T08:05"}),
])
def test_a_picked_day_and_time_become_a_schedule(repeat, want):
    assert run(f"w.pickedWhen('2026-12-24', '08:05', '{repeat}')") == want


@pytest.mark.parametrize("day, time", [("", "08:00"), ("2026-12-24", ""), ("", "")])
def test_nothing_is_guessed_until_both_are_picked(day, time):
    assert run(f"w.pickedWhen('{day}', '{time}', 'day')") is None


def test_the_calendar_month_starts_on_monday():
    weeks = run("w.monthWeeks(2026, 11)")                     # December 2026: the 1st is a Tuesday
    assert weeks[0] == [None] + [f"2026-12-0{n}" for n in range(1, 7)]
    assert weeks[-1] == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", None, None, None]
    assert all(len(w) == 7 for w in weeks)
    assert sum(d is not None for w in run("w.monthWeeks(2028, 1)") for d in w) == 29


def test_moving_a_day_crosses_months_and_years():
    assert run("w.addDays('2026-12-31', 1)") == "2027-01-01"
    assert run("w.addDays('2027-03-01', -1)") == "2027-02-28"


def hm(expr):
    return run(f"w.nextRuns({expr}, 3, now).map((t) => `${{t.getDate()}} ${{t.getHours()}}:${{String(t.getMinutes()).padStart(2, '0')}}`)")


def test_next_runs():
    assert hm("{every: 'day', at: '08:00'}") == ["10 8:00", "11 8:00", "12 8:00"]
    assert hm("{every: 'day', at: '18:00'}") == ["9 18:00", "10 18:00", "11 18:00"]
    assert hm("{every: 'weekday', at: '09:00'}") == ["10 9:00", "11 9:00", "14 9:00"]   # skips the weekend
    assert hm("{every: 'week', day: 'mon', at: '09:00'}") == ["14 9:00", "21 9:00", "28 9:00"]
    assert hm("{every: 'hour'}") == ["9 11:00", "9 12:00", "9 13:00"]
    assert hm("{every: 'once', run_at: '2026-12-08T09:00'}") == []                     # passed
    assert hm("null") == []


def test_next_runs_wait_for_the_picked_start():
    assert hm("{every: 'day', at: '08:00', starts: '2027-01-10T08:00'}") == ["10 8:00", "11 8:00", "12 8:00"]
    assert hm("{every: 'weekday', at: '08:00', starts: '2026-12-12T08:00'}") == ["14 8:00", "15 8:00", "16 8:00"]
    assert hm("{every: 'hour', starts: '2026-12-10T22:30'}") == ["10 22:30", "10 23:30", "11 0:30"]
    assert hm("{every: 'hour', starts: '2026-12-01T08:30'}") == ["9 10:30", "9 11:30", "9 12:30"]
