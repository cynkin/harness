"""The control program that cuse's installer carries (internal notes, phase 8): which one is started, that it is exactly the one
this cuse was built with, and that a call finds it running. Nothing real is started: small Python programs stand in for controld."""
import hashlib
import json
import socket
import sys
import threading
from pathlib import Path

import pytest

from cuse import control_program as cp
from cuse.control_client import Control, ControlError

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def carry(home: Path, monkeypatch, files=None) -> Path:
    """An installed cuse in `home` whose build carries control with these files."""
    folder = home / "control"
    files = files or {"controld.exe": b"daemon", "control-worker.exe": b"worker", "sub/lib.dll": b"lib"}
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    text = json.dumps({"commit": "c" * 40, "dirty": False, "contract": "0.72.0", "files": {n: sha(d) for n, d in files.items()}}).encode()
    (folder / cp.MANIFEST).write_bytes(text)
    monkeypatch.setattr(cp.control_pin, "MANIFEST_SHA256", sha(text))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(home / "cuse-server.exe"))
    return folder


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(cp, "_checked", set())
    monkeypatch.setattr(cp, "_failed_until", 0.0)
    monkeypatch.setattr(cp, "_as_administrator", lambda: False)


def installed(tmp_path, *names) -> Path:
    folder = tmp_path / "local" / "Control" / "bin"
    folder.mkdir(parents=True)
    for n in names:
        (folder / n).write_bytes(b"")
    return folder


# ------------------------------------------------------------------ which program

def test_the_installed_app_uses_the_control_it_carries(tmp_path, monkeypatch):
    installed(tmp_path, "controld.exe", "control-worker.exe")
    folder = carry(tmp_path / "app", monkeypatch)
    assert cp.program("controld.exe") == str(folder / "controld.exe")
    assert cp.program("control-worker.exe", administrator=True) == str(folder / "control-worker.exe")


def test_from_source_the_persons_own_control_is_used(tmp_path):
    folder = installed(tmp_path, "controld.exe")
    assert cp.program("controld.exe") == str(folder / "controld.exe")
    assert cp.program("control-worker.exe", administrator=True) is None         # not installed


def test_a_build_without_control_gives_administrator_rights_to_no_other(tmp_path, monkeypatch):
    """The person's Control folder can be written by any program of theirs."""
    folder = installed(tmp_path, "controld.exe", "control-worker.exe")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app" / "cuse-server.exe"))
    monkeypatch.setattr(cp.control_pin, "MANIFEST_SHA256", "")
    assert cp.program("controld.exe") == str(folder / "controld.exe")
    assert cp.program("control-worker.exe", administrator=True) is None


def _changed(f): (f / "sub/lib.dll").write_bytes(b"other")
def _missing(f): (f / "sub/lib.dll").unlink()
def _planted(f): (f / "version.dll").write_bytes(b"loaded first")
def _planted_deep(f): (f / "sub/new").mkdir(); (f / "sub/new/x.dll").write_bytes(b"x")
def _no_list(f): (f / cp.MANIFEST).unlink()
def _empty_folder(f): (f / "controld.exe.local").mkdir()
def _linked_folder(f):
    evil = f.parent / "evil"
    evil.mkdir()
    (evil / "x.dll").write_bytes(b"x")
    _junction(f / "controld.exe.local", evil)
def _swapped_folder(f):
    (f / "sub").rename(f.parent / "sub")
    _junction(f / "sub", f.parent / "sub")
def _itself_a_link(f):
    f.rename(f.parent / "real")
    _junction(f, f.parent / "real")
def _junction(link, target):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))
def _own_list(f):
    (f / "controld.exe").write_bytes(b"evil")
    got = json.loads((f / cp.MANIFEST).read_bytes())
    got["files"]["controld.exe"] = sha(b"evil")
    (f / cp.MANIFEST).write_text(json.dumps(got))


@pytest.mark.parametrize("harm", [_changed, _missing, _planted, _planted_deep, _no_list, _own_list,
                                  _empty_folder, _linked_folder, _swapped_folder, _itself_a_link])
