"""Alt+X in the middle of a list of steps (docs/designs/island.md, 1): do_steps, run_plan, replay, run_code and
plan_words run no further step, the task holds, and the change is the next thing the model reads."""
import dataclasses
import json
import queue
import threading
import time

import pytest

from cuse import loop
from cuse.config import Config
from cuse.interrupt import Interrupt
from cuse.tools import registry
from tests.harness import test_jev_steps as jev
from tests.harness import test_run_code as program
from tests.harness import test_steps as lists
from tests.harness.test_jev_steps import tools  # noqa: F401  (autouse: a form in a window, for plan_words)

CHANGE = "use the blue folder instead"


class Person:
    """Takes the PC when asked, and hands it back with a change a moment later."""

    def __init__(self):
        self.interrupt, self.inbox = Interrupt(), queue.Queue()
        self.state = {"interrupt": self.interrupt, "inbox": self.inbox}
        self.back = None                # when the PC was handed back

    def takes(self, after=0.3):
        self.interrupt.hit()

        def hand_back():
            time.sleep(after)
            self.inbox.put({"text": CHANGE, "now": True})
            self.back = time.monotonic()
            self.interrupt.resume()
        threading.Thread(target=hand_back, daemon=True).start()


@pytest.fixture
def person():
    return Person()


def then(person, last):
    """The model's next turn: only after the hand-back, with the change to read."""
    def turn(messages):
        assert person.back is not None and time.monotonic() >= person.back, "asked while the person had the PC"
        assert CHANGE in json.dumps(messages, ensure_ascii=False)
        return last
    return turn


def result(session, name):
    return [e for e in session.events() if e["type"] == "tool" and e["name"] == name][-1]


def steps_run(session):
    return [e["name"] for e in session.events() if e["type"] == "substep" and e.get("ok")]


@pytest.fixture
def form(monkeypatch, person):
    """fill, save and look. The person takes the PC during the save numbered `form["at"]`."""
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    seen = {"at": 1, "saves": 0, "fills": 0}

    def fill(a, ctx):
        seen["fills"] += 1
        return lists.ToolResult(f"{a['field']} holds {a['text']}", changed=True)

    def save(a, ctx):
        seen["saves"] += 1
        if seen["saves"] == seen["at"]:
            person.takes()
        return lists.ToolResult("Saved it", changed=True)

    text = {"type": "string"}
    for name, run, effect, props in (("fill", fill, "act", {"field": text, "text": text}), ("save", save, "act", {}),
                                     ("look", lambda a, c: lists.ToolResult("the form"), "read", {})):
        registry.register(lists.Tool(name=name, description=name, parameters=lists.params(props), run=run,
                                     toolset="test", effect=effect, facts=lambda a, c: {"label": a.get("field", "")}))
    return seen


# ---- do_steps, run_plan, replay

def test_do_steps_runs_no_further_step(tmp_path, person, form):
    steps = [{"tool": "save", "args": {}, "expect": ""}, *lists.record("Ann", "a@x", expect="")]
    out, driver, s = lists.go(tmp_path, lists.reply(lists.PLAN, ("do_steps", {"steps": steps, "read_after": True}),
                                                    ("save", {})),
                              then(person, lists.reply(lists.done())), state=person.state)
    assert out.status == "done" and driver.calls == 2
    assert form["saves"] == 1 and form["fills"] == 0 and steps_run(s) == ["save"]
    got = result(s, "do_steps")
    assert not got["ok"] and "step 2 was not run: the person took the PC" in got["content"]


def test_a_list_that_has_not_begun_does_not_begin(tmp_path, person, form):
    out, _, s = lists.go(tmp_path, lists.reply(lists.PLAN, ("save", {}), ("do_steps", {"steps": lists.record("Ann", "a@x")})),
                         then(person, lists.reply(lists.done())), state=person.state)
    assert out.status == "done" and form["fills"] == 0
    assert not [e for e in s.events() if e["type"] == "substep"]


def test_run_plan_runs_no_further_step_or_row(tmp_path, person, form):
    plan = {"rows": [{"n": n} for n in "abc"],
            "steps": [{"call": "fill", "args": {"field": "name", "text": "{row.n}"}}, {"call": "save", "args": {}},
                      {"call": "look", "args": {}}]}
    out, _, s = lists.go(tmp_path, lists.reply(lists.PLAN, ("run_plan", {"plan": plan})),
                         then(person, lists.reply(lists.done())), state=person.state)
    assert out.status == "done" and form["fills"] == 1 and steps_run(s) == ["fill", "save"]
    got = result(s, "run_plan")
    assert not got["ok"] and "the person took the PC" in got["content"]


