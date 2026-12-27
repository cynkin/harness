"""Jev as part of the driver (speed-screen.md 13): the shared piece (`ground`, `took_effect`),
experiment A (`plan_words`, [driver] jev = "exec") and experiment B (the hook at the top of a
driver turn, [driver] jev = "co"). Fake app tools and a fake Jev; no desktop, no network."""
import itertools

import pytest

from cuse import jev_steps, loop, profiles
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Decision, Reply, Tool, ToolCall, ToolResult, Usage

registry.load()
_ids = itertools.count()


def reply(*calls):
    tool_calls, wire = [], []
    for name, args in calls:
        call = ToolCall(f"c{next(_ids)}", name, args)
        tool_calls.append(call)
        wire.append({"id": call.id, "type": "function", "function": {"name": name, "arguments": str(args)}})
    return Reply("", tool_calls, Usage(prompt=100, completion=10), {"role": "assistant", "content": "", "tool_calls": wire},
                 "fake", 0.01)


def plan(*texts, at=0):
    return ("update_plan", {"steps": [{"text": t, "status": "done" if n < at else "in_progress" if n == at else "pending"}
                                      for n, t in enumerate(texts)]})


def done(answer="ok"):
    return ("finish", {"status": "done", "answer": answer, "evidence": "the tools said so"})


class Driver:
    def __init__(self, *script):
        self.script, self.calls, self.seen = list(script), 0, []

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        self.calls += 1
        self.seen.append(messages)
        item = self.script.pop(0)
        return item(messages) if callable(item) else item


MINE = ("Did this step", "Did this action", "Is this step", "Is this goal met")


class Jev:
    """pick: the option whose description contains `want[step]` (by the step's words), at `sure`.
    jev_p: `p` for the questions jev_steps asks (a callable of the question may vary it); `verify`
    for the finish check's question."""

    def __init__(self, want=None, sure=0.95, p=0.95, verify=0.95, chat=(True, 0.9, "")):
        self.want, self.sure, self.p, self.verify, self.chat = dict(want or {}), sure, p, verify, chat
        self.picks, self.asked = [], []

    def pick(self, question, facts, options):
        self.picks.append((facts, dict(options)))
        step = facts.split("Step: ", 1)[1].split("\n", 1)[0]
        want = self.want.get(step)
        if want is None:
            return "none", self.sure
        key = next((k for k, d in options.items() if want in d), "none")
        return key, self.sure

    def jev_p(self, question, facts):
        self.asked.append(question)
        if question.startswith(MINE):
            return self.p(question) if callable(self.p) else self.p
        return self.verify

    def second_opinion(self, question, facts):
        return self.chat

    def yes_no(self, question, facts):
        return self.chat


class Gate:
    def __init__(self, deny=()):
        self.deny, self.seen = set(deny), []

    def check(self, tool, args, ctx):
        self.seen.append((tool.name, dict(args)))
        return Decision("deny" if tool.name in self.deny else "allow", "", "it acts")


FORM = {1: {"kind": "fill", "role": "edit", "label": "Name"},
        2: {"kind": "fill", "role": "edit", "label": "Email"},
        3: {"kind": "click", "role": "button", "label": "Save"},
        4: {"kind": "select", "role": "combo box", "label": "Size",
            "options": [{"label": "Small"}, {"label": "Large"}]},
        5: {"kind": "click", "role": "button", "label": "Cancel"}}


def _form(ctx):
    controls = {sid: dict(c, sid=sid) for sid, c in FORM.items()}
    return {"hwnd": 1, "state": {"title": "Form"}, "controls": controls}


def _control(ctx, a):
    controls = ctx.state["app_seen"]["controls"]
    if a.get("label"):
        found = [c for c in controls.values() if c["label"] == a["label"]]
        return found[0] if len(found) == 1 else None
    return controls.get(a.get("id"))


