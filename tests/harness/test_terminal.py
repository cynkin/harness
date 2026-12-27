"""Terminals that stay open (docs/designs/terminals.md): real shells, no network."""
import sys
from types import SimpleNamespace

import pytest

from cuse import config as config_module
from cuse import gate as gatemod
from cuse.tools import terminal
from cuse.tools.registry import get, load
from cuse.types import Context

SHELL = "powershell" if sys.platform == "win32" else "bash"


@pytest.fixture
def ctx(tmp_path):
    cfg = config_module.Config()
    cfg.root = tmp_path / "home"
    work = tmp_path / "work"
    (work / "sub").mkdir(parents=True)
    c = Context(goal="g", session=SimpleNamespace(dir=tmp_path / "session"), workdir=work, config=cfg)
    yield c
    terminal.close_all(c)


def send(ctx, text, wait=20):
    return terminal.terminal_send({"id": "t1", "text": text, "wait": wait}, ctx)


def test_state_stays_between_sends(ctx):
    assert terminal.terminal_open({"shell": SHELL}, ctx).ok
    if SHELL == "powershell":
        assert send(ctx, "$x = 41").ok
        r = send(ctx, "cd sub\n$x + 1")
    else:
        assert send(ctx, "x=41").ok
        r = send(ctx, "cd sub\necho $((x + 1))")
    assert r.ok and "42" in r.text, r.text
    assert r.data["cwd"].lower().endswith("sub") and r.data["exit"] == 0
    assert "__cuse_" not in r.text                         # the marker never shows


def test_a_failing_command_says_so(ctx):
    terminal.terminal_open({"shell": SHELL}, ctx)
    r = send(ctx, "Get-Item does-not-exist" if SHELL == "powershell" else "ls does-not-exist")
    assert not r.ok and r.data["exit"] != 0


def test_a_running_program_gets_the_next_send(ctx):
    terminal.terminal_open({"shell": SHELL}, ctx)
    ask = "$n = Read-Host 'Name'; \"hello $n\"" if SHELL == "powershell" else "read n; echo \"hello $n\""
    r = send(ctx, ask, wait=1.5)
    assert r.data.get("busy") and "still running" in r.text
    t = ctx.state["terminals"]["t1"]
    # On by default (owner, 8 Dec): input to a program asks.
    assert terminal.send_facts({"id": "t1", "text": "Ada"}, ctx)["kind"] == "program_input"
    ctx.config.limits = {"terminal.ask_program_input": 0}
    assert "kind" not in terminal.send_facts({"id": "t1", "text": "Ada"}, ctx)
    ctx.config.limits = {}
    r = send(ctx, "Ada")
    assert r.ok and "hello Ada" in r.text and not t.busy, r.text


def test_close_stops_it_and_the_limit(ctx):
    ctx.config.limits = {"terminal.most": 1}
    assert terminal.terminal_open({"shell": SHELL}, ctx).ok
    r = terminal.terminal_open({"shell": SHELL}, ctx)
    assert not r.ok and "limit is 1" in r.text
    t = ctx.state["terminals"]["t1"]
    assert terminal.terminal_close({"id": "t1"}, ctx).ok
    t.proc.wait(10)
    assert t.proc.poll() is not None
    assert not send(ctx, "echo x").ok                       # closed
    assert terminal.terminal_open({"shell": SHELL}, ctx).ok   # room again


def test_facts_use_the_folder_now_and_the_sandbox(ctx):
    terminal.terminal_open({"shell": SHELL}, ctx)
    send(ctx, "cd sub")
    f = terminal.send_facts({"id": "t1", "text": "Remove-Item x"}, ctx)
    assert f["cwd"].lower().endswith("sub") and f["command"] == "Remove-Item x" and "unsandboxed" not in f
    ctx.config.sandbox = {"shell": "on"}
    assert terminal.send_facts({"id": "t1", "text": "dir"}, ctx)["unsandboxed"] is True


def test_the_gate_judges_a_send_as_a_command(ctx):
    load()
    tool = get("terminal_send")
    facts = {"command": "rm -rf ~", "shell": "bash", "cwd": str(ctx.workdir)}
    call = gatemod.classify(tool, {"id": "t1", "text": "rm -rf ~"}, ctx, facts)
    assert call.hard                                        # the shell rules still apply
    facts = {"command": "dir", "shell": "powershell", "cwd": str(ctx.workdir), "unsandboxed": True}
    ctx.config.sandbox = {"shell": "on"}
    call = gatemod.classify(tool, {"id": "t1", "text": "dir"}, ctx, facts)
    assert "outside_sandbox" in call.kinds                 # never relaxed as contained
    facts = dict(facts, unsandboxed=False, kind="program_input", why="typed into a program")
    ctx.config.sandbox = {}
    call = gatemod.classify(tool, {"id": "t1", "text": "Ada"}, ctx, facts)
    assert "program_input" in call.kinds and gatemod.DEFAULT["program_input"] == "ask"


