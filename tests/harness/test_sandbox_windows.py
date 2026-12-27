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
    sid = ctx.state["sandbox_box"]._sb.sid_text
    assert sid in acl(work)
    tmp = ctx.state["sandbox"]["tmp"]
    shell_tools.close(ctx)
    assert sid not in acl(work)
    assert not Path(tmp).exists()
    left = json.loads(sb.state.read_text()) if sb.state.exists() else []
    assert os.path.normcase(str(work)) not in [os.path.normcase(r["path"]) for r in left]


def test_a_file_the_container_made_keeps_no_entry_after_revoke(ctx, work):
    assert run(ctx, "Set-Content -Path made.txt -Value hi").ok
    sid = ctx.state["sandbox_box"]._sb.sid_text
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
    c.config.sandbox = {"shell": "off"}          # explicit: the default is on for Windows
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


def test_a_folder_holding_the_policy_is_refused(box, tmp_path):
    """Review fix: the native sandbox refuses what Docker's mount check refuses: a folder holding
    any of cuse's own files, not only cuse.toml and keys.dat (docs/designs/sandbox.md)."""
    from cuse.config import Config
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "policy.toml").write_text("", encoding="utf-8")
    cfg = Config(root=tmp_path / "home", policy_path=proj / "policy.toml")
    assert "one of cuse's own files" in windows.refused(proj, cfg.root, cfg)
    with pytest.raises(PermissionError):
        box.grant(proj, "M", cfg)
    assert box.mine() == []


def test_a_folder_holding_a_hook_script_is_refused(box, tmp_path):
    from cuse.config import Config
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    script = hooks / "check.py"
    script.write_text("", encoding="utf-8")
    cfg = Config(root=tmp_path / "home", hooks=[{"run": f"python {script}"}])
    assert "one of cuse's own files" in windows.refused(hooks, cfg.root, cfg)
    with pytest.raises(PermissionError):
        box.grant(hooks, "M", cfg)


def test_a_plain_folder_is_still_granted(box, tmp_path):
    """The new refusal names cuse's files only: an ordinary folder is unchanged."""
    folder = tmp_path / "plain"
    folder.mkdir()
    assert windows.refused(folder, box.root) == ""
    box.grant(folder, "RX")
    assert box.sid_text in acl(folder)


def test_every_grant_is_recorded_twice(box, tmp_path):
    """A torn write of the record must not lose a grant: the .bak copy is written with it."""
    folder = tmp_path / "twice"
    folder.mkdir()
    box.grant(folder, "RX")
    assert box.state.exists()
    assert box.state.with_name(box.state.name + ".bak").exists()


def test_the_records_are_recovered_from_the_backup(box, tmp_path):
    folder = tmp_path / "granted"
    folder.mkdir()
    box.grant(folder, "M")
    box.state.write_text('[{"path": "D:\\\\cut', encoding="utf-8")     # a write a crash cut off
    assert box.mine() == [str(folder)]


def test_a_torn_record_file_still_revokes_a_dead_grant(box, tmp_path):
    folder = tmp_path / "dead"
    folder.mkdir()
    box.grant(folder, "M")
    bak = box.state.with_name(box.state.name + ".bak")
    records = json.loads(bak.read_text(encoding="utf-8"))
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    for r in records:
        r["pid"] = dead.pid                     # a process that has ended
    bak.write_text(json.dumps(records), encoding="utf-8")
    box.state.write_text("not json", encoding="utf-8")
    assert box.sweep() == [str(folder)]
    assert box.sid_text not in acl(folder)


def test_sweep_revokes_a_grant_that_now_holds_cuse_toml(box, tmp_path):
    """A path that became protected after the grant is still revoked: otherwise the container keeps
    write access to the cuse.toml that appeared there (review, 9 Dec)."""
    folder = tmp_path / "turned"
    folder.mkdir()
    box.grant(folder, "M")
    (folder / "cuse.toml").write_text("", encoding="utf-8")
    records = json.loads(box.state.read_text(encoding="utf-8"))
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    for r in records:
        r["pid"] = dead.pid
    box.state.write_text(json.dumps(records), encoding="utf-8")
    assert box.sweep() == [str(folder)]
    assert box.sid_text not in acl(folder)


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


# ------------------------------------------------------------------ two processes, one folder (issue 150)

TAKER = r'''
import subprocess, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from cuse.sandbox.windows import Sandbox
root, tag, tree = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[2]) / "tree"
sb = Sandbox("cuse.sandbox.pytest." + tag, state=root / (tag + ".json"), root=root / "home")
print("ready", flush=True)
sys.stdin.readline()
lost = 0
for _ in range(5):
    sb.grant(tree, "RX")
    seen = subprocess.run(["icacls", str(tree), "/T", "/C", "/Q"], capture_output=True, text=True).stdout
    lost += seen.count(sb.sid_text) != int(sys.argv[4])
    sb.revoke(tree)
sb.delete_profile()
print("lost", lost, flush=True)
'''


