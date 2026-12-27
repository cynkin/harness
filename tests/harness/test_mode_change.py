"""The permission mode of a going run can be changed (docs/designs/app-controls.md, "Mode")."""
import dataclasses
import json
import threading
import types

import pytest

from cuse import policy
from cuse.app import answer_guard, phone_router
from cuse.app.runs import Refused
from cuse.gate import Gate
from cuse.session import Session
from cuse.tools import registry
from cuse.tui import commands
from tests.harness import ui_node
from tests.harness.test_app_catchup import ProjectHarness, project
from tests.harness.test_app_controls import held
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401
from tests.harness.test_loop import PLAN, done, reply

registry.load()
WRITE_FILE = registry._tools["write_file"]


class RealGate:
    """The harness hands a stand-in gate in; here a run makes cuse's own, over its own settings."""

    def inject(self):
        got = super().inject()
        got.pop("gate")
        return got


class Gated(RealGate, Harness):
    pass


class GatedProject(RealGate, ProjectHarness):
    pass


def writer(tmp_path):
    """cuse's own write_file over a file that exists: asked in `ask` mode, not in `edits`."""
    target = tmp_path / "work" / "a.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text("old", encoding="utf-8")
    registry.register(dataclasses.replace(WRITE_FILE, toolset="test"))
    return target, reply(("write_file", {"path": str(target), "content": "new"}))


def going(h, options=None):
    sid = h.runs.start("job", options or {"mode": "ask"})
    wait_for(lambda: h.drivers and len(h.drivers[0].seen) == 2)
    return sid


def test_ask_to_edits_counts_from_the_next_action(tmp_path):
    target, write = writer(tmp_path)
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, write), reply(done())])
    sid = going(h)
    h.runs.set_mode(sid, "edits")
    go_on.set()
    assert h.finished(sid) == "done"
    events = h.runs.events(sid)
    assert target.read_text(encoding="utf-8") == "new"
    assert not [e for e in events if e["type"] == "approval"]
    assert [(e["was"], e["mode"]) for e in events if e["type"] == "mode"] == [("ask", "edits")]
    assert h.runs.summary(sid)["mode"] == "edits"
    assert json.loads((h.runs.dir(sid) / "app.json").read_text(encoding="utf-8"))["mode"] == "edits"    # follow-ups too


def test_edits_to_ask_asks_at_the_next_action(tmp_path):
    target, write = writer(tmp_path)
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, write), reply(done())])
    sid = going(h, {"mode": "edits"})
    h.runs.set_mode(sid, "ask")
    go_on.set()
    asked = wait_for(lambda: h.runs.requests.pending(sid))
    assert asked[0]["tool"] == "write_file" and target.read_text(encoding="utf-8") == "old"
    h.runs.requests.answer(asked[0]["id"], {"answer": "no"})
    assert h.finished(sid) == "done"


def test_an_open_question_still_waits_for_its_answer(tmp_path):
    target, write = writer(tmp_path)
    h = Gated(tmp_path, [reply(PLAN), write, reply(done())])
    sid = h.runs.start("job", {"mode": "ask"})
    asked = wait_for(lambda: h.runs.requests.pending(sid))
    h.runs.set_mode(sid, "edits")
    assert h.runs.requests.pending(sid) == asked and target.read_text(encoding="utf-8") == "old"
    h.runs.requests.answer(asked[0]["id"], {"answer": "no"})
    assert h.finished(sid) == "done"
    assert target.read_text(encoding="utf-8") == "old"


def test_the_same_mode_logs_nothing_and_an_ended_run_is_refused(tmp_path):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))])
    sid = going(h)
    h.runs.set_mode(sid, "ask")
    with pytest.raises(Refused, match="mode must be one of"):
        h.runs.set_mode(sid, "yolo")
    go_on.set()
    assert h.finished(sid) == "done"
    assert not [e for e in h.runs.events(sid) if e["type"] == "mode"]
    with pytest.raises(Refused, match="not going"):
        h.runs.set_mode(sid, "edits")


def test_never_wider_than_the_project_file(tmp_path):
    work = project(tmp_path / "w", 'mode = "ask"\n')
    go_on = threading.Event()
    h = GatedProject(tmp_path, [reply(PLAN), held(go_on, reply(done()))], mode="goal")
    sid = going(h, {"workdir": str(work)})
    with pytest.raises(Refused, match="project file"):
        h.runs.set_mode(sid, "goal")
    assert h.runs.live[sid].cfg.mode == "ask"
    h.runs.set_mode(sid, "plan")                        # stricter is fine
    assert h.runs.live[sid].cfg.mode == "plan"
    go_on.set()
    h.finished(sid)


