"""do_steps and replay (bridge.md section 3): each step goes through the loop's own gate path,
the list stops where it should, and a macro learned from two lists replays rows with no model call."""
import itertools

import pytest

from cuse import loop
from cuse.config import Config
from cuse.session import Session
from cuse.steps import learn
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Decision, Reply, Tool, ToolCall, ToolResult, Usage

registry.load()
SHIPPED = dict(registry._tools)
PLAN = ("update_plan", {"steps": [{"text": "work", "status": "in_progress"}]})
_ids = itertools.count()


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
        self.script, self.calls = list(script), 0

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        self.calls += 1
        item = self.script.pop(0)
        return item(messages) if callable(item) else item


class Checker:
    def yes_no(self, question, facts):
        return (True, 0.9, "")


class Gate:
    """Records every check in order; `verdicts` by tool name, `kinds` likewise."""

    def __init__(self, verdicts=None, kinds=None):
        self.verdicts, self.kinds, self.seen = verdicts or {}, kinds or {}, []

    def check(self, tool, args, ctx):
        d = Decision(self.verdicts.get(tool.name, "allow"), self.kinds.get(tool.name, ""), "it acts")
        self.seen.append((tool.name, dict(args), d.verdict))
        return d


class Approver:
    def __init__(self, answers):
        self.answers, self.asked = dict(answers), []

    def ask(self, tool, args, decision):
        self.asked.append((tool.name, dict(args)))
        return self.answers.get(tool.name, "no")


@pytest.fixture(autouse=True)
def tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})

    def fill(a, ctx):
        ctx.state.setdefault("form", {})[a["field"]] = a["text"]
        return ToolResult(f"{a['field']} holds {a['text']}", changed=True)

    def save(a, ctx):
        form = ctx.state.pop("form", {})
        ctx.state.setdefault("saved", []).append(form)
        if ctx.state.get("dialog_next"):
            return ToolResult("saved; a box opened", changed=True, data={"surprise": "the page opened its own dialog box"})
        return ToolResult(f"Saved {form.get('name', '')}", changed=True)

    def look(a, ctx):
        return ToolResult(f"the form: {ctx.state.get('form', {})}")

    def broken(a, ctx):
        return ToolResult("no such control", ok=False)

    def facts(a, ctx):
        return {"label": ctx.state.get("box", {}).get("label", "Name") if a.get("field") == "name" else a.get("field", ""),
                "url": "http://local/form", "value": a.get("text", "")}

    for name, run, effect, props in (
            ("fill", fill, "act", {"field": {"type": "string"}, "text": {"type": "string"}}),
            ("save", save, "act", {}), ("look", look, "read", {}), ("broken", broken, "act", {}),
            ("find", look, "read", {"text": {"type": "string"}})):
        registry.register(Tool(name=name, description=name, parameters=params(props), run=run, toolset="test",
                               effect=effect, facts=facts))


def go(tmp_path, *script, gate=None, approver=None, state=None):
    driver = Driver(*script)
    out = loop.run("enter the records", config=Config(root=tmp_path), driver=driver, gate=gate or Gate(),
                   checker=Checker(), toolsets=["test"], approver=approver, state=state or {})
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def record(name, email, expect="Saved {name}"):
    return [{"tool": "fill", "args": {"field": "name", "text": name}, "expect": ""},
            {"tool": "fill", "args": {"field": "email", "text": email}, "expect": ""},
            {"tool": "save", "args": {}, "expect": expect.format(name=name)}]


def of(session, kind):
    return [e for e in session.events() if e["type"] == kind]


def test_a_list_runs_in_one_reply_with_one_result(tmp_path):
    state = {}
    out, driver, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": record("Ann", "a@x")})), reply(done()),
                        state=state)
    assert out.status == "done" and driver.calls == 2
    tools = [e for e in of(s, "tool") if e["name"] == "do_steps"]
    assert len(tools) == 1 and tools[0]["ok"] and "All 3 steps ran." in tools[0]["content"]
    assert "Saved Ann" in tools[0]["content"]
    subs = of(s, "substep")
    assert [e["name"] for e in subs] == ["fill", "fill", "save"]
    assert all(e["within"] == tools[0]["call_id"] for e in subs)


