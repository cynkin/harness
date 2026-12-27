"""Updating an installed key service (issue 143): a failure leaves the old one whole and running.

Real folders and real locks in tmp_path; Windows' service calls, the download and the plan are stand-ins.
"""
import sys
import threading
from types import SimpleNamespace as NS

import pytest

from cuse import keys_install as ki

windows = pytest.mark.skipif(sys.platform != "win32", reason="an open file blocks a rename on Windows only")


@pytest.fixture
def box(tmp_path, monkeypatch):
    """box.install() runs elevated_install over an installed service; box.log is what happened, in order."""
    pf, pd = tmp_path / "pf", tmp_path / "pd"
    (pf / "python" / "site-packages").mkdir(parents=True)
    (pf / "python" / "python.exe").write_text("old")
    (pf / "python" / "site-packages" / "a.py").write_text("old")
    pd.mkdir()
    b = NS(pf=pf, pd=pd, log=[], fail="", running=True, installed=True, steps=[])

    def unpack(got, py, cuse_keys_dir=None):
        b.log.append(("unpack", b.running))
        py.mkdir(parents=True)
        (py / "python.exe").write_text("new")
        if b.fail == "unpack":
            raise OSError(28, "No space left on device", str(py / "x.dll"))

    def run(cmd, *, allow=(0,)):
        what = cmd[1] if cmd[0] == "sc" else cmd[0]
        b.log.append(what)
        if b.fail == what and b.running is False and (pf / "python" / "python.exe").read_text() == "new":
            raise ki.InstallError(f"{what} failed")
        if what in ("start", "stop"):
            b.running = what == "start"
        return ""

    def answering(timeout=20.0):
        if b.fail == "answer" and (pf / "python" / "python.exe").read_text() == "new":
            raise ki.InstallError("the service did not answer within 20 seconds")
        assert b.running
        return ki.keybroker and __import__("cuse_keys").VERSION
    for name, fake in {"_check_start": lambda sid: None, "plan": lambda *a, **k: NS(items=[], env_names=[]),
                       "plan_digest": lambda p: "d", "program_files_dir": lambda: pf, "data_dir": lambda: pd,
                       "own_folder": lambda p: p, "clear_stale_marker": lambda: False, "missing_source": lambda: "",
                       "downloads": lambda: {}, "unpack_python": unpack, "_run": run, "_wait_stopped": lambda: None,
                       "_wait_answering": answering, "limits_for": lambda cfg: ({}, True),
                       "own_new_files": lambda: lambda: None,
                       "set_access": lambda path, service: b.log.append(("access", path.name, service)), "IN_USE_SECONDS": 1.5}.items():
        monkeypatch.setattr(ki, name, fake, raising=False)
    monkeypatch.setattr(ki.keybroker, "installed", lambda: b.installed)
    b.install = lambda: ki.elevated_install(NS(step=b.steps.append), "sid", str(tmp_path), "d")
    b.code = lambda: (pf / "python" / "python.exe").read_text()
    return b


def test_an_update_unpacks_while_the_old_service_still_runs(box):
    assert box.install()["ok"]
    assert ("unpack", True) in box.log and box.log.index("stop") < box.log.index("start")
    assert box.code() == "new" and box.running
    assert [p.name for p in box.pf.iterdir()] == ["python"]             # nothing left beside it


@windows
def test_a_file_still_in_use_for_a_moment_does_not_stop_the_update(box):
    held = open(box.pf / "python" / "python.exe")
    threading.Timer(0.5, held.close).start()
    assert box.install()["ok"] and box.code() == "new" and box.running


@windows
def test_a_file_that_stays_in_use_leaves_the_old_service_running(box):
    with open(box.pf / "python" / "site-packages" / "a.py"):
        with pytest.raises(ki.InstallError, match="in use") as e:
            box.install()
    assert "old" in str(e.value) and "running" in str(e.value)
    assert box.running and box.code() == "old" and (box.pf / "python" / "site-packages" / "a.py").exists()