@pytest.fixture
def organization(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "read_org", lambda org=None: ([], {"mode_max": "ask"}))


def test_never_wider_than_the_organization_allows(tmp_path, organization):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))])
    sid = going(h)
    with pytest.raises(Refused, match="organization"):
        h.runs.set_mode(sid, "edits")
    assert h.runs.live[sid].cfg.mode == "ask"
    go_on.set()
    h.finished(sid)


def test_an_organization_file_that_cannot_be_read_lets_nothing_be_loosened(monkeypatch):
    def broken(org=None):
        raise policy.PolicyError("org.toml: no")
    monkeypatch.setattr(policy, "read_org", broken)
    assert policy.mode_refusal("ask", "goal") and not policy.mode_refusal("goal", "ask")


@pytest.mark.parametrize("what", ["workdir", "driver", "profile", "settings"])
def test_a_stricter_mode_is_taken_whatever_else_is_wrong(tmp_path, what):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))])
    sid = going(h, {"mode": "goal"})
    gone = {"workdir": str(tmp_path / "gone"), "driver": "removed:m", "profile": "deleted"}
    if what in gone:                                    # what the task was started with is gone since
        (h.runs.dir(sid) / "app.json").write_text(json.dumps({**h.runs._options(sid), what: gone[what]}), encoding="utf-8")
    else:
        def bad():
            raise ValueError("cuse.toml: not valid TOML")
        h.runs.config = bad
    h.runs.set_mode(sid, "plan")
    assert h.runs.live[sid].cfg.mode == "plan"
    h.runs.config = h.config
    assert h.runs._options(sid) == {"mode": "plan", **({what: gone[what]} if what in gone else {})}
    go_on.set()
    h.finished(sid)


def test_a_project_file_as_strict_as_the_settings_holds_too(tmp_path):
    work = project(tmp_path / "w", 'mode = "ask"\n')
    go_on = threading.Event()
    h = GatedProject(tmp_path, [reply(PLAN), held(go_on, reply(done()))], mode="ask")
    sid = going(h, {"workdir": str(work)})
    with pytest.raises(Refused, match="project file"):
        h.runs.set_mode(sid, "goal")
    go_on.set()
    h.finished(sid)


def test_a_choice_made_on_an_older_mode_is_refused(tmp_path):
    """The guard judged `edits` as stricter than `goal`; meanwhile the person chose `plan`."""
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))])
    sid = going(h, {"mode": "goal"})
    h.runs.set_mode(sid, "plan", was="goal")
    with pytest.raises(Refused, match="changed meanwhile"):
        h.runs.set_mode(sid, "edits", was="goal")
    assert h.runs.live[sid].cfg.mode == "plan"
    go_on.set()
    h.finished(sid)


# ---- the mode shown is the mode the task has, or the one its next request takes

def test_a_phones_request_narrows_only_itself(tmp_path):
    h = Gated(tmp_path, *[[reply(PLAN), reply(done())] for _ in range(3)])
    sid = h.runs.start("job", {"mode": "goal"})
    h.finished(sid)
    h.runs.follow_up(sid, "from a phone", phone=True)
    assert h.runs.summary(sid)["mode"] == "ask"         # while it runs
    h.finished(sid)
    shown = h.runs.summary(sid)["mode"]
    h.runs.follow_up(sid, "at the PC again")
    ran = h.runs.live[sid].cfg.mode
    h.finished(sid)
    assert shown == ran == "goal"
    assert [e["mode"] for e in h.runs.events(sid) if e["type"] == "mode"] == ["ask", "goal"]


def test_a_rewound_task_goes_on_in_the_mode_it_had_there(tmp_path):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))], [reply(PLAN), reply(done())])
    sid = going(h)
    mark = h.runs.checkpoint(sid, "x")
    h.runs.set_mode(sid, "goal")
    go_on.set()
    h.finished(sid)
    fork = h.runs.rewind(sid, mark["seq"])["id"]
    assert h.runs.summary(fork)["mode"] == "ask"
    h.runs.follow_up(fork, "go on")
    assert h.runs.live[fork].cfg.mode == "ask"
    h.finished(fork)


