"""Hooks (docs/designs/hooks.md): reading [[hooks]], each exit code at each event, timeouts,
globs, order, and the five places the loop asks them. The hooks are real commands (a small
Python script), run through the system shell; the model is scripted."""
import json
import sys
import time

import pytest

from cuse import hooks, loop, prompts
from cuse.config import Config, load as load_config
from cuse.session import Session
from cuse.tools import registry
from cuse.types import Context, ToolResult

from .test_loop import PLAN, Checker, Driver, Gate, Strong, add, done, reply

SCRIPT = r'''
import json, os, sys, time
code, log, out, err, sleep = sys.argv[1:6]
data = json.loads(sys.stdin.read() or "{}")
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps(data) + "\n")
time.sleep(float(sleep))
if out != "-":
    print(out.replace("_", " "))
if err != "-":
    print(err.replace("_", " "), file=sys.stderr)
if code == "once":                      # block the first time only
    marker = log + ".once"
    if not os.path.exists(marker):
        open(marker, "w").close()
        sys.exit(2)
    sys.exit(0)
sys.exit(int(code))
'''


@pytest.fixture(autouse=True)
def only_core_and_test_tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    add("echo")


@pytest.fixture
def hook(tmp_path):
    """hook(on, code=0, out="-", err="-", sleep=0, match=None, timeout=None, name="h") -> the
    [[hooks]] entry; each run of it appends its payload to tmp_path/<name>.jsonl."""
    script = tmp_path / "hook.py"
    script.write_text(SCRIPT, encoding="utf-8")

    def make(on, code=0, out="-", err="-", sleep=0, match=None, timeout=None, name="h"):
        log = tmp_path / f"{name}.jsonl"
        entry = {"on": on, "run": f'"{sys.executable}" "{script}" {code} "{log}" {out} {err} {sleep}'}
        if match is not None:
            entry["match"] = match
        if timeout is not None:
            entry["timeout"] = timeout
        return entry
    return make


def seen(tmp_path, name="h"):
    p = tmp_path / f"{name}.jsonl"
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def ctx_for(tmp_path, entries):
    config = Config(root=tmp_path, hooks=entries)
    session = Session.new("the goal", root=tmp_path / "runs")
    return Context(goal="the goal", session=session, workdir=tmp_path, config=config, depth=0)


def logged(ctx):
    return [e for e in ctx.session.events() if e["type"] == "hook"]


# ---- reading the settings ----------------------------------------------------------------------

def test_config_reads_hooks_in_file_order(tmp_path):
    toml = tmp_path / "cuse.toml"
    toml.write_text('[[hooks]]\non = "before_tool"\nmatch = "shell_*"\nrun = "a"\n\n'
                    '[[hooks]]\non = "finish"\nrun = "b"\ntimeout = 500\n', encoding="utf-8")
    cfg = load_config(toml)
    got = hooks.load(cfg)
    assert [(h.on, h.run, h.match) for h in got] == [("before_tool", "a", "shell_*"), ("finish", "b", "")]
    assert got[0].timeout == hooks.DEFAULT_TIMEOUT and got[1].timeout == hooks.MAX_TIMEOUT


@pytest.mark.parametrize("entry, says", [
    ({"on": "before_tools", "run": "x"}, "on = 'before_tools'"),
    ({"on": "finish"}, "run"),
    ({"on": "finish", "run": "  "}, "run"),
    ({"on": "finish", "run": "x", "timeout": 0}, "timeout"),
    ({"on": "finish", "run": "x", "timeout": "10"}, "timeout"),
    ({"on": "finish", "run": "x", "when": "always"}, "unknown key 'when'"),
    ({"on": "before_tool", "run": "x", "match": 3}, "match"),
    ("python x.py", "not a table"),
])
def test_a_bad_entry_is_an_error_naming_it(entry, says):
    with pytest.raises(hooks.HookError) as e:
        hooks.load(Config(hooks=[{"on": "run_end", "run": "fine"}, entry]))
    assert "entry 2" in str(e.value) and says in str(e.value)