@pytest.fixture(autouse=True)
def tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})

    def app_read(a, ctx):
        ctx.state["box"].setdefault("reads", 0)
        ctx.state["box"]["reads"] += 1
        if "app_seen" not in ctx.state:
            ctx.state["app_seen"] = _form(ctx)
            ctx.state["app_current"] = 1
        seen = ctx.state["app_seen"]
        return ToolResult(f'Window "{seen["state"]["title"]}": ' + "; ".join(
            f'[{c["sid"]}] {c["role"]} "{c["label"]}"' + (f' holds "{c["value"]}"' if c.get("value") else "")
            for c in seen["controls"].values()))

    def app_fill(a, ctx):
        c = _control(ctx, a)
        if c is None:
            return ToolResult("no such control", ok=False)
        c["value"] = a["text"]
        return ToolResult(f'filled [{c["sid"]}] edit "{c["label"]}". The field holds "{a["text"]}" now.', changed=True)

    def app_click(a, ctx):
        c = _control(ctx, a)
        if c is None:
            return ToolResult("no such control", ok=False)
        ctx.state["box"].setdefault("clicked", []).append(c["label"])
        if c["label"] == "Cancel":
            return ToolResult("pressed Cancel; nothing visible changed", changed=False)
        return ToolResult(f'pressed [{c["sid"]}] button "{c["label"]}": Saved.', changed=True)

    def app_select(a, ctx):
        c = _control(ctx, a)
        c["value"] = a["option"]
        return ToolResult(f'selected "{a["option"]}"; it shows "{a["option"]}" now', changed=True)

    def app_key(a, ctx):
        ctx.state["box"].setdefault("keys", []).append(a["keys"])
        return ToolResult(f"pressed {a['keys']}", changed=True)

    def facts(a, ctx):
        c = _control(ctx, a) if "app_seen" in ctx.state else None
        return {"label": (c or {}).get("label", ""), "role": (c or {}).get("role", "")}

    target = {"id": {"type": "integer"}, "label": {"type": "string"}}
    for name, run, effect, props, opt in (
            ("app_read", app_read, "read", {"window": {"type": "integer"}, "mode": {"type": "string"}}, ("mode",)),
            ("app_fill", app_fill, "act", {**target, "text": {"type": "string"}}, ("id", "label")),
            ("app_click", app_click, "act", dict(target), ("id", "label")),
            ("app_select", app_select, "act", {**target, "option": {"type": "string"}}, ("id", "label")),
            ("app_key", app_key, "act", {"keys": {"type": "string"}}, ())):
        registry.register(Tool(name=name, description=name, parameters=params(props, opt), run=run, toolset="app",
                               effect=effect, facts=facts))


def go(tmp_path, *script, jev="exec", checker=None, gate=None, state=None, limits=None):
    cfg = Config(root=tmp_path)
    cfg.driver = {"jev": jev}
    cfg.limits.update({"steps.opening_look": 0, **(limits or {})})
    driver = Driver(*script)
    st = {"box": {}, **(state or {})}
    out = loop.run("enter the record", config=cfg, driver=driver, gate=gate or Gate(), checker=checker or Jev(),
                   toolsets=["app"], state=st)
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions"), st["box"]


def of(session, kind):
    return [e for e in session.events() if e["type"] == kind]


def last_plan(session):
    return [e for e in of(session, "tool") if e["name"] == "update_plan" and e["ok"]][-1]["args"]["steps"]


def valid_history(messages):
    """Every tool result answers a call of the assistant message just before it, and every call
    has its result, in the provider's order."""
    waiting = []
    for m in messages:
        if m["role"] == "tool":
            assert m["tool_call_id"] in waiting, m
            waiting.remove(m["tool_call_id"])
            continue
        assert not waiting, f"calls without results: {waiting}"
        if m["role"] == "assistant":
            waiting = [c["id"] for c in m.get("tool_calls") or []]
    assert not waiting
    return True


# ------------------------------------------------------------------ the shared piece

def test_candidates_use_labels_quoted_values_and_none():
    controls = {sid: dict(c, sid=sid) for sid, c in FORM.items()}
    got = jev_steps.candidates('type "Ann" into the name field, choose "Large"', controls, 40)
    shown = {d: (t, a) for t, a, d in got.values()}
    assert shown['type "Ann" into the edit "Name"'] == ("app_fill", {"label": "Name", "text": "Ann"})
    assert shown['choose "Large" in the combo box "Size"'] == ("app_select", {"label": "Size", "option": "Large"})
    assert not any(d.startswith('choose "Ann"') for d in shown)          # not one of the options
    assert ("app_click", {"label": "Save"}) in shown.values()
    assert list(got)[-1] == "none"
    assert jev_steps.quoted('press "ctrl+s" then “x”') == ["ctrl+s", "x"]
    keys = jev_steps.candidates('press "ctrl+s"', controls, 40)
    assert ("app_key", {"keys": "ctrl+s"}) in [(t, a) for t, a, _ in keys.values()]
    assert not any(t == "app_key" for t, _, _ in got.values())          # "Ann" is no key