@pytest.mark.parametrize("prompt", ["start", "user"])
def test_a_prompt_sent_again_takes_the_mode_it_had(tmp_path, prompt):
    h = Gated(tmp_path, *[[reply(PLAN), reply(done())] for _ in range(4)])
    sid = h.runs.start("job", {"mode": "ask"})
    h.finished(sid)
    h.runs.follow_up(sid, "more")
    h.finished(sid)
    h.runs.follow_up(sid, "and more", mode="goal")
    h.finished(sid)
    seq = next(e["seq"] for e in h.runs.events(sid) if e["type"] == prompt and (prompt == "start" or e.get("follow_up")))
    again = h.runs.from_prompt(sid, seq, "retry")["id"]
    assert h.runs.summary(again)["mode"] == "ask"
    h.finished(again)


@pytest.mark.parametrize("prompt", ["start", "user"])
@pytest.mark.parametrize("action", ["retry", "branch"])
def test_a_prompt_sent_again_never_undoes_a_stricter_choice(tmp_path, prompt, action):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), reply(done())], [reply(PLAN), held(go_on, reply(done()))], [reply(PLAN), reply(done())])
    sid = h.runs.start("job", {"mode": "goal"})
    h.finished(sid)
    h.runs.follow_up(sid, "more")
    wait_for(lambda: len(h.drivers[1].seen) == 2)
    h.runs.set_mode(sid, "plan")
    go_on.set()
    h.finished(sid)
    seq = next(e["seq"] for e in h.runs.events(sid) if e["type"] == prompt and (prompt == "start" or e.get("follow_up")))
    again = h.runs.from_prompt(sid, seq, action)["id"]
    if again is None:                                   # a branch at the first prompt only fills the box
        return
    if action == "retry":
        assert h.runs.live[again].cfg.mode == "plan"
        h.finished(again)
    assert h.runs.summary(again)["mode"] == h.runs._options(again)["mode"] == "plan"


def test_a_task_with_no_mode_in_its_log_goes_back_to_the_settings(tmp_path):
    h = Gated(tmp_path, [reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    s = Session.new("cli job", root=tmp_path / "runs" / "sessions")
    s.append("end", status="done", answer="x")
    mark = h.runs.checkpoint(s.id, "x")
    h.runs.follow_up(s.id, "more", mode="goal")
    h.finished(s.id)
    fork = h.runs.rewind(s.id, mark["seq"])["id"]
    assert h.runs.summary(fork)["mode"] == "ask"
    h.runs.follow_up(fork, "go on")
    assert h.runs.live[fork].cfg.mode == "ask"
    h.finished(fork)


def test_a_stricter_mode_that_cannot_be_kept_holds_now_and_says_so(tmp_path):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))])
    sid = going(h, {"mode": "goal"})
    kept = h.runs.dir(sid) / "app.json"
    kept.unlink()
    kept.mkdir()                                        # no file can be written there
    with pytest.raises(Refused, match="next request"):
        h.runs.set_mode(sid, "plan")
    assert h.runs.live[sid].cfg.mode == "plan"
    go_on.set()
    h.finished(sid)


def test_a_task_from_the_terminal_shows_its_follow_ups_mode(tmp_path):
    h = Gated(tmp_path, [reply(PLAN), reply(done())])
    s = Session.new("cli job", root=tmp_path / "runs" / "sessions")
    s.append("end", status="done", answer="x")
    h.runs.follow_up(s.id, "more", mode="goal")
    h.finished(s.id)
    assert h.runs.summary(s.id)["mode"] == "goal"


def test_a_sub_agent_shows_its_parents_mode_while_it_runs(tmp_path):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))])
    sid = going(h)
    child = h.runs._load(sid).fork(2, parent=sid, parent_n=1, kind="fork", agent="")
    h.runs.set_mode(sid, "edits")
    assert h.runs.details(child.id)["mode"] == "edits"
    go_on.set()
    h.finished(sid)


def test_the_terminals_mode_command_keeps_the_organizations_limit(tmp_path, organization):
    cfg = Harness(tmp_path).config()
    said = []
    conv = types.SimpleNamespace(cfg=cfg, say=lambda t, *a: said.append(str(t)))
    Gate(cfg)
    commands.c_mode(conv, "goal")
    assert cfg.mode == "ask" and "organization" in said[-1]