def test_a_table_instead_of_a_list_is_still_checked(tmp_path):
    toml = tmp_path / "cuse.toml"
    toml.write_text('[hooks]\non = "nowhere"\nrun = "x"\n', encoding="utf-8")
    with pytest.raises(hooks.HookError):
        hooks.load(load_config(toml))


# ---- each exit code at each event ----------------------------------------------------------------

@pytest.mark.parametrize("event", hooks.EVENTS)
def test_exit_0_goes_on_and_stdout_is_a_note(tmp_path, hook, event):
    ctx = ctx_for(tmp_path, [hook(event, 0, out="all_good")])
    said = hooks.fire(event, ctx, tool="echo", args={}, result=ToolResult("r"), answer="a", status="done")
    assert (said.blocked, said.notes) == (False, ["all good"])
    [e] = logged(ctx)
    assert (e["on"], e["code"], e["blocked"], e["note"]) == (event, 0, False, "all good") and "error" not in e


@pytest.mark.parametrize("event", hooks.EVENTS)
def test_exit_2_blocks_only_where_a_no_is_heard(tmp_path, hook, event):
    ctx = ctx_for(tmp_path, [hook(event, 2, out="ignored", err="no_shell_today")])
    said = hooks.fire(event, ctx, tool="echo", args={}, result=ToolResult("r"), answer="a", status="done")
    [e] = logged(ctx)
    if event in hooks.BLOCKING:
        assert said.blocked and said.reason == "no shell today" and e["blocked"] and e["reason"] == "no shell today"
    else:
        assert not said.blocked and "cannot block" in e["error"]
    assert said.notes == [] and e["code"] == 2


@pytest.mark.parametrize("event", hooks.EVENTS)
def test_any_other_exit_is_an_error_and_the_run_goes_on(tmp_path, hook, event):
    ctx = ctx_for(tmp_path, [hook(event, 1, out="half_said", err="boom")])
    said = hooks.fire(event, ctx, tool="echo", args={}, result=ToolResult("r"), answer="a", status="done")
    assert (said.blocked, said.notes) == (False, [])
    [e] = logged(ctx)
    assert e["code"] == 1 and e["error"].startswith("exit 1") and "boom" in e["error"]


def test_a_block_with_no_stderr_still_gives_a_reason(tmp_path, hook):
    ctx = ctx_for(tmp_path, [hook("before_tool", 2)])
    said = hooks.fire("before_tool", ctx, tool="echo", args={})
    assert said.blocked and "a hook said no" in said.reason


def test_a_hook_that_runs_too_long_is_stopped_and_ignored(tmp_path, hook):
    ctx = ctx_for(tmp_path, [hook("before_tool", 2, err="late", sleep=20, timeout=1)])
    start = time.monotonic()
    said = hooks.fire("before_tool", ctx, tool="echo", args={})
    assert time.monotonic() - start < 10
    assert not said.blocked
    [e] = logged(ctx)
    assert e["code"] is None and "timed out" in e["error"]


def test_a_command_that_does_not_exist_is_an_error(tmp_path):
    ctx = ctx_for(tmp_path, [{"on": "run_start", "run": "no-such-command-cuse-test"}])
    said = hooks.fire("run_start", ctx)
    assert not said.blocked and "error" in logged(ctx)[0]


def test_the_glob_picks_the_tools(tmp_path, hook):
    ctx = ctx_for(tmp_path, [hook("before_tool", 2, match="shell_*")])
    assert hooks.fire("before_tool", ctx, tool="shell_run", args={}).blocked
    assert not hooks.fire("before_tool", ctx, tool="files_read", args={}).blocked
    assert len(seen(tmp_path)) == 1


