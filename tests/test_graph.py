"""The LangGraph port, driven with the model and the OS stubbed out.

These assert on control flow and on state, so they need no Ollama host and never
touch the screen or the mouse.
"""
import json
import pytest
from PIL import Image
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from agent import graph, loop


def _img(shade="black"):
    return Image.new("RGB", (320, 200), shade)


@pytest.fixture
def harness(monkeypatch):
    """Stub the VLM, the planner transport and the OS. Returns a call log."""
    calls = {"describe": 0, "ask": 0, "act": [], "verify": []}

    def fake_describe(img):
        calls["describe"] += 1
        return f"screen #{calls['describe']}"

    def fake_ask(img, question):
        calls["ask"] += 1
        return "yes"

    def fake_act(verb, arg, img=None):
        calls["act"].append((verb, arg))

    monkeypatch.setattr(graph.vision, "describe", fake_describe)
    monkeypatch.setattr(graph.vision, "ask", fake_ask)
    monkeypatch.setattr(graph.primitives, "act", fake_act)
    monkeypatch.setattr(graph.primitives, "screenshot", lambda: _img())
    monkeypatch.setattr(graph.config, "STEP_PAUSE", 0)
    # Sub-goal verification agrees by default; the tests about it override this.
    monkeypatch.setattr(graph.vision, "is_true",
                        lambda img, claim: calls["verify"].append(claim) or True)
    return calls


def script(monkeypatch, actions):
    """Make the planner emit `actions` in order, schema-constrained shape."""
    seq = iter(actions)
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: json.dumps(dict(zip(("verb", "arg", "completes_step"), next(seq)))))


def drive(goal="goal", max_steps=10, dry=False, thread="t1", app=None, resume=(),
          subgoals=None, decompose=False):
    """Invoke the graph, feeding `resume` values to any interrupts it raises.

    The plan defaults to the whole goal as a single step, so tests that are not
    about sub-goals see the same flow as before. decompose=True makes the graph
    ask the planner to split the goal itself.
    """
    app = app or graph.build()
    cfg = {"configurable": {"thread_id": thread}, "recursion_limit": 200}
    payload = {"goal": goal, "dry": dry, "max_steps": max_steps,
               "subgoals": [] if decompose else list(subgoals or [goal]),
               "current": 0, "challenged": None, "completes": False,
               "history": [], "recent": [], "stuck": 0, "steps": 0,
               "screen": None, "screen_fp": None, "result": None}
    answers = iter(resume)
    state = app.invoke(payload, cfg)
    while "__interrupt__" in state:
        state = app.invoke(Command(resume=next(answers)), cfg)
    return state


# --- parity with loop.py -------------------------------------------------

def test_reaches_done_and_reports_the_summary(monkeypatch, harness):
    script(monkeypatch, [("type", "a"), ("type", "b"), ("done", "finished")])
    state = drive()
    assert state["result"] == "finished"
    assert harness["act"] == [("type", "a"), ("type", "b")]


def test_static_screen_is_described_once(monkeypatch, harness):
    """Same caching rule as the loop: re-describe only once the screen moves."""
    script(monkeypatch, [("type", "a"), ("type", "b"), ("done", "ok")])
    drive()
    assert harness["describe"] == 1


def test_moving_screen_is_re_described(monkeypatch, harness):
    shades = iter(["black", "black", "white", "white", "white", "white",
                   "white", "white", "white", "white"])
    monkeypatch.setattr(graph.primitives, "screenshot", lambda: _img(next(shades)))
    script(monkeypatch, [("type", "a"), ("done", "ok")])
    drive()
    assert harness["describe"] == 2


def test_dry_run_sends_no_input_events(monkeypatch, harness):
    script(monkeypatch, [("click", "the OK button"), ("done", "ok")])
    state = drive(dry=True)
    assert state["result"] == "ok"
    assert harness["act"] == []


def test_repeated_action_is_rejected_then_the_run_gives_up(monkeypatch, harness):
    monkeypatch.setattr(graph.config, "STUCK_LIMIT", 3)
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: json.dumps({"verb": "type", "arg": "same"}))
    state = drive(max_steps=50)
    assert state.get("result") is None
    assert harness["act"] == [("type", "same")], "acts once, then only repeats"


def test_repeated_looks_are_throttled(monkeypatch, harness):
    monkeypatch.setattr(graph.config, "STUCK_LIMIT", 3)
    questions = iter(f"q{i}" for i in range(50))
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: json.dumps({"verb": "look", "arg": next(questions)}))
    drive(max_steps=50)
    assert harness["ask"] == 2


def test_step_cap_ends_the_run(monkeypatch, harness):
    actions = iter([("type", f"x{i}") for i in range(50)])
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: json.dumps(dict(zip(("verb", "arg"), next(actions)))))
    state = drive(max_steps=4)
    assert state.get("result") is None
    assert len(harness["act"]) == 4


