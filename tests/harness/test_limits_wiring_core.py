"""The core modules read their caps through the limits catalogue (docs/designs/limits.md):
for a sample per file, setting the key changes the behaviour, and the defaults are as before."""
import datetime as dt

import pytest

from cuse import (commands, context, instructions, limits, llm, loop, milestones, plan, proposals,
                  schedule, search, skills)
from cuse.config import Config
from cuse.steps import Steps
from cuse.tools import agents as agents_tools, core, registry
from cuse.types import Context

from .test_context import long_run
from .test_loop import PLAN, go, reply
from .test_loop import only_core_and_test_tools   # noqa: F401  (autouse: core and test tools only)
from .test_loop_fixes import chain
from .test_schedule_next import home, parent       # noqa: F401  (home is a fixture)


@pytest.fixture(autouse=True)
def clean_current():
    limits.set_current(None)
    yield
    limits.set_current(None)


def use(tmp_path, **kw):
    """Make a config with these limits the process-wide current one, as loop.run does."""
    cfg = Config(root=tmp_path)
    cfg.limits.update(kw)
    limits.set_current(cfg)
    return cfg


def ctx_of(tmp_path, **kw):
    cfg = Config(root=tmp_path)
    cfg.limits.update(kw)
    return Context(goal="g", session=None, workdir=tmp_path, config=cfg)


# ---- loop.py -------------------------------------------------------------------------------------

def test_run_max_silent_ends_the_run_sooner(tmp_path):
    out, driver, _ = go(tmp_path, reply(PLAN), reply(content="a"), reply(content="b"), reply(content="c"))
    assert out.status == "gave_up" and len(driver.seen) == 4          # default: the third silent reply
    out, driver, _ = go(tmp_path, reply(PLAN), reply(content="a"), limits={"run.max_silent": 1})
    assert out.status == "gave_up" and len(driver.seen) == 2


def test_run_retries_and_retry_wait_are_read(tmp_path):
    blip = llm.ProviderError("no model of driver answered: could not connect")
    out, driver, _ = go(tmp_path, reply(PLAN), blip, blip, limits={"run.retries": 1, "run.retry_wait": 0})
    assert out.status == "error" and len(driver.seen) == 3            # default: four tries


def test_run_drift_every_and_advice_words_are_read(tmp_path):
    run = loop.Run.__new__(loop.Run)
    run.ctx = ctx_of(tmp_path, **{"model.advice_words": 5})
    assert loop._lim(run, "model.advice_words") == 5 and loop._lim(run, "run.drift_every") == 25
    run.ctx.config.limits["run.drift_every"] = 0
    assert loop._lim(run, "run.drift_every") is None                          # off: no drift check
    assert loop._lim(run, "run.same_view") == 4 and loop._lim(run, "run.unchanged") == 3 and loop._lim(run, "run.same_core") == 3
    assert loop._lim(run, "run.max_refusals") == 2 and loop._lim(run, "run.max_rounds") == 2


# ---- llm.py and registry.py ----------------------------------------------------------------------

def test_model_network_wait_gives_up_sooner(monkeypatch, tmp_path):
    p, slept = chain(monkeypatch, 10_000)
    use(tmp_path, **{"model.network_wait": 1.0})
    with pytest.raises(llm.ProviderError):
        p.chat([{"role": "user", "content": "hi"}])
    assert sum(s for s in slept if s) <= 1.0                          # default: about a minute


def test_model_lazy_tokens_hosted_sets_the_threshold(tmp_path):
    full = registry.tools_for({"core", "test"})
    big = registry.schema_tokens(full)
    assert big < 40_000 and not registry.lazy_wanted(full, {}, "auto")
    cfg = Config(root=tmp_path)
    cfg.limits["model.lazy_tokens_hosted"] = max(big - 1, 1)
    assert registry.lazy_wanted(full, {}, "auto", cfg)


# ---- context.py, instructions.py, commands.py ------------------------------------------------------

