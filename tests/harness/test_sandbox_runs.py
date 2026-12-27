"""Grants per run (issue 60): two runs at once in one process do not see each other's
folders, temp files or processes. Real AppContainers, only on folders under tmp_path; the Linux
part checks the bwrap arguments, on any system."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cuse import sandbox
from cuse.config import load
from cuse.sandbox import linux
from cuse.tools import registry
from cuse.tools import shell as shell_tools
from cuse.types import Context

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="the Windows sandbox")


def make(work: Path, **state) -> Context:
    work.mkdir(exist_ok=True)
    cfg = load()
    cfg.sandbox = {"shell": "on"}
    return Context(goal="test", session=None, workdir=work, config=cfg, state=dict(state))


def run(ctx, command, **args):
    return registry.get("shell_run").run({"command": command, "shell": "powershell", "timeout": 60, **args}, ctx)


def acl(path) -> str:
    return subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout


def storage(name: str) -> Path:
    """The folder Windows keeps for a container; it goes with the profile."""
    assert name.startswith("cuse.sandbox.")
    return Path(os.environ["LOCALAPPDATA"]) / "Packages" / name


@pytest.fixture
def two(tmp_path):
    a, b = make(tmp_path / "a"), make(tmp_path / "b")
    yield a, b
    shell_tools.close(a)
    shell_tools.close(b)


@windows_only
def test_two_runs_do_not_see_each_others_folders(two):
    a, b = two
    r = run(a, "Set-Content work.txt W-SECRET; Set-Content \"$env:USERPROFILE\\run.txt\" R-SECRET; "
               "Set-Content \"$env:TEMP\\own.txt\" T-SECRET; Write-Output \"TEMP=$env:TEMP\"")
    assert r.ok, r.text
    temp = next(line[5:] for line in r.text.splitlines() if line.startswith("TEMP="))
    for path in (a.workdir / "work.txt", a.state["sandbox"]["tmp"] / "run.txt", Path(temp) / "own.txt"):
        assert "SECRET" in path.read_text()
        r = run(b, f"Get-Content '{path}'; Set-Content '{path}' pwned; Set-Content '{path}.new' x")
        assert "SECRET" not in r.text, f"the other run read {path}"
        assert "SECRET" in path.read_text() and not Path(f"{path}.new").exists(), f"the other run wrote {path}"


@windows_only
def test_a_run_cannot_open_another_runs_process(two):
    a, b = two
    r = run(a, "Start-Sleep 60", background=True)
    command = (f"try {{ $h = [Diagnostics.Process]::GetProcessById({r.data['pid']}).Handle; 'OPENED' }} "
               "catch { 'REFUSED' }")
    assert "OPENED" in run(a, command).text             # its own: the check itself works
    assert "REFUSED" in run(b, command).text


@windows_only
def test_ending_one_run_leaves_the_other_working(two):
    a, b = two
    bg = run(b, "while ($true) { Add-Content tick.txt x; Start-Sleep -Milliseconds 100 }", background=True)
    assert run(a, "Write-Output hi").ok
    shell_tools.close(a)
    size = (b.workdir / "tick.txt").stat().st_size
    time.sleep(1)
    assert (b.workdir / "tick.txt").stat().st_size > size
    assert "still running" in registry.get("shell_output").run({"id": bg.data["id"]}, b).text
    assert run(b, "Set-Content after.txt x").ok


@windows_only
def test_two_runs_in_one_folder_both_keep_it(tmp_path):
    a, b = make(tmp_path / "w"), make(tmp_path / "w")
    try:
        assert run(a, "Set-Content a.txt A").ok and run(b, "Get-Content a.txt; Set-Content b.txt B").ok
        shell_tools.close(a)
        r = run(b, "Get-Content a.txt, b.txt")
        assert r.ok and "A" in r.text and "B" in r.text
    finally:
        shell_tools.close(a)
        shell_tools.close(b)
    assert "S-1-15-2-" not in acl(tmp_path / "w")


@windows_only
def test_nothing_is_left_of_a_run(tmp_path):
    a = make(tmp_path / "a")
    assert run(a, "Set-Content made.txt x").ok
    place = storage(a.state["sandbox_box"]._sb.name)
    assert place.is_dir()
    tmp = a.state["sandbox"]["tmp"]
    shell_tools.close(a)
    assert "S-1-15-2-" not in acl(a.workdir) + acl(a.workdir / "made.txt")
    assert not tmp.exists() and not place.exists()
    assert run(a, "Get-Content made.txt").ok             # a follow-up of the same run starts afresh
    shell_tools.close(a)


@windows_only
def test_a_crashed_runs_grants_and_container_are_swept(tmp_path):
    code = ("import os, sys; from pathlib import Path; sys.path.insert(0, sys.argv[2])\n"
            "import test_sandbox_runs as t\n"
            "c = t.make(Path(sys.argv[1])); assert t.run(c, 'Write-Output hi').ok\n"
            "print(c.state['sandbox_box']._sb.name, flush=True); os._exit(3)\n")
    p = subprocess.run([sys.executable, "-c", code, str(tmp_path / "dead"), str(Path(__file__).parent)],
                       capture_output=True, text=True, cwd=Path(__file__).parents[2])
    assert p.returncode == 3, p.stderr
    place = storage(p.stdout.strip())
    assert "S-1-15-2-" in acl(tmp_path / "dead") and place.is_dir()
    assert str(tmp_path / "dead") in sandbox.get().sweep()
    assert "S-1-15-2-" not in acl(tmp_path / "dead") and not place.exists()


@windows_only
def test_grants_of_the_version_before_are_swept(tmp_path):
    """sandbox.json written before grants had a container's name: they are the shared one's."""
    from cuse.sandbox import windows
    sb = windows.Sandbox(state=tmp_path / "sandbox.json", root=tmp_path / "home")
    old = tmp_path / "old"
    old.mkdir()
    windows.grant(old, sb.sid_text, "M")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    sb.state.write_text(json.dumps([{"path": str(old), "rights": "M", "pid": gone.pid, "started": time.time()}]))
    assert sb.sweep() == [str(old)] and sb.sid_text not in acl(old)


@windows_only
def test_a_record_cannot_make_sweep_delete_another_programs_container(tmp_path, monkeypatch):
    from cuse.sandbox import windows
    sb = windows.Sandbox(state=tmp_path / "sandbox.json", root=tmp_path / "home")
    deleted = []
    monkeypatch.setattr(windows, "delete_profile", deleted.append)
    sb.state.write_text(json.dumps([{"path": str(tmp_path / "x"), "rights": "M", "pid": 0, "started": 0, "name": n}
                                    for n in ("Some.StoreApp_1", "cuse.code", windows.NAME, windows.TOOLS)]))
    sb.sweep()
    assert deleted == []


@windows_only
def test_a_sub_agent_in_the_same_folder_shares_the_parents_container(tmp_path):
    """Files moved from temp keep temp's access list: two containers could not read each other's."""
    parent = make(tmp_path / "w")
    child = make(tmp_path / "w", sandbox_box=sandbox.box(parent))
    try:
        assert run(child, "Set-Content \"$env:TEMP\\m.txt\" MOVED; "
                          f"[IO.File]::Move(\"$env:TEMP\\m.txt\", '{tmp_path / 'w' / 'm.txt'}')").ok
        assert "MOVED" in run(parent, "Get-Content m.txt").text
        shell_tools.close(child)
        assert "MOVED" in run(parent, "Get-Content m.txt").text
    finally:
        shell_tools.close(child)
        shell_tools.close(parent)
    assert "S-1-15-2-" not in acl(tmp_path / "w")


@windows_only
def test_runs_starting_and_ending_together(tmp_path):
    places, bad = [], []

    def one(n):
        for _ in range(3):
            c = make(tmp_path / f"r{n}")
            r = run(c, "Set-Content x.txt x; Get-Content x.txt")
            if not r.ok:
                bad.append(r.text)
                break
            places.append(storage(c.state["sandbox_box"]._sb.name))
            shell_tools.close(c)
    threads = [threading.Thread(target=one, args=(n,)) for n in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not bad, bad
    assert len(set(places)) == 12 and not any(p.exists() for p in places)


@windows_only
def test_the_reviewers_command_reads_only_while_the_driver_works(tmp_path):
    from types import SimpleNamespace as NS
    from dataclasses import replace
    from cuse import review
    driver = make(tmp_path / "w")
    (tmp_path / "s").mkdir()
    try:
        assert run(driver, "Set-Content a.txt A").ok
        bg = run(driver, "while ($true) { Add-Content tick.txt x; Start-Sleep -Milliseconds 100 }", background=True)
        rctx = replace(driver, session=NS(dir=tmp_path / "s"), state={})
        r = review.run_check({"command": "Get-Content a.txt; Set-Content b.txt B"}, rctx)
        assert "A" in r.text and not (driver.workdir / "b.txt").exists()
        assert "still running" in registry.get("shell_output").run({"id": bg.data["id"]}, driver).text
        assert run(driver, "Set-Content c.txt C").ok
    finally:
        shell_tools.close(driver)


@windows_only
def test_the_record_is_written_while_another_run_resolves_its_path(tmp_path):
    """gate.harness_files does so for every grant; the write then failed with "Access is denied"."""
    from cuse.sandbox import windows
    f, stop = tmp_path / "sandbox.json", threading.Event()

    def look():
        while not stop.is_set():
            f.resolve()
    t = threading.Thread(target=look)
    t.start()
    try:
        for n in range(200):
            windows._write_records(f, [{"path": "x", "pid": n}])
    finally:
        stop.set()
        t.join()
    assert windows._read_records(f)[0]["pid"] == 199


def test_a_box_without_a_grant_runs_nothing(tmp_path):
    with pytest.raises(OSError):
        sandbox.Box().run("cmd.exe /c echo hi", tmp_path, tmp=tmp_path)


def test_each_run_has_a_box_of_its_own(tmp_path):
    a, b = make(tmp_path / "a"), make(tmp_path / "b")
    assert sandbox.box(a) is sandbox.box(a) and sandbox.box(a) is not sandbox.box(b)


def test_a_box_goes_with_its_last_grant_whatever_the_record_says(tmp_path, monkeypatch):
    """Another run may be writing the record of grants at that moment: a Box counts its own."""
    from types import SimpleNamespace as NS
    done = []
    inner = NS(grant=lambda *a: None, revoke=lambda p: done.append(p), drop=lambda: done.append("drop"), mine=list)
    monkeypatch.setattr(sandbox, "get", lambda: NS(fresh=lambda: inner))
    b = sandbox.Box()
    b.grant(tmp_path, "M")
    b.grant(tmp_path, "M")          # a hook of the run, in the run's folder
    b.revoke(tmp_path)
    assert b._sb is inner and "drop" not in done
    b.revoke(tmp_path)
    assert b._sb is None and done == [tmp_path, tmp_path, "drop"]


# ------------------------------------------------------------------ Linux: what bwrap is told

def linux_sandbox(root: Path) -> linux.Sandbox:
    sb = object.__new__(linux.Sandbox)          # __init__ wants Linux and bwrap; argv() needs neither
    sb.name, sb.exe, sb.root, sb._grants, sb._lock, sb._tools = "t", "bwrap", root, [], threading.Lock(), ([], [])
    return sb


def test_linux_binds_only_the_calling_runs_folders(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    base = linux_sandbox(tmp_path / "home")
    one, two = base.fresh(), base.fresh()
    one.grant(a, "M")
    two.grant(b, "M")
    args = one.argv(["true"], a, env={})
    assert linux._key(a) in args and linux._key(b) not in args
    args = two.argv(["true"], b, env={})
    assert linux._key(b) in args and linux._key(a) not in args
    two.revoke(b)
    assert one.mine() == [linux._key(a)] and two.mine() == [] and base.mine() == []


def test_linux_a_folder_granted_twice_is_kept_until_both_are_taken_back(tmp_path):
    """A hook or sub-agent that ends must not take the folder from the run it belongs to."""
    sb = linux_sandbox(tmp_path / "home").fresh()
    sb.grant(tmp_path, "M")
    sb.grant(tmp_path, "RX")
    a = sb.argv(["true"], tmp_path, env={})
    assert a[a.index(linux._key(tmp_path)) - 1] == "--bind"     # M covers RX
    sb.revoke(tmp_path)
    assert sb.mine() == [linux._key(tmp_path)]
    sb.revoke(tmp_path)
    assert sb.mine() == []
