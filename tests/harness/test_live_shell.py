"""Live shell (docs/designs/live-view.md, A): output as it prints, safe to show, and Stop command."""
import subprocess
import sys
import threading
import time

import pytest

from cuse.config import load
from cuse.live_output import MASK, ShellStream, display
from cuse.tools import registry
from cuse.tools import shell as shell_tools
from cuse.types import Context


@pytest.fixture
def ctx(tmp_path):
    c = Context(goal="test", session=None, workdir=tmp_path, config=load())
    yield c
    shell_tools.close(c)


def run(ctx, command, timeout=0, background=False, call="c1"):
    ctx.state["call_id"] = call
    try:
        return registry.get("shell_run").run({"command": command, "shell": "powershell", "timeout": timeout,
                                              "background": background}, ctx)
    finally:
        ctx.state.pop("call_id", None)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def stream(**kw):
    sent = []
    return ShellStream(sent.append, **kw), sent


def text_of(sent, call="c1"):
    return "".join(m.get("text", "") for m in sent if m["call"] == call)


# ---------------------------------------------------------------- the result is unchanged

def test_result_is_the_same_with_and_without_a_watcher(ctx):
    command = "Write-Output one; Write-Error 'bad thing'; Write-Output two; exit 3"
    plain = run(ctx, command)
    seen = []
    ctx.state["on_output"] = lambda call, text, info=None: seen.append((call, text, info))
    watched = run(ctx, command)
    assert (plain.text, plain.ok, plain.changed) == (watched.text, watched.ok, watched.changed)
    assert {k: v for k, v in plain.data.items() if k != "seconds"} == \
           {k: v for k, v in watched.data.items() if k != "seconds"}
    assert plain.text.startswith("exit 3") and "bad thing" in plain.text and "one" in plain.text
    assert seen[0] == ("c1", "", {"command": command})
    assert seen[-1][2]["done"] and seen[-1][2]["code"] == 3 and not seen[-1][2]["stopped"]
    assert "two" in "".join(t for _, t, _ in seen)


def test_timeout_result_is_unchanged_in_shape(ctx):
    ctx.state["on_output"] = lambda *a: None
    r = run(ctx, "Write-Output early; Start-Sleep 30", timeout=2)
    assert not r.ok and r.text.startswith("stopped after 2 s") and "early" in r.text and r.data["exit"] is None


def test_no_call_id_means_no_watching(ctx):
    seen = []
    ctx.state["on_output"] = lambda *a: seen.append(a)
    r = registry.get("shell_run").run({"command": "Write-Output hi", "shell": "powershell", "timeout": 0,
                                       "background": False}, ctx)
    assert r.ok and seen == [] and not ctx.state.get("running")


# ---------------------------------------------------------------- lines arrive one by one

def test_lines_arrive_as_they_are_printed(ctx):
    seen = []
    ctx.state["on_output"] = lambda call, text, info=None: seen.append((time.monotonic(), text, info))
    run(ctx, "1..3 | ForEach-Object { Write-Output \"line $_\"; Start-Sleep -Milliseconds 700 }")
    times = {n: next(t for t, text, _ in seen if f"line {n}" in text) for n in (1, 2, 3)}
    assert times[2] - times[1] > 0.4 and times[3] - times[2] > 0.4


def test_the_stream_sends_complete_lines_at_once_and_holds_an_unfinished_one():
    s, sent = stream()
    s("c1", "", {"command": "x"})
    s("c1", "first line\nsecond li")
    assert sent[-1]["text"] == "first line\n"
    s("c1", "", {"done": True, "code": 0, "seconds": 1.0})
    assert sent[-1] == {"call": "c1", "text": "second li", "done": True, "code": 0, "seconds": 1.0, "stopped": False}


def test_at_most_one_message_per_interval_per_call():
    clock = Clock()
    s, sent = stream(clock=clock)
    s("c1", "", {"command": "x"})
    for n in range(5):
        s("c1", f"{n}\n")
        clock.t += 0.01
    assert [m["text"] for m in sent[1:]] == ["0\n"]            # the rest wait for the interval
    time.sleep(0.25)                                           # the timer sends them together
    assert [m["text"] for m in sent[1:]] == ["0\n", "1\n2\n3\n4\n"]


# ---------------------------------------------------------------- a flood is cut

