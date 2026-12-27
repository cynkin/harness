"""Issue 82: an administrator command never holds the helper past its time limit, whatever it leaves running.

`serve` runs in a thread here, without administrator rights: the commands are ordinary hidden ones.
"""
import json
import os
import secrets
import subprocess
import sys
import threading
import time

import pytest

from cuse import elevated
from tests.harness.test_elevated_device import _client, _pipe

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="named pipes, Windows")


class BusyWorker:
    def call(self, msg):
        return {"ok": False, "refused": True, "refusal": "timeout", "text": "the device worker is still busy"}

    def stop(self):
        pass


@pytest.fixture
def helper(monkeypatch, tmp_path):
    monkeypatch.setattr(elevated, "_is_admin", lambda: True)
    monkeypatch.setattr(elevated, "log_path", lambda: tmp_path / "admin-log.jsonl")
    monkeypatch.setattr(elevated, "write_admin_marker", lambda *a, **k: None)
    monkeypatch.setattr(elevated, "Worker", BusyWorker)
    monkeypatch.setattr(elevated, "target_refusal", lambda hwnd, f=None: "")
    pipe, key = _pipe(), secrets.token_bytes(elevated.KEY_BYTES)
    key_file = tmp_path / "k.key"
    key_file.write_bytes(key)
    t = threading.Thread(target=elevated.serve, args=(pipe, str(key_file), os.getpid()), daemon=True)
    t.start()
    h = elevated.Helper(tmp_path)
    h.conn = _client(pipe, key)
    h.log = lambda: [json.loads(x) for x in (tmp_path / "admin-log.jsonl").read_text(encoding="utf-8").splitlines()]
    yield h
    h.stop()
    t.join(10)


def _child(tmp_path, seconds, how=""):
    """A PowerShell line that starts a program which keeps the command's output open, and notes its pid."""
    code = tmp_path / "child.py"
    code.write_text(f"import time; print('child here', flush=True); time.sleep({seconds})", encoding="utf-8")
    pid = tmp_path / "pid.txt"
    return (f"$p = Start-Process -NoNewWindow -PassThru '{sys.executable}' '\"{code}\"'; "
            f"[IO.File]::WriteAllText('{pid}', [string]$p.Id); " + how), pid


def _running(pid_file):
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid_file.read_text()}", "/NH"], capture_output=True).stdout
    return pid_file.read_text().encode() in out


def test_an_ordinary_command_is_as_before(helper, tmp_path):
    got = helper.run("Write-Output hello; [Console]::Error.WriteLine('oops'); exit 3", str(tmp_path), 30)
    assert got["exit"] == 3 and not got["ok"] and "hello" in got["text"] and "oops" in got["text"]
    assert "still running" not in got["text"]
    assert helper.log()[-1]["event"] == "done" and helper.log()[-1]["exit"] == 3


def test_much_output_does_not_block(helper, tmp_path):
    got = helper.run("'x' * 300000; [Console]::Error.Write('y' * 300000)", str(tmp_path), 30)
    assert got["ok"] and len(got["text"]) == elevated.OUTPUT_CHARS and got["text"].endswith("y")


def test_a_program_left_running_does_not_hold_the_helper(helper, tmp_path):
    command, pid = _child(tmp_path, 40, "'the command is through'")
    t0 = time.monotonic()
    got = helper.run(command, str(tmp_path), 5)
    assert 5 <= time.monotonic() - t0 < 20
    assert got["ok"] and got["exit"] == 0           # the command itself ended well
    assert "the command is through" in got["text"] and "still running" in got["text"]
    assert helper.log()[-1]["left_running"] is True
    assert _running(pid)                            # left alone, as the ordinary shell leaves it
    assert helper.run("'next'", str(tmp_path), 30)["text"].strip() == "next"
    subprocess.run(["taskkill", "/F", "/PID", pid.read_text()], capture_output=True)


def test_a_command_out_of_time_is_ended_with_what_it_started(helper, tmp_path):
    command, pid = _child(tmp_path, 40, "'so far'; Start-Sleep 40")
    t0 = time.monotonic()
    got = helper.run(command, str(tmp_path), 7)
    assert 7 <= time.monotonic() - t0 < 20
    assert not got["ok"] and got["exit"] is None and "ran out of time and was ended" in got["text"]
    assert "so far" in got["text"] and not _running(pid)
    assert helper.log()[-1]["why"] == "timed out"


def test_a_device_call_that_was_not_done_is_logged_so(helper):
    helper.device({"op": "read", "hwnd": 5})
    last = helper.log()[-1]
    assert last["event"] == "refused" and last["op"] == "read" and "still busy" in last["why"]


def _orphan(tmp_path):
    """A line that starts a program which starts another one and ends, then sleeps: no parent leads to the second."""
    _child(tmp_path, 40)
    pid, start = tmp_path / "pid.txt", tmp_path / "start.py"
    start.write_text("import subprocess, sys\n"
                     f"p = subprocess.Popen([sys.executable, {str(tmp_path / 'child.py')!r}])\n"
                     f"open({str(pid)!r}, 'w').write(str(p.pid))\n", encoding="utf-8")
    return f"& '{sys.executable}' '{start}'; Start-Sleep 40", pid


def test_also_what_was_started_by_a_program_that_is_gone_is_ended(helper, tmp_path):
    command, pid = _orphan(tmp_path)
    got = helper.run(command, str(tmp_path), 6)
    assert got["exit"] is None and not _running(pid)
    assert "still running" not in got["text"] and "left_running" not in helper.log()[-1]


def test_what_could_not_be_ended_is_said(helper, tmp_path, monkeypatch):
    """Without the job only the command itself can be ended: the answer and the log say what is left, in time."""
    monkeypatch.setattr(elevated, "_job_of", lambda proc: None)
    command, pid = _orphan(tmp_path)
    t0 = time.monotonic()
    got = helper.run(command, str(tmp_path), 6)
    assert time.monotonic() - t0 < 20
    assert _running(pid)
    subprocess.run(["taskkill", "/F", "/PID", pid.read_text()], capture_output=True)
    assert got["exit"] is None and "still running" in got["text"]
    assert helper.log()[-1]["left_running"] is True and helper.log()[-1]["why"] == "timed out"
