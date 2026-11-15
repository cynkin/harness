"""Old results cleared early (parity O4): past half the context limit, stage 1's stubs for
results older than the newest 12 messages, once per crossing, logged as compaction stage 0."""
from types import SimpleNamespace

from cuse import context, loop
from cuse.config import Config

from .test_context import long_run


def fake_run(session, limit):
    """Enough of a Run for Run.compact (the stage-2 helper is never reached here)."""
    return SimpleNamespace(session=session, last_prompt=None, compacted_at=None, over_limit_logged=False,
                           early_at=None, helper=None, count=lambda *a: None,
                           ctx=SimpleNamespace(config=Config()), context_limit=lambda: limit)


def stage0(session):
    return [e for e in session.events() if e["type"] == "compaction" and e["stage"] == 0]


def test_early_stubs_old_long_results_and_leaves_the_newest_12(tmp_path):
    s = long_run(tmp_path)
    before = s.messages()
    event = context.early(s)
    assert event["stage"] == 0 and event["stubs"]
    after = s.messages()
    assert after[-context.KEEP:] == before[-context.KEEP:]
    stubbed = [m for m in after if m["role"] == "tool" and "shortened to save room" in m["content"]]
    assert stubbed and all(m not in after[-context.KEEP:] for m in stubbed)
    path = stubbed[0]["content"].split("the full text is in ")[1].rstrip("]")
    assert open(path, encoding="utf-8").read().startswith("0:")     # full text kept on disk


def test_the_newest_12_are_untouched_even_old_views(tmp_path):
    s = long_run(tmp_path)
    recent = {seq for seq, _ in s.entries()[-context.KEEP:]}
    assert not recent & {int(k) for k in context.early(s)["stubs"]}


def test_the_loop_runs_it_past_half_and_not_again_without_growth(tmp_path):
    s = long_run(tmp_path)
    size = context.estimate(s.messages())
    run = fake_run(s, limit=int(size * 1.5))           # about 67% full, under the limit
    loop.Run.compact(run)
    assert len(stage0(s)) == 1
    assert not [e for e in s.events() if e["type"] == "compaction" and e["stage"] != 0]
    loop.Run.compact(run)
    loop.Run.compact(run)
    assert len(stage0(s)) == 1


def test_under_half_nothing_happens(tmp_path):
    s = long_run(tmp_path)
    loop.Run.compact(fake_run(s, limit=context.estimate(s.messages()) * 3))
    assert not stage0(s)


def budget_line(tmp_path, limit):
    import time
    from cuse.types import Usage
    s = long_run(tmp_path)
    config = Config()
    config.limits["steps"] = 10
    said = []
    run = fake_run(s, limit)
    run.ctx = SimpleNamespace(config=config)
    run.steps, run.started, run.prior_tokens, run.usage, run.warned = 8, time.monotonic(), 0, Usage(), set()
    run.remind = lambda kind, text: said.append(text)
    run.context_full = lambda: loop.Run.context_full(run)
    loop.Run.budget(run)
    return said[0]


def test_the_budget_line_says_how_full_the_context_is_past_60_percent(tmp_path):
    size = context.estimate(long_run(tmp_path / "a").messages())
    line = budget_line(tmp_path / "b", limit=int(size / 0.75))
    assert "8 of 10 steps used; context 7" in line and "% full. Head for finish soon." in line
    assert "context" not in budget_line(tmp_path / "c", limit=size * 3)