def test_candidates_trim_to_the_controls_nearest_the_step():
    controls = {n: {"sid": n, "kind": "click", "role": "button", "label": f"Item {n}"} for n in range(1, 80)}
    controls[77]["label"] = "Apply changes"
    got = jev_steps.candidates('click "Apply changes"', controls, 10)
    assert len(got) == 10 and list(got)[-1] == "none"
    assert got["a1"][1] == {"label": "Apply changes"}                     # the nearest first
    dup = {1: {"sid": 1, "kind": "click", "role": "button", "label": "OK"},
           2: {"sid": 2, "kind": "click", "role": "button", "label": "OK"}}
    assert [a for _, a, _ in jev_steps.candidates('click "OK"', dup, 10).values()][:2] == [{"id": 1}, {"id": 2}]


def test_ground_acts_only_when_sure(tmp_path):
    from types import SimpleNamespace as NS
    controls = {sid: dict(c, sid=sid) for sid, c in FORM.items()}
    ctx = NS(goal="enter the record", state={}, config=Config(root=tmp_path))
    sure = Jev(want={'type "Ann" into the name': 'type "Ann" into the edit "Name"'})
    got = jev_steps.ground(NS(ctx=ctx, checker=sure), 'type "Ann" into the name', controls, "Form")
    assert got[:2] == ("app_fill", {"label": "Name", "text": "Ann"}) and got[2] == 0.95
    facts = sure.picks[0][0]
    assert "Goal: enter the record" in facts and 'edit "Name"' in facts and 'Window "Form"' in facts
    unsure = Jev(want={'type "Ann" into the name': 'type "Ann" into the edit "Name"'}, sure=0.6)
    assert jev_steps.ground(NS(ctx=ctx, checker=unsure), 'type "Ann" into the name', controls) is None
    assert jev_steps.ground(NS(ctx=ctx, checker=Jev()), "think about it", controls) is None      # none
    assert jev_steps.ground(NS(ctx=ctx, checker=object()), 'type "Ann"', controls) is None       # no Jev
    assert jev_steps.took_effect(NS(ctx=ctx, checker=Jev(p=0.3)), "x", "y") == 0.3
    assert jev_steps.took_effect(NS(ctx=ctx, checker=object()), "x", "y") == 0.0


def test_off_by_default_and_plan_words_not_offered(tmp_path):
    assert jev_steps.mode(Config(root=tmp_path)) == "off"
    out, driver, s, _ = go(tmp_path, reply(plan("work"), ("plan_words", {"steps": ['click "Save"']})), reply(done()),
                           jev="off")
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert not tool["ok"] and "plan_words" in tool["content"]          # unknown in this run
    assert not [e for e in of(s, "assistant") if e.get("model") == "jev"]


def test_profiles_set_the_switch(tmp_path):
    import shutil
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2] / "profiles"
    (tmp_path / "profiles").mkdir()
    want_of = {"benchmark": "off", "bench-jev-exec": "exec", "bench-jev-co": "co"}
    here = [name for name in want_of if (repo / f"{name}.toml").is_file()]       # the public edition has no bench-*.toml
    assert "benchmark" in here
    for name in here:
        shutil.copy(repo / f"{name}.toml", tmp_path / "profiles" / f"{name}.toml")
    for name, want in ((name, want_of[name]) for name in here):
        cfg = Config(root=tmp_path)
        profiles.apply(cfg, name)
        assert jev_steps.mode(cfg) == want and cfg.mode == "goal"
    (tmp_path / "profiles" / "bad.toml").write_text('[driver]\njev = "always"\n', encoding="utf-8")
    with pytest.raises(profiles.ProfileError):
        profiles.apply(Config(root=tmp_path), "bad")


# ------------------------------------------------------------------ A: plan_words

STEPS = ['type "Ann" into the name', 'type "a@x" into the email', 'click "Save"']
WANT = {STEPS[0]: 'type "Ann" into the edit "Name"', STEPS[1]: 'type "a@x" into the edit "Email"',
        STEPS[2]: 'click the button "Save"'}


def test_plan_words_runs_every_step_through_the_gate(tmp_path):
    gate = Gate()
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": STEPS})), reply(done()),
                            checker=Jev(want=WANT), gate=gate)
    assert out.status == "done" and driver.calls == 2
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert tool["ok"] and "All 3 steps ran." in tool["content"] and "The window now:" in tool["content"]
    acts = [(n, a) for n, a in gate.seen if n.startswith("app_") and n != "app_read"]
    assert acts == [("app_fill", {"label": "Name", "text": "Ann"}), ("app_fill", {"label": "Email", "text": "a@x"}),
                    ("app_click", {"label": "Save"})]
    subs = of(s, "substep")
    assert [e["name"] for e in subs] == ["app_read", "app_fill", "app_fill", "app_click", "app_read"]
    assert all(e["within"] == tool["call_id"] for e in subs)
    assert st["reads"] == 2                 # one read before (none yet), one at the end


