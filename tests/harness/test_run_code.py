"""run_code (docs/designs/run-code.md): the bridge, limits, output, the callable filter, substeps,
cancel and pause, and that it is not offered without the sandbox. Programs run in the REAL
sandbox ("cuse.code" AppContainer); skipped where it is unavailable. No model calls."""
import itertools
import sys
import threading
import time

import pytest

from cuse import code, loop
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Decision, Reply, Tool, ToolCall, ToolResult, Usage

registry.load()
PLAN = ("update_plan", {"steps": [{"text": "work", "status": "in_progress"}]})
_ids = itertools.count()
OK, WHY = code.available() if sys.platform == "win32" else (False, "not Windows")
real = pytest.mark.skipif(not OK, reason=f"the run_code sandbox is unavailable: {WHY}")


def reply(*calls):
    tool_calls, wire = [], []
    for name, args in calls:
        call = ToolCall(f"c{next(_ids)}", name, args)
        tool_calls.append(call)
        wire.append({"id": call.id, "type": "function", "function": {"name": name, "arguments": str(args)}})
    return Reply("", tool_calls, Usage(prompt=100, completion=10), {"role": "assistant", "content": "", "tool_calls": wire},
                 "fake", 0.01)


def done():
    return ("finish", {"status": "done", "answer": "ok", "evidence": "the tools said so"})


class Driver:
    def __init__(self, *script):
        self.script, self.calls, self.tools = list(script), 0, None

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        self.calls += 1
        self.tools = [t["function"]["name"] for t in tools or []]
        item = self.script.pop(0)
        return item(messages) if callable(item) else item


class Checker:
    def yes_no(self, question, facts):
        return (True, 0.9, "")


class Gate:
    def __init__(self, verdicts=None):
        self.verdicts, self.seen = verdicts or {}, []

    def check(self, tool, args, ctx):
        self.seen.append((tool.name, dict(args), dict(ctx.state.get("code_taint") or {})))
        return Decision(self.verdicts.get(tool.name, "allow"), "", "it acts")


@pytest.fixture(autouse=True)
def tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})

    def echo(a, ctx):
        ctx.state.setdefault("echoed", []).append(a.get("text"))
        return ToolResult(f"echo {a.get('text')}", data={"n": len(a.get("text") or "")})

    def page(a, ctx):
        return ToolResult(f"PAGE {a.get('url')}: the answer is 42", data={"url": a.get("url")})

    def slow(a, ctx):
        ctx.state["slow_started"] = time.monotonic()
        time.sleep(float(a.get("seconds") or 0))
        return ToolResult("slept")

    def broken(a, ctx):
        return ToolResult("it broke", ok=False)

    def table(a, ctx):
        return ToolResult("a table", data={"server": "s"}, structured={"rows": ["x" * int(a.get("size") or 0)]})

    for name, run, effect, set_, props in (
            ("table", table, "read", "test", {"size": {"type": "number"}}),
            ("echo", echo, "act", "test", {"text": {"type": "string"}}),
            ("slow", slow, "read", "test", {"seconds": {"type": "number"}}),
            ("broken", broken, "act", "test", {}),
            ("web_page", page, "read", "web", {"url": {"type": "string"}})):
        registry.register(Tool(name=name, description=name, parameters=params(props), run=run, toolset=set_,
                               effect=effect))


def go(tmp_path, *script, gate=None, state=None, limits=None, cancel=None):
    driver = Driver(*script)
    cfg = Config(root=tmp_path)
    cfg.limits.update({"run_code": 1, **(limits or {})})
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    out = loop.run("compute it", config=cfg, driver=driver, gate=gate or Gate(), checker=Checker(),
                   toolsets=["test", "web"], state=state if state is not None else {}, workdir=work,
                   cancel=cancel)
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def of(session, kind):
    return [e for e in session.events() if e["type"] == kind]


def program(s):
    return next(e for e in of(s, "tool") if e["name"] == "run_code")


# ---------------------------------------------------------------- offered or not

def test_on_by_default_for_large_models_where_the_sandbox_is(tmp_path):
    assert code.offered(Config(root=tmp_path), {}) == OK
    assert not code.offered(Config(root=tmp_path), {"tier": "small"})