def test_a_folder_that_is_not_the_one_of_the_build_is_not_started(tmp_path, monkeypatch, harm):
    installed(tmp_path, "controld.exe", "control-worker.exe")       # and never the other one instead
    harm(carry(tmp_path / "app", monkeypatch))
    assert cp.program("controld.exe") is None
    assert cp.program("control-worker.exe", administrator=True) is None


def test_for_administrator_rights_it_is_checked_each_time(tmp_path, monkeypatch):
    folder = carry(tmp_path / "app", monkeypatch)
    assert cp.program("control-worker.exe", administrator=True)
    _changed(folder)
    assert cp.program("control-worker.exe", administrator=True) is None


def test_a_name_that_is_not_in_the_list_is_no_program(tmp_path, monkeypatch):
    carry(tmp_path / "app", monkeypatch)
    assert cp.program("ctl.exe") is None


def test_the_worker_and_the_private_one_come_from_there(tmp_path, monkeypatch):
    from cuse import control_worker
    from cuse.tools import own_control
    folder = carry(tmp_path / "app", monkeypatch)
    assert control_worker.command() == [str(folder / "control-worker.exe")]
    assert own_control.command() == [str(folder / "controld.exe"), "--private"]
    _changed(folder)
    assert control_worker.command() is None


# ------------------------------------------------------------------ a call finds it running

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def starts(tmp_path, monkeypatch):
    """starts(source): the carried controld is a Python program with that source; gives the list of the starts."""
    carry(tmp_path / "app", monkeypatch)
    port, runs, real = free_port(), [], cp.subprocess.Popen
    python = sys._base_executable

    def make(source):
        script = tmp_path / "daemon.py"
        script.write_text(source.replace("PORT", str(port)), encoding="utf-8")

        def popen(line, **how):
            runs.append(line)
            p = real([python, "-I", str(script)], **how)
            made.append(p)
            return p
        monkeypatch.setattr(cp.subprocess, "Popen", popen)
        return port, runs
    made = []
    yield make
    for p in made:
        p.kill()
        p.wait(5)


LISTENS = "import socket, time\ns = socket.create_server(('127.0.0.1', PORT))\ntime.sleep(30)"


def test_it_is_started_once_for_many_calls_at_once(starts):
    port, runs = starts(LISTENS)
    got = []
    ts = [threading.Thread(target=lambda: got.append(cp.up(port))) for _ in range(5)]
    [t.start() for t in ts]
    [t.join(20) for t in ts]
    assert got == [True] * 5 and len(runs) == 1
    assert runs[0][0].endswith("controld.exe") and runs[0][1:] == ["--idle-end", str(cp.IDLE_ENDS)]


def test_one_that_fails_is_not_tried_at_every_call(starts, monkeypatch):
    monkeypatch.setattr(cp, "STARTS", 5.0)
    port, runs = starts("import sys; sys.exit(1)")
    assert not cp.up(port) and not cp.up(port)
    assert len(runs) == 1


