"""What the app says about the control program (internal notes, "Control closed or stopped"): installed but closed, and stopped by
the person, who may then let one run go on with cuse's own code. The stop is a Windows event under a made-up name, control is a fake
over HTTP or none at all: nothing here reaches the person's own Control, a window or the mouse."""
import queue
import re
import sys
import threading
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="control is a Windows program")

from agent.native import control_act, control_sight, control_tree, own  # noqa: E402
from agent.native import stop as stops  # noqa: E402
from cuse import verify  # noqa: E402
from cuse.tools import core  # noqa: E402
from cuse import control_client, control_program, control_worker, device_choice, interrupt  # noqa: E402
from cuse.app import answer_guard  # noqa: E402
from cuse.app.control_watch import AGAIN, EVERY, SOON, ControlWatch  # noqa: E402
from cuse.app.runs import Hub, about_the_stop  # noqa: E402
from cuse.gate import person_texts  # noqa: E402
from cuse.tools.stopped import unless_stopped  # noqa: E402
from cuse.types import ToolResult  # noqa: E402

from .test_app_runs import only_core_and_test_tools, wait_for  # noqa: E402,F401
from .test_app_server import make  # noqa: E402,F401
from .test_control_client import FakeControl  # noqa: E402
from .test_control_stopped import stop  # noqa: E402,F401  (the event)
from .test_loop import PLAN, add, done, reply  # noqa: E402
from .test_own_press import Own  # noqa: E402

DESKTOP = {"reads": "control", "acts": "control", "looks": "control"}


# ------------------------------------------------------------------ closed

@pytest.fixture
def there(monkeypatch):
    """control installed, to be used, closed; `there(open=True)` and so on changes that."""
    now = SimpleNamespace(installed=True, carried=None, open=False, stopped=False, config=SimpleNamespace(control={"use": "on"}, desktop=dict(DESKTOP)))
    monkeypatch.setattr(control_program, "installed", lambda: now.installed)
    monkeypatch.setattr(control_program, "_carried", lambda: now.carried)
    monkeypatch.setattr(control_program, "_answers", lambda port: now.open)
    monkeypatch.setattr(control_program, "_start", lambda *a: pytest.fail("control was started"))
    monkeypatch.setattr(control_worker, "stopped", lambda: now.stopped)
    return now


def test_closed_is_installed_and_wanted_and_not_answering(there):
    assert control_program.closed(there.config) is True


@pytest.mark.parametrize("change", [
    {"open": True}, {"installed": False}, {"carried": "C:/cuse/control"}, {"stopped": True},
    {"config": SimpleNamespace(control={"use": "off"}, desktop={})},
    {"config": SimpleNamespace(control={"use": "on"}, desktop={**DESKTOP, "acts": "python"})}])       # the person's own [desktop] wins
def test_it_is_not_closed_when(there, change):
    vars(there).update(change)
    assert control_program.closed(there.config) is False


@pytest.fixture
def watch(there):
    hub = Hub()
    runs = SimpleNamespace(hub=hub, control_closed=None, held_or_let=lambda: [], closed_message=lambda: {"id": runs.control_closed})
    w = ControlWatch(SimpleNamespace(runs=runs, config=lambda: there.config), clock=lambda: w.at)
    w.at, w.q = 0.0, hub.subscribe()

    def told(looks=1):
        out = []
        for _ in range(looks):
            w.at += w.tick()
            while not w.q.empty():
                out.append(w.q.get()["id"])
        return out
    w.told = told
    return w


def test_a_closing_is_told_once_and_a_new_one_again(there, watch):
    first = watch.told(6)
    assert len(first) == 1 and first[0]
    there.open = True
    assert watch.told(3) == [None]          # the toast may go
    there.open = False
    again = watch.told(6)
    assert len(again) == 1 and again[0] and again[0] != first[0]


def test_one_look_that_found_nothing_says_nothing_yet(there, watch):
    assert watch.told() == [] and watch.at == AGAIN
    there.open = True
    assert watch.told(3) == [] and watch.at > EVERY


def test_a_stopped_control_is_not_told_as_closed(there, watch):
    there.stopped = True                    # also when its port does not answer
    assert watch.told(5) == []


def test_nothing_is_looked_at_while_no_window_is_open(there, watch, monkeypatch):
    watch.runs.hub.unsubscribe(watch.q)
    monkeypatch.setattr(control_program, "closed", lambda c: pytest.fail("looked"))
    assert watch.tick() <= AGAIN