def test_context_keep_and_short_enough(tmp_path):
    s = long_run(tmp_path, steps=20, size=1000)
    assert context.stubs(s)                                           # old page reads become stubs
    use(tmp_path, **{"context.short_enough": 100_000})
    assert context.stubs(s) == {}                                     # all are "short enough"
    s2 = long_run(tmp_path / "b", steps=20, size=9000)
    use(tmp_path, **{"context.trim_over": 0, "context.short_enough": 100_000})
    assert context.stubs(s2) == {}                                    # trim_over off: never trimmed
    use(tmp_path, **{"context.trim_over": 1000, "context.short_enough": 100_000})
    n_default_keep = len(context.stubs(s2))
    use(tmp_path, **{"context.trim_over": 1000, "context.short_enough": 100_000, "context.keep": 2})
    assert len(context.stubs(s2)) > n_default_keep                    # fewer protected messages


def test_context_trim_head_tail_and_message_chars(tmp_path):
    s = long_run(tmp_path, steps=2, size=20_000)
    use(tmp_path, **{"context.keep": 1, "context.trim_over": 1000, "context.trim_head": 10,
                     "context.trim_tail": 5, "context.short_enough": 100_000})
    trimmed = list(context.stubs(s).values())
    assert trimmed and all(len(v) < 1000 for v in trimmed)
    msgs = [{"role": "user", "content": "x" * 3000}]
    assert len(context._transcript(msgs)) > 2000
    use(tmp_path, **{"context.message_chars": 50})
    assert len(context._transcript(msgs)) < 100


def test_context_instructions_chars(tmp_path):
    (tmp_path / "CUSE.md").write_text("a" * 9000, encoding="utf-8")
    shown = lambda: len(instructions._read(tmp_path / "CUSE.md").splitlines()[0])
    assert shown() == 8000
    use(tmp_path, **{"context.instructions_chars": 100})
    assert shown() == 100
    use(tmp_path, **{"context.instructions_chars": 0})
    assert shown() == 9000                                            # off: the whole file


def test_context_command_chars(tmp_path):
    f = tmp_path / "c.md"
    text = "b" * 25_000
    assert len(commands._parse(text, f, "user").body) == 20_000
    use(tmp_path, **{"context.command_chars": 50})
    assert len(commands._parse(text, f, "user").body) == 50
    use(tmp_path, **{"context.command_chars": 0})
    assert len(commands._parse(text, f, "user").body) == 25_000


# ---- skills.py, proposals.py, search.py --------------------------------------------------------------

BODY = "## When to use\nx\n## Procedure\nx\n## Pitfalls\nx\n## Verification\nx"


def test_skills_memory_chars(tmp_path):
    assert skills.remember(tmp_path, "a" * 3000)[0] is False
    use(tmp_path, **{"skills.memory_chars": 0})
    assert skills.remember(tmp_path, "a" * 3000)[0] is True           # off: no cap
    use(tmp_path, **{"skills.memory_chars": 100})
    assert len(skills.load_memory(tmp_path)) == 100


def test_skills_index_lines_description_and_skill_chars(tmp_path):
    for n in ("one", "two", "three"):
        assert skills.check(n, "does it", BODY)[0]
        assert skills.save(tmp_path, n, "does it", BODY)[0]
    assert len(skills.index(tmp_path).splitlines()) == 3
    use(tmp_path, **{"skills.index_lines": 2})
    assert len(skills.index(tmp_path).splitlines()) == 2
    use(tmp_path, **{"skills.description_chars": 3})
    assert all(len(d) <= 3 for _, d in skills.skills(tmp_path))
    assert not skills.check("four", "does it", BODY)[0]
    use(tmp_path, **{"skills.skill_chars": 20})
    assert not skills.check("four", "ok", BODY)[0]
    use(tmp_path, **{"skills.skill_chars": 0})
    assert skills.check("four", "ok", BODY + "y" * 9000)[0]


class Log:
    id = "s"

    def __init__(self, *events):
        self._events = list(events)

    def events(self):
        return self._events


