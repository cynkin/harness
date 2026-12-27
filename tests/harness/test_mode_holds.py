"""The stricter mode always holds: an agent file's (issue 157), the project file's at a start (158),
and one chosen while an action is being judged (159)."""
import threading

import pytest

from cuse import config as config_module, loop, schedule
from cuse import gate as gatemod
from cuse.session import Session
from cuse.tools import agents, registry
from cuse.types import Context
from tests.harness.test_app_catchup import ProjectHarness, project
from tests.harness.test_app_runs import only_core_and_test_tools  # noqa: F401
from tests.harness.test_app_controls import held
from tests.harness.test_gate import browser, make, policy  # noqa: F401
from tests.harness.test_agents_memory import Yes
from tests.harness.test_loop import PLAN, Driver, done, reply
from tests.harness.test_mode_change import Gated, going

registry.load()
WRITE, READ, DELEGATE = (registry._tools[n] for n in ("write_file", "read_file", "delegate"))


# ---- 157: an agent file's mode

def child_of(gate, ctx, tmp_path, mode):
    """The child of an agent file with `mode`, as delegate prepares it: (its gate, its context)."""
    home = tmp_path / "home"
    (home / "agents").mkdir(parents=True, exist_ok=True)
    line = f"mode: {mode}\n" if mode else ""
    (home / "agents" / "rev.md").write_text(
        f"---\nname: rev\ndescription: Reads.\ntoolsets: [files]\n{line}---\nReview it.\n", encoding="utf-8")
    ctx.config.root = home
    ctx.session = Session.new("job", root=tmp_path / "sessions")
    ctx.gate, ctx.state["provider_for"] = gate, lambda *a, **k: object()
    got = agents.prepare({"task": "look", "agent": "rev"}, ctx)
    assert isinstance(got, dict), got.text
    kw = got["kwargs"]
    return kw["gate"], Context(goal="look", session=kw["session"], workdir=kw["workdir"], config=kw["config"],
                               state=kw["state"], depth=1)


def over(ctx):
    target = ctx.workdir / "a.txt"
    target.write_text("old", encoding="utf-8")
    return {"path": str(target), "content": "new"}


@pytest.mark.parametrize("parent,agent,verdict", [
    ("edits", "plan", "deny"), ("edits", "ask", "ask"), ("goal", "plan", "deny"), ("goal", "edits", "allow"),
    ("ask", "goal", "ask"), ("plan", "goal", "deny"), ("edits", "", "allow")])
def test_a_child_is_judged_by_the_stricter_mode(make, tmp_path, parent, agent, verdict):  # noqa: F811
    gate, ctx = make(mode=parent)
    args = over(ctx)
    child_gate, child = child_of(gate, ctx, tmp_path, agent)
    assert child_gate.check(WRITE, args, child).verdict == verdict
    assert child_gate.check(READ, {"path": args["path"]}, child).verdict == "allow"


def test_the_agents_mode_does_not_touch_its_parent(make, tmp_path):  # noqa: F811
    gate, ctx = make(mode="edits")
    args = over(ctx)
    child_gate, child = child_of(gate, ctx, tmp_path, "plan")
    assert child_gate.check(WRITE, args, child).verdict == "deny"
    assert gate.check(WRITE, args, ctx).verdict == "allow" and gate.config.mode == "edits"


def test_a_child_follows_its_parents_mode_up_to_its_own(make, tmp_path):  # noqa: F811
    gate, ctx = make(mode="plan")
    args = over(ctx)
    child_gate, child = child_of(gate, ctx, tmp_path, "ask")
    seen = []
    for mode in ("plan", "ask", "edits", "plan"):
        gate.config.mode = mode
        seen.append(child_gate.check(WRITE, args, child).verdict)
    assert seen == ["deny", "ask", "ask", "deny"]


def test_the_reason_names_the_mode_it_was_judged_in(make, tmp_path):  # noqa: F811
    gate, ctx = make(mode="goal")
    child_gate, child = child_of(gate, ctx, tmp_path, "ask")
    d = child_gate.check(WRITE, {"path": str(tmp_path / "out.txt"), "content": "x"}, child)
    assert d.verdict == "ask" and "The task did not ask" not in d.reason
    assert "The task did not ask" in gate.check(WRITE, {"path": str(tmp_path / "out.txt"), "content": "x"}, ctx).reason