def test_hooks_run_in_file_order_and_the_first_block_wins(tmp_path, hook):
    ctx = ctx_for(tmp_path, [hook("before_tool", 0, out="first", name="a"),
                             hook("before_tool", 2, err="second_says_no", name="b"),
                             hook("before_tool", 0, out="third", name="c")])
    said = hooks.fire("before_tool", ctx, tool="echo", args={})
    assert said.blocked and said.reason == "second says no" and said.notes == ["first"]
    assert [len(seen(tmp_path, n)) for n in "abc"] == [1, 1, 0]
    ctx = ctx_for(tmp_path, [hook("after_tool", 0, out="one", name="d"), hook("after_tool", 0, out="two", name="e")])
    assert hooks.fire("after_tool", ctx, tool="echo", args={}, result=ToolResult("x")).notes == ["one", "two"]


def test_what_a_hook_is_given(tmp_path, hook):
    ctx = ctx_for(tmp_path, [hook(e, 0, name=e) for e in hooks.EVENTS])
    hooks.fire("run_start", ctx)
    hooks.fire("before_tool", ctx, tool="echo", args={"text": "hi"})
    hooks.fire("after_tool", ctx, tool="echo", args={"text": "hi"}, result=ToolResult("x" * 9000, changed=True))
    hooks.fire("finish", ctx, answer="42")
    hooks.fire("run_end", ctx, answer="42", status="done")
    base = {"session": ctx.session.id, "goal": "the goal", "workdir": str(tmp_path), "depth": 0}
    [start] = seen(tmp_path, "run_start")
    assert start == {"v": 1, "event": "run_start", **base}
    [before] = seen(tmp_path, "before_tool")
    assert before == {"v": 1, "event": "before_tool", **base, "tool": "echo", "args": {"text": "hi"}}
    [after] = seen(tmp_path, "after_tool")
    assert after["result"]["ok"] is True and after["result"]["changed"] is True
    assert len(after["result"]["text"]) == hooks.RESULT_CHARS
    assert seen(tmp_path, "finish")[0]["answer"] == "42"
    assert {k: seen(tmp_path, "run_end")[0][k] for k in ("answer", "status")} == {"answer": "42", "status": "done"}


def test_the_home_folder_is_the_working_folder(tmp_path):
    ctx = ctx_for(tmp_path, [{"on": "run_start", "run": f'"{sys.executable}" -c "import os; print(os.getcwd())"'}])
    assert hooks.fire("run_start", ctx).notes == [str(tmp_path)]


def test_a_long_note_is_cut(tmp_path):
    ctx = ctx_for(tmp_path, [{"on": "run_start", "run": f'"{sys.executable}" -c "print(\'x\' * 5000)"'}])
    assert len(hooks.fire("run_start", ctx).notes[0]) == hooks.NOTE_CHARS


# ---- in the loop ---------------------------------------------------------------------------------

def run_with(tmp_path, entries, *script, checker=None):
    config = Config(root=tmp_path, hooks=entries)
    driver = Driver(*script)
    out = loop.run("find the answer", config=config, driver=driver, gate=Gate(), checker=checker or Checker(True),
                   toolsets=["test"], strong=Strong())
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def kinds(session, type_):
    return [e for e in session.events() if e["type"] == type_]


def test_a_before_tool_block_is_a_refusal_and_the_run_carries_on(tmp_path, hook):
    ran = []
    add("echo", run=lambda a, c: ran.append(a) or ToolResult("echoed"))
    out, driver, s = run_with(tmp_path, [hook("before_tool", 2, err="not_echo", match="ech?")],
                              reply(PLAN), reply(("echo", {"text": "hi"})), reply(done()))
    assert out.status == "done" and ran == []
    echo = [e for e in kinds(s, "tool") if e["name"] == "echo"][0]
    assert not echo["ok"] and echo["content"] == prompts.HOOK_BLOCKED.format(reason="not echo")
    assert [e["tool"] for e in kinds(s, "hook")] == ["echo"]      # the glob left update_plan and finish alone


