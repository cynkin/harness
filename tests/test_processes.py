import json
import subprocess
import sys
import time
from types import SimpleNamespace

from cuse import processes
from cuse.tools import core


def _ctx(tmp_path):
    return SimpleNamespace(state={}, session=SimpleNamespace(dir=tmp_path))


def _sleeper():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


def test_register_list_stop(tmp_path):
    ctx, p = _ctx(tmp_path), _sleeper()
    try:
        assert processes.register(ctx, p.pid, "sleep 60", "shell")
        saved = json.loads((tmp_path / "processes.json").read_text())
        assert saved[0]["pid"] == p.pid and saved[0]["state"] == "running"
        assert "running" in core.process_list({}, ctx).text
        r = core.process_stop({"pid": p.pid}, ctx)
        assert r.ok, r.text
        p.wait(10)
        assert ctx.state["started_pids"][0]["state"] == "stopped"
    finally:
        p.kill()


def test_unregistered_pid_is_refused(tmp_path):
    ctx, p = _ctx(tmp_path), _sleeper()
    try:
        r = core.process_stop({"pid": p.pid}, ctx)
        assert not r.ok and "not started by cuse" in r.text
        assert p.poll() is None                 # untouched
    finally:
        p.kill()


def test_app_window_of_older_process_not_registered(tmp_path):
    ctx, p = _ctx(tmp_path), _sleeper()
    try:
        time.sleep(1.5)
        assert processes.register(ctx, p.pid, "app", "app", not_before=time.time() + 5) is None
    finally:
        p.kill()


def test_reused_pid_not_stopped(tmp_path):
    ctx, p = _ctx(tmp_path), _sleeper()
    try:
        processes.register(ctx, p.pid, "x", "shell")
        ctx.state["started_pids"][0]["os_started"] -= 1000     # as if the pid now names another process
        ok, text = processes.stop(ctx, p.pid)
        assert not ok and p.poll() is None
    finally:
        p.kill()


def test_across_sessions(tmp_path):
    (tmp_path / "s1").mkdir()
    ctx, p = _ctx(tmp_path / "s1"), _sleeper()
    try:
        processes.register(ctx, p.pid, "cmd", "shell")
        rows = processes.all_sessions(tmp_path)
        assert rows[0]["session"] == "s1" and rows[0]["state"] == "running"
        assert not processes.stop_in_sessions(tmp_path, 4)[0]
        assert processes.stop_in_sessions(tmp_path, p.pid)[0]
        p.wait(10)
    finally:
        p.kill()
