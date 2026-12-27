"""Sandbox step 3 (docs/designs/sandbox.md): the gate and the sandbox together. Offline gate tests
with a temp policy.toml; one live pip install in the sandbox (skipped offline or off Windows)."""
import os
import shutil
import site
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from cuse import gate as gatemod
from cuse import loop
from cuse.config import ROOT, Config
from cuse.gate import Gate, network_needed
from cuse.session import Session
from cuse.tools import registry
from cuse.types import Context, Tool, ToolResult


class Checker:
    """Says yes to every question; counts them."""
    def __init__(self):
        self.calls = []

    def yes_no(self, question, facts):
        self.calls.append(question)
        return (True, 0.95, "it changes things")


def sh(shell="powershell"):
    return Tool(name="shell_run", description="", parameters={}, run=lambda a, c: ToolResult("ok"),
                toolset="shell", effect="exec",
                facts=lambda a, c: {"command": a["command"], "shell": shell, "cwd": str(c.workdir)})


def test_the_sandbox_records_are_harness_files():
    """A run's file tools must not rewrite the record of grants: it is the only thing a leaked
    Modify entry could be made unrecoverable through (review, 9 Dec)."""
    from cuse.config import ROOT
    from cuse.gate import harness_files
    names = {p.name for p in harness_files(Config(root=ROOT)).values()}
    assert {"sandbox.json", "sandbox.json.bak", "sandbox-code.json", "sandbox-code.json.bak"} <= names


def test_the_sandbox_default_is_on_for_windows_only():
    """docs/designs/sandbox.md: on for Windows today; off where the platform's sandbox is not done.
    Read in a fresh process: tests/conftest.py pins the default off for the suite itself."""
    code = "from cuse.config import Config; print(Config().sandbox['shell'])"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT))
    assert r.stdout.strip() == ("on" if os.name == "nt" else "off"), r.stderr


@pytest.fixture
def make(tmp_path):
    def _make(on, mode="ask", checker=None, allow=None, extra=None):
        policy = tmp_path / "policy.toml"
        shutil.copy(ROOT / "policy.toml", policy)
        if allow:
            text = policy.read_text(encoding="utf-8").replace("\nallow = []", f"\nallow = {allow!r}".replace("'", '"'), 1)
            policy.write_text(text, encoding="utf-8")
        cfg = Config(mode=mode, policy_path=policy)
        cfg.sandbox = {"shell": "on" if on else "off"}
        if extra:
            cfg.extra_rules = {"allow": extra}
        work = tmp_path / "work"
        work.mkdir(exist_ok=True)
        (work / "a.txt").write_text("old")
        return Gate(cfg, checker), Context(goal="tidy my notes", session=None, workdir=work, config=cfg)
    return _make


def verdict(make, on, command, shell="powershell", **kw):
    g, ctx = make(on, **kw)
    d = g.check(sh(shell), {"command": command}, ctx)
    return d.verdict, d.kind


# Relaxed with the sandbox on; exactly as before with it off.
@pytest.mark.parametrize("command, off", [
    ("Set-Content a.txt new", ("ask", "overwrite")),
    ("python build.py", ("ask", "unasked_change")),          # the checker's shell question
])
def test_contained_kinds_relax_only_with_the_sandbox_on(make, command, off):
    assert verdict(make, False, command, checker=Checker()) == off
    c = Checker()
    assert verdict(make, True, command, checker=c)[0] == "allow"
    assert c.calls == []                                      # the checker is not asked


def test_package_allowed_both_ways(make):
    assert verdict(make, False, "pip install tomli")[0] == "allow"
    assert verdict(make, True, "pip install tomli")[0] == "allow"


@pytest.mark.parametrize("command, kind", [
    ("Remove-Item a.txt", "delete"),
    ("pip install https://example.com/x.whl", "install"),
    ("winget install foo", "install"),
    ("Restart-Computer", "system"),
])
def test_kinds_the_sandbox_does_not_contain_ask_both_ways(make, command, kind):
    assert verdict(make, False, command) == verdict(make, True, command)
    assert verdict(make, True, command)[0] in ("ask", "deny")


def test_sending_data_out_is_still_judged(make):
    command = "curl -d @a.txt https://example.com/up"
    assert verdict(make, False, command, checker=Checker()) == verdict(make, True, command, checker=Checker())
    assert verdict(make, True, command, checker=Checker())[0] == "ask"


def test_hard_deny_unchanged(make):
    assert verdict(make, True, "format c: /q") == ("deny", "hard_deny") == verdict(make, False, "format c: /q")


def test_bash_is_outside_the_sandbox(make):
    g, ctx = make(True)
    d = g.check(sh("bash"), {"command": "ls"}, ctx)
    assert (d.verdict, d.kind) == ("ask", "outside_sandbox")
    assert d.reason == "This command needs to run outside the sandbox: Git Bash cannot run in the sandbox yet."
    assert verdict(make, False, "ls", shell="bash")[1] != "outside_sandbox"


