"""A task done before replays its actions without the model (speed-screen.md 13, part 7)."""
import pytest

from cuse import loop, replay_runs
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_steps import Checker, Driver, Gate, done, reply

GOAL = "put the word eggs in the box and save"


@pytest.fixture(autouse=True)
def tools(monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    monkeypatch.setattr(replay_runs, "_file", lambda goal: tmp_path / "replays" / "kept.json")
    monkeypatch.setattr(Checker, "jev_p", lambda self, q, f: 0.95, raising=False)

    def put(a, ctx):
        ctx.state.setdefault("box", []).append(a.get("text", ""))
        return ToolResult(f'filled [{a.get("id", "?")}] fill "Words": it took effect.', changed=True)

    def save(a, ctx):
        if ctx.state.get("break_save"):
            return ToolResult("no such control", ok=False)
        ctx.state.setdefault("saved", []).append(list(ctx.state.get("box", [])))
        return ToolResult(f'clicked [{a.get("id", "?")}] button "Save": it took effect.', changed=True)

    def read(a, ctx):
        return ToolResult('WINDOW "Box" (boxer)\n[3] fill "Words"\n[4] button "Save"')

    def listing(a, ctx):
        return ToolResult(ctx.state.get("listing") or '[1] "Box" (boxer)\n[2] "Box" (other)')

    for name, run, effect in (("app_put", put, "act"), ("app_press", save, "act"), ("app_look", read, "read"),
                              ("app_list", listing, "read")):
        registry.register(Tool(name=name, description=name, toolset="test", effect=effect, run=run,
                               parameters=params({"id": {"type": "integer"}, "label": {"type": "string"},
                                                  "text": {"type": "string"}, "window": {}},
                                                 optional=("id", "label", "text", "window"))))


def go(tmp_path, *script, state=None):
    driver = Driver(*script)
    out = loop.run(GOAL, config=Config(root=tmp_path), driver=driver, gate=Gate(), checker=Checker(),
                   toolsets=["test"], state=state if state is not None else {})
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def first_run(tmp_path):
    return go(tmp_path, reply(("app_look", {"window": 1})), reply(("app_put", {"id": 3, "text": "eggs"})),
              reply(("app_press", {"id": 4})), reply(done()))


CHOOSE = {"type": "tool", "name": "app_read", "ok": True, "args": {"window": 2}, "content": 'WINDOW "W" (a)'}


def test_learn_names_controls_by_label():
    events = [CHOOSE,
        {"type": "tool", "name": "app_put", "ok": True, "args": {"id": 3, "text": "x"},
         "content": 'filled [3] fill "Words": it took effect.'},
        {"type": "tool", "name": "app_look", "ok": True, "args": {}, "content": "..."},
        {"type": "tool", "name": "screen_click", "ok": True, "args": {"target": "11"},
         "content": 'Clicked "Apply" in "Palette"'},
        {"type": "tool", "name": "app_fill", "ok": True, "args": {"label": "File name:", "text": "C:\\w\\a.txt"},
         "content": "filled"},
    ]
    effects = {"app_put": "act", "app_look": "read", "screen_click": "act", "app_fill": "act"}
    effects["app_read"] = "read"
    steps = replay_runs.learn(events, effects, "C:\\w", "type x and save a.txt")[1:]
    assert [s["tool"] for s in steps] == ["app_put", "screen_click", "app_fill"]
    assert steps[0]["args"] == {"label": "Words", "text": "x"}
    assert steps[1]["args"] == {"target": "Apply"}
    assert steps[2]["args"]["text"] == "{workdir}\\a.txt"


def test_hidden_text_or_unnamed_ids_are_never_kept():
    effects = {"app_put": "act"}
    hidden = [{"type": "tool", "name": "app_put", "ok": True, "args": {"id": 3, "text": "•••"},
               "content": 'filled [3] fill "Password"'}]
    unnamed = [{"type": "tool", "name": "app_put", "ok": True, "args": {"id": 3, "text": "x"}, "content": "done"}]
    assert replay_runs.learn(hidden, effects, "C:\\w") is None
    assert replay_runs.learn(unnamed, effects, "C:\\w") is None


def subs(s):
    return [(e["name"], e["ok"]) for e in s.events() if e["type"] == "substep"]


def test_a_checked_run_is_replayed_with_no_reply(tmp_path):
    """speed-screen.md 15: a replay that ran through is finished by the harness, checked."""
    out, driver, _ = first_run(tmp_path)
    assert out.status == "done" and driver.calls == 4
    assert (tmp_path / "replays" / "kept.json").exists()
    out, driver, s = go(tmp_path, reply(done()))
    assert out.status == "done" and driver.calls == 0
    assert subs(s) == [("app_look", True), ("app_put", True), ("app_press", True)]
    replies = [e for e in s.events() if e["type"] == "assistant"]
    assert [e["model"] for e in replies] == ["replay", "replay"]
    assert any(e["type"] == "verify" and e["ok"] for e in s.events())
    assert (tmp_path / "replays" / "kept.json").exists()


def test_a_replay_finish_the_check_refuses_goes_to_the_driver(tmp_path, monkeypatch):
    first_run(tmp_path)
    from cuse import verify
    said = iter([(False, "the answer does not say what was saved"), (True, "met")])
    monkeypatch.setattr(verify, "check", lambda *a, **k: next(said))
    out, driver, s = go(tmp_path, reply(done()))
    assert out.status == "done" and driver.calls == 1
    finishes = [e for e in s.events() if e["type"] == "tool" and e.get("name") == "finish"]
    assert finishes[0]["ok"] is False


def test_a_refused_replay_finish_leaves_the_driver_its_refusals(tmp_path, monkeypatch):
    first_run(tmp_path)
    from cuse import verify
    off(monkeypatch, "run.max_refusals", 1)
    said = iter([(False, "the harness's answer"), (False, "the driver's first"), (True, "met")])
    monkeypatch.setattr(verify, "check", lambda *a, **k: next(said))
    out, driver, s = go(tmp_path, reply(done()), reply(done()))
    assert out.status == "done" and driver.calls == 2


def test_a_refused_replay_finish_never_ends_the_run_before_the_driver(tmp_path, monkeypatch):
    first_run(tmp_path)
    from cuse import verify
    off(monkeypatch, "run.max_refusals", 0)
    said = iter([(False, "the harness's answer"), (True, "met")])
    monkeypatch.setattr(verify, "check", lambda *a, **k: next(said))
    out, driver, s = go(tmp_path, reply(done()))
    assert out.status == "done" and driver.calls == 1


def test_a_replay_finish_the_review_turns_down_uses_no_round(tmp_path, monkeypatch):
    first_run(tmp_path)
    from cuse import loop
    off(monkeypatch, "run.max_rounds", 2)
    problems = iter([["not saved"], ["still not saved"], []])
    monkeypatch.setattr(loop.Run, "acceptance_turn", lambda self, request: {"lines": []})
    monkeypatch.setattr(loop.acceptance, "code_checks", lambda *a, **k: next(problems))
    monkeypatch.setattr(loop.review, "needed", lambda *a, **k: False)
    out, driver, s = go(tmp_path, reply(done()), reply(done()))
    assert out.status == "done" and driver.calls == 2


def test_replay_finish_off_leaves_the_finish_to_the_driver(tmp_path, monkeypatch):
    first_run(tmp_path)
    off(monkeypatch, "run.replay_finish")
    out, driver, s = go(tmp_path, reply(done()))
    assert out.status == "done" and driver.calls == 1


def off(monkeypatch, key, value=0):
    from cuse import limits
    real = limits.get
    monkeypatch.setattr(limits, "get", lambda c, k: value if k == key else real(c, k))


def test_a_replay_that_stops_hands_over_to_the_driver(tmp_path):
    first_run(tmp_path)
    out, driver, s = go(tmp_path, reply(done()), state={"break_save": True})
    assert driver.calls == 1
    assert subs(s) == [("app_look", True), ("app_put", True), ("app_press", False)]
    assert any("stopped at a surprise" in str(e.get("content")) for e in s.events() if e["type"] == "reminder")


def test_switch_off_never_replays(tmp_path, monkeypatch):
    first_run(tmp_path)
    from cuse import limits
    real = limits.get
    monkeypatch.setattr(limits, "get", lambda c, k: 0 if k == "run.replay_runs" else real(c, k))
    out, driver, s = go(tmp_path, reply(done()))
    assert subs(s) == []


def test_the_window_read_first_is_kept_by_title():
    events = [
        {"type": "tool", "name": "app_read", "ok": True, "args": {"window": 2, "mode": "both"},
         "content": '<data>\nWINDOW "Notes (fixture)" (powershell)\n[1] fill "Text"'},
        {"type": "tool", "name": "app_put", "ok": True, "args": {"id": 1, "text": "x"},
         "content": 'filled [1] fill "Text": it took effect.'},
    ]
    steps = replay_runs.learn(events, {"app_read": "read", "app_put": "act"}, "C:\\w", "write x")
    assert steps[0] == {"tool": "app_read", "args": {"window": {"title": "Notes (fixture)", "app": "powershell"},
                                                     "mode": "both"},
                        "expect": ""}
    assert steps[1]["args"] == {"label": "Text", "text": "x"}
    only_read = events[:1]
    assert replay_runs.learn(only_read, {"app_read": "read"}, "C:\\w", "write x") is None


def test_window_number_from_app_list():
    listing = '[1] "Palette" (pythonw)\n[2] "Notes (fixture)" (powershell)\n[3] "Palette" (pythonw)'
    assert replay_runs.window_number(listing, "Notes (fixture)") == 2
    assert replay_runs.window_number(listing, "Palette") is None
    assert replay_runs.window_number(listing, "Gone") is None
    assert replay_runs.window_number(listing, "Notes (fixture)", "powershell") == 2
    assert replay_runs.window_number(listing, "Notes (fixture)", "msedge") is None


def test_the_actions_own_line_names_it_and_no_op_actions_are_left_out():
    events = [CHOOSE,
        {"type": "tool", "name": "app_put", "ok": True, "changed": True, "args": {"id": 2},
         "content": 'clicked [2] button "Save As...": it opened a dialog\nWINDOW "Save As"\n[2] fill "File name:"'},
        {"type": "tool", "name": "app_put", "ok": True, "changed": False, "args": {"id": 9},
         "content": 'clicked [9] button "Clear": nothing in the window changed'},
    ]
    steps = replay_runs.learn(events, {"app_put": "act", "app_read": "read"}, "C:\\w")
    assert [s["args"] for s in steps][1:] == [{"label": "Save As..."}]


def test_a_run_that_chose_no_window_first_or_by_look_is_handled():
    act = {"type": "tool", "name": "screen_click", "ok": True, "changed": True, "args": {"target": "8"},
           "content": 'Clicked "Emerald" in "Palette" (pythonw, process 7) (mark).'}
    fx = {"screen_click": "act", "look": "read"}
    assert replay_runs.learn([act], fx, "C:\\w", "pick Emerald") is None     # no window in use on replay
    look = {"type": "tool", "name": "look", "ok": True, "args": {"window": 1, "mode": "marks"},
            "content": '<data>\nLooked at "Palette" (pythonw, process 7), 800x600.'}
    steps = replay_runs.learn([look, act], fx, "C:\\w", "pick Emerald")
    assert steps[0] == {"tool": "screen_find", "args": {"window": {"title": "Palette", "app": "pythonw"},
                                                        "target": ""}, "expect": ""}


def test_review_text_not_in_the_goal_page_ids_passwords_and_other_folders_are_never_kept():
    """Opus review, 10 Dec: what a replay must not carry."""
    def act(args, content="filled [3] fill \"Words\": it took effect.", name="app_put", data=None):
        e = {"type": "tool", "name": name, "ok": True, "changed": True, "args": args, "content": content}
        if data:
            e["data"] = data
        return [CHOOSE, e]
    fx = {"app_put": "act", "browser_click": "act", "app_key": "act", "app_read": "read"}
    goal = "write eggs and flour, save as list.txt"
    assert replay_runs.learn(act({"id": 3, "text": "eggs\nflour"}), fx, "C:\\w", goal)
    # words read from a page or a file: the gate's from_content would not know them next time
    assert replay_runs.learn(act({"id": 3, "text": "Monday Thursday"}), fx, "C:\\w", goal) is None
    # a page's element numbers change between visits
    assert replay_runs.learn(act({"id": 12}, 'clicked [12] link "Open"', "browser_click"), fx, "C:\\w", goal) is None
    # a password field
    assert replay_runs.learn(act({"id": 3, "text": "eggs"}, 'filled [3] password "PIN": it took effect.'),
                             fx, "C:\\w", goal) is None
    # the working folder however it is written is {workdir}; another folder is not kept
    ok = replay_runs.learn(act({"id": 3, "text": "c:/W/list.txt"}), fx, "C:\\w", goal)
    assert ok[1]["args"]["text"] == "{workdir}/list.txt"
    assert replay_runs.learn(act({"id": 3, "text": "D:\\other\\list.txt"}), fx, "C:\\w", goal) is None
    # key names are not text
    assert replay_runs.learn(act({"keys": "ctrl+s"}, "pressed ctrl+s: it took effect.", "app_key"), fx, "C:\\w", goal)
    # the label whole, from the result's data, over the shortened one in its text
    whole = replay_runs.learn(act({"id": 3, "text": "eggs"}, 'filled [3] fill "Words of a long…"',
                                  data={"label": "Words of a long label"}), fx, "C:\\w", goal)
    assert whole[1]["args"]["label"] == "Words of a long label"
    assert replay_runs.learn(act({"id": 3, "text": "eggs"}, 'filled [3] fill "Words of a long…"'),
                             fx, "C:\\w", goal) is None


def test_a_replay_the_driver_had_to_fix_is_forgotten(tmp_path, monkeypatch):
    """Opus review, 10 Dec: replay plus the driver's fix is not kept (nor kept twice over)."""
    first_run(tmp_path)
    off(monkeypatch, "run.replay_finish")
    out, driver, s = go(tmp_path, reply(("app_press", {"label": "Save"})), reply(done()))
    assert out.status == "done"
    assert not (tmp_path / "replays" / "kept.json").exists()


def test_a_replay_whose_run_does_not_end_checked_is_forgotten(tmp_path, monkeypatch):
    first_run(tmp_path)
    off(monkeypatch, "run.replay_finish")
    gave_up = ("finish", {"status": "cannot", "answer": "no", "evidence": "none"})
    out, driver, s = go(tmp_path, *[reply(gave_up) for _ in range(6)])
    assert out.status != "done"
    assert not (tmp_path / "replays" / "kept.json").exists()


def test_a_clean_replay_stays_kept(tmp_path):
    first_run(tmp_path)
    go(tmp_path, reply(done()))
    assert (tmp_path / "replays" / "kept.json").exists()


def test_a_check_after_a_replay_is_not_a_fix(tmp_path, monkeypatch):
    """A read or a failed shell check after a clean replay keeps it."""
    first_run(tmp_path)
    off(monkeypatch, "run.replay_finish")
    go(tmp_path, reply(("app_look", {"window": 1})), reply(done()))
    assert (tmp_path / "replays" / "kept.json").exists()


# ---- speed-screen.md 15: the opening read

LISTING = '[1] "Terminal" (windowsterminal)\n[2] "Notes (fixture)" (powershell)\n[3] "A very long title of a pa…" (firefox)'


def test_opening_window_is_the_one_the_goal_names():
    assert replay_runs.opening_window(LISTING, 'In the "Notes (fixture)" window, type x') == 2
    assert replay_runs.opening_window(LISTING, "open a very long title of a page") == 3     # cut title
    assert replay_runs.opening_window(LISTING, "type x somewhere") is None
    assert replay_runs.opening_window(LISTING, "type x somewhere", front=True) == 1
    both = LISTING + '\n[4] "Notes (fixture)" (other)'
    assert replay_runs.opening_window(both, "the Notes (fixture) window", front=True) is None   # two fit


def test_the_opening_read_is_a_logged_call_before_the_first_reply(tmp_path, monkeypatch):
    def read(a, ctx):
        return ToolResult(f'WINDOW "the box" (boxer)\n[3] fill "Words"\n[4] button "Save"')
    registry.register(Tool(name="app_read", description="app_read", toolset="test", effect="read", run=read,
                           parameters=params({"window": {}, "mode": {"type": "string"}}, optional=("mode",))))
    seen = []

    def first(messages):
        seen.append(messages)
        return reply(("app_put", {"id": 3, "text": "eggs"}), done())
    out, driver, s = go(tmp_path, first, state={"listing": '[1] "Shell" (x)\n[7] "the box" (boxer)'})
    assert out.status == "done" and driver.calls == 1
    opening = next(e for e in s.events() if e["type"] == "assistant")
    assert opening["model"] == "harness"
    tool = next(e for e in s.events() if e["type"] == "tool")
    assert tool["name"] == "app_read" and tool["args"] == {"window": 7, "mode": "both"}
    assert 'WINDOW "the box"' in str(seen[0])
    # learned like a driver's own read: the replay chooses the window by its title
    steps = replay_runs.kept(GOAL, str(tmp_path))
    assert steps and steps[0]["tool"] == "app_read" and steps[0]["args"]["window"]["title"] == "the box"


def test_the_opening_read_off_or_unmatched_reads_nothing(tmp_path, monkeypatch):
    registry.register(Tool(name="app_read", description="app_read", toolset="test", effect="read",
                           run=lambda a, c: ToolResult("WINDOW"), parameters=params({"window": {}})))
    out, driver, s = go(tmp_path, reply(done()), state={"listing": '[1] "Shell" (x)'})
    assert not any(e["type"] == "tool" and e["name"] == "app_read" for e in s.events())
    off(monkeypatch, "steps.opening_read", "off")
    out, driver, s = go(tmp_path, reply(done()), state={"listing": '[1] "Shell" (x)\n[7] "the box" (boxer)'})
    assert not any(e["type"] == "tool" and e["name"] == "app_read" for e in s.events())


def test_the_replay_answer_says_what_the_window_shows_now():
    """speed-screen.md 16: a goal asking what the window shows was answered with no value."""
    from cuse import prompts
    from cuse.loop import replay_answer
    result = ("All 3 steps ran.\nThe surface after the last step:\n<data>\nWINDOW \"Calculator\"\n[1] button \"One\"\n"
              "TEXT\nCalculator\nDisplay is 70,06,561\n[ocr] 7006652 -91 =\nREAD 4: app_read(since=4) later\n</data>\n"
              "This is the check: no need to read again.")
    answer = replay_answer(result)
    assert answer.startswith(prompts.REPLAY_ANSWER) and "Display is 70,06,561" in answer
    assert "[ocr]" not in answer and "READ 4" not in answer and "button" not in answer
    assert replay_answer("All 2 steps ran.\n1. app_click: ok") == prompts.REPLAY_ANSWER


def test_multiple_windows_resolved_before_any_action(tmp_path):
    choose = dict(CHOOSE, name="app_look")
    act = {"type": "tool", "name": "app_press", "ok": True, "args": {"label": "Save", "window": 2}}
    other = dict(choose, args={"window": 5}, content='WINDOW "Other" (b)')
    steps = replay_runs.learn([choose, act, other, dict(act, args={"label": "Save", "window": 5})],
                              {"app_look": "read", "app_press": "act"}, "", GOAL)
    replay_runs.keep(GOAL, steps)
    state = {"listing": '[7] "W" (a)'}
    _, driver, _ = go(tmp_path, reply(done()), state=state)
    assert driver.calls == 1 and "saved" not in state
    state["listing"] += '\n[9] "Other" (b)'
    _, driver, s = go(tmp_path, reply(done()), state=state)
    assert driver.calls == 0
    assert [e["args"]["window"] for e in s.events() if e["type"] == "substep"] == [7, 7, 9, 9]


def test_long_replay_uses_bounded_lists_and_one_final_observation(tmp_path, monkeypatch):
    first_run(tmp_path)
    off(monkeypatch, "steps.max_steps", 2)
    out, driver, session = go(tmp_path, reply(done()))
    assert out.status == "done" and driver.calls == 0
    lists = [e["args"] for e in session.events() if e["type"] == "tool" and e["name"] == "do_steps"]
    assert [(len(a["steps"]), a["read_after"]) for a in lists] == [(2, False), (1, True)]
    assert len(subs(session)) == 3


def test_stopped_chunk_never_dispatches_the_next_chunk(tmp_path, monkeypatch):
    first_run(tmp_path)
    steps = replay_runs.kept(GOAL, str(tmp_path))
    replay_runs.keep(GOAL, steps + [steps[1]])
    off(monkeypatch, "steps.max_steps", 1)
    state = {"break_save": True}
    _, driver, session = go(tmp_path, reply(done()), state=state)
    assert driver.calls == 1
    assert subs(session) == [("app_look", True), ("app_put", True), ("app_press", False)]
    assert replay_runs.kept(GOAL, str(tmp_path)) is None