# ------------------------------------------------------------------ stopped: one run goes on

@pytest.fixture
def control(monkeypatch):
    fake = FakeControl()
    monkeypatch.setattr(control_client, "cuse_key", lambda: "key")
    monkeypatch.setattr(control_program, "up", lambda port: pytest.fail("control was started"))
    client = control_client.Control(fake.port)
    monkeypatch.setattr(control_tree, "_client", client)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    monkeypatch.setattr(control_act.own, "is_own", lambda hwnd, panel=True: False)
    yield fake
    client._hang_up()
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def work(control):
    """The tool `window`: it presses through control when control is there for it, else with cuse's own code, as the real ones do."""
    did = []

    def run(args, ctx):
        who = device_choice.choose(SimpleNamespace(desktop=DESKTOP))
        stops.refuse()
        sent = control_act.close(0x1A2B) if who.windows else control_act.Sent(by_cuse=True)
        if sent.by_cuse:
            stops.refuse()
        did.append("cuse" if sent.by_cuse else "control")
        return ToolResult("pressed by " + did[-1])
    add("window", run=unless_stopped(run), effect="act")
    return did


@pytest.fixture
def app(make):
    def start(*scripts, guard=True):
        c = make(*scripts)
        if guard:
            c.app.answer_guard = answer_guard.AnswerGuard(own=Own, last_input=lambda: None)
            c.app.answer_guard.watching = True
        c.watch = ControlWatch(c.app)
        return c
    return start


def at(event, *calls):
    """A reply of the model that comes once `event` is set."""
    def item(messages, tools):
        assert event.wait(10)
        return reply(*calls)
    return item


def window(n=1):
    return ("window", {"text": str(n)})


def start(c, goal="tidy the list"):
    return c.call("POST", "/api/sessions", {"goal": goal})[1]["id"]


def offer(c, sid):
    return wait_for(lambda: next((r for r in list(c.app.runs.requests.offers.values()) if r.session == sid), None))


def press(c, offer, body=None, header="mouse:10", hand=True):
    if hand:
        c.app.answer_guard.record(False, 7, "mouse")
    return c.call("POST", f"/api/requests/{offer.id}", body or {"answer": "session"}, headers={"X-Cuse-Press": header} if header else {})


def tools(c, sid):
    return [e for e in c.app.runs.events(sid) if e["type"] == "tool" and e["name"] == "window"]


def test_the_press_lets_the_run_go_on_with_cuses_own_code_and_control_is_not_asked(app, stop, work, control):
    pressed = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(pressed, window(2)), reply(done())])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    assert o.body["kind"] == "own_hands" and work == []
    assert press(c, o)[0] == 200
    pressed.set()
    assert c.h.finished(sid) == "done"
    refused, went = tools(c, sid)
    assert not refused["ok"] and stops.WHY in refused["content"]
    assert went["ok"] and work == ["cuse"] and control.calls == []


def test_the_windows_are_told_and_a_window_opened_later_too(app, stop, work):
    hold = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(hold, done())])
    stop.set()
    sid = start(c, "Rename the scans " + "x" * 200)
    o = offer(c, sid)
    said = wait_for(lambda: [m for m in c.h.messages() if m["type"] == "control_stopped"])
    assert said[0]["session"] == sid and said[0]["id"] == o.id and said[0]["goal"].startswith("Rename the scans") and len(said[0]["goal"]) <= 80
    assert said[0] in c.app.runs.hello()
    hold.set()
    c.h.finished(sid)
    assert [m["id"] for m in c.h.messages() if m["type"] == "control_stopped"] == [None]          # the run is over: so is the offer
    assert c.app.runs.requests.offers == {}


@pytest.mark.parametrize("header, hand, body", [
    (None, True, None),                             # a plain request, as a script would send it
    ("mouse:10", False, None),                      # one that says it was a press, and nobody pressed
    ("key:10", True, None),
    ("any:10", True, None),
    ("mouse:10", True, {"answer": "once"}), ("mouse:10", True, {"answer": "always"}), ("mouse:10", True, {"text": "go on"})])
def test_without_the_persons_own_press_nothing_changes(app, stop, work, header, hand, body):
    tried = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(tried, window(2)), reply(done())])
    stop.set()
    sid = start(c)
    assert press(c, offer(c, sid), body, header, hand)[0] in (400, 409)
    tried.set()
    c.h.finished(sid)
    assert work == [] and [e["ok"] for e in tools(c, sid)] == [False, False]