def test_not_offered_when_off_or_small_or_without_the_sandbox(tmp_path, monkeypatch):
    cfg = Config(root=tmp_path)
    cfg.limits["run_code"] = 0
    assert not code.offered(cfg, {})                            # [limits] run_code = 0: off
    cfg.limits["run_code"] = 1
    assert not code.offered(cfg, {"tier": "small"})
    monkeypatch.setattr(code, "available", lambda: (False, "no sandbox"))
    assert not code.offered(cfg, {})
    _, driver, _ = go(tmp_path, reply(PLAN), reply(done()))
    assert "run_code" not in driver.tools


@real
def test_offered_when_on(tmp_path):
    _, driver, _ = go(tmp_path, reply(PLAN), reply(done()))
    assert "run_code" in driver.tools


def test_run_code_never_runs_unsandboxed(tmp_path, monkeypatch):
    monkeypatch.setattr(code, "available", lambda: (False, "no sandbox"))
    r = code.run(type("R", (), {"ctx": type("C", (), {"state": {"steps": object()}})()})(), {"code": "print(1)"}, "x")
    assert not r.ok and "not available" in r.text


# ---------------------------------------------------------------- the bridge

@real
def test_calls_go_through_the_loop_as_substeps_and_only_prints_come_back(tmp_path):
    prog = ("total = 0\n"
            "for w in ['ab', 'cde', 'f']:\n"
            "    r = tools.echo(text=w)\n"
            "    total += r.data['n']\n"
            "r = tools.call('broken', {})\n"
            "print('broken ok?', r.ok, r.text)\n"
            "print('total', total)\n")
    gate = Gate()
    out, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog, "purpose": "sum"})), reply(done()), gate=gate)
    r = program(s)
    assert r["ok"], r["content"]
    assert r["content"].startswith("Ran 4 tool calls (0 refused, 1 failed) in ")
    assert "total 6" in r["content"] and "broken ok? False it broke" in r["content"]
    assert "1. echo: ok: echo ab" in r["content"]
    subs = of(s, "substep")
    assert [e["name"] for e in subs] == ["echo", "echo", "echo", "broken"]
    assert all(e["within"] == r["call_id"] for e in subs)
    assert [g[0] for g in gate.seen if g[0] not in ("update_plan", "run_code")][:4] == ["echo", "echo", "echo", "broken"]
    assert r["args"]["code"] == prog and r["data"]["calls"] == 4 and r["data"]["failed"] == 1


@real
def test_a_refused_call_returns_ok_false_and_the_program_goes_on(tmp_path):
    prog = "r = tools.echo(text='x')\nprint('refused:', not r.ok)\nprint(tools.echo(text='y').ok)\n"
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()),
                 gate=Gate({"echo": "deny"}))
    r = program(s)
    assert "(2 refused, 0 failed)" in r["content"] and "refused: True" in r["content"]


@real
def test_core_tools_are_not_callable(tmp_path):
    prog = ("for n in ['finish', 'delegate', 'update_plan', 'note', 'ask_user', 'run_code', 'do_steps', 'run_plan', 'replay']:\n"
            "    r = tools.call(n, {})\n"
            "    print(n, r.ok, r.text)\n"
            "print('wait', tools.wait(seconds=1).ok)\n")
    out, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()))
    r = program(s)
    for n in ("finish", "delegate", "update_plan", "note", "ask_user", "run_code", "do_steps", "run_plan", "replay"):
        assert f"{n} False {n} is not callable from a program" in r["content"]
    assert "wait True" in r["content"]
    assert out.status == "done"


@real
def test_stop_ends_the_program_and_an_exception_shows_stderr(tmp_path):
    prog = "print('before')\ntools.stop('found it')\nprint('after')\n"
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})),
                 reply(("run_code", {"code": "print('x')\nraise ValueError('boom')\n"})), reply(done()))
    a, b = [e for e in of(s, "tool") if e["name"] == "run_code"]
    assert a["ok"] and "stopped itself: found it" in a["content"] and "before" in a["content"] and "after" not in a["content"]
    assert not b["ok"] and "ValueError: boom" in b["content"] and "exit 1" in b["content"]


# ---------------------------------------------------------------- limits