def test_an_agents_own_mode_is_in_its_log(make, tmp_path):  # noqa: F811
    gate, ctx = make(mode="edits")
    _, child = child_of(gate, ctx, tmp_path, "plan")
    assert [e.get("mode") for e in child.session.events() if e["type"] == "agent"] == ["plan"]


def test_a_delegated_run_of_a_read_only_agent_leaves_the_file_alone(tmp_path):
    """The whole way: a parent in `edits`, cuse's own gate and write_file, an agent file with `mode: plan`."""
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "rev.md").write_text(
        "---\nname: rev\ndescription: Reads.\ntoolsets: [files]\nmode: plan\n---\nReview it.\n", encoding="utf-8")
    target = tmp_path / "work" / "a.txt"
    target.parent.mkdir()
    target.write_text("old", encoding="utf-8")
    config = config_module.Config(root=tmp_path, mode="edits")
    config.limits["bot_checks"] = 0
    for tool in (WRITE, READ, DELEGATE):         # the fixture leaves only the core tools
        registry.register(tool)
    child = Driver(reply(PLAN), reply(("write_file", {"path": str(target), "content": "new"})),
                   reply(("read_file", {"path": str(target), "offset": 0, "limit": 0, "question": ""})), reply(done("read it", "a.txt says old")))
    parent = Driver(reply(PLAN), reply(("delegate", {"task": "look", "agent": "rev"})), reply(done()))
    out = loop.run("the goal", config=config, driver=parent, checker=Yes(), strong=None,
                   toolsets=["files", "agents"], state={"provider_for": lambda role: child}, workdir=target.parent)
    assert out.status == "done" and target.read_text(encoding="utf-8") == "old"
    sessions = tmp_path / "runs" / "sessions"
    events = Session.load(out.session_id, root=sessions).events()
    log = Session.load(next(e["session"] for e in events if e["type"] == "child"), root=sessions).events()
    assert [(e["name"], e["ok"]) for e in log if e["type"] == "tool" and e["name"].endswith("_file")] == \
        [("write_file", False), ("read_file", True)]
    assert log[-1]["type"] == "end" and log[-1]["status"] == "done"


def test_a_sub_agent_shows_its_own_stricter_mode_until_the_person_goes_on_with_it(tmp_path):
    go_on = threading.Event()
    h = Gated(tmp_path, [reply(PLAN), held(go_on, reply(done()))], [reply(PLAN), reply(done())])
    sid = going(h, {"mode": "edits"})
    child = h.runs._load(sid).fork(2, parent=sid, parent_n=1, kind="delegate", agent="rev")
    child.append("agent", name="rev", level="home", path="", mode="plan")
    child.append("end", status="done", answer="x")
    assert h.runs.details(child.id)["mode"] == "plan"
    go_on.set()
    h.finished(sid)
    h.runs.follow_up(child.id, "now write", mode="edits")
    h.finished(child.id)
    assert h.runs.summary(child.id)["mode"] == h.runs._options(child.id)["mode"] == "edits"


# ---- 158: a start in a folder whose project file is as strict as the settings

@pytest.mark.parametrize("home", ["ask", "goal"])
@pytest.mark.parametrize("want,runs_in", [("goal", "ask"), ("edits", "ask"), ("ask", "ask"), ("plan", "plan")])
def test_a_start_is_never_wider_than_the_project_file(tmp_path, home, want, runs_in):
    work = project(tmp_path / "w", 'mode = "ask"\n')
    h = ProjectHarness(tmp_path, [reply(PLAN), reply(done())], [reply(PLAN), reply(done())], mode=home)
    sid = h.runs.start("job", {"workdir": str(work), "mode": want})
    assert h.runs.live[sid].cfg.mode == runs_in
    h.finished(sid)
    h.runs.follow_up(sid, "more", mode=want)
    assert h.runs.live[sid].cfg.mode == runs_in
    h.finished(sid)
    said = any("project file sets 'ask'" in e.get("note", "") for e in h.runs.events(sid) if e["type"] == "project_settings")
    assert said is (want in ("goal", "edits"))