@pytest.mark.parametrize("bad, why", [
    ({"tool": "broken", "args": {}, "expect": ""}, "step 2 (broken) failed"),
    ({"tool": "save", "args": {}, "expect": "Saved Zed"}, "was not seen after it"),
    ({"tool": "nope", "args": {}, "expect": ""}, "step 2 (nope) was not run"),
    ({"tool": "fill", "args": {"field": "name"}, "expect": ""}, "step 2 (fill) was not run"),
])
def test_a_list_stops_at_the_first_failure(tmp_path, bad, why):
    steps = [record("Ann", "a@x")[0], bad, {"tool": "look", "args": {}, "expect": ""}]
    out, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps})), reply(done()))
    result = next(e for e in of(s, "tool") if e["name"] == "do_steps")
    assert not result["ok"] and why in result["content"]
    assert "step 3-3 were not run" in result["content"] or "steps 3-3 were not run" in result["content"]
    assert "look" not in [e["name"] for e in of(s, "substep")]


def test_a_list_stops_at_a_surprise(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": record("Ann", "a@x", expect="") + [
        {"tool": "look", "args": {}, "expect": ""}]})), reply(done()), state={"dialog_next": True})
    result = next(e for e in of(s, "tool") if e["name"] == "do_steps")
    assert "dialog" in result["content"] and not result["ok"]


def test_core_tools_other_than_wait_are_not_steps(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": [{"tool": "finish", "args": {}, "expect": ""}]})),
                   reply(done()))
    result = next(e for e in of(s, "tool") if e["name"] == "do_steps")
    assert "cannot be a step" in result["content"] and not of(s, "substep")


def test_a_stopped_list_skips_the_rest_of_the_reply(tmp_path):
    steps = [{"tool": "broken", "args": {}, "expect": ""}]
    out, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps}), ("save", {})), reply(done()))
    save = next(e for e in of(s, "tool") if e["name"] == "save")
    assert not save["ok"] and "Skipped" in save["content"]


# ---- the gate sees a list exactly as it sees the same calls sent one by one ---------------------

CALLS = [("fill", {"field": "name", "text": "Ann"}), ("look", {}), ("save", {}),
         ("fill", {"field": "name", "text": "Bo"}), ("save", {})]


def _approvals(s):
    return [{k: e.get(k) for k in ("tool", "verdict", "args", "kind", "reason", "answer")} for e in of(s, "approval")]


@pytest.mark.parametrize("answers", [{"save": "once"}, {"save": "session"}])
def test_gate_decisions_are_identical_with_and_without_a_list(tmp_path, answers):
    def both(sub):
        return Gate({"save": "ask"}), Approver(answers), tmp_path / sub

    g1, a1, p1 = both("alone")
    _, _, s1 = go(p1, reply(PLAN), *[reply(c) for c in CALLS], reply(done()), gate=g1, approver=a1)
    g2, a2, p2 = both("list")
    _, _, s2 = go(p2, reply(PLAN, ("do_steps", {"steps": [{"tool": n, "args": a, "expect": ""} for n, a in CALLS]})),
                  reply(done()), gate=g2, approver=a2)
    alone = [x for x in g1.seen if x[0] != "update_plan" and x[0] != "finish"]
    listed = [x for x in g2.seen if x[0] not in ("update_plan", "finish", "do_steps")]
    assert alone == listed and len(alone) == 5
    assert a1.asked == a2.asked and a1.asked     # the person was asked, and about the same calls
    strip = lambda rows: [r for r in rows if r["tool"] not in ("update_plan", "finish", "do_steps")]
    assert strip(_approvals(s1)) == strip(_approvals(s2))


def test_a_no_stops_the_list_where_the_person_said_it(tmp_path):
    gate, approver = Gate({"save": "ask"}), Approver({"save": "no"})
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": [{"tool": n, "args": a, "expect": ""} for n, a in CALLS]})),
                 reply(done()), gate=gate, approver=approver)
    assert [x[0] for x in gate.seen if x[0] in ("fill", "look", "save")] == ["fill", "look", "save"]
    result = next(e for e in of(s, "tool") if e["name"] == "do_steps")
    assert "step 3 (save) was not run" in result["content"] and "said no" in result["content"]


