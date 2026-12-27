"""/usage (usage.md): spend by source, conversation forks, today and this week, the CLI table."""
import time

from cuse import usage
from cuse.config import Config
from cuse.session import Session
from cuse.tui import commands

from .test_context_commands import Conv


def _end(s, cost, prompt=1000, completion=100, **extra):
    s.append("end", status="done", answer="ok", steps=1,
             usage={"prompt": prompt, "cached": 0, "completion": completion, "cost": cost, **extra})


def _family(root):
    s = Session.new("main goal", root=root)
    kid = Session.new("sub task", root=root, parent=s.id, parent_n=1, kind="general", agent="")
    _end(kid, 0.30, 400, 40)
    s.append("child", session=kid.id, n=1, goal="sub task", kind="general")
    s.append("usage", source="aside", usage={"prompt": 200, "completion": 20}, cost=0.05, run=True)
    _end(s, 1.00, 3000, 300, sub_agents=1)            # the end holds the child and the side chat
    s.append("usage", source="compact", usage={"prompt": 500, "completion": 50}, cost=0.10)
    return s, kid


def test_sources_take_children_and_side_calls_out_of_the_main_row(tmp_path):
    s, _ = _family(tmp_path)
    rows = {r["source"]: r for r in usage.sources(s, tmp_path)}
    assert round(rows["main run"]["cost"], 2) == 0.65 and rows["main run"]["n"] == 1
    assert rows["sub-agents"]["cost"] == 0.30 and rows["sub-agents"]["n"] == 1
    assert rows["side chats"]["cost"] == 0.05 and rows["/compact"]["cost"] == 0.10
    assert round(sum(r["cost"] for r in rows.values()), 2) == 1.10


def test_a_conversation_fork_counts_only_its_own_runs(tmp_path):
    s, _ = _family(tmp_path)
    f = s.fork_last()
    _end(f, 0.40)
    rows = {r["source"]: r for r in usage.sources(s, tmp_path)}
    assert rows["conversation forks"]["n"] == 1 and rows["conversation forks"]["cost"] == 0.40


def test_periods_skip_sub_agent_sessions_and_old_events(tmp_path):
    s, _ = _family(tmp_path)
    p = usage.periods(tmp_path)
    assert round(p["today"]["cost"], 2) == 1.10 and p["today"]["sessions"] == 1
    later = usage.periods(tmp_path, now=time.time() + 8 * 86400)
    assert later["week"]["cost"] == 0 and later["today"]["cost"] == 0


def test_report_without_a_session_has_only_the_periods(tmp_path):
    r = usage.report(None, Config(root=tmp_path), tmp_path)
    assert r["sources"] == [] and r["context"] is None and "today" in r["periods"]


def test_the_usage_command_prints_each_part(tmp_path):
    s, _ = _family(tmp_path)
    conv = Conv(tmp_path, session=s)
    conv.root = tmp_path
    commands.c_usage(conv, "")
    out = conv.text()
    for word in ("context", "spend limit", "this session", "main run", "sub-agents", "side chats",
                 "/compact", "today", "this week"):
        assert word in out, word


# ---- the cost of a session is all its runs', not the last one's

def _three_prompts(root):
    """Two runs, a /compact between them that the second run's end holds, and a side chat after."""
    s = Session.new("g", root=root)
    _end(s, 0.50)
    s.append("usage", source="compact", usage={"prompt": 500, "completion": 50}, cost=0.10)
    _end(s, 0.35, 1500, 150)                           # 0.25 of its own and the 0.10 before it
    s.append("usage", source="aside", usage={"prompt": 200, "completion": 20}, cost=0.05)
    return s


def test_a_side_call_that_a_later_run_counted_is_not_added_again(tmp_path):
    s = _three_prompts(tmp_path)
    assert usage.session_total(s.events())["cost"] == 0.90
    assert round(sum(r["cost"] for r in usage.sources(s, tmp_path)), 6) == 0.90
    assert round(usage.periods(tmp_path)["today"]["cost"], 6) == 0.90


def test_the_app_and_the_session_lists_show_the_cost_of_every_prompt(tmp_path):
    from cuse.app.runs import Runs

    s = _three_prompts(tmp_path)
    r = Runs.__new__(Runs)
    r.live, r.events, r.running = {}, lambda sid: s.events(), lambda sid: False
    r.status, r.details = lambda sid: "done", lambda sid, start: {}
    assert r.summary(s.id)["cost"] == 0.90
    assert commands.recent(tmp_path)[0]["cost"] == 0.90


def test_a_session_with_no_finished_run_has_no_cost_yet(tmp_path):
    Session.new("g", root=tmp_path)
    assert commands.recent(tmp_path)[0]["cost"] is None


def test_a_fork_does_not_show_its_sources_cost(tmp_path):
    f = _three_prompts(tmp_path).fork_last()
    _end(f, 0.40)
    assert usage.session_total(f.events())["cost"] == 0.40


def test_the_cost_command_counts_the_runs_before_this_window_opened(tmp_path):
    from cuse.tui.render import money

    conv = Conv(tmp_path, session=_three_prompts(tmp_path))      # resumed: the window itself ran nothing
    commands.c_cost(conv, "")
    assert "2 runs" in conv.text() and money(0.90) in conv.text()
