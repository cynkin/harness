"""What a typing tool types never reaches the session log in clear (internal notes, FF-078).

The log's tool, substep, approval and assistant events and the journal hide it; the model's own
conversation (its call, kept in memory, and the tool's result) is left as it was, and a checked
finish still keeps a replay that types the text, from memory."""
import json
from pathlib import Path

import pytest

from cuse import loop, replay_runs, typed
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Decision, Tool, ToolResult

from tests.harness.test_gate import make, policy  # noqa: F401  (fixtures)

from .test_steps import Checker, Driver, Gate, done, reply

SECRET_ISH = "Dear Sam, the launch moves to May 3"


def test_scrub_hides_each_typing_tools_text_and_leaves_the_call_alone():
    args = {"label": "Body", "text": SECRET_ISH}
    out = typed.scrub("app_fill", args)
    assert out == {"label": "Body", "text": f"••• (typed, {len(SECRET_ISH)} characters)"}
    assert args["text"] == SECRET_ISH                                   # a copy, never the call's own
    for name in ("browser_fill", "screen_type", "browser_dialog"):
        assert SECRET_ISH not in json.dumps(typed.scrub(name, {"text": SECRET_ISH}))
    form = {"fields": [{"id": 1, "text": "ada@example.com"}, {"id": 2, "text": "hunter2"}]}
    shown = typed.scrub("browser_fill_form", form)
    assert [f["id"] for f in shown["fields"]] == [1, 2] and "hunter2" not in json.dumps(shown)
    assert form["fields"][1]["text"] == "hunter2"


def test_scrub_leaves_other_tools_and_untyped_arguments_as_they_are():
    for name, args in (("shell_run", {"command": "echo hi"}), ("note", {"text": "remember"}),
                       ("app_click", {"label": "Send"}), ("app_fill", {"label": "x", "text": ""})):
        assert typed.scrub(name, args) is args
    already = {"text": "•••"}                                            # a goal secret, masked first
    assert typed.scrub("app_fill", already) is already


def test_scrub_reaches_into_lists_replays_and_plans():
    steps = {"steps": [{"tool": "app_click", "args": {"label": "New"}},
                       {"tool": "app_fill", "args": {"label": "To", "text": "sam@example.com"}}]}
    out = typed.scrub("do_steps", steps)
    assert out["steps"][0] == steps["steps"][0] and "sam@example.com" not in json.dumps(out)
    rows = typed.scrub("replay", {"macro": "m1", "rows": [{"p1": "Ada", "p2": 3}]})
    assert rows["rows"][0]["p1"].startswith("•••") and rows["rows"][0]["p2"] == 3
    plan = {"plan": {"rows": [{"n": "Ada"}], "steps": [{"call": "fill", "args": {"text": "{row.n}"}},
                                                       {"call": "app_fill", "args": {"text": "{row.n} Lovelace"}}]}}
    shown = typed.scrub("run_plan", plan)
    assert "Ada" not in json.dumps(shown) and "Lovelace" not in json.dumps(shown)
    assert shown["plan"]["steps"][0]["args"]["text"] == "{row.n}"       # not a typing tool


# ------------------------------------------------------------------ through the loop