@pytest.mark.parametrize("fail", ["unpack", "icacls", "config", "start", "answer"])
def test_a_step_that_fails_leaves_the_old_service_running(box, fail):
    box.fail = fail
    with pytest.raises(ki.InstallError) as e:
        box.install()
    assert box.running and box.code() == "old" and "running" in str(e.value)
    assert [p.name for p in box.pf.iterdir()] == ["python"]
    box.fail = ""
    assert box.install()["ok"] and box.code() == "new"                  # and a second run works


def test_when_the_old_one_does_not_start_again_the_message_says_so(box, monkeypatch):
    box.fail = "answer"
    real = ki._run

    def run(cmd, *, allow=(0,)):
        if cmd[:2] == ["sc", "start"] and box.code() == "old":
            raise ki.InstallError("start failed")
        return real(cmd, allow=allow)
    monkeypatch.setattr(ki, "_run", run)
    with pytest.raises(ki.InstallError, match="not running.*cuse keys install"):
        box.install()
    assert box.code() == "old"


def test_what_a_cut_off_update_left_is_picked_up(box):
    """The PC went off between the two renames: the old folder stands under its waiting name."""
    (box.pf / "python").rename(box.pf / "python.old")
    (box.pf / "python.new").mkdir()
    (box.pf / "python.new" / "half").write_text("x")
    box.running, box.fail = False, "answer"
    with pytest.raises(ki.InstallError):
        box.install()
    assert box.code() == "old" and box.running
    box.fail = ""
    assert box.install()["ok"] and box.code() == "new" and [p.name for p in box.pf.iterdir()] == ["python"]


def test_a_first_install_has_nothing_to_put_back(box, monkeypatch):
    import shutil
    shutil.rmtree(box.pf)
    box.pd.rmdir()
    box.installed = box.running = False
    monkeypatch.setattr(ki, "prepare_data_dir", lambda pd, update: pd.mkdir())
    assert box.install()["ok"] and box.code() == "new" and "stop" not in box.log
    # Windows knows the service's account only once the service is made
    assert box.log.index("create") < box.log.index(("access", "pd", True)) < box.log.index("start")


@windows
def test_uninstall_waits_for_files_still_in_use(tmp_path):
    folder = tmp_path / "pf"
    folder.mkdir()
    held = open(folder / "python.exe", "w")
    threading.Timer(0.5, held.close).start()
    assert ki.remove_folder(folder) and not folder.exists()


# ---- the review of 25 Dec

@pytest.mark.parametrize("fail", ["", "answer"])
def test_a_window_closed_in_the_middle_does_not_leave_the_service_down(box, fail):
    """The pipe to the window is gone from the stop on: progress is then said to nobody."""
    def step(text):
        if not box.running:
            raise BrokenPipeError(232, "The pipe is being closed")
    box.fail = fail
    install = lambda: ki.elevated_install(NS(step=step), "sid", "root", "d")
    if fail:
        with pytest.raises(ki.InstallError):
            install()
    else:
        assert install()["ok"]
    assert box.running and box.code() == ("old" if fail else "new")


@pytest.mark.parametrize("offline", [False, True])
def test_an_update_that_was_never_confirmed_is_undone_first(box, monkeypatch, offline):
    """Power lost after the swap, before the new one answered: the old folder is the only good one."""
    (box.pf / "python").rename(box.pf / "python.old")
    (box.pf / "python").mkdir()
    (box.pf / "python" / "python.exe").write_text("bad")
    box.running, box.fail = False, "answer"
    if offline:
        monkeypatch.setattr(ki, "downloads", lambda: (_ for _ in ()).throw(ki.InstallError("no network")))
    with pytest.raises(ki.InstallError):
        box.install()
    assert box.code() == "old" and box.running
    assert [p.name for p in box.pf.iterdir()] == ["python"]


def test_the_message_never_says_running_when_it_is_not(box, monkeypatch):
    box.fail, box.running = "unpack", False              # it was down before: it is started, then it may be said
    with pytest.raises(ki.InstallError, match="is running"):
        box.install()
    assert box.running

    def dead(timeout=20.0):
        raise ki.InstallError("the service did not answer")
    monkeypatch.setattr(ki, "_wait_answering", dead)
    with pytest.raises(ki.InstallError, match="not running.*cuse keys install"):
        box.install()