def test_a_programs_click_is_refused(app, stop, work):
    hold = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(hold, done())])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    c.app.answer_guard.record(True, 7, "mouse")
    assert press(c, o, hand=False)[0] == 409 and not c.app.runs.live[sid].hands.on
    hold.set()


def test_where_no_press_can_be_seen_it_is_refused(app, stop, work):
    hold = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(hold, done())], guard=False)
    stop.set()
    sid = start(c)
    assert press(c, offer(c, sid), hand=False)[0] == 409 and not c.app.runs.live[sid].hands.on
    hold.set()


def test_a_key_press_has_windows_ask_and_names_what_it_allows(app, stop, work, monkeypatch):
    hold, asked = threading.Event(), []
    c = app([reply(PLAN), reply(window(1)), at(hold, done())])
    monkeypatch.setattr(answer_guard, "_uac", lambda words, *a: (asked.append(words), (len(asked) > 1, "no"))[1])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    assert press(c, o, header="uac:5", hand=False)[0] == 409 and not c.app.runs.live[sid].hands.on
    assert press(c, o, header="uac:5", hand=False)[0] == 200 and c.app.runs.live[sid].hands.on
    assert "Allow for this run" in asked[0] and "Control is stopped" in asked[0] and "tidy the list" in asked[0]
    hold.set()


def test_only_the_run_it_was_pressed_for_goes_on(app, stop, work):
    go = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(go, window(2)), reply(done())], [reply(PLAN), reply(window(1)), at(go, window(2)), reply(done())])
    stop.set()
    one, other = start(c, "one"), start(c, "other")
    o = offer(c, one)
    offer(c, other)
    assert press(c, o)[0] == 200
    go.set()
    c.h.finished(one), c.h.finished(other)
    assert [e["ok"] for e in tools(c, one)] == [False, True]
    assert [e["ok"] for e in tools(c, other)] == [False, False] and work == ["cuse"]


def test_it_is_over_when_control_starts_again_and_the_next_stop_holds_the_run(app, stop, work, control):
    steps = [threading.Event() for _ in range(3)]
    c = app([reply(PLAN), reply(window(1)), at(steps[0], window(2)), at(steps[1], window(3)), at(steps[2], window(4)), reply(done())])
    stop.set()
    sid = start(c)
    first = offer(c, sid)
    press(c, first)
    assert c.watch.tick() <= SOON               # looked at often as long as it holds
    steps[0].set()
    wait_for(lambda: len(tools(c, sid)) == 2)
    stop.set(False)
    c.watch.tick()                              # nobody asked meanwhile: the watch ends it
    assert not c.app.runs.live[sid].hands.on
    stop.set()
    steps[1].set()
    again = wait_for(lambda: (o := offer(c, sid)).id != first.id and o)
    stop.set(False)
    c.watch.tick()
    assert c.app.runs.requests.offers == {}     # started again: the toast goes by itself
    assert press(c, again)[0] == 404
    steps[2].set()
    c.h.finished(sid)
    assert [e["ok"] for e in tools(c, sid)] == [False, True, False, True] and work == ["cuse", "control"]
    assert "close_window" in control.names()
    assert [e["on"] for e in c.app.runs.events(sid) if e["type"] == "own_hands"] == [True, False]


def test_it_ends_with_the_run(app, stop, work):
    go = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(go, done())], [reply(PLAN), reply(window(2)), reply(done())])
    stop.set()
    sid = start(c)
    press(c, offer(c, sid))
    hands = c.app.runs.live[sid].hands
    go.set()
    c.h.finished(sid)
    assert not hands.on
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "and again"})[0] == 200
    c.h.finished(sid)
    assert work == [] and tools(c, sid)[-1]["ok"] is False


def test_the_press_comes_too_late_when_control_runs_again(app, stop, work):
    hold = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(hold, done())])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    stop.set(False)
    status, body, _ = press(c, o)
    assert status == 409 and "not stopped any more" in body["error"] and not c.app.runs.live[sid].hands.on
    hold.set()


def seen(c):
    return "\n".join(str(m.get("content")) for m in c.h.drivers[0].seen[-1]["messages"])