@pytest.fixture(autouse=True)
def tools(monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    monkeypatch.setattr(replay_runs, "_file", lambda goal: tmp_path / "replays" / "kept.json")
    monkeypatch.setattr(Checker, "jev_p", lambda self, q, f: 0.95, raising=False)

    def fill(a, ctx):
        ctx.state.setdefault("box", []).append(a.get("text", ""))
        return ToolResult(f'filled [{a.get("id", "?")}] fill "Words": it now holds "{a.get("text", "")}".',
                          changed=True)

    def press(a, ctx):
        ctx.state.setdefault("saved", []).append(list(ctx.state.get("box", [])))
        return ToolResult(f'clicked [{a.get("id", "?")}] button "Save": it took effect.', changed=True)

    def look(a, ctx):
        return ToolResult('WINDOW "Box" (boxer)\n[3] fill "Words"\n[4] button "Save"')

    def listing(a, ctx):
        return ToolResult('[1] "Box" (boxer)')

    for name, run, effect in (("app_fill", fill, "act"), ("app_press", press, "act"), ("app_look", look, "read"),
                              ("app_list", listing, "read")):
        registry.register(Tool(name=name, description=name, toolset="test", effect=effect, run=run,
                               parameters=params({"id": {"type": "integer"}, "label": {"type": "string"},
                                                  "text": {"type": "string"}, "window": {}},
                                                 optional=("id", "label", "text", "window"))))


GOAL = "put the word eggs in the box and save"


class Seeing(Driver):
    """A driver that keeps every request's messages (`seen`)."""

    def __init__(self, *script):
        super().__init__(*script)
        self.seen = []

    def chat(self, messages, tools=None, **kw):
        self.seen.append(json.loads(json.dumps(messages, ensure_ascii=False, default=str)))
        return super().chat(messages, tools, **kw)


def go(tmp_path, *script, gate=None, state=None, approver=None, session=None, follow_up=None):
    driver = Seeing(*script)
    out = loop.run(GOAL, config=Config(root=tmp_path), driver=driver, gate=gate or Gate(), checker=Checker(),
                   toolsets=["test"], state=state if state is not None else {}, approver=approver,
                   session=session, follow_up=follow_up)
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def test_the_tool_event_hides_the_text_and_the_model_still_reads_its_own_call(tmp_path):
    out, driver, s = go(tmp_path, reply(("app_look", {"window": 1})),
                        reply(("app_fill", {"id": 3, "text": "eggs and ham"})), reply(done()))
    assert out.status == "done"
    tool = next(e for e in s.events() if e["type"] == "tool" and e["name"] == "app_fill")
    assert tool["args"] == {"id": 3, "text": "••• (typed, 12 characters)"}
    # The model's own conversation is untouched in memory: the next request carried its call as
    # written, and what the tool said back. The file holds the call with the text hidden.
    call = next(e for e in s.events() if e["type"] == "assistant" and "app_fill" in json.dumps(e["message"]))
    assert "eggs and ham" not in json.dumps(call["message"], ensure_ascii=False)
    assert "••• (typed, 12 characters)" in json.dumps(call["message"], ensure_ascii=False)
    assert "eggs and ham" in json.dumps(driver.seen[-1])
    assert "eggs and ham" in tool["content"]


def test_an_approval_event_hides_it_too(tmp_path):
    class Asks(Gate):
        def check(self, tool, args, ctx):
            return Decision("ask" if tool.name == "app_fill" else "allow", "message", "it may send")

    class Yes:
        def ask(self, tool, args, decision):
            return "once"
    _, _, s = go(tmp_path, reply(("app_fill", {"id": 3, "text": "eggs and ham"})), reply(done()),
                 gate=Asks(), approver=Yes())
    approval = next(e for e in s.events() if e["type"] == "approval" and e["tool"] == "app_fill")
    assert approval["answer"] == "once" and "eggs and ham" not in json.dumps(approval)


def test_steps_of_a_list_are_hidden_in_the_outer_call_and_each_substep(tmp_path):
    steps = [{"tool": "app_fill", "args": {"id": 3, "text": "eggs and ham"}, "expect": ""},
             {"tool": "app_press", "args": {"id": 4}, "expect": ""}]
    _, _, s = go(tmp_path, reply(("app_look", {"window": 1})), reply(("do_steps", {"steps": steps})), reply(done()))
    outer = next(e for e in s.events() if e["type"] == "tool" and e["name"] == "do_steps")
    assert outer["ok"], outer["content"]
    sub = next(e for e in s.events() if e["type"] == "substep" and e["name"] == "app_fill")
    assert "eggs and ham" not in json.dumps(outer["args"]) and "eggs and ham" not in json.dumps(sub["args"])
    assert outer["args"]["steps"][1] == steps[1]


def test_a_kept_replay_still_types_the_text(tmp_path):
    out, _, s = go(tmp_path, reply(("app_look", {"window": 1})), reply(("app_fill", {"id": 3, "text": "eggs"})),
                   reply(("app_press", {"id": 4})), reply(done()))
    assert out.status == "done"
    kept = json.loads((tmp_path / "replays" / "kept.json").read_text(encoding="utf-8"))
    assert any(k["tool"] == "app_fill" and k["args"]["text"] == "eggs" for k in kept["steps"])
    out, driver, s2 = go(tmp_path, reply(done()))
    sub = next(e for e in s2.events() if e["type"] == "substep" and e["name"] == "app_fill")
    assert driver.calls == 0 and sub["ok"] and 'it now holds "eggs"' in sub["content"]   # typed the real text
    assert sub["args"]["text"].startswith("•••")                         # and still not logged


def test_a_goal_secret_stays_unkept(tmp_path):
    gate = Gate(kinds={"app_fill": "goal_secret"})
    go(tmp_path, reply(("app_look", {"window": 1})), reply(("app_fill", {"id": 3, "text": "hunter2"})),
       reply(("app_press", {"id": 4})), reply(done()), gate=gate)
    assert not (tmp_path / "replays" / "kept.json").exists()


def test_the_journal_line_hides_it(tmp_path):
    class Message(Gate):
        def check(self, tool, args, ctx):
            return Decision("allow", "message" if tool.name == "app_fill" else "", "")
    _, _, s = go(tmp_path, reply(("app_fill", {"id": 3, "text": "eggs and ham"})), reply(done()), gate=Message())
    files = [p for p in tmp_path.rglob("*") if p.is_file() and "journal" in p.name]
    assert files and all("eggs and ham" not in p.read_text(encoding="utf-8") for p in files)
    assert "app_fill" in "".join(p.read_text(encoding="utf-8") for p in files)


@pytest.mark.parametrize("name,args", [("app_type", {"text": "python login.py --password Hunter2"}),
                                       ("app_type", {"text": "python login.py \"it's\" --password Hunter2"}),
                                       ("app_type", {"text": "format c: /q Hunter2"}),
                                       ("app_type", {"text": "format c: Hunter2x; dir"}), ("app_type", {"text": "format c: /v:Hunter2x;a"}),
                                       ("app_type", {"text": "runas /user:Hunter2x;a cmd"})])
def test_the_real_gates_reason_does_not_quote_the_typed_line_in_the_log(make, name, args):
    """The person is shown the line; the log is not."""
    from cuse.approve import AutoApprover, decide
    from tests.harness.test_gate import tool
    gate, ctx = make()
    facts = lambda a, c: {"app": "explorer", "title": "Run", "role": "", "label": "x", "secret": False,     # noqa: E731
                          "focus": {"role": "edit", "in_dialog": True}}
    d = gate.check(tool(name, "act", facts), args, ctx)
    assert d.verdict in ("ask", "deny")
    decide(gate, AutoApprover("once"), tool(name, "act", facts), args, ctx)
    assert ctx.session.log and "Hunter2" not in json.dumps(ctx.session.log)


def test_a_logged_typing_call_is_never_typed_again_from_its_mask():
    from types import SimpleNamespace
    from cuse import mcp_server
    called = []
    event = {"seq": 4, "type": "tool", "name": "app_fill", "args": typed.scrub("app_fill", {"id": 3, "text": "Ada"})}
    server = SimpleNamespace(device=SimpleNamespace(tools={"app_fill": 1}, call=lambda *a: called.append(a)), _session_dir=lambda sid: Path("."))
    with pytest.MonkeyPatch.context() as m:
        m.setattr(mcp_server, "_events", lambda p: [event])
        assert "Not run" in mcp_server.Server.replay(server, "s", 4)
    assert not called


# ------------------------------------------------------------------ the assistant event on disk

def _wire(name, arguments):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": name, "arguments": arguments}}]}


def test_scrub_message_hides_a_typing_calls_arguments_in_each_wire_form():
    for raw in (json.dumps({"id": 3, "text": SECRET_ISH}), str({"id": 3, "text": SECRET_ISH}),
                {"id": 3, "text": SECRET_ISH}):
        message = _wire("app_fill", raw)
        out = typed.scrub_message(message)
        args = out["tool_calls"][0]["function"]["arguments"]
        assert SECRET_ISH not in json.dumps(out) and message["tool_calls"][0]["function"]["arguments"] == raw
        read = args if isinstance(args, dict) else json.loads(args)
        assert read == {"id": 3, "text": typed.hidden(SECRET_ISH)}


def test_scrub_message_hides_arguments_that_do_not_read_and_leaves_the_rest():
    broken = _wire("screen_type", '{"text": "Dear Sam, the la')
    out = typed.scrub_message(broken)
    assert "Dear Sam" not in json.dumps(out)
    assert json.loads(out["tool_calls"][0]["function"]["arguments"])["arguments"].startswith("•••")
    for message in (_wire("shell_run", json.dumps({"command": "echo hi"})), _wire("app_fill", ""),
                    {"role": "assistant", "content": "no calls"}, _wire("app_fill", json.dumps({"text": "•••"}))):
        assert typed.scrub_message(message) is message


def test_a_session_keeps_the_real_reply_in_memory_and_its_fork_too(tmp_path):
    s = Session.new("g", root=tmp_path)
    s.append("assistant", message=_wire("app_fill", json.dumps({"text": SECRET_ISH})))
    on_disk = (s.dir / "events.jsonl").read_text(encoding="utf-8")
    assert SECRET_ISH not in on_disk and SECRET_ISH not in json.dumps(s.events(), ensure_ascii=False)
    assert SECRET_ISH in json.dumps(s.messages(), ensure_ascii=False)
    fork = s.fork_last()
    assert SECRET_ISH in json.dumps(fork.messages(), ensure_ascii=False)
    assert SECRET_ISH not in (fork.dir / "events.jsonl").read_text(encoding="utf-8")
    loaded = Session.load(s.id, root=tmp_path)
    assert SECRET_ISH not in json.dumps(loaded.messages(), ensure_ascii=False)     # a reload: hidden


def test_a_held_secret_is_still_a_placeholder_in_memory(tmp_path):
    s = Session.new("sign in at https://example.com, my password is hunter2pass", root=tmp_path)
    assert s.held
    s.append("assistant", message=_wire("app_fill", json.dumps({"text": "hunter2pass"})))
    assert "hunter2pass" not in json.dumps(s.messages()) and "hunter2pass" not in json.dumps(s.events())


def test_a_resumed_run_reads_its_typing_masked_and_still_runs(tmp_path):
    out, _, s = go(tmp_path, reply(("app_look", {"window": 1})),
                   reply(("app_fill", {"id": 3, "text": "eggs and ham"})), reply(done()))
    assert out.status == "done"
    out2, driver, s2 = go(tmp_path, reply(("app_fill", {"id": 3, "text": "toast"})), reply(done()),
                          session=s, follow_up="now put toast in the box")
    assert out2.status == "done" and driver.calls == 2
    first = driver.seen[0]
    calls = [m for m in first if m.get("role") == "assistant" and "app_fill" in json.dumps(m)]
    assert calls and "eggs and ham" not in json.dumps(calls)                 # its own call, masked
    assert "typed, 12 characters" in json.dumps(calls, ensure_ascii=False)
    assert "toast" in json.dumps(driver.seen[1])                              # this run's call, real
    assert all("toast" not in json.dumps(e["message"]) for e in s2.events() if e["type"] == "assistant")