def test_a_click_that_works_is_recorded_as_working(monkeypatch, harness):
    frames = iter([_img("black"), _img("black"), _img("white")] + [_img("white")] * 8)
    monkeypatch.setattr(graph.primitives, "screenshot", lambda: next(frames))
    script(monkeypatch, [("click", "Next"), ("done", "ok")])
    state = drive()
    assert any("the screen changed, so this worked" in h for h in state["history"])


def test_a_click_that_does_nothing_is_recorded_as_suspect(monkeypatch, harness):
    script(monkeypatch, [("click", "Next"), ("done", "ok")])
    state = drive()
    assert any("may have failed" in h for h in state["history"])


def test_an_unparseable_plan_does_not_end_the_run(monkeypatch, harness):
    replies = iter(["not an action at all", json.dumps({"verb": "done", "arg": "ok"})])
    monkeypatch.setattr(loop.ollama, "generate", lambda *a, **k: next(replies))
    assert drive()["result"] == "ok"


# --- what the graph adds -------------------------------------------------

def test_a_risky_action_interrupts_instead_of_blocking_on_stdin(monkeypatch, harness):
    """The whole point of interrupt(): no input() anywhere in the agent."""
    script(monkeypatch, [("click", "the Delete button"), ("done", "ok")])
    app = graph.build()
    cfg = {"configurable": {"thread_id": "risky"}, "recursion_limit": 200}
    state = app.invoke({"goal": "g", "dry": False, "max_steps": 10, "history": [],
                        "recent": [], "stuck": 0, "steps": 0, "screen": None,
                        "screen_fp": None, "result": None, "subgoals": ["g"]}, cfg)

    assert "__interrupt__" in state, "should have paused for approval"
    request = state["__interrupt__"][0].value
    assert request == {"kind": "approval", "verb": "click", "arg": "the Delete button"}
    assert harness["act"] == [], "nothing done while waiting for the decision"


def test_approving_a_risky_action_carries_it_out(monkeypatch, harness):
    script(monkeypatch, [("click", "the Delete button"), ("done", "ok")])
    state = drive(thread="approve-yes", resume=[True])
    assert harness["act"] == [("click", "the Delete button")]
    assert state["result"] == "ok"


def test_refusing_a_risky_action_skips_it_and_records_why(monkeypatch, harness):
    script(monkeypatch, [("click", "the Delete button"), ("done", "ok")])
    state = drive(thread="approve-no", resume=[False])
    assert harness["act"] == []
    assert any("human REFUSED" in h for h in state["history"])


def test_a_safe_action_is_never_interrupted(monkeypatch, harness):
    script(monkeypatch, [("click", "the search box"), ("done", "ok")])
    state = drive(thread="safe")
    assert state["result"] == "ok"
    assert harness["act"] == [("click", "the search box")]


def test_the_ask_verb_interrupts_and_the_answer_reaches_history(monkeypatch, harness):
    script(monkeypatch, [("ask", "which account?"), ("done", "ok")])
    state = drive(thread="ask", resume=["the work one"])
    assert any("human said 'the work one'" in h for h in state["history"])


def test_state_is_checkpointed_so_a_run_can_be_inspected(monkeypatch, harness):
    """Checkpointing is what makes resume, replay and debugging possible."""
    saver = MemorySaver()
    app = graph.build(checkpointer=saver)
    script(monkeypatch, [("type", "a"), ("done", "ok")])
    cfg = {"configurable": {"thread_id": "inspect"}, "recursion_limit": 200}
    drive(app=app, thread="inspect")

    snapshot = app.get_state(cfg)
    assert snapshot.values["result"] == "ok"
    assert snapshot.values["steps"] == 2
    history = list(app.get_state_history(cfg))
    assert len(history) > 3, "every node wrote a checkpoint"


def test_two_threads_do_not_share_state(monkeypatch, harness):
    app = graph.build()
    script(monkeypatch, [("type", "a"), ("done", "first"),
                         ("type", "b"), ("done", "second")])
    assert drive(app=app, thread="one")["result"] == "first"
    assert drive(app=app, thread="two")["result"] == "second"


def test_routing_is_data_and_can_be_drawn():
    """The if-chain became a diagram, which is the point of the port."""
    g = graph.build().get_graph()
    names = {n for n in g.nodes if not n.startswith("__")}
    assert names == {"perceive", "plan", "look", "ask_human", "reject",
                     "throttle_look", "approve", "act", "finish", "blocked",
                     "decompose", "check_subgoal"}
    assert g.draw_mermaid(), "the graph renders as a diagram"