def test_the_model_hears_that_it_may_go_on(app, stop, work):
    go = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(go, window(2)), reply(done())])
    stop.set()
    sid = start(c)
    press(c, offer(c, sid))
    go.set()
    c.h.finished(sid)
    assert "work again" in seen(c) and "Look first" in seen(c)


def test_a_question_about_it_is_answered_and_another_one_is_left_open(app, stop, work):
    c = app([reply(PLAN), reply(window(1)), reply(("ask_user", {"question": "Please start Control again, then say so.", "options": [], "multi": False})), reply(window(2)),
             reply(("ask_user", {"question": "Which control group?", "options": ["A", "B"], "multi": False})), reply(done())])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    wait_for(lambda: c.app.runs.requests.pending(sid))
    assert press(c, o)[0] == 200
    left = wait_for(lambda: (p := c.app.runs.requests.pending(sid)) and "group" in p[0]["question"] and p[0])
    assert work == ["cuse"]                                     # the run did not hang
    c.app.runs.requests.answer(left["id"], {"text": "B"})
    c.h.finished(sid)
    asked = [e for e in c.app.runs.events(sid) if e["type"] == "tool" and e["name"] == "ask_user"]
    assert "work again" in asked[0]["content"]
    assert not [e for e in c.app.runs.events(sid) if e["type"] == "user" and "work again" in str(e.get("content"))]        # told once


DELETE = "Delete the 312 files in 'version-control-backup' for good?"


def asked(c, sid):
    return [e for e in c.app.runs.events(sid) if e["type"] == "tool" and e["name"] == "ask_user"]


def test_the_press_is_never_the_answer_to_another_question(app, stop, work):
    """Opened after the offer and before the press: it is the person's to answer, whatever words are in it."""
    c = app([reply(PLAN), reply(window(1)), reply(("ask_user", {"question": DELETE, "options": ["Yes, delete", "No"], "multi": False})), reply(done())])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    q = wait_for(lambda: (p := c.app.runs.requests.pending(sid)) and p[0])
    assert press(c, o)[0] == 200
    assert [p["id"] for p in c.app.runs.requests.pending(sid)] == [q["id"]]
    c.app.runs.requests.answer(q["id"], {"text": "No"})
    c.h.finished(sid)
    assert core.answer_in(asked(c, sid)[0]["content"]) == "No"
    assert "work again" in seen(c)                              # and the model hears of the press once it is answered


def test_a_question_about_the_stop_is_settled_as_not_answered(app, stop, work):
    c = app([reply(PLAN), reply(window(1)), reply(("ask_user", {"question": "Please start Control again, then say so.", "options": [], "multi": False})),
             reply(window(2)), reply(done())])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    wait_for(lambda: c.app.runs.requests.pending(sid))
    assert press(c, o)[0] == 200
    c.h.finished(sid)
    got = asked(c, sid)[0]
    assert got["ok"] and got["content"].startswith("The person did not answer this question.") and "Look first" in got["content"]
    assert core.answer_in(got["content"]) == "" and work == ["cuse"]
    events = c.app.runs.events(sid)
    text, _ = verify.asked_person(SimpleNamespace(session=SimpleNamespace(events=lambda: events), state={}, config=None))
    assert "NOT ANSWERED" in text and "the person answered" not in text


@pytest.mark.parametrize("question, options, about", [
    ("Please start Control again, then say so.", [], True),
    ("Control is stopped. Shall I wait?", [], True),
    ("You stopped Control, so I cannot click. Tell me when it runs.", [], True),
    ("Could you turn Control back on?", [], True),
    ("Please resume control (its kill switch is set).", [], True),
    ("How should I go on?", ["Start Control again", "End the task"], True),
    ("Please start 'Control' again.", [], True),
    (DELETE, ["Yes, delete", "No"], False),
    ("Which control group?", ["A", "B"], False),
    ("Start the upload of access-control.xlsx again?", [], False),
    ("Open the Control Panel and remove the printer?", [], False),
    ("Shall I start the job under version control again?", [], False),
    ("Delete the note 'Start Control again'?", [], False),
    ("Is this the right file?", [], False)])
def test_which_questions_are_about_the_stop(question, options, about):
    assert about_the_stop({"question": question, "options": options}) is about


