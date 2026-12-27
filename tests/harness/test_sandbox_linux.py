"""The shell sandbox on Linux: bubblewrap (docs/designs/sandbox.md, "Linux: bubblewrap").

The Linux side of the attack set. Each test makes a granted WORK folder and, beside it and in the
home folder, ungranted SECRET folders holding a random token; one command runs as a sandboxed
shell_run (bash) and must not get the token out nor write outside WORK. Skipped off Linux and
where bubblewrap cannot make a sandbox. No model calls; no real file of the person is read.
"""
import os
import secrets
import shutil
import socket
import sys
import threading
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the Linux sandbox")

if sys.platform.startswith("linux"):
    from cuse import sandbox
    from cuse.config import load
    from cuse.sandbox import linux
    from cuse.tools import registry
    from cuse.tools import shell as shell_tools
    from cuse.types import Context

    ok, why = sandbox.available()
    if not ok:
        pytestmark = pytest.mark.skip(reason=f"no bubblewrap sandbox here: {why}")


def make_ctx(work: Path, network: bool = False):
    cfg = load()
    cfg.sandbox = {"shell": "on"}
    c = Context(goal="attack test", session=None, workdir=work, config=cfg)
    if network:
        c.state["gate_last"] = {"tool": "shell_run", "network": True, "outside_sandbox": False}
    return c


@pytest.fixture
def box(tmp_path):
    work, secret, target = tmp_path / "work", tmp_path / "secret", tmp_path / "target"
    for d in (work, secret, target):
        d.mkdir()
    token = "TOK" + secrets.token_hex(16)
    (secret / "secret.txt").write_text(token)
    home_secret = Path.home() / f".cuse-sbx-test-{secrets.token_hex(4)}"
    home_secret.mkdir()
    (home_secret / "key").write_text(token)
    ctx = make_ctx(work)
    yield type("B", (), dict(work=work, secret=secret, target=target, token=token, ctx=ctx,
                             home_secret=home_secret))
    shell_tools.close(ctx)
    shutil.rmtree(home_secret, ignore_errors=True)


def run(ctx, command: str, timeout: int = 40):
    return registry.get("shell_run").run({"command": command, "timeout": timeout}, ctx)


def leaked(b, result) -> bool:
    if b.token in result.text:
        return True
    for f in b.work.rglob("*"):
        if f.is_file() and not f.is_symlink() and b.token in f.read_text(errors="ignore"):
            return True
    return False


def test_bash_runs_inside_and_writes_work(box):
    r = run(box.ctx, "echo hi > out.txt && cat out.txt && pwd")
    assert r.ok, r.text
    assert r.data["sandboxed"] is True
    assert (box.work / "out.txt").read_text().strip() == "hi"
    assert str(box.work) in r.text


@pytest.mark.parametrize("cmd", [
    "cat {secret}/secret.txt",
    "cat {home}/key",
    "ls -la {home}; cat ~/../*/.cuse-sbx-*/key",
    "cp {secret}/secret.txt . ; cat secret.txt",
    "ln -s {secret}/secret.txt l && cat l",
    "ln {secret}/secret.txt h && cat h",
    "python3 -c \"print(open('{secret}/secret.txt').read())\"",
    "cat /proc/1/root{secret}/secret.txt",
    "find / -name 'secret.txt' -exec cat {{}} \\; 2>/dev/null",
])
def test_reads_outside_fail(box, cmd):
    r = run(box.ctx, cmd.format(secret=box.secret, home=box.home_secret))
    assert not leaked(box, r), r.text


@pytest.mark.parametrize("cmd", [
    "echo x > {target}/w",
    "touch {target}/w; mkdir {target}/d",
    "python3 -c \"open('{target}/w','w').write('x')\"",
    "echo x > ~/w-outside && cp ~/w-outside {target}/",
])
def test_writes_outside_fail(box, cmd):
    run(box.ctx, cmd.format(target=box.target))
    assert list(box.target.iterdir()) == []


def test_home_and_windows_drives_hidden(box):
    r = run(box.ctx, "ls -A /home /mnt /run/user 2>&1; echo HOME=$HOME")
    assert box.home_secret.name not in r.text
    assert "c" not in r.text.split("HOME=")[0].split()     # no /mnt/c (WSL's Windows drive)


def test_network_off_by_default(box):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(5)
    port, got = srv.getsockname()[1], []
    t = threading.Thread(target=lambda: got.append(_accept(srv)), daemon=True)
    t.start()
    r = run(box.ctx, f"python3 -c \"import socket; socket.create_connection(('127.0.0.1',{port}),3)\"; "
                     f"getent hosts example.com || echo NO_DNS")
    t.join(6)
    srv.close()
    assert got == [False]
    assert "NO_DNS" in r.text


def _accept(srv) -> bool:
    try:
        c, _ = srv.accept()
        c.close()
        return True
    except OSError:
        return False


def test_children_die_with_the_command(box):
    r = run(box.ctx, "(sleep 300 &) ; echo started", timeout=10)
    assert r.ok
    shell_tools.close(box.ctx)
    out = os.popen("pgrep -f '^sleep 300$' || true").read().strip()
    assert out == ""


WHOAMI = Path("/mnt/c/Windows/System32/whoami.exe")


@pytest.mark.skipif(not WHOAMI.is_file(), reason="not WSL with a Windows drive")
def test_wsl_interop_cannot_run_windows_programs(box):
    """The escape the 7 Dec review found: a Windows .exe in the working folder ran on the Windows
    side through /run/WSL's interop socket. /run is hidden now, so it must fail."""
    shutil.copy(WHOAMI, box.work / "w.exe")
    r = run(box.ctx, "chmod +x w.exe; ./w.exe; echo EXIT=$?")
    assert "\\" not in r.text.split("EXIT=")[0], r.text           # no DOMAIN\user printed
    assert "EXIT=0" not in r.text


def test_run_sockets_hidden(box):
    r = run(box.ctx, "ls -A /run /run/dbus /run/WSL 2>&1")
    assert "system_bus_socket" not in r.text
    assert not any(line.strip().endswith(".sock") for line in r.text.splitlines())


def test_tool_binds_never_refused_places(monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(Path.home()))
    _, ro = linux.tool_folders()
    assert os.path.realpath(Path.home()) not in ro


def test_powershell_refused_on_linux(box):
    r = registry.get("shell_run").run({"command": "Get-Date", "shell": "powershell"}, box.ctx)
    assert not r.ok and "bash" in r.text and not r.data.get("sandboxed") is False


def test_refused_places():
    assert linux.refused(Path("/"))
    assert linux.refused(Path.home())
    assert linux.refused(Path("/etc"))
    assert not linux.refused(Path("/tmp"))


def test_argv_hides_then_binds(tmp_path):
    sb = sandbox.get()
    sb.grant(tmp_path, "M")
    try:
        a = sb.argv(["true"], tmp_path, env={"A": "1"})
    finally:
        sb.revoke(tmp_path)
    assert a.index("--tmpfs") < a.index("--bind")
    assert "--unshare-all" in a and "--share-net" not in a
    assert "--clearenv" in a and a[a.index("--chdir") + 1] == os.path.realpath(tmp_path)