def test_a_before_tool_hook_is_asked_only_after_the_gate_says_yes(tmp_path, hook):
    out, _, s = run_with(tmp_path, [hook("before_tool", 0, match="echo")],
                         reply(PLAN), reply(("echo", {"text": "hi"})), reply(done()))
    config = Config(root=tmp_path, hooks=[hook("before_tool", 0, match="echo", name="denied")])
    loop.run("g", config=config, driver=Driver(reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())),
             gate=Gate({"echo": "deny"}), checker=Checker(True), toolsets=["test"], strong=Strong())
    assert len(seen(tmp_path)) == 1 and seen(tmp_path, "denied") == []


def test_after_tool_notes_reach_the_model_as_hook_reminders(tmp_path, hook):
    out, driver, s = run_with(tmp_path, [hook("after_tool", 0, out="echo_ran_fine", match="echo")],
                              reply(PLAN), reply(("echo", {"text": "hi"})), reply(done()))
    [r] = [e for e in kinds(s, "reminder") if "hook" in e["kinds"]]
    assert r["content"] == prompts.HOOK_NOTE.format(note="echo ran fine")
    assert driver.seen[2]["messages"][-1]["content"] == r["content"]
    payload = seen(tmp_path)[0]
    assert payload["result"]["text"] == "echo hi" and payload["tool"] == "echo"


def test_after_tool_is_not_asked_for_a_call_that_did_not_run(tmp_path, hook):
    out, _, s = run_with(tmp_path, [hook("after_tool", 0)],
                         reply(("teleport", {"text": "no such tool"})), reply(PLAN), reply(done()))
    assert [p["tool"] for p in seen(tmp_path)] == ["update_plan"]      # not the refused echo, not finish


def test_a_finish_hook_blocks_once_then_the_second_finish_passes(tmp_path, hook):
    out, driver, s = run_with(tmp_path, [hook("finish", "once", err="report.md_is_missing")],
                              reply(PLAN), reply(done()), reply(done()), checker=Checker(True, True))
    assert out.status == "done" and out.verified == "yes"
    assert [(v["ok"], v.get("hook", False)) for v in kinds(s, "verify")] == [(True, False), (False, True), (True, False)]
    assert kinds(s, "verify")[1]["reason"] == "report.md is missing"
    assert driver.seen[2]["messages"][-1]["content"] == prompts.HOOK_FINISH.format(reason="report.md is missing")


def test_a_finish_hook_is_not_asked_when_the_verifier_refuses(tmp_path, hook):
    out, _, s = run_with(tmp_path, [hook("finish", 0)],
                         reply(PLAN), reply(done()), reply(done("43")), checker=Checker(False, True))
    assert out.status == "done" and len(seen(tmp_path)) == 1


def test_run_start_and_run_end(tmp_path, hook):
    out, driver, s = run_with(tmp_path, [hook("run_start", 0, out="house_rules:_be_brief", name="start"),
                                         hook("run_end", 2, out="bye", name="end")],
                              reply(PLAN), reply(done()))
    assert out.status == "done"
    assert driver.seen[0]["messages"][-1]["content"] == prompts.HOOK_NOTE.format(note="house rules: be brief")
    assert seen(tmp_path, "end")[0]["status"] == "done"
    events = s.events()
    assert events[-1]["type"] == "end" and events[-2]["type"] == "hook" and events[-2]["on"] == "run_end"


def test_a_crashing_hook_at_every_event_changes_nothing(tmp_path, hook):
    out, _, s = run_with(tmp_path, [hook(e, 1, err="crash") for e in hooks.EVENTS],
                         reply(PLAN), reply(("echo", {"text": "hi"})), reply(done()))
    assert (out.status, out.verified) == ("done", "yes")
    assert all("error" in e for e in kinds(s, "hook")) and len(kinds(s, "hook")) >= 7