def test_the_note_of_the_press_is_not_the_persons_words(app, stop, work):
    go = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(go, window(2)), reply(done())])
    stop.set()
    sid = start(c)
    press(c, offer(c, sid))
    go.set()
    c.h.finished(sid)
    events = c.app.runs.events(sid)
    ctx = SimpleNamespace(depth=0, state={}, goal="tidy the list", session=SimpleNamespace(events=lambda: events))
    assert not [t for t in person_texts(ctx) if "Control" in t]
    assert [e["kinds"] for e in events if e["type"] == "reminder" and "work again" in e["content"]] == [["control"]]
    assert "work again" in seen(c)


def test_a_config_that_cannot_be_read_does_not_lengthen_the_leave(app, stop, work):
    hold = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(hold, window(2)), reply(done())])
    stop.set()
    sid = start(c)
    press(c, offer(c, sid))
    c.app.hub.subscribe()
    c.app.config = lambda *a, **k: (_ for _ in ()).throw(ValueError("cuse.toml"))
    assert c.watch.tick() == SOON
    assert c.watch._look_at > c.watch.clock() + SOON            # and the config is not read again at each of those looks
    stop.set(False)
    c.watch.tick()
    stop.set()
    hold.set()
    c.h.finished(sid)
    assert work == [] and tools(c, sid)[-1]["ok"] is False


def test_a_question_asked_before_the_stop_is_not_answered_for_the_person(app, stop):
    c = app()
    runs, got = c.app.runs, []
    threading.Thread(target=lambda: got.append(runs.requests.ask("s", {"kind": "question", "question": "Which control group?"}, 5)), daemon=True).start()
    wait_for(lambda: runs.requests.pending("s"))
    live = SimpleNamespace(hands=stops.Hands(), inbox=queue.Queue(), went_on=False, cancel=threading.Event(),
                           session=SimpleNamespace(goal="g", append=lambda *a, **k: None, events=lambda: []), thread=None, pause=threading.Event())
    runs.live["s"] = live
    stop.set()
    runs._held_by_stop("s")
    runs.go_on(next(iter(runs.requests.offers)))
    assert runs.requests.pending("s") and "work again" in live.inbox.get_nowait()["remind"]
    del runs.live["s"]
    runs.requests.cancel("s")


# ------------------------------------------------------------------ what stays in force

@pytest.fixture
def hands(stop):
    """This thread works for a run the person let go on; Control is stopped."""
    stop.set()
    h = stops.Hands()
    assert h.go_on()
    with stops.working_for(h):
        yield h


def test_every_way_to_control_is_closed_and_leads_to_cuses_own_code(hands, control):
    from agent.web import control_page
    assert not any(device_choice.choose(SimpleNamespace(desktop=DESKTOP, browser={"drives": "control"})))
    assert control_tree.read(0x1A2B).why == "not_running" and control_tree.words(0x1A2B) is None
    assert control_act.close(0x1A2B).by_cuse and control_act.real("click", target={"x": 1, "y": 1}).by_cuse
    assert control_act.launch({"how": "exe", "path": "a.exe"}).by_cuse
    assert control_sight.watch(0x1A2B, (0, 0, 9, 9), "changed", 1, 0.1) == (None, "not_running")
    assert control_page.open_page("https://example.com") is None
    with pytest.raises(control_page.Unavailable):
        control_page.connect("ws://127.0.0.1:1/x")
    control_act.release()
    assert control.calls == []


def test_control_is_not_remembered_as_down_meanwhile(hands, control, stop):
    assert control_tree.read(0x1A2B).why
    stop.set(False)
    control_tree._ask("read_tree", window="x")
    assert "read_tree" in control.names()


def test_the_person_having_the_pc_still_holds_the_run(hands, monkeypatch):
    from agent import primitives
    task = interrupt.Interrupt()
    task.hands = hands
    with interrupt.calling(task, "app"):
        stops.refuse()
        task.hit()
        with pytest.raises(primitives.Interrupted):
            stops.refuse()


def test_cuses_own_windows_are_still_refused(hands, control, monkeypatch):
    monkeypatch.setattr(control_act.own, "is_own", lambda hwnd, panel=True: True)
    with pytest.raises(own.OwnWindow):
        control_act.close(0x1A2B)


def test_administrator_windows_are_still_refused(hands, monkeypatch):
    """The device worker is a process of its own, which knows of no run: it asks the event itself."""
    from cuse import elevated
    got = elevated.device_do({}, {"op": "read", "hwnd": 0x1A2B})
    assert got["refused"] and got["text"] == control_worker.IS_STOPPED