def test_with_no_old_folder_nothing_is_said_to_be_put_back(box):
    import shutil
    shutil.rmtree(box.pf / "python")
    box.running, box.fail = False, "answer"
    with pytest.raises(ki.InstallError, match="no old version") as e:
        box.install()
    assert "put back and" not in str(e.value)


@windows
def test_the_old_folder_comes_back_though_a_file_of_it_is_in_use_for_a_moment(box, monkeypatch):
    real = ki._wait_answering

    def answering(timeout=20.0):
        if box.code() == "new":
            held = open(box.pf / "python.old" / "python.exe")
            threading.Timer(0.5, held.close).start()
        return real(timeout)
    box.fail = "answer"
    monkeypatch.setattr(ki, "_wait_answering", answering)
    with pytest.raises(ki.InstallError, match="put back and is running"):
        box.install()
    assert box.code() == "old"


def test_grants_planted_in_the_program_folder_are_reset_before_the_start(box, monkeypatch):
    seen, real = [], ki._run
    monkeypatch.setattr(ki, "_run", lambda cmd, *, allow=(0,): seen.append(cmd) or real(cmd, allow=allow))
    assert box.install()["ok"]
    reset = ["icacls", str(box.pf / "python"), "/reset", "/T", "/C"]
    assert seen.index(reset) < seen.index(ki.start_command())
    assert max(i for i, c in enumerate(seen) if "/grant:r" in c and c[1] == str(box.pf)) < seen.index(reset)


def test_the_files_of_the_key_folder_lose_their_own_grants_too(box, monkeypatch):
    (box.pd / "vault.dat").write_text("v")
    seen, real = [], ki._run
    monkeypatch.setattr(ki, "_run", lambda cmd, *, allow=(0,): seen.append(cmd) or real(cmd, allow=allow))
    assert box.install()["ok"]
    assert seen.index(["icacls", str(box.pd / "vault.dat"), "/reset"]) < seen.index(ki.start_command())


def test_new_files_belong_to_administrators_from_the_start(box, monkeypatch):
    """Their maker's account could else rewrite their permissions before the service runs them."""
    order = []
    unpack = ki.unpack_python
    monkeypatch.setattr(ki, "own_new_files", lambda: order.append("own") or (lambda: order.append("back")))
    monkeypatch.setattr(ki, "unpack_python", lambda *a, **k: order.append("unpack") or unpack(*a, **k))
    assert box.install()["ok"] and order == ["own", "unpack", "back"]


@windows
def test_own_new_files_really_does(tmp_path):
    """In a process of its own: it changes what every later file of the process belongs to."""
    import subprocess
    from cuse import elevated
    if not elevated._is_admin():
        pytest.skip("needs an administrator's token")
    code = ("import sys, pathlib; from cuse import keys_install as k; back = k.own_new_files();"
            "d = pathlib.Path(sys.argv[1]) / 'made'; d.mkdir(); (d / 'f').write_text('x');"
            "back(); (pathlib.Path(sys.argv[1]) / 'after').write_text('x')")
    (tmp_path / "before").write_text("x")
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True, cwd=str(ki.Path(ki.__file__).parent.parent))
    owner = {made: _acl(tmp_path / made)[0] for made in ("before", "made", "made\\f", "after")}
    assert owner["made"] == owner["made\\f"] == "S-1-5-32-544" and owner["after"] == owner["before"]


def _acl(path):
    """(owner, {account: rights}) by SID, as Windows reads them back."""
    import subprocess
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"""$a = Get-Acl -LiteralPath '{path}'
        $s = [System.Security.Principal.SecurityIdentifier]; $a.GetOwner($s).Value
        $a.GetAccessRules($true, $true, $s) | % {{ "$($_.IdentityReference.Value)=$([int]$_.FileSystemRights)" }}"""],
                         capture_output=True, text=True, check=True).stdout.split()
    return out[0], dict(x.split("=") for x in out[1:])