@real
def test_the_call_limit_stops_at_the_limit(tmp_path):
    prog = "n = 0\nwhile True:\n    tools.echo(text='a')\n    n += 1\n    print(n)\n"
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()), limits={"code_calls": 5})
    r = program(s)
    assert "Ran 5 tool calls" in r["content"] and "call limit (5 calls" in r["content"]
    assert len(of(s, "substep")) == 5 and not r["ok"]


@real
def test_an_endless_loop_is_killed_at_the_time_limit(tmp_path):
    began = time.monotonic()
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": "while True:\n    pass\n"})), reply(done()),
                 limits={"code_seconds": 2})
    r = program(s)
    assert "time limit (2 s" in r["content"] and not r["ok"]
    assert time.monotonic() - began < 30


@real
def test_time_in_a_tool_call_is_counted_after_it_returns(tmp_path):
    prog = "tools.slow(seconds=3)\nprint('back')\nwhile True:\n    pass\n"
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()), limits={"code_seconds": 2})
    r = program(s)
    assert "1. slow: ok: slept" in r["content"] and "time limit" in r["content"]


@real
def test_ten_megabytes_of_output_are_cut_and_saved(tmp_path):
    prog = "import sys\nfor i in range(10_000):\n    sys.stdout.write('x' * 1023 + '\\n')\nprint('END')\n"
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()))
    r = program(s)
    assert len(r["content"]) < 60_000 and "END" in r["content"]
    assert r["data"]["output_bytes"] >= 10_000_000 and r["data"].get("saved")


@real
def test_memory_over_512_mb_fails(tmp_path):
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": "x = bytearray(700 * 1024 * 1024)\nprint(len(x))\n"})),
                 reply(done()))
    r = program(s)
    assert not r["ok"] and "MemoryError" in r["content"]


# ---------------------------------------------------------------- cancel and pause

@real
def test_a_stop_from_the_person_kills_the_job_at_once(tmp_path):
    cancel = threading.Event()
    state = {}

    def stop_soon(a, ctx):
        threading.Timer(0.5, cancel.set).start()
        return ToolResult("armed")
    registry.register(Tool(name="arm", description="arm", parameters=params({}), run=stop_soon, toolset="test",
                           effect="read"))
    prog = "tools.arm()\nimport time\nwhile True:\n    time.sleep(0.01)\n"
    began = time.monotonic()
    out, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()), cancel=cancel,
                   state=state)
    r = program(s)
    assert "stopped by the person" in r["content"]
    assert time.monotonic() - began < 15


@real
def test_a_pause_holds_the_program_at_its_next_call(tmp_path):
    pause = threading.Event()
    seen = []

    def hold_next(a, ctx):
        pause.set()
        threading.Timer(1.5, pause.clear).start()
        return ToolResult("paused")

    def stamp(a, ctx):
        seen.append(time.monotonic())
        return ToolResult("stamped")
    registry.register(Tool(name="hold_next", description="", parameters=params({}), run=hold_next, toolset="test", effect="read"))
    registry.register(Tool(name="stamp", description="", parameters=params({}), run=stamp, toolset="test", effect="read"))
    prog = "import time\ntools.stamp()\ntools.hold_next()\ntools.stamp()\nprint('done')\n"
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()), state={"pause": pause},
                 limits={"code_seconds": 1})
    r = program(s)
    assert r["ok"] and "done" in r["content"], r["content"]
    assert seen[1] - seen[0] >= 1.3                       # held, and the hold did not count as time


# ---------------------------------------------------------------- taint and labels

@real
def test_taint_follows_reads_and_the_output_is_wrapped(tmp_path):
    gate = Gate()
    prog = "r = tools.web_page(url='https://a.example/x')\ntools.echo(text=r.text[::-1])\nprint(r.text)\n"
    _, _, s = go(tmp_path, reply(PLAN), reply(("use_tools", {"set": "web"})),
                 reply(("run_code", {"code": prog})), reply(done()), gate=gate)
    seen = {name: taint for name, _, taint in gate.seen}
    assert seen["web_page"] == {} and "outside" in seen["echo"]
    r = program(s)
    assert "<data>" in r["content"] and r["data"]["taint"]["outside"].startswith("https://a.example/x")