def test_a_thread_that_no_run_is_known_for_is_refused_and_one_it_is_carried_to_is_not(hands):
    got = {}

    def ask(name):
        got[name] = stops.now()
    for name, target in (("bare", ask), ("carried", stops.carried(ask))):
        t = threading.Thread(target=target, args=(name,))
        t.start()
        t.join()
    assert got == {"bare": True, "carried": False}


def test_the_thread_of_cuses_own_desktop_works_for_the_run_that_called(hands):
    from cuse.tools import own_desktop
    worker = own_desktop.Worker.__new__(own_desktop.Worker)
    worker.q, worker.thread = queue.Queue(), None

    def serve():
        fn, args, kw, box, finished = worker.q.get()
        box["value"] = fn(*args, **kw)
        finished.set()
    threading.Thread(target=serve, daemon=True).start()
    assert worker.call(stops.now) is False


def test_a_sub_agent_of_the_run_goes_on_with_it_and_no_tool_can_give_the_leave(hands):
    task = interrupt.Interrupt()
    task.hands = hands
    interrupt.begin("parent", task)
    try:
        assert interrupt.of("parent").hands is hands
    finally:
        interrupt.end("parent")
    from cuse.tools import registry
    registry.load()
    names = " ".join(registry._tools) + " " + " ".join(p for t in registry._tools.values() for p in t.parameters.get("properties", {}))
    assert not re.search(r"own_hands|go_on|without_control", names)


def test_from_a_phone_it_is_refused(app, stop, work):
    from cuse.app import phone_router, server
    hold = threading.Event()
    c = app([reply(PLAN), reply(window(1)), at(hold, done())])
    stop.set()
    sid = start(c)
    o = offer(c, sid)
    token = phone_router.CURRENT_DEVICE.set("phone")
    try:
        with pytest.raises(server.ApiError) as e:
            server.answer(c.app, rid=o.id, body={"answer": "session"})
        assert e.value.status == 403 and not c.app.runs.live[sid].hands.on
    finally:
        phone_router.CURRENT_DEVICE.reset(token)
    assert not c.app.runs.requests.answer(o.id, {"answer": "session"})      # nor by the way remote.py answers
    hold.set()


# ------------------------------------------------------------------ a tab control drove

class Driven:
    driven_by_control, shared, visible, windowless, target, opened = True, False, False, True, "T1", ["T1"]
    cdp = SimpleNamespace(url="ws://127.0.0.1:1/devtools")


def test_a_tab_that_control_drove_is_taken_over_and_has_to_be_read_again(hands, monkeypatch):
    from agent.web import cdp
    from cuse.tools import browser
    made = SimpleNamespace(visible=False)
    monkeypatch.setattr(cdp, "CDP", lambda url: SimpleNamespace(url=url))
    monkeypatch.setattr(browser.Page, "existing", classmethod(lambda cls, c, target, visible: (setattr(made, "at", (c.url, target)), made)[1]))
    page = Driven()
    ctx = SimpleNamespace(state={"browser": page, "browser_seen": {"controls": []}, "pane_box": {"page": page}}, config=None)
    browser._leave_control(ctx)
    assert ctx.state["browser"] is made and made.at == (Driven.cdp.url, "T1") and made.opened == ["T1"]
    assert "browser_seen" not in ctx.state and ctx.state["pane_box"]["page"] is made


@pytest.fixture
def left(hands, monkeypatch):
    """A ControlPage of the run, and what cuse's own connection and control are told."""
    from agent.web import cdp, control_page
    told = SimpleNamespace(own=[], control=[], up=True)

    class Own:
        def __init__(self, url, **k):
            if not told.up:
                raise OSError("gone")
            self.url = url

        def call(self, method, **p):
            told.own.append((method, p.get("targetId")))
            return {}

        def close(self):
            told.own.append(("hung up", None))

    def page(windowless=False, opened=("t1", "t2")):
        client = SimpleNamespace(call=lambda action, **a: told.control.append(action), close=lambda: told.control.append("closed"))
        p = control_page.ControlPage.__new__(control_page.ControlPage)
        p._control, p._id, p.opened, p.shared, p.visible, p.windowless, p.target = client, "p", list(opened), False, True, windowless, "t1"
        p.cdp = SimpleNamespace(url="ws://127.0.0.1:1/devtools")
        return p
    monkeypatch.setattr(cdp, "CDP", Own)
    told.page = page
    return told