def test_a_folder_without_a_mode_in_its_project_file_takes_the_choice(tmp_path):
    work = project(tmp_path / "w", "memory = false\n")
    h = ProjectHarness(tmp_path, [reply(PLAN), reply(done())], mode="ask")
    sid = h.runs.start("job", {"workdir": str(work), "mode": "goal"})
    assert h.runs.live[sid].cfg.mode == "goal"
    h.finished(sid)


@pytest.mark.parametrize("line,runs_in", [('mode = "ask"\n', "ask"), ('mode = "plan"\n', "plan"), ("memory = false\n", "edits")])
def test_a_scheduled_task_keeps_the_project_files_mode_too(tmp_path, monkeypatch, line, runs_in):
    work = project(tmp_path / "w", line)
    home = tmp_path / "home"
    home.mkdir()
    (home / "cuse.toml").write_text('mode = "ask"\n', encoding="utf-8")
    real = config_module.load
    monkeypatch.setattr(config_module, "load", lambda path=None, **kw: real(home / "cuse.toml", **kw))
    schedule._run_goal(home, {"id": "s1", "goal": "job", "mode": "edits", "workdir": str(work)}, lambda *a, **kw: None)
    assert f"(mode {runs_in})" in (home / "runs" / "schedule.log").read_text(encoding="utf-8")


# ---- 159: the mode gets stricter while the checker is asked

class Slow:
    """A checker that says yes, and changes the mode while it is asked, as the person would."""

    def __init__(self, to):
        self.to, self.asked, self.config = to, 0, None

    def yes_no(self, question, facts):
        self.asked += 1
        self.config.mode = self.to
        return True, 0.99, "yes"


def outside(make, tmp_path, to):  # noqa: F811
    checker = Slow(to)
    gate, ctx = make(mode="goal", checker=checker, goal="write out.txt beside the folder")
    checker.config = gate.config
    target = tmp_path / "elsewhere" / "out.txt"
    target.parent.mkdir()
    d = gate.check(WRITE, {"path": str(target), "content": "x"}, ctx)
    assert checker.asked >= 1
    return d, ctx


@pytest.mark.parametrize("to,verdict", [("plan", "deny"), ("ask", "ask"), ("edits", "ask"), ("goal", "allow")])
def test_a_stricter_mode_counts_for_an_action_being_judged(make, tmp_path, to, verdict):  # noqa: F811
    assert outside(make, tmp_path, to)[0].verdict == verdict


def test_a_refusal_after_the_change_keeps_nothing_of_the_first_yes(make, tmp_path):  # noqa: F811
    assert gatemod._created(outside(make, tmp_path, "goal")[1])
    (tmp_path / "elsewhere").rename(tmp_path / "before")
    assert not gatemod._created(outside(make, tmp_path, "plan")[1])


def test_a_question_is_judged_again_too(make):  # noqa: F811
    """The checker fails, so the click would be asked; the mode is `plan` by then: refused, not asked."""
    d, _ = failing_once(make, "plan")
    assert d.verdict == "deny"


def test_the_second_judgement_keeps_no_mark_of_the_first(make):  # noqa: F811
    """A stale "unjudged" would make a yes for the session cover every button."""
    d, checker = failing_once(make, "ask")
    assert checker.asked > 1 and d.verdict == "ask"
    assert "raised" in d.kinds and "unjudged" not in d.kinds


def failing_once(make, to):  # noqa: F811
    checker = Slow(to)

    def yes_no(question, facts):
        checker.asked += 1
        if checker.asked == 1:
            checker.config.mode = to
            raise RuntimeError("down")
        return True, 0.95, "it deletes"
    checker.yes_no = yes_no
    gate, ctx = make(mode="goal", checker=checker)
    checker.config = gate.config
    return gate.check(browser("browser_click", label="Archive"), {"id": 1}, ctx), checker


def test_a_looser_mode_half_way_does_not_help_the_action_being_judged(make):  # noqa: F811
    """Judged in one mode from start to end: a looser one that came and went is not used."""
    gate, ctx = make(mode="ask")
    args = over(ctx)
    real = gate._by_mode

    def loosened(kind, call, c):
        gate.config.mode = "goal"
        try:
            return real(kind, call, c)
        finally:
            gate.config.mode = "ask"
    gate._by_mode = loosened
    assert gate.check(WRITE, args, ctx).verdict == "ask"