def test_a_flood_loses_its_middle():
    clock = Clock()
    s, sent = stream(clock=clock)
    s("c1", "", {"command": "x"})
    for n in range(100):                        # 100 x 10 000 characters in one second
        s("c1", f"{n:04d}" + "x" * 9995 + "\n")
    clock.t += 1.5
    s("c1", "the end\n")
    s("c1", "", {"done": True, "code": 0, "seconds": 2})
    shown = text_of(sent)
    assert len(shown) < 300_000 and shown.startswith("0000")
    assert ShellStream.SKIPPED.strip() in shown and shown.rstrip().endswith("the end")
    assert "0099" not in shown


# ---------------------------------------------------------------- secrets

def test_a_secret_split_across_two_chunks_is_masked():
    secrets = []
    s, sent = stream(secrets=secrets)
    secrets.append("hunter2-very-secret")       # the loop adds it during the run
    s("c1", "", {"command": "x"})
    s("c1", "token is hunter2-ve")
    s("c1", "ry-secret and more\n")
    s("c1", "key sk-abcdefgh")
    s("c1", "ijklmnop\n")
    s("c1", "", {"done": True, "code": 0, "seconds": 1})
    shown = text_of(sent)
    assert "hunter2" not in shown and "secret and" not in shown.replace(MASK, "")
    assert f"token is {MASK} and more" in shown and f"key sk-{MASK}" in shown and "ijkl" not in shown


def test_a_secret_across_the_hold_back_edge_of_a_long_line_is_masked():
    s, sent = stream(keys=["KEYVALUE1234567890"])
    s("c1", "", {"command": "x"})
    s("c1", "a" * 290 + "KEYVALUE12345")             # the 200-character cut falls inside it
    s("c1", "67890 tail\n")
    s("c1", "", {"done": True, "code": 0, "seconds": 1})
    shown = text_of(sent)
    assert "KEYVALUE" not in shown and "67890" not in shown and f"{MASK} tail" in shown


def test_the_command_line_is_masked():
    s, sent = stream(keys=["topsecretkey"])
    s("c1", "", {"command": "curl -H 'x: topsecretkey' host"})
    assert "topsecretkey" not in sent[0]["command"] and MASK in sent[0]["command"]


# ---------------------------------------------------------------- escape codes (stripped on the server)

def test_only_colour_codes_are_kept():
    raw = ("\x1b[31mred\x1b[0m \x1b]52;c;aGVsbG8=\x07clip \x1b]8;;http://example.test/\x1b\\link\x1b]8;;\x1b\\ "
           "\x1b[2J\x1b[10;5H\x1b]0;a title\x07\x1b7\x1b8\x9b2Jend\r\n")
    shown = display(raw)
    assert shown.startswith("\x1b[31mred\x1b[0m ")
    assert "52;" not in shown and "example.test" not in shown and "title" not in shown
    assert "\x1b[2J" not in shown and "\x1b[10;5H" not in shown and "\x9b" not in shown
    assert [c for c in shown.replace("\x1b[31m", "").replace("\x1b[0m", "") if c == "\x1b"] == []
    assert "clip" in shown and "link" in shown and shown.endswith("end\n")


def test_an_escape_split_across_chunks_is_still_removed():
    s, sent = stream()
    s("c1", "", {"command": "x"})
    s("c1", "before \x1b]52;c;aGVsbG8gd29y")
    s("c1", "bGQ=\x07after\n")
    s("c1", "", {"done": True, "code": 0, "seconds": 1})
    shown = text_of(sent)
    assert shown == "before after\n"


# ---------------------------------------------------------------- Stop command

def test_stop_ends_only_that_command(ctx):
    outsider = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        seen = []
        ctx.state["on_output"] = lambda call, text, info=None: seen.append((call, text, info))
        bg = run(ctx, "Start-Sleep 30", background=True, call="c0")
        assert bg.ok and "c0" in ctx.state["running"]
        result = {}
        t = threading.Thread(target=lambda: result.update(r=run(ctx, "Write-Output going; Start-Sleep 30")))
        t.start()
        deadline = time.monotonic() + 10
        while "c1" not in ctx.state.get("running", {}) and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(1.0)
        started = time.monotonic()
        ctx.state["running"]["c1"]()
        t.join(15)
        r = result["r"]
        assert time.monotonic() - started < 10
        assert not r.ok and r.text.startswith(shell_tools.STOPPED) and r.data["stopped"] and "going" in r.text
        assert "c1" not in ctx.state["running"]
        assert ctx.state["shells"]["bg1"].proc.poll() is None        # the background command goes on
        assert outsider.poll() is None                               # and so does a process it did not start
        end = [i for c, _, i in seen if c == "c1" and i and i.get("done")]
        assert end and end[0]["stopped"] and end[0]["code"] is None
        ctx.state["running"]["c0"]()                                 # its own Stop ends it
        deadline = time.monotonic() + 10
        while ctx.state["shells"]["bg1"].proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        out = registry.get("shell_output").run({"id": "bg1"}, ctx)
        assert shell_tools.STOPPED in out.text
    finally:
        outsider.kill()