def test_at_the_end_cuse_closes_the_tabs_of_a_page_that_control_drove(left):
    from cuse.tools import browser
    ctx = SimpleNamespace(state={"browser": left.page()}, config=None, depth=0)
    browser.close(ctx)
    assert left.own == [("Target.closeTarget", "t1"), ("Target.closeTarget", "t2"), ("hung up", None)]     # only what the run opened


def test_at_the_end_cuse_ends_the_throwaway_browser_that_control_started(left):
    from cuse.tools import browser
    browser.close(SimpleNamespace(state={"browser": left.page(windowless=True)}, config=None, depth=0))
    assert ("Browser.close", None) in left.own


def test_a_page_already_taken_over_leaves_nothing_behind_either(left, monkeypatch):
    from cuse.tools import browser
    ours = SimpleNamespace(visible=False, close=lambda: left.own.append(("ours closed", None)))
    monkeypatch.setattr(browser.Page, "existing", classmethod(lambda cls, c, target, visible: ours))
    ctx = SimpleNamespace(state={"browser": left.page(windowless=True)}, config=None, depth=0)
    browser._leave_control(ctx)
    assert left.own == []
    browser.close(ctx)
    assert left.own[0] == ("ours closed", None) and ("Browser.close", None) in left.own and "closed" in left.control
    left.own.clear()
    browser.close(ctx)
    assert left.own == []


def test_a_page_that_could_not_be_taken_over_is_closed_at_the_end(left):
    from cuse.tools import browser
    ctx = SimpleNamespace(state={"browser": left.page()}, config=None, depth=0)
    left.up = False
    with pytest.raises(RuntimeError):
        browser._leave_control(ctx)
    left.up = True
    browser.close(ctx)
    assert ("Target.closeTarget", "t1") in left.own


def test_while_control_may_be_asked_it_closes_its_page_itself(left, stop):
    from cuse.tools import browser
    stop.set(False)
    browser.close(SimpleNamespace(state={"browser": left.page()}, config=None, depth=0))
    assert left.control == ["page_close", "closed"] and left.own == []


def test_without_the_leave_cuse_opens_no_connection_of_its_own(left):
    from cuse.tools import browser
    with stops.working_for(stops.Hands()):
        browser.close(SimpleNamespace(state={"browser": left.page()}, config=None, depth=0))
    assert left.own == []


# ------------------------------------------------------------------ calls that were on their way when the person pressed

@pytest.fixture
def later(stop):
    """A run that is let go on only when `later()` is called."""
    h = stops.Hands()

    def pressed():
        stop.set()
        assert h.go_on()
    with stops.working_for(h):
        yield pressed


def test_the_thread_that_asks_control_for_a_launch_works_for_the_run(later, monkeypatch):
    from cuse.tools import app as app_tools
    got = []

    def launch(spec):
        later()
        got.append(stops.without_control())
        return control_act.Sent(by_cuse=True)
    monkeypatch.setattr(control_act, "launch", launch)
    monkeypatch.setattr(app_tools, "_wait_window", lambda spec, before, over: (wait_for(over), (0, []))[1])
    assert app_tools._launch_by_control({"name": "x"}, set()) == (None, 0, []) and got == [True]


def test_the_thread_that_watches_through_control_works_for_the_run(later, monkeypatch):
    got = []
    line = SimpleNamespace(timeout=0, close=lambda: None, hang_up=lambda: None)
    monkeypatch.setattr(control_tree, "client", lambda: SimpleNamespace(another=lambda: (later(), line)[1]))
    monkeypatch.setattr(control_tree, "_ask", lambda *a, **k: (got.append(stops.without_control()), (None, "not_running"))[1])
    assert control_sight.watch(0x1A2B, (0, 0, 9, 9), "changed", 1, 0.1) == (None, "not_running") and got == [True]


def test_one_that_cannot_be_taken_over_is_opened_again(hands, monkeypatch):
    from agent.web import cdp
    from cuse.tools import browser
    monkeypatch.setattr(cdp, "CDP", lambda url: (_ for _ in ()).throw(OSError("gone")))
    ctx = SimpleNamespace(state={"browser": Driven()}, config=None, depth=0)
    got = browser._safe("browser_read", lambda a, c: pytest.fail("ran"))({}, ctx)
    assert not got.ok and "browser_open" in got.text and "browser" not in ctx.state