def test_a_real_gate_sees_the_same_with_and_without_a_list(tmp_path, monkeypatch):
    """The shipped gate and approve.decide, on file tools: identical decisions and approvals."""
    from cuse.gate import Gate as RealGate
    registry._tools.update({k: v for k, v in SHIPPED.items() if v.toolset == "files"})
    calls = [("write_file", {"path": "a.txt", "content": "one"}), ("read_file", {"path": "a.txt", "offset": 0, "limit": 0, "question": ""}),
             ("write_file", {"path": str(tmp_path / "elsewhere" / "b.txt"), "content": "two"}),
             ("list_dir", {"path": "."})]

    class Recording:
        def __init__(self, cfg):
            self.gate, self.seen = RealGate(cfg, None), []

        def check(self, tool, args, ctx):
            d = self.gate.check(tool, args, ctx)
            self.seen.append((tool.name, dict(args), d.verdict, d.kind))
            return d

        def __getattr__(self, name):
            return getattr(self.gate, name)

    def one(sub, script):
        root = tmp_path / sub
        (root / "work").mkdir(parents=True)
        cfg = Config(root=root)
        gate = Recording(cfg)
        approver = Approver({"write_file": "once"})
        out = loop.run("write the files", config=cfg, driver=Driver(*script), gate=gate, checker=Checker(),
                       toolsets=["files"], approver=approver, workdir=root / "work")
        s = Session.load(out.session_id, root=root / "runs" / "sessions")
        keep = ("update_plan", "finish", "do_steps")
        return ([x for x in gate.seen if x[0] not in keep], approver.asked,
                [r for r in _approvals(s) if r["tool"] not in keep])

    alone = one("alone", [reply(PLAN), *[reply(c) for c in calls], reply(done())])
    listed = one("list", [reply(PLAN, ("do_steps", {"steps": [{"tool": n, "args": a, "expect": ""}
                                                              for n, a in calls]})), reply(done())])
    assert alone == listed
    assert alone[0] and any(x[2] == "ask" for x in alone[0])     # the outside write was asked about


# ---- macros and replay --------------------------------------------------------------------------

def test_learn_parameters_and_expect_templates():
    a = {"steps": record("Ann", "a@x"), "facts": [{"label": "Name", "value": "Ann"}, {"label": "email"}, {"label": ""}]}
    b = {"steps": record("Bo", "b@x"), "facts": [{"label": "Name", "value": "Bo"}, {"label": "email"}, {"label": ""}]}
    m = learn("m1", a, b)
    assert list(m.params) == ["p1", "p2"] and m.params["p1"]["was"] == ["Ann", "Bo"]
    assert m.steps[2]["expect"] == "Saved {p1}"
    assert m.signatures[0] == {"label": "Name"}          # the value differed: not part of the signature
    other = {"steps": record("Bo", "b@x")[:2], "facts": [{}, {}]}
    assert learn("m2", a, other) is None                 # not the same work
    assert learn("m3", a, a) is None                     # nothing to fill in


def _wants_macro(rows):
    def answer(messages):
        text = "\n".join(str(m.get("content", "")) for m in messages)
        assert 'Macro "m1"' in text
        return reply(("replay", {"macro": "m1", "rows": rows}))
    return answer


def test_replay_runs_rows_without_model_calls(tmp_path):
    rows = [{"p1": f"N{i}", "p2": f"n{i}@x"} for i in range(5)]
    state = {}
    out, driver, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": record("Ann", "a@x")})),
                        reply(("do_steps", {"steps": record("Bo", "b@x")})), _wants_macro(rows), reply(done()),
                        state=state)
    assert out.status == "done" and driver.calls == 4
    result = next(e for e in of(s, "tool") if e["name"] == "replay")
    assert result["ok"] and "all 5 rows done" in result["content"]
    saves = [e for e in of(s, "substep") if e["name"] == "save" and e["within"] == result["call_id"]]
    assert len(saves) == 5 and all(e["ok"] for e in saves)