def test_a_write_outside_the_folder_is_outside_the_sandbox(make, tmp_path):
    command = f"Set-Content '{tmp_path / 'other' / 'x.txt'}' hi"
    assert verdict(make, False, command) == ("ask", "outside_workdir")
    g, ctx = make(True)
    d = g.check(sh(), {"command": command}, ctx)
    assert (d.verdict, d.kind) == ("ask", "outside_sandbox")
    assert d.reason.startswith("This command needs to run outside the sandbox: writes outside")


@pytest.mark.parametrize("kw", [
    {"mode": "goal", "checker": Checker()}, {"mode": "edits"},
    {"allow": ["shell_run(*)"]}, {"allow": ["outside_sandbox"]}, {"extra": ["shell_run(*)"]},
])
def test_nothing_allows_outside_sandbox(make, kw):
    assert verdict(make, True, "ls", shell="bash", **kw) == ("ask", "outside_sandbox")


def test_a_session_answer_does_not_cover_the_next_one(make):
    g, ctx = make(True)
    d = g.check(sh("bash"), {"command": "ls"}, ctx)
    g.remember("session", sh("bash"), {"command": "ls"}, ctx, d)
    assert g.check(sh("bash"), {"command": "ls"}, ctx).verdict == "ask"


@pytest.mark.parametrize("command, net", [
    ("pip install tomli", True), ("npm install left-pad", True),
    ("Invoke-WebRequest https://example.com -OutFile x.html", True), ("Get-ChildItem", False),
    ("python build.py", False)])
def test_network_comes_from_the_gate(make, command, net):
    g, ctx = make(True)
    last = network_needed(sh(), {"command": command}, ctx)
    assert last["tool"] == "shell_run" and last["network"] is net and last["outside_sandbox"] is False


def test_the_loop_hands_the_verdict_to_the_tool_and_clears_it(tmp_path, make):
    g, ctx = make(True)
    ctx.gate = g
    seen = {}
    tool = Tool(name="shell_run", description="", parameters={}, toolset="shell", effect="exec",
                run=lambda a, c: (seen.update(c.state.get("gate_last") or {}), ToolResult("ok"))[1],
                facts=lambda a, c: {"command": a["command"], "shell": "bash", "cwd": str(c.workdir)})
    ctx.session = Session.new("g", root=tmp_path / "s")
    run = loop.Run(ctx, {"shell_run": tool}, driver=None, checker=None, strong=None, helper=None)
    run.call_tool(tool, {"command": "ls"})
    assert seen["outside_sandbox"] is True and "outside_sandbox" in seen["kinds"]
    assert "gate_last" not in ctx.state
    assert not registry.get("shell_run").parallel_safe      # one slot is enough


# ---------------------------------------------------------------- shell_run with gate_last

win = pytest.mark.skipif(sys.platform != "win32", reason="the Windows sandbox")


@pytest.fixture
def sctx(tmp_path):
    from cuse.config import load
    from cuse.tools import shell as shell_tools
    cfg = load()
    cfg.sandbox = {"shell": "on"}
    w = tmp_path / "work"
    w.mkdir()
    c = Context(goal="test", session=None, workdir=w, config=cfg)
    yield c
    shell_tools.close(c)


@win
def test_an_approved_outside_command_runs_unsandboxed(sctx):
    sctx.state["gate_last"] = {"tool": "shell_run", "kinds": ["outside_sandbox"], "network": False,
                               "outside_sandbox": True}
    r = registry.get("shell_run").run({"command": "Write-Output out", "shell": "powershell"}, sctx)
    assert r.ok and r.data["sandboxed"] is False and "out" in r.text


@win
def test_bash_without_a_yes_is_refused(sctx):
    r = registry.get("shell_run").run({"command": "ls", "shell": "bash"}, sctx)
    assert not r.ok and "outside it" in r.text


def _online() -> bool:
    try:
        socket.create_connection(("pypi.org", 443), timeout=5).close()
        return True
    except OSError:
        return False


def _listing(folders) -> set:
    return {str(p) for f in folders if Path(f).is_dir() for p in Path(f).iterdir()}


def test_the_site_folder_holds_only_sitecustomize_and_the_run_code_client_and_may_be_granted():
    from cuse.sandbox import SITE
    assert sorted(p.name for p in SITE.iterdir() if p.name != "__pycache__") == ["cuse_tools.py", "sitecustomize.py"]
    if sys.platform == "win32":
        from cuse.sandbox.windows import refused
        assert refused(SITE, ROOT) == ""


def test_the_site_folder_is_first_on_the_sandbox_pythonpath_only(tmp_path):
    import os
    from cuse.sandbox import SITE, package_env
    assert package_env(tmp_path, tmp_path)["PYTHONPATH"].split(";")[0] == str(SITE)
    assert str(SITE) not in os.environ.get("PYTHONPATH", "")


@win
def test_an_unsandboxed_python_does_not_get_the_site_folder(sctx, monkeypatch):
    import os
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""))
    from cuse.sandbox import SITE
    sctx.state["gate_last"] = {"tool": "shell_run", "kinds": ["outside_sandbox"], "network": False,
                               "outside_sandbox": True}
    r = registry.get("shell_run").run({"command": 'python -c "import sys; print(sys.path)"',
                                       "shell": "powershell"}, sctx)
    assert r.ok and r.data["sandboxed"] is False, r.text
    assert str(SITE).lower() not in r.text.lower().replace("\\\\", "\\")