def test_plan_words_stops_at_an_unsure_pick(tmp_path):
    jev = Jev(want={STEPS[0]: WANT[STEPS[0]]})          # the second step: "none"
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": STEPS})), reply(done()),
                            checker=jev)
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert not tool["ok"] and "step 2 was not run: no action on the window is surely what it says" in tool["content"]
    assert "1 of 3 steps ran" in tool["content"] and "steps 3-3 were not run" in tool["content"]
    assert "clicked" not in st
    assert driver.calls == 2                # the driver carries on


def test_plan_words_stops_at_a_failed_check(tmp_path):
    jev = Jev(want=WANT, p=lambda q: 0.2 if "email" in q else 0.95)
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": STEPS})), reply(done()),
                            checker=jev)
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert not tool["ok"] and "step 2 (app_fill) ran, but it is not sure" in tool["content"]
    assert "clicked" not in st


def test_plan_words_stops_at_a_refusal(tmp_path):
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": STEPS})), reply(done()),
                            checker=Jev(want=WANT), gate=Gate(deny={"app_click"}))
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert not tool["ok"] and "step 3 (app_click) was refused" in tool["content"]
    assert "clicked" not in st


def test_plan_words_finish_goes_through_run_finish(tmp_path):
    jev = Jev(want=WANT)
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": STEPS, "finish_answer": "Saved Ann."})),
                            checker=jev)
    assert out.status == "done" and out.answer == "Saved Ann." and driver.calls == 1
    assert any(q.startswith("Is this goal met") for q in jev.asked)
    assert any(not q.startswith(MINE) for q in jev.asked)             # the finish check ran too
    fin = [e for e in of(s, "assistant") if e.get("jev") == "finish"]
    assert len(fin) == 1 and fin[0]["message"]["tool_calls"][0]["function"]["name"] == "finish"
    assert of(s, "verify")[-1]["ok"]
    assert valid_history(s.messages())


def test_plan_words_finish_refused_goes_back_to_the_driver(tmp_path):
    jev = Jev(want=WANT, verify=0.05, chat=(False, 0.9, "the email is missing"))
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": STEPS, "finish_answer": "Saved."})),
                            reply(("finish", {"status": "cannot", "answer": "no", "evidence": ""})), checker=jev)
    assert driver.calls == 2 and out.status == "gave_up"
    refused = [e for e in of(s, "tool") if e["name"] == "finish" and e["call_id"].startswith("jev_")]
    assert refused and not refused[0]["ok"] and "the email is missing" in refused[0]["content"]
    assert valid_history(driver.seen[-1])


def test_plan_words_keeps_a_goal_secret_out_of_the_log(tmp_path):
    class SecretGate(Gate):
        def check(self, tool, args, ctx):
            self.seen.append((tool.name, dict(args)))
            return Decision("allow", "goal_secret" if args.get("text") == "hunter2" else "", "")

    steps = ['type "hunter2" into the name', 'click "Save"']
    want = {steps[0]: 'type "hunter2" into the edit "Name"', steps[1]: 'click the button "Save"'}
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": steps})), reply(done()),
                            checker=Jev(want=want), gate=SecretGate())
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert tool["ok"] and "hunter2" not in str(tool["args"])
    assert 'type "•••" into the name -> app_fill {"label": "Name", "text": "•••"}' in tool["content"]
    assert all("hunter2" not in str(e["args"]) for e in of(s, "substep"))


def test_plan_words_keeps_typed_text_out_of_the_log(tmp_path):
    """internal notes, FF-078: text a step typed is hidden in the call's words and its steps."""
    steps = ['type "Ada Lovelace" into the name', 'click "Save"']
    want = {steps[0]: 'type "Ada Lovelace" into the edit "Name"', steps[1]: 'click the button "Save"'}
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": steps})), reply(done()),
                            checker=Jev(want=want))
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert tool["ok"] and "Ada Lovelace" not in str(tool["args"]) and '"Save"' in str(tool["args"])
    assert all("Ada Lovelace" not in str(e["args"]) for e in of(s, "substep"))
    assert "Ada Lovelace" in tool["content"]                        # what the model reads is as it was