def test_replay_runs_no_further_row(tmp_path, person, form):
    form["at"] = 3                      # two lists teach the macro: the third save is the replay's first row
    rows = [{"p1": f"n{n}", "p2": f"m{n}"} for n in range(3)]
    out, _, s = lists.go(tmp_path,
                         lists.reply(lists.PLAN, ("do_steps", {"steps": lists.record("Ann", "a@x", expect="")})),
                         lists.reply(("do_steps", {"steps": lists.record("Bo", "b@x", expect="")})),
                         lists.reply(("replay", {"macro": "m1", "rows": rows})),
                         then(person, lists.reply(lists.done())), state=person.state)
    assert out.status == "done" and form["saves"] == 3 and form["fills"] == 6
    got = result(s, "replay")
    assert not got["ok"] and "the person took the PC" in got["content"]


# ---- run_code

@program.real
@pytest.mark.parametrize("rest", ["for n in range(50): tools.save()", "tools.save()", "while True: pass"],
                         ids=["goes on calling", "calls once more", "calls nothing more"])
def test_a_program_is_ended(tmp_path, person, form, rest):
    out, _, s = program.go(tmp_path, program.reply(program.PLAN, ("run_code", {"code": f"tools.save()\n{rest}"})),
                           then(person, program.reply(program.done())), state=person.state)
    assert out.status == "done" and form["saves"] == 1
    got = result(s, "run_code")
    assert not got["ok"] and "Stopped: the person took the PC" in got["content"]


@program.real
def test_a_program_whose_last_call_is_being_judged_is_ended(tmp_path, person, form):
    """It ends by itself right after that call: the model is still told that the call did not run."""
    form["at"] = 0

    class Gate(program.Gate):
        def check(self, tool, args, ctx):
            if tool.name == "save":
                person.takes()
            return super().check(tool, args, ctx)
    out, _, s = program.go(tmp_path, program.reply(program.PLAN, ("run_code", {"code": "tools.save()"})),
                           then(person, program.reply(program.done())), state=person.state, gate=Gate())
    assert out.status == "done" and form["saves"] == 0
    got = result(s, "run_code")
    assert not got["ok"] and "Stopped: the person took the PC" in got["content"]


# ---- plan_words

def test_plan_words_runs_no_further_step(tmp_path, person):
    fill = registry.get("app_fill")

    def taken(a, ctx):
        got = fill.run(a, ctx)
        person.takes()
        return got
    registry.register(dataclasses.replace(fill, run=taken))
    checker = jev.Jev(want=jev.WANT)
    out, _, s, _ = jev.go(tmp_path, jev.reply(jev.plan("enter it"), ("plan_words", {"steps": jev.STEPS})),
                          then(person, jev.reply(jev.done())), checker=checker, state=person.state)
    assert out.status == "done"
    assert steps_run(s) == ["app_read", "app_fill"]         # nothing after it, and no look at the end
    assert len(checker.picks) == 1
    got = result(s, "plan_words")
    assert not got["ok"] and "step 2 was not run: the person took the PC" in got["content"]


# ---- what the island is told

@pytest.mark.parametrize("name", ["browser_fill", "browser_type", "app_type", "screen_type", "terminal_send"])
def test_a_tool_that_types_says_typing_and_never_what(name):
    assert loop._now(name, {"id": 3, "text": "hunter2"}) == "Typing"


def test_no_secret_held_out_of_the_log_is_shown(tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(loop.island, "wanted", lambda config: True)
    monkeypatch.setattr(loop.island, "join", lambda id, title, *a, **k: said.append(title))
    monkeypatch.setattr(loop.island, "say", lambda id, state, now="", **k: said.append(now))
    monkeypatch.setattr(loop.island, "leave", lambda *a, **k: None)
    driver = lists.Driver(lists.reply(lists.PLAN), lists.reply(("tool_search", {"words": "about Hunter2x"})),
                          lists.reply(lists.done()))
    loop.run("sign in at https://example.com, my password is Hunter2x", config=Config(root=tmp_path), driver=driver,
             gate=lists.Gate(), checker=lists.Checker(), toolsets=["test"])
    assert "example.com" in said[0] and "Hunter2x" not in " ".join(said)