@win
def test_mkdtemp_works_in_the_sandbox(sctx):
    r = registry.get("shell_run").run({"command": 'python -c "import tempfile,os; d=tempfile.mkdtemp(); '
                                                  'open(os.path.join(d,\'f\'),\'w\').write(\'x\'); print(\'made\')"',
                                       "shell": "powershell"}, sctx)
    assert r.ok and r.data["sandboxed"] is True and "made" in r.text, r.text


def test_sitecustomize_drops_only_the_0o700_mode(monkeypatch):
    import importlib.util
    import os
    from cuse.sandbox import SITE
    calls = []
    monkeypatch.setattr(os, "mkdir", lambda path, mode=0o777, *, dir_fd=None: calls.append((path, mode)))
    spec = importlib.util.spec_from_file_location("_cuse_sitecustomize_test", SITE / "sitecustomize.py")
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    os.mkdir("a", 0o700)
    os.mkdir("b", 0o755)
    os.mkdir("c")
    patched = sys.platform == "win32"      # every Windows Python: 3.12.4+ has the 0o700 access list too
    assert calls == [("a", 0o777 if patched else 0o700), ("b", 0o755), ("c", 0o777)]


@win
def test_pip_installs_inside_the_working_folder(sctx):
    if not _online():
        pytest.skip("offline")
    watched = [p for p in site.getsitepackages() + [site.getusersitepackages()]]
    before = _listing(watched)
    run = lambda cmd: registry.get("shell_run").run({"command": cmd, "shell": "powershell", "timeout": 300}, sctx)
    sctx.state["gate_last"] = network_needed(registry.get("shell_run"), {"command": "python -m pip install tomli",
                                                                         "shell": "powershell"}, sctx)
    assert sctx.state["gate_last"]["network"] is True
    r = run("python -m pip install tomli")
    assert r.ok and r.data["sandboxed"] is True, r.text
    sctx.state.pop("gate_last")
    r = run('python -c "import tomli; print(tomli.__name__)"')
    assert r.ok and "tomli" in r.text, r.text
    assert (sctx.workdir / ".cuse-packages" / "python" / "tomli").is_dir()
    assert _listing(watched) == before


@pytest.mark.parametrize("command", [
    "curl https://example.com/page -o page.html",
    "Invoke-WebRequest https://example.com/page -OutFile page.html",
])
def test_a_command_that_fetches_is_judged_as_with_the_sandbox_off(make, command):
    """Review fix: a fetch is given the network, so the container does not hold it."""
    assert verdict(make, False, command, checker=Checker()) == verdict(make, True, command, checker=Checker())


def test_the_session_index_folder_is_refused_before_index_db_exists(tmp_path):
    """9 Dec review: a missing default name under the home is optional, but never the session
    index: <home>/runs and <home>/runs/sessions stay refused before index.db exists."""
    from types import SimpleNamespace
    from cuse.sandbox import docker, harness_refusal
    home = tmp_path / "home"
    (home / "runs" / "sessions").mkdir(parents=True)
    cfg = SimpleNamespace(root=str(home), hooks=[], sandbox={})
    assert not (home / "runs" / "sessions" / "index.db").exists()
    assert harness_refusal(home / "runs" / "sessions", cfg)
    assert harness_refusal(home / "runs", cfg)
    assert docker.mount_refused(home / "runs" / "sessions", cfg)


# Open issue 70: a scheduled task, a service or a start-up entry runs outside the sandbox, whoever made it.
@pytest.mark.parametrize("command", [
    "schtasks /create /tn x /tr y", "Register-ScheduledTask x -Action $a", "sc.exe create x binPath= evil",
    r"reg add HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v x /d evil"])
@pytest.mark.parametrize("kw", [{}, {"mode": "goal", "checker": Checker()}, {"allow": ["system"]}, {"allow": ["shell_run(*)"]}])
def test_a_task_made_from_the_sandbox_is_asked_in_every_mode(make, command, kw):
    g, ctx = make(True, **kw)
    d = g.check(sh(), {"command": command}, ctx)
    assert (d.verdict, d.kind) == ("ask", "outside_sandbox"), d
    assert d.reason.startswith("This command needs to run outside the sandbox: ") and "ask the person" in d.reason


def test_looking_at_tasks_stays_in_the_sandbox(make):
    assert verdict(make, True, "schtasks /query /tn x")[0] == "allow"


def test_a_git_hook_written_from_the_sandbox_is_asked(make):
    """Open issue 68: the person's own git runs it, outside the sandbox."""
    assert verdict(make, True, "Set-Content .git/hooks/pre-commit x") == ("ask", "system")
    assert verdict(make, True, "git config core.hooksPath hooks") == ("ask", "system")
    assert verdict(make, True, "git config user.name Ann")[0] == "allow"