@real
def test_the_structured_answer_reaches_the_program_up_to_the_size_limit(tmp_path):
    prog = ("a, b = tools.table(size=10), tools.table(size=5000)\n"
            "print(a.data)\nprint(b.ok, b.text, sorted(b.data), b.data['structured_left_out'])\n")
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()),
                 limits={"code.reply_chars": 1000})
    r = program(s)
    assert "{'server': 's', 'structured': {'rows': ['xxxxxxxxxx']}}" in r["content"]
    assert "True a table ['server', 'structured_left_out'] 5" in r["content"]
    assert "x" * 100 not in "".join(str(e) for e in s.events())


def test_the_size_note_counts_characters_and_does_not_say_what_the_text_holds():
    assert code._with_structured({}, {"t": "\u044f" * 500}, 600) == {"structured": {"t": "\u044f" * 500}}
    note = code._with_structured({"server": "s"}, {"t": "x" * 700}, 600)["structured_left_out"]
    assert note == "709 characters, with .text over the limit ([limits] code.reply_chars)"


@real
def test_no_taint_is_left_after_the_program(tmp_path):
    state = {}
    prog = "tools.web_page(url='https://a.example/x')\n"
    go(tmp_path, reply(PLAN), reply(("use_tools", {"set": "web"})), reply(("run_code", {"code": prog})),
       reply(done()), state=state)
    assert "code_taint" not in state


@real
def test_a_flood_of_raw_requests_never_hangs_the_harness(tmp_path):
    prog = ("import sys\nfr = chr(30) + '{\"call\": \"echo\", \"args\": {\"text\": \"z\"}}' + chr(10)\n"
            "sys.stdout.buffer.write(fr.encode() * 2000)\nsys.stdout.buffer.flush()\nimport time\ntime.sleep(60)\n")
    began = time.monotonic()
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_code", {"code": prog})), reply(done()),
                 limits={"code_seconds": 3, "code_calls": 500})
    r = program(s)
    assert not r["ok"] and time.monotonic() - began < 60, r["content"][:300]


GRANTER = r'''
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from cuse.sandbox.windows import Sandbox
root = Path(sys.argv[2])
sb = Sandbox("cuse.racetest", state=root / "s.json", root=root)
for i in range(8):
    d = root / f"{sys.argv[3]}{i}"
    d.mkdir()
    sb.grant(d, "RX")
'''


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows sandbox")
def test_two_processes_granting_at_once_lose_no_record(tmp_path):
    """The records are shared by every cuse process; a lost one let another process's revoke take
    away a folder a live process used (its programs then failed to start)."""
    import json
    import subprocess
    from pathlib import Path
    repo = str(Path(__file__).resolve().parents[2])
    (tmp_path / "g.py").write_text(GRANTER, encoding="utf-8")
    procs = [subprocess.Popen([sys.executable, str(tmp_path / "g.py"), repo, str(tmp_path), tag]) for tag in "ab"]
    assert [p.wait(120) for p in procs] == [0, 0]
    records = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert len(records) == 16
    from cuse.sandbox.windows import Sandbox
    sb = Sandbox("cuse.racetest", state=tmp_path / "s.json", root=tmp_path)
    sb.sweep()                                  # both writers have ended: every grant is taken back
    sb.delete_profile()


@real
def test_waiting_for_sandbox_is_not_program_time(tmp_path, monkeypatch):
    from types import SimpleNamespace
    clock = code.awake.clock
    offset = [0]
    enter = code._PcLock.__enter__

    def queued(lock):
        offset[0] += 60
        return enter(lock)

    monkeypatch.setattr(code, "awake", SimpleNamespace(clock=lambda: clock() + offset[0]))
    monkeypatch.setattr(code._PcLock, "__enter__", queued)
    _, _, session = go(tmp_path, reply(PLAN), reply(("run_code", {"code": "print('ran')"})), reply(done()),
                       limits={"code_seconds": 5})
    r = program(session)
    assert r["ok"] and "ran" in r["content"] and r["data"]["seconds"] < 5


@real
@pytest.mark.parametrize("takeover", [True, False])
def test_stop_waiting_for_program_slot(monkeypatch, takeover):
    cancel = threading.Event()

    class Held:
        def acquire(self, timeout):
            assert timeout > 0
            if not takeover:
                cancel.set()
            return False

    monkeypatch.setattr(code, "_lock", Held())
    with pytest.raises(InterruptedError), code._PcLock(cancel, lambda: takeover):
        pytest.fail("entered a busy sandbox")