@windows
@pytest.mark.parametrize("service", [False, True])
def test_set_access_leaves_nobodys_own_grant(tmp_path, service):
    """Real permissions: a grant planted on the folder itself outlived icacls /grant:r, which replaces
    only the accounts it names."""
    import subprocess
    from cuse import elevated, keybroker
    if not elevated._is_admin():
        pytest.skip("needs an administrator's token: only one may give a folder to Administrators (error 1307)")
    folder = tmp_path / "cuse-keys"
    folder.mkdir()
    (folder / "f").write_text("x")
    for account in ("*S-1-1-0", "*S-1-5-11"):           # everyone, everyone signed in
        subprocess.run(["icacls", str(folder), "/grant", f"{account}:(OI)(CI)F"], check=True, capture_output=True)
    assert _acl(folder)[0] != "S-1-5-32-544"            # the person's: an owner could grant itself all again
    ki.set_access(folder, service)
    assert _acl(folder)[0] == "S-1-5-32-544"
    third = keybroker.sid_text(keybroker._service_sid()) if service else "S-1-5-32-545"
    try:
        for p in (folder, folder / "f"):
            got = _acl(p)[1]
            assert set(got) == {"S-1-5-32-544", "S-1-5-18", third}
            assert got["S-1-5-18"] == "2032127" and got[third] == ("1245631" if service else "1179817")
    finally:
        subprocess.run(["icacls", str(folder), "/reset", "/T"], capture_output=True)


def test_both_folders_are_closed_before_anything_is_put_in_them(box):
    assert box.install()["ok"]
    program, data = box.log.index(("access", "pf", False)), box.log.index(("access", "pd", True))
    assert program < box.log.index(("unpack", True)) and box.log.index("stop") < data < box.log.index("start")


@windows
def test_a_held_leftover_does_not_stop_a_running_service(box):
    """Both folders are there and the service runs; a file of python.new is in use."""
    import shutil
    shutil.copytree(box.pf / "python", box.pf / "python.old")
    (box.pf / "python" / "python.exe").write_text("bad")
    (box.pf / "python.new").mkdir()
    with open(box.pf / "python.new" / "x", "w"):
        with pytest.raises(ki.InstallError):
            box.install()
        assert box.running and box.code() == "old"


@windows
def test_a_version_that_runs_unconfirmed_is_not_said_to_be_down(box):
    """The old folder cannot come back since python.bad is held: nothing was stopped yet."""
    import shutil
    shutil.copytree(box.pf / "python", box.pf / "python.old")
    (box.pf / "python.bad").mkdir()
    with open(box.pf / "python.bad" / "x", "w"):
        with pytest.raises(ki.InstallError, match="python.bad.*is running") as e:
            box.install()
    assert "not running" not in str(e.value) and box.running and "stop" not in box.log


def test_an_owner_that_cannot_be_set_back_does_not_hide_that_the_update_worked(box, monkeypatch):
    def fails():
        raise ki.InstallError("the owner of new files could not be set (error 5)")
    monkeypatch.setattr(ki, "own_new_files", lambda: fails)
    with pytest.raises(ki.InstallError, match="error 5.*new key service is running.*no keys were moved"):
        box.install()
    assert box.running and box.code() == "new"


def test_a_failed_download_says_how_the_service_stands_and_starts_it(box, monkeypatch):
    monkeypatch.setattr(ki, "downloads", lambda: (_ for _ in ()).throw(ki.InstallError("no network")))
    box.running = False
    with pytest.raises(ki.InstallError, match="no network.*is running"):
        box.install()
    assert box.running


@windows
def test_an_old_version_that_cannot_come_back_is_said_to_be_down(box, monkeypatch):
    held = []
    real = ki._wait_answering

    def answering(timeout=20.0):
        if box.code() == "new":
            held.append(open(box.pf / "python.old" / "python.exe"))
        return real(timeout)
    box.fail = "answer"
    monkeypatch.setattr(ki, "_wait_answering", answering)
    try:
        with pytest.raises(ki.InstallError, match="not running.*cuse keys install"):
            box.install()
    finally:
        [h.close() for h in held]
    box.fail = ""
    assert box.install()["ok"] and box.code() == "new" and box.running