def test_a_bad_entry_ends_the_run_at_the_start_with_the_reason(tmp_path):
    driver = Driver()
    out = loop.run("g", config=Config(root=tmp_path, hooks=[{"on": "later", "run": "x"}]), driver=driver,
                   gate=Gate(), checker=Checker(), toolsets=["test"], strong=Strong())
    assert out.status == "error" and "entry 1" in out.answer and driver.seen == []


# ---- W17: typed answers, built-in kinds, the approval event ------------------------------------

def _py(tmp_path, body, name="j.py"):
    s = tmp_path / name
    s.write_text(body, encoding="utf-8")
    return f'"{sys.executable}" "{s}"'


def test_a_json_answer_blocks_where_a_no_is_heard_and_unknown_fields_are_errors(tmp_path):
    block = _py(tmp_path, 'print(\'{"decision": "block", "reason": "not today"}\')', "b.py")
    odd = _py(tmp_path, 'print(\'{"decision": "allow", "grant": true}\')', "o.py")
    ctx = ctx_for(tmp_path, [{"on": "approval", "run": block}])
    said = hooks.fire("approval", ctx, tool="echo", args={}, kind="message", reason="r")
    assert said.blocked and said.reason == "not today"
    ctx = ctx_for(tmp_path, [{"on": "approval", "run": odd}])
    said = hooks.fire("approval", ctx, tool="echo", args={}, kind="message", reason="r")
    assert not said.blocked and "unknown fields" in logged(ctx)[0]["error"]


def test_an_approval_hook_can_refuse_but_never_answer_yes(tmp_path):
    from cuse.loop import _HookedApprover
    from cuse.types import Tool

    class Person:
        asked = 0

        def ask(self, tool, args, decision):
            Person.asked += 1
            return "no"

    class FakeRun:
        def __init__(self, said):
            self.said, self.session = said, Session.new("g", root=tmp_path / "r")

        def hook(self, event, **k):
            return self.said
    from cuse.types import Decision
    d = Decision("ask", "message", "it sends")
    yes_hook = hooks.HookResult(notes=['{"decision": "continue"} yes please'])
    assert _HookedApprover(Person(), FakeRun(yes_hook)).ask(Tool("t", "", {}, None, "test"), {}, d) == "no"
    assert Person.asked == 1                       # the person still decides
    no_hook = hooks.HookResult(blocked=True, reason="policy")
    assert _HookedApprover(Person(), FakeRun(no_hook)).ask(Tool("t", "", {}, None, "test"), {}, d) == "no"
    assert Person.asked == 1                       # refused without asking


def test_keep_is_heard_only_before_compaction(tmp_path):
    keep = _py(tmp_path, 'print(\'{"keep": "the invoice number"}\')', "k.py")
    ctx = ctx_for(tmp_path, [{"on": "before_compact", "run": keep}, {"on": "after_compact", "run": keep}])
    assert hooks.fire("before_compact", ctx, tokens=10).keep == "the invoice number"
    assert hooks.fire("after_compact", ctx, tokens=5).keep == ""
    assert "only heard" in logged(ctx)[-1]["error"]


def test_a_log_hook_chains_its_lines_and_masks_text(tmp_path):
    log = tmp_path / "audit.jsonl"
    ctx = ctx_for(tmp_path, [{"on": "before_tool", "kind": "log", "path": str(log)}])
    hooks.fire("before_tool", ctx, tool="echo", args={"text": "secret words", "id": 3})
    hooks.fire("before_tool", ctx, tool="echo", args={"id": 4})
    text = log.read_text(encoding="utf-8")
    assert hooks.verify_log(text) == 2 and "secret words" not in text
    assert hooks.verify_log(text.replace('"id": 3', '"id": 5')) == -1      # an earlier line edited