def test_skills_long_run_and_failed_calls(tmp_path):
    log = Log({"type": "start"}, {"type": "end", "status": "done", "verified": "yes", "steps": 16})
    assert proposals.worth_proposing(log)                             # default: over 15 steps
    use(tmp_path, **{"skills.long_run": 30})
    assert not proposals.worth_proposing(log)
    fails = [{"type": "tool", "name": "shell", "ok": False}] * 3
    log = Log({"type": "start"}, *fails, {"type": "end", "status": "done", "verified": "yes", "steps": 2})
    assert proposals.worth_proposing(log)                             # default: three failed calls
    use(tmp_path, **{"skills.failed_calls": 4})
    assert not proposals.worth_proposing(log)


def test_search_text_and_result_chars(tmp_path):
    events = [{"seq": 1, "type": "assistant", "message": {"content": "w" * 5000}},
              {"seq": 2, "type": "tool", "content": "r" * 3000}]
    _, rows = search._rows(events)
    assert [len(t) for _, _, t in rows] == [5000, 2000]
    use(tmp_path, **{"search.text_chars": 20, "search.result_chars": 10})
    _, rows = search._rows(events)
    assert [len(t) for _, _, t in rows] == [20, 10]


# ---- tools/core.py, plan.py, steps.py ------------------------------------------------------------------

def test_run_ask_options(tmp_path):
    ctx = ctx_of(tmp_path)
    ctx.state["ask_user"] = lambda q, **k: "1"
    seven = {"question": "which?", "options": [str(n) for n in range(7)]}
    assert not core.ask_user(seven, ctx).ok                           # default: six at most
    ctx.config.limits["run.ask_options"] = 8
    assert core.ask_user(seven, ctx).ok


def test_plan_limits(tmp_path):
    with pytest.raises(plan.PlanError):
        plan._pattern("x" * 201)                                      # default: 200 characters
    use(tmp_path, **{"plan.pattern_chars": 300})
    plan._pattern("x" * 201)
    use(tmp_path, **{"plan.pattern_chars": 5})
    with pytest.raises(plan.PlanError):
        plan._pattern("x" * 6)
    use(tmp_path, **{"plan.max_steps": 2})
    with pytest.raises(plan.PlanError, match="at most 2 steps"):
        plan._steps([{}, {}, {}], set(), 0)


def test_steps_max_steps(tmp_path):
    class R:
        tools = {}
    s = Steps(R())
    many = [{"tool": "echo", "args": {}} for _ in range(26)]
    assert "At most 25" in s._check_list(many)
    use(tmp_path, **{"steps.max_steps": 30})
    assert "At most" not in s._check_list(many)
    use(tmp_path, **{"steps.max_steps": 2})
    assert "At most 2 steps" in s._check_list(many[:3])


# ---- milestones.py, schedule.py, agents.py -------------------------------------------------------------

def test_milestones_min_share(tmp_path):
    steps = [{"text": f"m{n}"} for n in range(3)]
    p = milestones.Progress(tmp_path, 6)
    p.set(steps)
    assert [m.budget for m in p.items] == [5, 5, 5]
    use(tmp_path, **{"milestones.min_share": 2})
    p = milestones.Progress(tmp_path / "b", 6)
    p.set(steps)
    assert [m.budget for m in p.items] == [2, 2, 2]


def test_schedule_max_chain(home):
    root, _ = home
    sid = parent(root)
    first = schedule.add_next(root, sid, "again", dt.datetime.now() + dt.timedelta(hours=1), system=False)
    use(root, **{"schedule.max_chain": 1})
    with pytest.raises(schedule.ScheduleError, match="stops after 1"):
        schedule.add_next(root, first, "again", dt.datetime.now() + dt.timedelta(hours=2), system=False)


def test_agents_at_once_and_child_steps(tmp_path):
    assert agents_tools._slots(ctx_of(tmp_path))._value == 3
    ctx = ctx_of(tmp_path, **{"agents.at_once": 5})
    assert agents_tools._slots(ctx)._value == 5
    assert limits.get(ctx.config, "agents.child_steps") == 30