@pytest.mark.parametrize("state, expected", [
    ({"verb": "done", "arg": "x"},                              "check_subgoal"),
    ({"verb": "ask", "arg": "x"},                               "ask_human"),
    ({"verb": "click", "arg": "x"},                             "approve"),
    ({"verb": "look", "arg": "x"},                              "look"),
    ({"verb": None, "arg": None},                               "perceive"),
    ({"verb": "click", "arg": "x", "recent": ["click: x"]},     "reject"),
    ({"verb": "look", "arg": "x",
      "recent": ["look: a", "look: b"]},                        "throttle_look"),
])
def test_route_decisions(state, expected):
    assert graph.route(state) == expected


@pytest.mark.parametrize("state, expected", [
    ({"steps": 0, "max_steps": 20},              "plan"),
    ({"steps": 19, "max_steps": 20},             "plan"),
    ({"steps": 20, "max_steps": 20},             "give_up"),
    ({"stuck": 99, "steps": 0, "max_steps": 20}, "give_up"),
])
def test_budget_is_checked_before_planning(state, expected):
    """Stopping is decided before work is done, not after."""
    assert graph.check_budget(state) == expected


# --- the CAPTCHA guard ---------------------------------------------------

def test_graph_refuses_to_touch_a_captcha(monkeypatch, harness):
    script(monkeypatch, [("click", "the checkbox labeled 'I’m not a robot'"),
                         ("done", "finished")])
    state = drive(thread="captcha")
    assert state.get("result") is None
    assert state.get("stopped") == "captcha"
    assert harness["act"] == []
    assert "__interrupt__" not in state, "a hard stop, not an approval prompt"


def test_graph_stops_when_the_screen_itself_is_a_bot_check(monkeypatch, harness):
    monkeypatch.setattr(graph.vision, "describe",
                        lambda img: "Google page: our systems have detected unusual traffic")
    script(monkeypatch, [("click", "the checkbox"), ("done", "finished")])
    state = drive(thread="captcha-screen")
    assert state.get("stopped") == "captcha"
    assert harness["act"] == []


@pytest.mark.parametrize("state, expected", [
    ({"verb": "click", "arg": "the reCAPTCHA checkbox"},             "blocked"),
    ({"verb": "look", "arg": "is there a reCAPTCHA?"},               "look"),
    ({"verb": "click", "arg": "the box", "screen": "I'm not a robot"}, "blocked"),
])
def test_route_blocks_captchas_but_still_lets_the_agent_look(state, expected):
    assert graph.route(state) == expected


# --- sub-goals -----------------------------------------------------------

def test_the_goal_is_decomposed_before_anything_else(monkeypatch, harness):
    replies = iter([json.dumps({"steps": ["Notepad is open", "Notepad says hi"]}),
                    json.dumps({"verb": "launch", "arg": "notepad", "completes_step": True}),
                    json.dumps({"verb": "type", "arg": "hi", "completes_step": True})])
    monkeypatch.setattr(loop.ollama, "generate", lambda *a, **k: next(replies))
    state = drive(goal="open notepad and type hi", decompose=True, thread="decomp")
    assert state["subgoals"] == ["Notepad is open", "Notepad says hi"]
    assert state["current"] == 2
    assert state["result"] == "all 2 steps complete"
    assert harness["act"] == [("launch", "notepad"), ("type", "hi")]


def test_a_supplied_plan_skips_decomposition(monkeypatch, harness):
    calls = []

    def fake(*a, **k):
        calls.append(k.get("schema"))
        return json.dumps({"verb": "done", "arg": "ok", "completes_step": False})

    monkeypatch.setattr(loop.ollama, "generate", fake)
    drive(subgoals=["A is showing"], thread="supplied")
    assert calls == [loop.STEP_SCHEMA], "one planning call, no decomposition call"


def test_an_action_that_finishes_a_step_advances_the_plan(monkeypatch, harness):
    script(monkeypatch, [("type", "a", True), ("type", "b", True)])
    state = drive(subgoals=["one", "two"], thread="adv")
    assert state["current"] == 2
    assert state["result"] == "all 2 steps complete"
    assert any("STEP 1 DONE" in h for h in state["history"])


def test_the_same_action_is_allowed_again_in_a_later_step(monkeypatch, harness):
    """Repeat detection is per step: the same action can be right in two steps."""
    script(monkeypatch, [("type", "hello", True), ("type", "hello", True)])
    state = drive(subgoals=["first box says hello", "second box says hello"], thread="rep")
    assert harness["act"] == [("type", "hello"), ("type", "hello")]
    assert state["result"] == "all 2 steps complete"


def test_a_click_that_changes_nothing_does_not_finish_the_step(monkeypatch, harness):
    """The planner's confidence is not enough: the click has to land."""
    script(monkeypatch, [("click", "Next", True), ("done", "ok")])
    state = drive(subgoals=["page 2 is showing"], thread="miss")
    assert any("may have failed" in h for h in state["history"])
    assert not any("finished by this action" in h for h in state["history"])
    assert any("DONE (confirmed on screen)" in h for h in state["history"])