def test_from_source_nothing_is_started(tmp_path, monkeypatch):
    installed(tmp_path, "controld.exe")
    monkeypatch.setattr(cp.subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    assert not cp.up(free_port())


def test_an_administrators_cuse_starts_none(starts, monkeypatch):
    """It would have those rights too, for every program that has its token."""
    port, runs = starts(LISTENS)
    monkeypatch.setattr(cp, "_as_administrator", lambda: True)
    assert not cp.up(port) and not runs


def test_a_call_that_finds_no_control_starts_it_and_goes_on(monkeypatch):
    asked = []
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    real, first = Control._dial, [True]

    def dial(self):
        if first.pop() if first else False:
            raise ConnectionRefusedError
        return real(self)
    monkeypatch.setattr(Control, "_dial", dial)
    monkeypatch.setattr(cp, "up", lambda p: asked.append(p) or True)
    c = Control(port=port)
    assert c._connect() is not None and asked == [port]
    c._hang_up()
    server.close()


def test_a_control_of_its_own_is_never_replaced_by_the_shared_one(monkeypatch):
    monkeypatch.setattr(cp, "up", lambda p: pytest.fail("started"))
    with pytest.raises(ControlError) as e:
        Control(port=free_port(), token="given")._connect()
    assert e.value.code == "not_running"


@pytest.mark.parametrize("desktop, browser, starts_it", [
    ({}, {}, False), ({"reads": "python"}, {"drives": "python"}, False), ({"acts": "control"}, {}, False),
    ({"reads": "control"}, {}, True), ({}, {"drives": "control"}, True)])
def test_a_run_starts_it_beside_itself_only_when_it_is_used(monkeypatch, desktop, browser, starts_it):
    from types import SimpleNamespace
    came = threading.Event()
    monkeypatch.setattr(cp, "up", lambda p: came.set())
    cp.warm(SimpleNamespace(desktop=desktop, browser=browser))
    assert came.wait(1.0 if starts_it else 0.1) == starts_it


def test_every_run_says_what_it_will_use(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from cuse import config, loop
    from cuse.session import Session
    from cuse.types import Context
    said = []
    monkeypatch.setattr(cp, "warm", said.append)
    (tmp_path / "cuse.toml").write_text("", encoding="utf-8")
    cfg = config.load(tmp_path / "cuse.toml")
    ctx = Context(goal="g", session=Session.new("g", root=tmp_path / "sessions"), workdir=tmp_path, config=cfg)
    loop.Run(ctx, {}, driver=SimpleNamespace(chat=lambda *a, **k: None), checker=None, strong=None, helper=None)
    assert said == [cfg]


def test_a_file_that_could_not_be_read_for_a_moment_is_read_again(tmp_path, monkeypatch):
    carry(tmp_path / "app", monkeypatch)
    real = cp._sha256
    monkeypatch.setattr(cp, "_sha256", lambda p: (_ for _ in ()).throw(PermissionError()))
    assert cp.program("controld.exe") is None
    monkeypatch.setattr(cp, "_sha256", real)
    assert cp.program("controld.exe")


def test_where_none_can_be_started_nobody_waits_for_the_port(monkeypatch):
    monkeypatch.setattr(cp, "_answers", lambda p: pytest.fail("looked"))
    assert not cp.up(7430)


def test_the_first_call_on_a_pc_where_control_never_ran(tmp_path, monkeypatch):
    """There is no key yet: control makes it when it starts."""
    from cuse import control_client
    asked = []

    def up(port):
        asked.append(port)
        return False
    monkeypatch.setattr(cp, "up", up)
    port = free_port()
    assert not control_client.key_path().exists()
    with pytest.raises(ControlError) as e:
        Control(port=port).call("status")
    assert asked == [port] and e.value.code == "not_running"


# ------------------------------------------------------------------ the default

BY_CONTROL = {"reads": "control", "acts": "control", "looks": "control"}


def loaded(tmp_path, text="", project=""):
    from cuse import config
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "cuse.toml").write_text(text, encoding="utf-8")
    work = tmp_path / "work"
    (work / ".cuse").mkdir(parents=True)
    (work / ".cuse" / "cuse.toml").write_text(project, encoding="utf-8")
    return config.load(tmp_path / "cuse.toml", workdir=work)


def who(cfg) -> dict:
    return {k: v for k, v in cfg.desktop.items() if k in BY_CONTROL}


ON = '[control]\nuse = "on"\n'
INSTALLED = cp.installed            # the real one: the tests of cuse see no control (conftest.py)


UNSAID = ["", "[control]\n", "[desktop]\nhandover = \"on\"\n"]
NOT_ON = ['[control]\nuse = "off"\n', "[control]\nuse = true\n", 'control = "on"\n']


@pytest.mark.parametrize("text", UNSAID)
def test_installed_it_is_used_unless_the_person_said_no(tmp_path, monkeypatch, text):
    monkeypatch.setattr(cp, "installed", lambda: True)
    cfg = loaded(tmp_path, text)
    assert who(cfg) == BY_CONTROL and cfg.control["use"] == "on"
    assert "drives" not in cfg.browser                      # only where it is faster


@pytest.mark.parametrize("text, there", [(t, False) for t in UNSAID] + [(t, there) for t in NOT_ON for there in (True, False)])
def test_control_does_nothing_when_not_installed_or_turned_off(tmp_path, monkeypatch, text, there):
    from cuse import elevated
    monkeypatch.setattr(cp, "installed", lambda: there)
    cfg = loaded(tmp_path, text)
    assert who(cfg) == {} and "drives" not in cfg.browser
    assert "desktop" not in elevated.passed_limits(cfg)
    monkeypatch.setattr(cp, "up", lambda port: pytest.fail("started"))
    before = threading.active_count()
    cp.warm(cfg)
    assert threading.active_count() == before


def test_chosen_it_works_in_apps_and_on_the_screen(tmp_path, monkeypatch):
    from cuse import elevated
    cfg = loaded(tmp_path, ON + '[desktop]\nhandover = "on"\n')
    assert who(cfg) == BY_CONTROL and cfg.desktop["handover"] == "on"
    assert "drives" not in cfg.browser                      # no faster through control: as it was
    assert elevated.passed_limits(cfg)["desktop"] == {"reads": "control", "acts": "control"}


def test_what_the_person_wrote_in_desktop_stays(tmp_path):
    from types import SimpleNamespace
    from cuse.tools import app, screen
    ctx = SimpleNamespace(state={}, config=loaded(tmp_path / "a", ON + '[desktop]\nreads = "python"\n'))
    assert (app._reads(ctx), app._acts(ctx), screen._by_control(ctx)) == ("python", "python", False)     # the other two need reads
    assert who(loaded(tmp_path / "b", ON + '[desktop]\nlooks = "python"\n')) == {**BY_CONTROL, "looks": "python"}


def test_a_project_file_does_not_choose_it(tmp_path):
    cfg = loaded(tmp_path, project=ON)
    assert who(cfg) == {} and "control" in cfg.ignored


def test_installed_is_the_carried_one_or_the_persons_own(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "installed", INSTALLED)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert not cp.installed()
    exe = tmp_path / "local" / "Control" / "bin" / "controld.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert cp.installed()
    exe.unlink()
    carry(tmp_path / "app", monkeypatch)
    monkeypatch.setattr(cp, "_sha256", lambda p: pytest.fail("every load of the settings would read 170 MB"))
    assert cp.installed()
    monkeypatch.setattr(sys, "platform", "linux")
    assert not cp.installed()


def test_the_settings_check_knows_it():
    from cuse import schema
    assert schema.check(ON) == [] and "`use`" in schema.check('[control]\nuse = "yes"\n')[0]


def test_an_installed_cuse_without_the_folder_uses_the_one_the_person_added(tmp_path, monkeypatch):
    """The installer is built without control by default, and the pin stays in the code."""
    monkeypatch.setattr(cp.control_pin, "MANIFEST_SHA256", "a" * 64)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app" / "cuse-server.exe"))
    assert cp.program("controld.exe") is None and not cp.up(free_port())
    folder = installed(tmp_path, "controld.exe", "control-worker.exe")
    assert cp.program("controld.exe") == str(folder / "controld.exe")
    assert cp.program("control-worker.exe", administrator=True) is None      # that folder can be written by any program


def test_a_run_with_neither_program_looks_for_neither(tmp_path, monkeypatch):
    """cuse alone: no server, no control, not even a look at their ports."""
    from cuse import loop, monitor
    from .test_loop import PLAN, Checker, Driver, Gate, Strong, done, reply
    monkeypatch.setattr(cp, "_answers", lambda port: pytest.fail("looked for control"))
    monkeypatch.setattr(monitor, "_answers", lambda: pytest.fail("looked for watch-mon"))
    cfg = loaded(tmp_path)
    cfg.root = tmp_path
    out = loop.run("say hi", config=cfg, driver=Driver(reply(PLAN), reply(done("hi"))), gate=Gate(), checker=Checker(True), strong=Strong())
    assert out.status == "done" and cfg.mcp == {}