def test_two_records_on_one_folder_lose_no_entry(tmp_path):
    """The shell and run_code each have their own record and lock, and are given the same Python folder:
    icacls reads and writes a whole access list, so two at once dropped each other's entries."""
    tree = tmp_path / "tree"
    for d in range(10):
        (tree / f"d{d}").mkdir(parents=True)
        for f in range(40):
            (tree / f"d{d}" / f"{f}.txt").write_text("x")
    (tmp_path / "taker.py").write_text(TAKER, encoding="utf-8")
    repo = str(Path(__file__).resolve().parents[2])
    procs = [subprocess.Popen([PY, str(tmp_path / "taker.py"), repo, str(tmp_path), tag, str(1 + 10 + 400)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for tag in "ab"]
    try:
        assert [p.stdout.readline().strip() for p in procs] == ["ready", "ready"]
        for p in procs:
            p.stdin.write("go\n")
            p.stdin.flush()
        assert [p.communicate(timeout=120)[0].strip() for p in procs] == ["lost 0", "lost 0"]
    finally:
        for p in procs:
            p.kill()


def test_a_process_that_dies_with_the_folder_lock_frees_it(box, tmp_path):
    repo = str(Path(__file__).resolve().parents[2])
    holder = subprocess.Popen([PY, "-c", "import sys, time; sys.path.insert(0, sys.argv[1])\n"
                               "from cuse.sandbox import windows\n"
                               "with windows.ACL_LOCK:\n    print('held', flush=True); time.sleep(60)", repo],
                              stdout=subprocess.PIPE, text=True)
    folder = tmp_path / "f"
    folder.mkdir()
    done = threading.Event()
    try:
        assert holder.stdout.readline().strip() == "held"
        t = threading.Thread(target=lambda: (box.grant(folder, "RX"), done.set()), daemon=True)
        t.start()
        assert not done.wait(1), "the grant did not wait for the other process"
    finally:
        holder.kill()
        holder.wait()
    assert done.wait(60)            # the user's real lock: another cuse may be granting
    assert box.sid_text in acl(folder)


def test_a_grant_that_never_got_the_folder_lock_leaves_no_record(box, tmp_path, monkeypatch):
    """A record left behind counted as a live grant, so the next grant's revoke left its entry on the folder."""
    lock = tmp_path / "acl.lock"
    monkeypatch.setattr(windows, "ACL_LOCK", windows._StateLock(lock))
    monkeypatch.setattr(windows, "LOCK_WAIT", 0.2)
    folder = tmp_path / "f"
    folder.mkdir()
    with windows._StateLock(lock):              # another process's, as far as the byte is concerned
        with pytest.raises(OSError, match="another process holds"):
            box.grant(folder, "RX")
    assert box.mine() == []
    box.grant(folder, "RX")
    box.revoke(folder)
    assert box.sid_text not in acl(folder)


@pytest.fixture
def cut_off(monkeypatch):
    """Makes the next grants end as an icacls killed midway does: entries on files, and a failure."""
    real = windows.grant

    def start():
        monkeypatch.setattr(windows, "grant", lambda *a: real(*a) and False)
    return start


def test_a_grant_that_fails_midway_takes_back_what_it_gave(box, tmp_path, cut_off):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "a.txt").write_text("x")
    cut_off()
    with pytest.raises(OSError, match="could not grant"):
        box.grant(folder, "RX")
    assert box.sid_text not in acl(folder) + acl(folder / "a.txt")
    assert box.mine() == []


def test_a_failed_second_grant_leaves_the_first_one_standing(box, tmp_path, cut_off):
    folder = tmp_path / "f"
    folder.mkdir()
    box.grant(folder, "RX")
    cut_off()
    with pytest.raises(OSError, match="could not grant"):
        box.grant(folder, "RX")
    assert box.sid_text in acl(folder)
    assert box.mine() == [str(folder)]


def test_a_failed_grant_that_cannot_be_taken_back_keeps_its_record(box, tmp_path, cut_off, monkeypatch):
    folder = tmp_path / "f"
    folder.mkdir()
    cut_off()
    with monkeypatch.context() as m:
        m.setattr(windows, "revoke", lambda *a: (_ for _ in ()).throw(OSError("no lock")))
        with pytest.raises(OSError):
            box.grant(folder, "RX")
    assert box.mine() == [str(folder)]          # so a later revoke or sweep still finds it


# ------------------------------------------------------------------ two cuse homes, one Python (issue 153)

def _code_box(home):
    home.mkdir(exist_ok=True)
    return windows.Sandbox(windows.home_name(sandbox.CODE_NAME, home), state=home / "sandbox-code.json", root=home)


@pytest.fixture
def one_python(tmp_path, monkeypatch):
    """A folder that stands for the Python both homes are given."""
    folder = tmp_path / "python"
    folder.mkdir()
    monkeypatch.setattr(windows, "tool_folders", lambda: ([str(folder)], [str(folder)]))
    monkeypatch.setattr(windows.atexit, "register", lambda *a: None)
    return folder


@pytest.mark.parametrize("kind", ["shell", "run_code"])
def test_a_cuse_that_ends_leaves_another_homes_tool_folders(tmp_path, one_python, kind):
    """The installed app and a checkout have records of their own; one that ended took the Python
    folder from the other's running programs."""
    def make(home):
        return _code_box(home) if kind == "run_code" else windows.Sandbox(state=home / "sandbox.json", root=home)
    a, b = make(tmp_path / "a"), make(tmp_path / "b")
    try:
        a.tools(), b.tools()
        entry = windows.sid_of(b._tools_name)
        a._revoke_tools(a._tools[1])                    # what a's exit does
        left = acl(one_python)
        b._revoke_tools(b._tools[1])
        assert entry in left
        assert entry not in acl(one_python) and windows.sid_of(a._tools_name) not in acl(one_python)
    finally:
        if kind == "run_code":
            a.delete_profile(), b.delete_profile()


def test_a_command_reads_its_own_homes_tool_folder(tmp_path, one_python):
    """The capability a run's container holds is the one its home's tool folders are granted to."""
    (one_python / "x.txt").write_text("READABLE")
    base = windows.Sandbox(state=tmp_path / "h" / "sandbox.json", root=tmp_path / "h")
    work = tmp_path / "work"
    work.mkdir()
    env = base.env(work)
    sb = base.fresh()
    sb.grant(work, "M")
    try:
        p = sb.start(f'cmd.exe /d /c type "{one_python / "x.txt"}"', work, env=env)
        assert b"READABLE" in p.communicate(timeout=30)[0]
    finally:
        sb.revoke(work)
        sb.drop()
        base._revoke_tools(base._tools[1])


def test_the_box_of_run_code_is_named_for_its_home():
    from cuse.config import ROOT
    assert sandbox.code_box().name == windows.home_name(sandbox.CODE_NAME, ROOT) != sandbox.CODE_NAME


@pytest.mark.parametrize("name, record", [("cuse.tools", {"name": "cuse.tools"}), ("cuse.code", {"name": "cuse.code"}),
                                          ("cuse.code", {})])       # {}: from before 24 Dec
def test_grants_under_the_names_before_homes_are_swept(tmp_path, name, record):
    dead = subprocess.Popen([PY, "-c", "pass"])
    dead.wait()
    sb = _code_box(tmp_path / "h")
    folder = tmp_path / "f"
    folder.mkdir()
    sid = windows.sid_of(name)
    try:
        assert windows.grant(folder, sid, "RX")
        sb.state.write_text(json.dumps([{"path": str(folder), "rights": "RX", "pid": dead.pid,
                                         "started": time.time(), **record}]))
        assert sb.sweep() == [str(folder)]
        assert sid not in acl(folder)
    finally:
        sb.delete_profile()


# ------------------------------------------------------------------ a revoke that fails (issue 153)

@pytest.fixture
def stuck(monkeypatch):
    """icacls /remove fails while this list holds something, and changes nothing."""
    real, on = subprocess.run, []

    def run_(cmd, *a, **k):
        if on and cmd[0] == "icacls" and "/remove" in cmd:
            return subprocess.CompletedProcess(cmd, 5, "", "Access is denied.")
        return real(cmd, *a, **k)
    monkeypatch.setattr(windows.subprocess, "run", run_)
    return on


def test_a_revoke_that_fails_is_tried_again_by_sweep(box, tmp_path, stuck):
    folder = tmp_path / "f"
    folder.mkdir()
    box.grant(folder, "RX")
    stuck.append(1)
    box.revoke(folder)
    assert box.mine() == [] and box.sid_text in acl(folder)
    assert box.sweep() == [] and box.state.exists()      # still stuck: still recorded
    stuck.clear()
    assert box.sweep() == [str(folder)]
    assert box.sid_text not in acl(folder) and not box.state.exists()


def test_a_failed_revoke_does_not_hold_up_the_next_one(box, tmp_path, stuck):
    folder = tmp_path / "f"
    folder.mkdir()
    box.grant(folder, "RX")
    stuck.append(1)
    box.revoke(folder)
    assert box.state.exists()
    stuck.clear()
    box.grant(folder, "RX")
    box.revoke(folder)
    assert box.sid_text not in acl(folder) and not box.state.exists()


def test_a_folder_that_is_gone_leaves_no_record(box, tmp_path):
    folder = tmp_path / "f"
    folder.mkdir()
    box.grant(folder, "RX")
    folder.rmdir()
    box.revoke(folder)
    assert not box.state.exists()


def test_a_second_failed_revoke_keeps_the_record(box, tmp_path, stuck):
    folder = tmp_path / "f"
    folder.mkdir()
    box.grant(folder, "RX")
    stuck.append(1)
    box.revoke(folder)
    box.revoke(folder)
    stuck.clear()
    assert box.sweep() == [str(folder)] and box.sid_text not in acl(folder)


def test_stuck_records_of_one_folder_do_not_pile_up(box, tmp_path, stuck):
    folder = tmp_path / "f"
    folder.mkdir()
    box.grant(folder, "RX")
    record = json.loads(box.state.read_text())[0]
    box.state.write_text(json.dumps([{**record, "pid": 0, "started": i} for i in range(3)]))
    stuck.append(1)
    box.sweep()
    assert len(json.loads(box.state.read_text())) == 1
    stuck.clear()
    box.sweep()
    assert not box.state.exists()