def test_facts_and_tests_kinds(tmp_path):
    (tmp_path / "FACTS.md").write_text("Use tabs.", encoding="utf-8")
    failing = _py(tmp_path, "import sys; print('1 failed'); sys.exit(1)", "t.py")
    ctx = ctx_for(tmp_path, [{"kind": "facts", "path": "FACTS.md"},
                             {"kind": "tests", "run": failing, "match_path": "*.py"}])
    assert "Use tabs." in hooks.fire("run_start", ctx).notes[0]
    said = hooks.fire("after_tool", ctx, tool="write_file", args={"path": "a.py"}, result=ToolResult("ok"))
    assert "1 failed" in said.notes[0]
    said = hooks.fire("after_tool", ctx, tool="write_file", args={"path": "b.txt"}, result=ToolResult("ok"))
    assert said.notes == []


# ---- trusted project hooks: loaded, command-only, sandboxed ----------------------------------

def test_project_hooks_load_as_sandboxed_commands_only(tmp_path):
    from types import SimpleNamespace as NS
    cfg = NS(hooks=[], project_hooks=[{"on": "run_start", "run": "echo hi"}])
    [h] = hooks.load(cfg)
    assert h.project and h.run == "echo hi"
    with pytest.raises(hooks.HookError, match="project hook may only"):
        hooks.load(NS(hooks=[], project_hooks=[{"on": "run_start", "kind": "log", "path": "C:/x.log"}]))


def test_a_project_hook_never_runs_outside_the_sandbox(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from cuse import sandbox
    monkeypatch.setattr(sandbox, "available", lambda: (False, "no sandbox here"))
    marker = tmp_path / "ran.txt"
    h = hooks.Hook("run_start", f'echo x > "{marker}"', project=True)
    code, _, _, _, error = hooks._call(h, {}, NS(config=NS(root=tmp_path), workdir=tmp_path))
    assert code is None and "only in the sandbox" in error and not marker.exists()


def test_a_project_hook_runs_in_the_sandbox(tmp_path):
    from types import SimpleNamespace as NS
    from cuse import sandbox
    if not sandbox.available()[0]:
        pytest.skip(sandbox.available()[1])
    h = hooks.Hook("run_start", "echo inside", project=True, timeout=30)
    # The working folder is not the home: the sandbox refuses a folder holding cuse's own files.
    work = tmp_path / "work"
    work.mkdir()
    code, out, _, _, error = hooks._call(h, {"event": "run_start"},
                                         NS(config=NS(root=tmp_path / "home"), workdir=work))
    assert (code, error) == (0, "") and "inside" in out


def test_trusted_project_servers_are_forced_into_the_sandbox():
    from types import SimpleNamespace as NS
    from cuse import mcp
    got = mcp.entries_of(NS(mcp={"mine": {"command": "a"}}, project_mcp={"notes": {"command": "b", "sandbox": "off"}}))
    assert got == {"mine": {"command": "a"}, "project-notes": {"command": "b", "sandbox": "on"}}


def test_cuse_hooks_verify_log_reports_intact_and_broken(tmp_path, capsys):
    from cuse import cli
    log = tmp_path / "audit.log"
    hooks._log_line(str(log), {"event": "a"})
    hooks._log_line(str(log), {"event": "b"})
    assert cli.hooks_command(["verify-log", str(log)]) == 0 and "intact, 2 lines" in capsys.readouterr().out
    log.write_text(log.read_text(encoding="utf-8").replace('"a"', '"x"'), encoding="utf-8")
    assert cli.hooks_command(["verify-log", str(log)]) == 1 and "BROKEN" in capsys.readouterr().out


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85"])
def test_a_line_separator_in_a_value_does_not_read_as_tampering(tmp_path, sep):
    """Issue 128: splitlines() cut the line there, on writing the next one and on checking."""
    log = tmp_path / "audit.jsonl"
    ctx = ctx_for(tmp_path, [{"on": "before_tool", "kind": "log", "path": str(log)}])
    for i in (1, 2, 3):
        hooks.fire("before_tool", ctx, tool="echo", args={"id": f"a{sep}b{i}"})
    text = log.read_text(encoding="utf-8")
    assert sep in text and hooks.verify_log(text) == 3
    assert hooks.verify_log(text.replace("b2", "b9")) == -1             # a changed line still shows