def test_a_macro_is_learned_from_single_calls_and_from_one_long_list(tmp_path):
    rows = [{"p1": "Cy", "p2": "c@x"}]
    singles = [reply(*[(s["tool"], s["args"]) for s in record(n, e)]) for n, e in (("Ann", "a@x"), ("Bo", "b@x"))]
    out, driver, s = go(tmp_path, reply(PLAN), *singles, _wants_macro(rows), reply(done()))
    assert next(e for e in of(s, "tool") if e["name"] == "replay")["ok"]
    out, driver, s = go(tmp_path / "long", reply(PLAN, ("do_steps", {"steps": record("Ann", "a@x") + record("Bo", "b@x")})),
                        _wants_macro(rows), reply(done()))
    assert next(e for e in of(s, "tool") if e["name"] == "replay")["ok"]
    macros = [e for e in of(s, "reminder") if 'Macro "m' in e["content"]]
    assert len(macros) == 1                   # offered once


def test_different_commands_in_a_row_are_no_macro(tmp_path):
    fills = [reply(("fill", {"field": "name", "text": w}), ("fill", {"field": "email", "text": w + "@x"}))
             for w in ("a", "b", "c")]
    out, driver, s = go(tmp_path, reply(PLAN), *fills, reply(done()))
    assert not [e for e in of(s, "reminder") if "Replay is available" in e["content"]]


def test_reads_alone_offer_no_macro(tmp_path):
    reads = [reply(("find", {"text": w}), ("look", {})) for w in ("a", "b", "c")]
    out, driver, s = go(tmp_path, reply(PLAN), *reads, reply(done()))
    assert not [e for e in of(s, "reminder") if "Replay is available" in e["content"]]


def test_replay_refuses_a_step_whose_signature_differs(tmp_path):
    rows = [{"p1": "Cy", "p2": "c@x"}, {"p1": "Di", "p2": "d@x"}]

    def relabel_then_replay(messages):
        box["label"] = "Search"              # the field at that place is another one now
        return _wants_macro(rows)(messages)

    box = {}
    state = {"box": box}
    out, driver, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": record("Ann", "a@x")})),
                        reply(("do_steps", {"steps": record("Bo", "b@x")})), relabel_then_replay, reply(done()),
                        state=state)
    result = next(e for e in of(s, "tool") if e["name"] == "replay")
    assert not result["ok"] and "not on the surface it was recorded on" in result["content"]
    assert "rows 1-0 done" in result["content"]
    assert not [e for e in of(s, "substep") if e["within"] == result["call_id"]]   # nothing ran


def test_replay_checks_rows(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": record("Ann", "a@x")})),
                        reply(("do_steps", {"steps": record("Bo", "b@x")})),
                        _wants_macro([{"p1": "only one"}]), reply(done()))
    result = next(e for e in of(s, "tool") if e["name"] == "replay")
    assert not result["ok"] and "must give exactly p1, p2" in result["content"]


def test_a_goal_secret_step_is_masked_in_the_log(tmp_path):
    gate = Gate(kinds={"fill": "goal_secret"})
    out, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": record("hunter2", "a@x", expect="")})),
                   reply(done()), gate=gate)
    sub = next(e for e in of(s, "substep") if e["name"] == "fill")
    assert sub["args"]["text"] == "•••"
    outer = next(e for e in of(s, "tool") if e["name"] == "do_steps")
    assert "hunter2" not in str(outer["args"])



def test_run_plan_goes_over_rows_through_the_loop_and_stops_where_told(tmp_path):
    plan = {"rows": [{"n": "Ada", "e": "a@x"}, {"n": "Bob", "e": "b@x"}, {"n": "stop", "e": ""}],
            "steps": [{"if": {"equals": ["{row.n}", "stop"]}, "then": "stop"},
                      {"call": "fill", "args": {"field": "name", "text": "{row.n}"}},
                      {"call": "fill", "args": {"field": "email", "text": "{row.e}"}},
                      {"call": "save", "args": {}, "expect": "Saved {row.n}"}]}
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_plan", {"plan": plan})), reply(done()))
    r = [e for e in of(s, "tool") if e["name"] == "run_plan"][0]
    assert "Stopped at row 3 of 3" in r["content"] and "2 rows were done" in r["content"]
    assert len(of(s, "substep")) == 6


def test_run_plan_refuses_core_tools_and_unknown_keys(tmp_path):
    bad = {"steps": [{"call": "finish", "args": {}}]}
    _, _, s = go(tmp_path, reply(PLAN), reply(("run_plan", {"plan": bad})), reply(done()))
    r = [e for e in of(s, "tool") if e["name"] == "run_plan"][0]
    assert not r["ok"] and "not a tool this run is offered" in r["content"] and not of(s, "substep")