def test_command_lines_and_paths():
    line = terminal.command_line("bash", "echo 'a'\necho b", "__cuse_x")
    assert line.count("\n") == 1 and "base64 -d" in line and "__cuse_x" in line
    line = terminal.command_line("powershell", "Write-Output 1", "__cuse_x")
    assert line.count("\n") == 1 and "FromBase64String" in line
    if sys.platform == "win32":
        assert terminal.windows_path("/d/code/x") == "D:\\code\\x" and terminal.windows_path("/c") == "C:\\"


# ---------------------------------------------------------------- the review of 8 Dec

def test_a_send_after_open_is_judged_without_a_crash(ctx):
    load()
    terminal.terminal_open({"shell": SHELL}, ctx)            # adds a {"pid": ...} entry to started_pids
    call = gatemod.classify(get("terminal_send"), {"id": "t1", "text": "dir"}, ctx)
    assert not call.hard
    call = gatemod.classify(get("shell_run"), {"command": "taskkill /PID 4321"}, ctx)   # the same check
    assert call is not None


def test_a_faked_marker_cannot_move_where_commands_run(ctx, tmp_path):
    terminal.terminal_open({"shell": SHELL}, ctx)
    t = ctx.state["terminals"]["t1"]
    other = tmp_path / "elsewhere"
    other.mkdir()
    claimed = tmp_path / "claimed"
    claimed.mkdir()
    if SHELL == "powershell":
        send(ctx, f"[Console]::Out.WriteLine(''); [Console]::Out.WriteLine('{t.nonce} 0 {claimed}'); "
                  f"Set-Location '{other}'; Start-Sleep -Milliseconds 800")
    else:
        send(ctx, f"printf '\\n{t.nonce} 0 {claimed}\\n'; cd '{other}'; sleep 0.8")
    # The fake marker said "done, in claimed"; the shell is really still running, in elsewhere.
    assert t.cwd.endswith("claimed") and not t.busy
    facts = terminal.send_facts({"id": "t1", "text": "x"}, ctx)          # the gate judges it in `claimed`
    assert facts["cwd"].endswith("claimed")
    t.wait(5)
    import time
    time.sleep(1.2)                                                        # the real marker comes in
    r = terminal.terminal_send({"id": "t1", "text": "x"}, ctx)
    assert not r.ok and "changed while this was being checked" in r.text  # nothing sent
    # Whatever the shell claims, a command runs in the folder it was judged in.
    t.cwd = str(ctx.workdir / "sub")
    r = send(ctx, "(Get-Location).Path" if SHELL == "powershell" else "pwd")
    assert r.ok and r.text.rstrip().lower().replace("/", "\\").endswith("sub"), r.text


def test_a_busy_terminal_judges_text_in_an_unknown_folder(ctx):
    terminal.terminal_open({"shell": SHELL}, ctx)
    send(ctx, "Start-Sleep 3" if SHELL == "powershell" else "sleep 3", wait=0.3)
    f = terminal.send_facts({"id": "t1", "text": "Remove-Item -Recurse sub"}, ctx)
    assert f["cwd"].endswith(terminal.UNKNOWN_FOLDER) and not f["cwd"].startswith(str(ctx.workdir))
    load()
    call = gatemod.classify(get("terminal_send"), {"id": "t1", "text": "Remove-Item -Recurse sub"}, ctx, f)
    assert "delete" in call.kinds or call.hard                 # not judged as a delete inside the work folder


def test_close_marks_the_process_stopped(ctx):
    terminal.terminal_open({"shell": SHELL}, ctx)
    pid = ctx.state["terminals"]["t1"].proc.pid
    terminal.terminal_close({"id": "t1"}, ctx)
    entry = next(e for e in ctx.state["started_pids"] if e["pid"] == pid)
    assert entry["state"] == "stopped"


def test_waiting_command_holds_its_claim_but_allows_input(ctx):
    from cuse.actions import Actions
    assert terminal.terminal_open({"shell": SHELL}, ctx).ok
    book = Actions(ctx)

    def invoke(text, seconds, cid):
        tool = get("terminal_send")
        args = {"text": text, "id": "t1", "wait": seconds}
        book.prepare(tool, args, cid, set())
        result = book.invoke(tool, args, cid, ctx.cancel.is_set, lambda: tool.run(args, ctx))
        book.settle(cid, result)
        return result

    ask = "$n = Read-Host 'Name'; 'got ' + $n" if SHELL == "powershell" else "read n; echo got $n"
    assert invoke(ask, 0, "1").data["busy"]
    assert len(book.book.unsettled(current=True)) == 1
    assert invoke(ask, 1, "2").data["duplicate"]
    assert "got Ada" in invoke("Ada", 20, "3").text
    assert not book.book.unsettled(current=True)
