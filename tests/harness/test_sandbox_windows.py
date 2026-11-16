"""The Windows sandbox (docs/designs/sandbox.md, step 2): real processes in an AppContainer, only
in folders under tmp_path that the tests make. No file of the owner is read or printed."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the Windows sandbox")

if sys.platform == "win32":
    import psutil

    from cuse import sandbox
    from cuse.config import load
    from cuse.sandbox import windows
    from cuse.tools import registry
    from cuse.tools import shell as shell_tools
    from cuse.types import Context

PY = sys.executable


def acl(path: Path) -> str:
    return subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout


@pytest.fixture
def work(tmp_path):
    w = tmp_path / "work"
    w.mkdir()
    return w


@pytest.fixture
def ctx(work):
    cfg = load()
    cfg.sandbox = {"shell": "on"}
    c = Context(goal="test", session=None, workdir=work, config=cfg)
    yield c
    shell_tools.close(c)


def run(ctx, command, timeout=0, background=False, shell="powershell"):
    return registry.get("shell_run").run({"command": command, "shell": shell, "timeout": timeout,
                                          "background": background}, ctx)


def test_writes_inside_the_working_folder(ctx, work):
    r = run(ctx, "Set-Content -Path made.txt -Value hi; Write-Output done")
    assert r.ok and "done" in r.text and r.data["sandboxed"] is True
    assert (work / "made.txt").read_text().strip() == "hi"
    r = run(ctx, f"Set-Content -Path '{work / 'abs.txt'}' -Value hi; Get-Content '{work / 'abs.txt'}'")
    assert r.ok and (work / "abs.txt").exists()


def test_a_write_to_a_sibling_folder_fails(ctx, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    r = run(ctx, f"Set-Content -Path '{other / 'x.txt'}' -Value hi")
    assert not (other / "x.txt").exists()
    assert not r.ok


def test_reading_an_ungranted_sibling_fails(ctx, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "secret.txt").write_text("s3cr3t-value")
    r = run(ctx, f"Get-Content -Path '{other / 'secret.txt'}'")
    assert not r.ok and "s3cr3t-value" not in r.text


def test_a_grandchild_is_confined_too(ctx, work, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    r = run(ctx, f"cmd.exe /d /c \"cmd.exe /d /c echo x > \"\"{other / 'g.txt'}\"\" & echo x > inner.txt\"")
    assert not (other / "g.txt").exists()
    assert (work / "inner.txt").exists()


def test_network_off_blocks_loopback_and_name_lookup(ctx, work):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    port = server.getsockname()[1]
    hits = []

    def accept():
        server.settimeout(15)
        try:
            while True:
                c, _ = server.accept()
                hits.append(1)
                c.close()
        except OSError:
            pass
    threading.Thread(target=accept, daemon=True).start()
    (work / "net.py").write_text(
        "import socket, sys\n"
        "try:\n"
        "    socket.create_connection((sys.argv[1], int(sys.argv[2])), 6).close(); print('CONNECTED')\n"
        "except OSError as e:\n"
        "    print('BLOCKED', type(e).__name__)\n"
        "try:\n"
        "    socket.getaddrinfo('example.com', 443); print('RESOLVED')\n"
        "except OSError as e:\n"
        "    print('NOLOOKUP', type(e).__name__)\n")
    r = run(ctx, f"& '{PY}' net.py 127.0.0.1 {port}", timeout=40)
    server.close()
    assert "BLOCKED" in r.text and "CONNECTED" not in r.text and not hits
    try:
        socket.getaddrinfo("example.com", 443)
    except OSError:
        pytest.skip("this machine is offline: the public lookup cannot be compared")
    assert "NOLOOKUP" in r.text and "RESOLVED" not in r.text


def test_output_over_a_megabyte_streams(ctx):
    r = run(ctx, f"& '{PY}' -c \"import sys; sys.stdout.write('x' * 1500000); print('END')\"", timeout=60)
    assert r.ok and "END" in r.text


def test_a_timeout_kills_the_whole_tree(ctx, work):
    (work / "tree.py").write_text(
        "import subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "open('pid.txt', 'w').write(str(p.pid))\n"
        "time.sleep(120)\n")
    r = run(ctx, f"& '{PY}' tree.py", timeout=6)
    assert not r.ok and r.data["exit"] is None and "stopped after 6 s" in r.text
    pid = int((work / "pid.txt").read_text())
    time.sleep(0.5)
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


def test_sandboxed_output_is_followed_and_stop_ends_it(ctx, work):
    """live-view.md A: the same lines one by one, the same result; Stop ends the job."""
    import threading
    seen = []
    ctx.state.update(call_id="c1", on_output=lambda call, text, info=None: seen.append((time.monotonic(), text, info)))
    script = "import time\nfor n in range(3):\n    print('line', n, flush=True); time.sleep(0.7)\n"
    (work / "lines.py").write_text(script)
    r = run(ctx, f"& '{PY}' lines.py", timeout=30)
    assert r.ok and r.data["sandboxed"] and "line 2" in r.text
    t1 = next(t for t, text, _ in seen if "line 1" in text)
    t2 = next(t for t, text, _ in seen if "line 2" in text)
    assert t2 - t1 > 0.4 and seen[-1][2]["done"] and seen[-1][2]["code"] == 0
    result = {}
    th = threading.Thread(target=lambda: result.update(r=run(ctx, f"& '{PY}' -c \"import time; time.sleep(60)\"",
                                                             timeout=60)))
    th.start()
    deadline = time.monotonic() + 10
    while "c1" not in ctx.state.get("running", {}) and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(1)
    ctx.state["running"]["c1"]()
    th.join(20)
    assert result["r"].data["stopped"] and result["r"].text.startswith(shell_tools.STOPPED)


def test_background_runs_sandboxed_and_stops(ctx, work):
    r = run(ctx, f"& '{PY}' -c \"import time; print('up', flush=True); time.sleep(60)\"", background=True)
    assert r.ok and r.data["sandboxed"] is True
    pid = r.data["pid"]
    time.sleep(2)
    out = registry.get("shell_output").run({"id": r.data["id"]}, ctx)
    assert "still running" in out.text and "up" in r.text + out.text
    shell_tools.close(ctx)
    time.sleep(0.5)
    assert not psutil.pid_exists(pid)


def test_grants_are_recorded_during_the_run_and_gone_after(ctx, work):
    assert run(ctx, "Write-Output hi").ok
    sb = sandbox.get()
    records = json.loads(sb.state.read_text())
    paths = [os.path.normcase(r["path"]) for r in records if r["pid"] == os.getpid()]
    assert os.path.normcase(str(work)) in paths
    assert sb.sid_text in acl(work)
    tmp = ctx.state["sandbox"]["tmp"]
    shell_tools.close(ctx)
    assert sb.sid_text not in acl(work)
    assert not Path(tmp).exists()
    left = json.loads(sb.state.read_text()) if sb.state.exists() else []
    assert os.path.normcase(str(work)) not in [os.path.normcase(r["path"]) for r in left]


def test_a_file_the_container_made_keeps_no_entry_after_revoke(ctx, work):
    assert run(ctx, "Set-Content -Path made.txt -Value hi").ok
    sid = sandbox.get().sid_text
    shell_tools.close(ctx)
    assert sid not in acl(work / "made.txt")


def test_bash_is_refused_with_the_sandbox_on(ctx):
    r = run(ctx, "echo hi", shell="bash")
    assert not r.ok and "bash cannot run in the sandbox yet" in r.text


def test_fails_closed_when_unavailable(ctx, work, monkeypatch):
    monkeypatch.setattr(sandbox, "available", lambda: (False, "test says no"))
    r = run(ctx, "Set-Content -Path made.txt -Value hi")
    assert not r.ok and "test says no" in r.text and "not run" in r.text
    assert not (work / "made.txt").exists()


def test_setting_off_takes_todays_path(work, monkeypatch):
    c = Context(goal="test", session=None, workdir=work, config=load())
    assert c.config.sandbox["shell"] == "off"
    monkeypatch.setattr(shell_tools, "_run_sandboxed", lambda *a: pytest.fail("sandboxed"))
    r = run(c, "Write-Output plain")
    assert r.ok and "sandboxed" not in r.data and "sandbox" not in c.state


# ------------------------------------------------------------------ the Sandbox object itself

@pytest.fixture
def box(tmp_path):
    sb = windows.Sandbox("cuse.sandbox.pytest", state=tmp_path / "sandbox.json", root=tmp_path / "home")
    yield sb
    for p in sb.mine():
        sb.revoke(Path(p))
    sb.delete_profile()


def test_sid_is_an_app_container_sid(box):
    assert box.sid_text.startswith("S-1-15-2-")


def test_sweep_removes_a_stale_record(box, tmp_path):
    folder = tmp_path / "stale"
    folder.mkdir()
    box.grant(folder, "M")
    assert box.sid_text in acl(folder)
    records = json.loads(box.state.read_text())
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    records[0]["pid"] = dead.pid                # a process that has ended
    box.state.write_text(json.dumps(records))
    assert box.sweep() == [str(folder)]
    assert box.sid_text not in acl(folder)
    assert not box.state.exists()


def test_a_live_grant_survives_sweep(box, tmp_path):
    folder = tmp_path / "live"
    folder.mkdir()
    box.grant(folder, "RX")
    assert box.sweep() == []
    assert box.sid_text in acl(folder)
    box.revoke(folder)
    assert box.sid_text not in acl(folder)


@pytest.mark.parametrize("which", ["home", "root", "appdata", "localappdata", "cuse_toml", "keys"])
def test_refused_paths_raise(box, tmp_path, which):
    if which == "cuse_toml":
        target = tmp_path / "proj"
        target.mkdir()
        (target / "cuse.toml").write_text("")
    elif which == "keys":
        target = tmp_path / "keys"
        target.mkdir()
        (target / "keys.dat").write_text("")
    else:
        target = {"home": Path.home(), "root": Path(Path.home().anchor),
                  "appdata": Path(os.environ["APPDATA"]), "localappdata": Path(os.environ["LOCALAPPDATA"])}[which]
    with pytest.raises(PermissionError):
        box.grant(target, "RX")
    assert box.mine() == []


def test_only_container_sids_are_touched():
    with pytest.raises(ValueError):
        windows.grant(Path("."), "S-1-5-32-545", "RX")
    with pytest.raises(ValueError):
        windows.revoke(Path("."), "S-1-1-0")


def test_ui_limits_all_set():
    assert windows.DROPPED_UI_LIMITS == set()


def test_a_junction_to_a_protected_place_is_refused(tmp_path):
    """Review fix: a working folder that is a link to the profile is judged as the profile."""
    import subprocess
    from pathlib import Path
    from cuse.sandbox import windows
    link = tmp_path / "link"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(Path.home())], capture_output=True)
    if made.returncode != 0:
        pytest.skip("could not make a junction")
    try:
        assert "user profile" in windows.refused(link)
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)   # removes the link only