def test_done_is_checked_on_screen_before_moving_on(monkeypatch, harness):
    # The done claim is not confirmed on screen; the typing that follows is.
    verdicts = iter([False, True])
    monkeypatch.setattr(graph.vision, "is_true", lambda img, claim: next(verdicts))
    script(monkeypatch, [("done", "already there"), ("type", "x", True)])
    state = drive(subgoals=["the box says x"], thread="verify")
    assert harness["act"] == [("type", "x")], "the unconfirmed claim sent it back to work"
    assert any("does not show it yet" in h for h in state["history"])
    assert state["result"] == "all 1 step complete"


def test_an_insisted_done_is_accepted_after_one_challenge(monkeypatch, harness):
    """The screen gets one veto per step, so a wrong verifier cannot loop forever."""
    monkeypatch.setattr(graph.vision, "is_true", lambda img, claim: False)
    script(monkeypatch, [("done", "it is there"), ("done", "it really is")])
    state = drive(subgoals=["the box says x"], thread="insist")
    assert state["result"] == "it really is"
    assert any("reported done twice" in h for h in state["history"])


def test_verification_can_be_switched_off(monkeypatch, harness):
    checked = []
    monkeypatch.setattr(graph.vision, "is_true",
                        lambda img, claim: checked.append(claim) or False)
    monkeypatch.setattr(graph.config, "VERIFY_SUBGOALS", False)
    script(monkeypatch, [("done", "ok")])
    assert drive(subgoals=["x"], thread="noverify")["result"] == "ok"
    assert checked == []


def test_a_dry_run_walks_the_whole_plan(monkeypatch, harness):
    """Dry runs used to stall, because nothing on screen ever changed."""
    script(monkeypatch, [("click", "the box", True), ("type", "hi", True),
                         ("key", "enter", True)])
    state = drive(subgoals=["a", "b", "c"], dry=True, thread="dry-plan")
    assert state["current"] == 3
    assert harness["act"] == []


def test_the_page_two_regression(monkeypatch, harness):
    """Live failure: the agent reached results page 2, then kept clicking Next.

    Once the click that got there marks the step finished, the planner is asked
    about the next step instead, and Next is never clicked again.
    """
    frames = iter([_img("black"), _img("black"), _img("white")] + [_img("white")] * 20)
    monkeypatch.setattr(graph.primitives, "screenshot", lambda: next(frames))
    script(monkeypatch, [("click", "the Next link", True), ("launch", "notepad", True)])
    state = drive(subgoals=["Results page 2 is showing", "Notepad is open"], thread="p2")
    assert harness["act"] == [("click", "the Next link"), ("launch", "notepad")]
    assert state["result"] == "all 2 steps complete"


# --- a flagged action is checked against the screen ----------------------

def test_a_flagged_action_only_finishes_the_step_if_the_screen_shows_it(monkeypatch, harness):
    """Live failure: the planner flagged `clear` as filling the search box."""
    verdicts = iter([False, True])
    monkeypatch.setattr(graph.vision, "is_true", lambda img, claim: next(verdicts))
    script(monkeypatch, [("clear", "field", True), ("type", "hello world", True)])
    state = drive(subgoals=["The search box contains 'hello world'"], thread="flag")
    assert harness["act"] == [("clear", "field"), ("type", "hello world")]
    assert any("did not finish step 1" in h for h in state["history"])
    assert state["result"] == "all 1 step complete"


def test_a_failed_flag_check_does_not_use_up_the_done_veto(monkeypatch, harness):
    """The one veto per step belongs to `done`; a failed flag check must not spend it."""
    monkeypatch.setattr(graph.vision, "is_true", lambda img, claim: False)
    script(monkeypatch, [("type", "x", True), ("done", "sure"), ("done", "really sure")])
    state = drive(subgoals=["the box says x"], thread="veto")
    assert any("did not finish step 1" in h for h in state["history"])
    assert any("does not show it yet" in h for h in state["history"])
    assert state["result"] == "really sure"


def test_flagged_actions_are_not_checked_in_a_dry_run(monkeypatch, harness):
    script(monkeypatch, [("type", "hi", True)])
    drive(subgoals=["the box says hi"], dry=True, thread="dry-noverify")
    assert harness["verify"] == []


def test_flagged_actions_are_not_checked_when_verification_is_off(monkeypatch, harness):
    monkeypatch.setattr(graph.config, "VERIFY_SUBGOALS", False)
    script(monkeypatch, [("type", "hi", True)])
    state = drive(subgoals=["the box says hi"], thread="off")
    assert harness["verify"] == []
    assert state["result"] == "all 1 step complete"
