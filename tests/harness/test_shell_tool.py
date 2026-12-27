"""shell_run and shell_output: harmless commands in tmp_path only."""
import time

import pytest

from cuse.config import load
from cuse.tools import registry
from cuse.tools import shell as shell_tools
from cuse.types import Context

HAS_BASH = __import__("agent.shell", fromlist=["bash_exe"]).bash_exe() is not None


@pytest.fixture
def ctx(tmp_path):
    c = Context(goal="test", session=None, workdir=tmp_path, config=load())
    yield c
    shell_tools.close(c)


def run(ctx, command, shell="powershell", timeout=0, background=False):
    return registry.get("shell_run").run({"command": command, "shell": shell, "timeout": timeout,
                                          "background": background}, ctx)


def test_schema_and_facts(ctx, tmp_path):
    tool = registry.get("shell_run")
    assert tool.effect == "exec"
    assert sorted(tool.parameters["required"]) == ["background", "command", "shell", "timeout"]
    assert tool.facts({"command": "dir", "shell": "powershell"}, ctx) == \
        {"command": "dir", "shell": "powershell", "cwd": str(tmp_path)}


def test_powershell_runs_in_the_workdir(ctx, tmp_path):
    (tmp_path / "marker.txt").write_text("x")
    r = run(ctx, "Write-Output hello; Get-ChildItem -Name")
    assert r.ok and r.text.startswith("exit 0") and "hello" in r.text and "marker.txt" in r.text


def test_failure_is_not_ok_and_keeps_stderr(ctx):
    r = run(ctx, "Write-Output before; Write-Error 'boom'; exit 3")
    assert not r.ok and r.text.startswith("exit 3") and "before" in r.text and "boom" in r.text


def test_ansi_codes_are_cleaned(ctx):
    r = run(ctx, 'Write-Output "$([char]27)[31mred$([char]27)[0m plain"')
    assert r.ok and "red plain" in r.text and "\x1b" not in r.text


@pytest.mark.skipif(not HAS_BASH, reason="Git bash is not installed")
def test_bash(ctx, tmp_path):
    r = run(ctx, "echo from-bash; pwd", shell="bash")
    assert r.ok and "from-bash" in r.text


def test_bad_shell(ctx):
    r = run(ctx, "echo x", shell="cmd")
    assert not r.ok and "powershell or bash" in r.text


def test_timeout_kills_and_suggests_background(ctx):
    started = time.monotonic()
    r = run(ctx, "Write-Output started; Start-Sleep -Seconds 20", timeout=2)
    assert time.monotonic() - started < 15
    assert r.uncertain and not r.ok and "stopped after 2 s" in r.text and "background" in r.text


def test_background_and_output(ctx):
    r = run(ctx, "Write-Output first; Start-Sleep -Seconds 2; Write-Output second; Start-Sleep -Seconds 30",
            background=True)
    assert r.ok and "bg1" in r.text
    job = ctx.state["shells"]["bg1"]
    out = registry.get("shell_output")
    deadline = time.monotonic() + 15
    seen = r.text
    while "second" not in seen and time.monotonic() < deadline:
        time.sleep(0.5)
        seen += out.run({"id": "bg1"}, ctx).text
    assert "first" in seen and "second" in seen
    r = out.run({"id": "bg1"}, ctx)
    assert "still running" in r.text and "first" not in r.text
    shell_tools.close(ctx)
    job.proc.wait(timeout=10)
    r = out.run({"id": "bg1"}, ctx)
    assert "ended" in r.text
    assert not out.run({"id": "bg9"}, ctx).ok


def test_background_that_ends(ctx):
    run(ctx, "Write-Output done-now", background=True)
    ctx.state["shells"]["bg1"].proc.wait(timeout=20)
    r = registry.get("shell_output").run({"id": "bg1"}, ctx)
    assert r.ok and "ended, exit 0" in r.text