def test_read_after_reads_the_surface_once_at_the_end_through_the_gate(tmp_path):
    """computer-use-next.md 8: do_steps(read_after=true): one line per step, one read at the end."""
    reads = []
    registry.register(Tool(name="app_fill", description="f", parameters=params({"id": {"type": "integer"}}),
                           run=lambda a, c: ToolResult("filled, and the long window below", changed=True),
                           toolset="test", effect="act"))
    registry.register(Tool(name="app_read", description="r",
                           parameters=params({"window": {"type": "integer"}, "mode": {"type": "string"}}),
                           run=lambda a, c: reads.append(a) or ToolResult("WINDOW after"), toolset="test",
                           effect="read"))
    gate = Gate()
    steps = [{"tool": "app_fill", "args": {"id": 1}, "expect": ""}, {"tool": "app_fill", "args": {"id": 2}, "expect": ""}]
    out, driver, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps, "read_after": True})), reply(done()),
                        gate=gate)
    tool = [e for e in of(s, "tool") if e["name"] == "do_steps"][0]
    assert "The surface after the last step:" in tool["content"] and "WINDOW after" in tool["content"]
    assert "The last step's result:" not in tool["content"]
    assert reads == [{"window": 0, "mode": "both"}]
    assert [n for n, _, _ in gate.seen if n in ("app_fill", "app_read")] == ["app_fill", "app_fill", "app_read"]


def test_an_expected_number_is_met_whatever_the_digit_grouping():
    from cuse.steps import _norm
    for shown in ("Display is 1,234", "Display is 1 234", "Display is 1'234", "Display is 1 234"):
        assert _norm("1234") in _norm(shown)
    assert _norm("7,006,561") in _norm("the window says 70,06,561")
    assert _norm("1234") not in _norm("Display is 12.34")      # a decimal point is not grouping


def test_an_expect_not_there_word_for_word_is_judged_by_the_decision_model():
    """speed-screen.md part 10: a sure yes from Jev keeps the list going; unsure, or no Jev, stops it."""
    from types import SimpleNamespace as NS
    from cuse.steps import Steps

    class J:
        def __init__(self, p):
            self.p, self.asked = p, []

        def jev_p(self, q, facts):
            self.asked.append(q)
            return self.p

    def steps(checker):
        run = NS(ctx=NS(state={"surface_read": lambda: "Status: saved to shopping.txt"}, config=Config()),
                 checker=checker)
        return Steps(run)

    assert steps(J(0.0))._seen("saved", ToolResult("clicked"))                   # word for word: no question
    sure = J(0.95)
    assert steps(sure)._seen("the file was stored", ToolResult("clicked")) and len(sure.asked) == 1
    assert not steps(J(0.6))._seen("the file was stored", ToolResult("clicked"))
    assert not steps(object())._seen("the file was stored", ToolResult("clicked"))


@pytest.mark.parametrize("expect, state", [("Saved", "done"), ("missing", "unconfirmed")])
def test_nested_action_settles_after_expectation(tmp_path, expect, state):
    from cuse.journal import Journal
    step = {"tool": "save", "args": {}, "expect": expect}
    _, _, s = go(tmp_path, reply(PLAN), reply(("do_steps", {"steps": [step]})), reply(done()),
                 gate=Gate(kinds={"save": "message"}))
    assert Journal(s.dir).entries()[-1]["state"] == state
    assert of(s, "substep")[0]["uncertain"] == (state == "unconfirmed")
    assert next(e for e in of(s, "tool") if e["name"] == "do_steps")["uncertain"] == (state == "unconfirmed")


def test_read_after_reuses_only_the_exact_terminal_read(tmp_path):
    reads = []
    registry.register(Tool(name="app_read", description="r",
                           parameters=params({"window": {"type": "integer"}, "mode": {"type": "string"}}),
                           run=lambda a, c: reads.append(a) or ToolResult("WINDOW after"), toolset="test",
                           effect="read"))
    for mode, count in (("both", 1), ("text", 2)):
        reads.clear()
        steps = [{"tool": "app_read", "args": {"window": 0, "mode": mode}, "expect": ""}]
        _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps, "read_after": True})), reply(done()))
        assert len(reads) == count
        assert any("The surface after the last step:" in e["content"] for e in of(s, "tool"))