def test_a_background_command_keeps_one_block_and_ends_it(ctx):
    seen = []
    ctx.state["on_output"] = lambda call, text, info=None: seen.append((call, text, info))
    run(ctx, "Write-Output a; Start-Sleep -Milliseconds 800; Write-Output b", background=True, call="c0")
    deadline = time.monotonic() + 15
    while not any(i and i.get("done") for _, _, i in seen) and time.monotonic() < deadline:
        time.sleep(0.05)
    ctx.state["call_id"] = "c9"
    registry.get("shell_output").run({"id": "bg1"}, ctx)
    starts = [i for _, _, i in seen if i and "command" in i]
    assert len(starts) == 1 and starts[0]["background"]
    assert {c for c, _, _ in seen} == {"c0"}
    assert "b" in "".join(t for _, t, _ in seen)
    assert [i for _, _, i in seen if i and i.get("done")][0]["code"] == 0
    assert "c0" not in ctx.state.get("running", {})


def test_the_loop_names_the_running_exec_call_and_clears_it(tmp_path):
    from cuse import loop
    from cuse.session import Session
    from cuse.types import Tool, ToolResult
    ctx = Context(goal="g", session=Session.new("g", root=tmp_path / "s"), workdir=tmp_path, config=load())
    seen = []
    tool = Tool(name="x_exec", description="", parameters={}, toolset="shell", effect="exec",
                run=lambda a, c: (seen.append(c.state.get("call_id")), ToolResult("ok"))[1])
    reader = Tool(name="x_read", description="", parameters={}, toolset="shell", effect="read",
                  run=lambda a, c: (seen.append(c.state.get("call_id")), ToolResult("ok"))[1])
    run = loop.Run(ctx, {"x_exec": tool, "x_read": reader}, driver=None, checker=None, strong=None, helper=None)
    run.call_tool(tool, {}, "call_7")
    run.call_tool(reader, {}, "call_8")
    assert seen == ["call_7", None] and "call_id" not in ctx.state


def test_a_run_in_the_app_streams_a_command_line_by_line(tmp_path):
    """The live check: a scripted run whose command prints a line a second; the hub's shell
    messages with their times; the stored result is the usual one."""
    from tests.harness.test_app_runs import Harness
    from tests.harness.test_loop import PLAN, done, reply

    class ShellHarness(Harness):
        def inject(self):
            return {**super().inject(), "toolsets": ["shell"]}

    command = "1..4 | ForEach-Object { Write-Output \"tick $_\"; Start-Sleep -Seconds 1 }"
    h = ShellHarness(tmp_path, [reply(PLAN), reply(("shell_run", {"command": command, "shell": "powershell", "timeout": 30,
                                                     "background": False})), reply(done())])
    t0 = time.monotonic()
    sid = h.runs.start("print four ticks")
    times = []
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            m = h.q.get(timeout=0.5)
        except Exception:
            if not h.runs.running(sid):
                break
            continue
        if m.get("type") == "shell":
            times.append((round(time.monotonic() - t0, 2), m))
    shell = [m for _, m in times]
    assert shell[0]["command"] == command and shell[0]["session"] == sid
    ticks = {n: next(t for t, m in times if f"tick {n}" in m.get("text", "")) for n in (1, 2, 3, 4)}
    assert all(0.6 < ticks[n + 1] - ticks[n] < 1.6 for n in (1, 2, 3)), ticks
    assert shell[-1]["done"] and shell[-1]["code"] == 0 and not shell[-1]["stopped"]
    print("\nlive timings (s since start):", [(t, m.get("text", "").strip() or ("done" if m["done"] else "start"))
                                              for t, m in times])
    stored = next(e for e in h.runs.events(sid) if e["type"] == "tool" and e["name"] == "shell_run")
    assert "exit 0\ntick 1\ntick 2\ntick 3\ntick 4" in stored["content"]
    assert not any(e["type"] == "shell" for e in h.runs.events(sid))       # nothing of it in the log


def test_runs_stop_call_refuses_what_is_not_running():
    from cuse.app.runs import Hub, Refused, Runs
    runs = Runs(Hub())
    with pytest.raises(Refused):
        runs.stop_call("nope", "c1")