def test_a_follow_up_in_another_mode_shows_that_mode(tmp_path):
    h = Gated(tmp_path, [reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    sid = h.runs.start("job", {"mode": "ask"})
    h.finished(sid)
    h.runs.follow_up(sid, "more", mode="edits")
    assert h.finished(sid) == "done"
    assert h.runs.summary(sid)["mode"] == "edits"


def test_the_route_and_that_no_phone_may_use_it(make):  # noqa: F811
    go_on = threading.Event()
    c = make([reply(PLAN), held(go_on, reply(done()))])
    sid = c.call("POST", "/api/sessions", {"goal": "job", "mode": "ask"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    assert c.call("POST", f"/api/sessions/{sid}/mode", {"mode": "edits"})[1] == {"ok": True, "mode": "edits"}
    assert c.call("POST", f"/api/sessions/{sid}/mode", {"mode": "x"})[0] == 400
    assert c.call("POST", f"/api/sessions/{sid}/mode", {})[0] == 400
    assert c.call("POST", "/api/sessions/nope/mode", {"mode": "edits"})[0] == 404

    def bad():
        raise ValueError("cuse.toml: not valid TOML")
    real, c.h.runs.config = c.h.runs.config, bad        # the settings broken meanwhile: stricter is still taken
    assert c.call("POST", f"/api/sessions/{sid}/mode", {"mode": "plan", "was": "edits"})[1] == {"ok": True, "mode": "plan"}
    c.h.runs.config = real
    go_on.set()
    assert c.h.finished(sid) == "done"
    assert c.call("POST", f"/api/sessions/{sid}/mode", {"mode": "ask"})[0] == 409
    assert phone_router.CLASSES[("POST", "/api/sessions/{sid}/mode")] == phone_router.LAPTOP_ONLY


class Own:
    def busy(self):
        return False

    def is_own(self, hwnd, panel=True):
        return True


@pytest.mark.parametrize("now,want,press", [("ask", "edits", True), ("ask", "goal", True), ("edits", "ask", False),
                                            ("goal", "plan", False), ("ask", "ask", False), ("ask", "x", True), ("ask", None, True)])
def test_a_looser_mode_needs_the_persons_press(now, want, press):
    live = types.SimpleNamespace(cfg=types.SimpleNamespace(mode=now))
    app = types.SimpleNamespace(runs=types.SimpleNamespace(live={"s1": live}))
    ask = lambda sid, was=now: answer_guard.needs_press("POST", f"/api/sessions/{sid}/mode", {"mode": want, "was": was}, app)  # noqa: E731
    assert ask("s1") is press
    assert ask("s1", None) is ask("s1", "goal" if now == "ask" else "ask") is True      # judged on another mode than the page's
    assert ask("s2") is True                            # a run nobody knows: never taken unasked


def test_a_program_cannot_loosen_the_mode_and_a_key_pick_says_use_the_mouse(monkeypatch):
    monkeypatch.setattr(answer_guard, "_diag_path", lambda: None)
    live = types.SimpleNamespace(cfg=types.SimpleNamespace(mode="ask"))
    app = types.SimpleNamespace(runs=types.SimpleNamespace(live={"s1": live}))
    guard = answer_guard.AnswerGuard(own=Own(), clock=lambda: 100.0, last_input=lambda: None, tick=lambda: 0)
    guard.watching = True
    ask = lambda press: guard.refuse_request("POST", "/api/sessions/s1/mode", {"mode": "goal"}, press, app)  # noqa: E731
    assert ask("") == answer_guard.BY_MOUSE             # no press: a key, or a program's Invoke
    assert ask("uac:0") and ask("any:0")
    guard.record(True, 1, "mouse", t=100.0)
    assert ask("mouse:0") == answer_guard.INJECTED
    guard.record(False, 1, "mouse", t=100.0)
    assert ask("mouse:0") == ""
    assert ask("mouse:0")                               # one press, one change


CHIP = r"""
const { liveMode } = await import('./ui/livemode.js');
const out = [], calls = [];
function make(now, going, post) {
  const chip = document.createElement('button'), s = { mode: now, going };
  chip.value = now;
  const m = liveMode(chip, { session: () => 's1', going: () => s.going, current: () => s.mode, post,
    done: (id, x) => { s.mode = x; out.push(['done', id, x]); }, fail: (e) => out.push(['fail', e.message]) });
  return { chip, m, s, async pick(v) { chip.value = v; await chip.emit('change'); out.push([chip.value, m.chosen()]); } };
}
const refuse = (text) => async () => { throw new Error(text); };
const a = make('ask', true, async (u, b) => { calls.push([u, b]); return { mode: b.mode }; });
await a.pick('edits'); a.m.sync(); out.push(a.chip.value);
await make('ask', true, refuse('the project file')).pick('goal');
const b = make('goal', false, refuse('never sent'));
await b.pick('plan'); b.m.sync(); out.push(b.chip.value);
b.s.going = true; b.m.sync(); out.push([b.chip.value, b.m.chosen()]);
console.log(JSON.stringify({ calls, out }));
"""


@pytest.mark.skipif(ui_node.NODE is None, reason="needs node")
def test_the_chip_changes_a_going_run_and_never_shows_another_mode_than_it_has(tmp_path):
    got = ui_node.run(tmp_path, ["ui/livemode.js"], {}, CHIP)
    assert got["calls"] == [["/api/sessions/s1/mode", {"mode": "edits", "was": "ask"}]]
    assert got["out"] == [["done", "s1", "edits"], ["edits", ""], "edits",
                          ["fail", "the project file"], ["ask", ""],
                          ["plan", "plan"], "plan",     # nothing runs: for the next request, as before
                          ["goal", ""]]                 # resumed without it: the mode it runs in


RIDE = r"""
let clock = 1000; const L = {};
const target = { screenX: 0, screenY: 0, innerWidth: 800, innerHeight: 600, document, addEventListener(k, f) { (L[k] ||= []).push(f); } };
const { makeGesture } = await import('./ui/gesture.js');
const g = globalThis.G = makeGesture(target, () => clock);
const { createSelect } = await import('./ui/select.js');
globalThis.Event = class { constructor(t) { this.type = t; } };
Object.assign(Node.prototype, { dispatchEvent(e) { return this.emit(e.type, { isTrusted: false }); }, closest() { return null; },
  scrollIntoView() {}, removeAttribute(k) { delete this.attrs[k]; } });
document.querySelectorAll = () => [];
const fire = (k, ev) => { for (const f of L[k] || []) f({ isTrusted: true, screenX: 5, screenY: 5, type: k, ...ev }); };
const btn = createSelect('Mode', [['plan', 'p'], ['ask', 'a'], ['edits', 'e'], ['goal', 'full']], 'ask');
document.body.append(btn);
const sent = []; btn.addEventListener('change', () => { sent.push([btn.value, g.pressHeader(document)]); });
async function open() {
  clock += 5000; fire('pointerover', { target: btn }); clock += 1000;
  fire('pointerdown', { target: btn }); fire('click', { target: btn }); await btn.emit('click');
  clock += 300;
  return document.body.all((n) => n.className === 'sel-pop')[0];
}
let pop = await open();
await pop.emit('keydown', { key: 'End' }); await pop.emit('keydown', { key: 'Enter' });
pop = await open();
const li = pop.children[2];
fire('pointerover', { target: li }); clock += 700;
fire('pointerdown', { target: li }); fire('click', { target: li }); await li.emit('click');
console.log(JSON.stringify(sent));
"""


@pytest.mark.skipif(ui_node.NODE is None, reason="needs node")
@pytest.mark.parametrize("look", ["", "classic/"])
def test_only_a_press_on_the_choice_itself_goes_with_it(tmp_path, look):
    """The click that opened the list does not vouch for a key that picks in it."""
    line = next(x for x in (ui_node.UI / look / "ui/select.js").read_text(encoding="utf-8").splitlines() if "./gesture.js" in x)
    source = (ui_node.UI / look / "ui/select.js").read_text(encoding="utf-8").replace(
        line, "const byHand = (b) => G.byHand(b), keysOk = () => G.keysOk(), dropPress = () => G.dropPress();")
    stubs = {"ui/select.js": source, "ui/glide.js": "export const glide = () => {};",
             "ui/pop.js": "export const place = () => {}, layer = () => document.body, onOutside = () => () => {}, typeahead = () => () => -1;"}
    assert ui_node.run(tmp_path, ["ui/gesture.js"], stubs, RIDE) == [["goal", ""], ["edits", "mouse:0"]]