def test_plan_words_finish_not_sent_when_goal_unsure(tmp_path):
    jev = Jev(want=WANT, p=lambda q: 0.5 if q.startswith("Is this goal") else 0.95)
    out, driver, s, st = go(tmp_path, reply(plan("enter it"), ("plan_words", {"steps": STEPS, "finish_answer": "x"})),
                            reply(done()), checker=jev)
    assert driver.calls == 2 and not [e for e in of(s, "assistant") if e.get("jev") == "finish"]
    tool = [e for e in of(s, "tool") if e["name"] == "plan_words"][0]
    assert "Not sure the goal is met" in tool["content"]


# ------------------------------------------------------------------ B: co

CO_PLAN = ["read the form", 'type "Ann" into the name', 'type "a@x" into the email', 'click "Save"']


def test_co_does_sure_steps_without_the_driver(tmp_path):
    jev = Jev(want=WANT)
    gate = Gate()

    def finish_now(messages):
        assert valid_history(messages)
        return reply(done())

    out, driver, s, st = go(tmp_path, reply(plan(*CO_PLAN), ("app_read", {"window": 0})),
                            reply(plan(*CO_PLAN, at=1)), finish_now, jev="co", checker=jev, gate=gate)
    assert out.status == "done" and driver.calls == 3
    assert st["clicked"] == ["Save"]
    mine = [e for e in of(s, "assistant") if e.get("model") == "jev"]
    names = [e["message"]["tool_calls"][0]["function"]["name"] for e in mine]
    assert names == ["app_fill", "update_plan", "app_fill", "update_plan", "app_click", "update_plan"]
    assert ("app_fill", {"label": "Name", "text": "Ann"}) in gate.seen       # through the gate, by label
    assert all(x["status"] == "done" for x in last_plan(s))
    from cuse import stats
    split = stats.summarize(s.events())
    assert split["replies"] == 3 and split["jev_turns"] == 6       # the driver's replies only
    assert valid_history(s.messages())


def test_co_unsure_pick_calls_the_driver(tmp_path):
    jev = Jev(want={})              # never sure what a step means
    out, driver, s, st = go(tmp_path, reply(plan(*CO_PLAN), ("app_read", {"window": 0})),
                            reply(plan(*CO_PLAN, at=1)), reply(done()), jev="co", checker=jev)
    assert driver.calls == 3 and not [e for e in of(s, "assistant") if e.get("model") == "jev"]
    assert len(jev.picks) == 2      # once per step in progress (the read, the name), never twice


def test_co_failed_check_leaves_the_result_and_calls_the_driver(tmp_path):
    jev = Jev(want=WANT, p=0.4)

    def look(messages):
        assert valid_history(messages)
        assert any(m["role"] == "tool" and "The field holds \"Ann\"" in m["content"] for m in messages)
        return reply(done())

    out, driver, s, st = go(tmp_path, reply(plan(*CO_PLAN), ("app_read", {"window": 0})),
                            reply(plan(*CO_PLAN, at=1)), look, jev="co", checker=jev)
    assert out.status == "done" and driver.calls == 3
    names = [e["message"]["tool_calls"][0]["function"]["name"] for e in of(s, "assistant") if e.get("model") == "jev"]
    assert names == ["app_fill"]
    assert last_plan(s)[1]["status"] == "in_progress"


def test_co_is_bounded(tmp_path):
    jev = Jev(want=WANT)
    out, driver, s, st = go(tmp_path, reply(plan(*CO_PLAN), ("app_read", {"window": 0})),
                            reply(plan(*CO_PLAN, at=1)), reply(done()), jev="co", checker=jev,
                            limits={"jev.co_max": 1})
    names = [e["message"]["tool_calls"][0]["function"]["name"] for e in of(s, "assistant") if e.get("model") == "jev"]
    assert names == ["app_fill", "update_plan"] and driver.calls == 3


def test_co_after_the_driver_acted_asks_whether_the_step_is_done(tmp_path):
    jev = Jev(want=WANT)
    out, driver, s, st = go(tmp_path, reply(plan(*CO_PLAN), ("app_read", {"window": 0})),
                            reply(plan(*CO_PLAN, at=1), ("app_fill", {"label": "Name", "text": "Ann"})),
                            reply(done()), jev="co", checker=jev)
    assert driver.calls == 3
    assert any(q.startswith("Is this step") for q in jev.asked)
    names = [e["message"]["tool_calls"][0]["function"]["name"] for e in of(s, "assistant") if e.get("model") == "jev"]
    assert names == ["update_plan", "app_fill", "update_plan", "app_click", "update_plan"]
    assert valid_history(s.messages())
