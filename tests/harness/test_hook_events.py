"""Hook events under Claude Code's names (claude-code-adoption.md, 7): before_tool, after_tool,
prompt_submit, stop, session_start, session_end, pre_compact. The three aliases are the events
they name; session_start and session_end are events of their own, the main agent's only."""
import sys
from types import SimpleNamespace as NS

import pytest

from cuse import hooks, loop, prompts
from cuse.config import Config
from cuse.session import Session

from .test_hooks import ctx_for, hook, kinds, only_core_and_test_tools, seen  # noqa: F401 (fixtures)
from .test_loop import PLAN, Checker, Driver, Gate, Strong, done, reply


def run_with(tmp_path, entries, *script, session=None, follow_up=None, depth=0, checker=None):
    config = Config(root=tmp_path, hooks=entries)
    out = loop.run("find the answer", config=config, driver=Driver(*script), gate=Gate(), checker=checker or Checker(True),
                   toolsets=["test"], strong=Strong(), session=session, follow_up=follow_up, depth=depth)
    return out, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


# ---- reading -----------------------------------------------------------------------------------

@pytest.mark.parametrize("name,event", [("prompt_submit", "prompt"), ("stop", "finish"),
                                        ("pre_compact", "before_compact"), ("before_tool", "before_tool"),
                                        ("after_tool", "after_tool"), ("session_start", "session_start"),
                                        ("session_end", "session_end")])
def test_claude_code_names_are_read_as_their_events(name, event):
    [h] = hooks.load(NS(hooks=[{"on": name, "run": "echo x"}]))
    assert h.on == event


def test_an_unknown_event_names_the_claude_code_names_too():
    with pytest.raises(hooks.HookError) as e:
        hooks.load(NS(hooks=[{"on": "PreToolUse", "run": "echo x"}]))
    assert "prompt_submit" in str(e.value) and "session_start" in str(e.value)


def test_the_existing_names_are_unchanged():
    got = hooks.load(NS(hooks=[{"on": e, "run": "echo x"} for e in ("run_start", "prompt", "finish",
                                                                    "before_compact", "run_end")]))
    assert [h.on for h in got] == ["run_start", "prompt", "finish", "before_compact", "run_end"]


# ---- each event in the loop --------------------------------------------------------------------

def test_session_start_comes_first_with_its_source_and_its_note_reaches_the_model(tmp_path, hook):
    out, s = run_with(tmp_path, [hook("run_start", name="run"), hook("session_start", out="session_rules", name="ss")],
                      reply(PLAN), reply(done()))
    assert out.status == "done"
    [ss] = seen(tmp_path, "ss")
    assert ss["event"] == "session_start" and ss["source"] == "startup" and ss["goal"] == "find the answer"
    ons = [e["on"] for e in kinds(s, "hook")]
    assert ons.index("session_start") < ons.index("run_start")
    assert any(e.get("kind") == "hook" and "session rules" in str(e.get("content") or e.get("text") or "")
               for e in s.events()) or "session rules" in str(s.messages())


def test_session_end_runs_after_run_end_and_cannot_block(tmp_path, hook):
    out, s = run_with(tmp_path, [hook("session_end", 2, err="no", name="se"), hook("run_end", name="re")],
                      reply(PLAN), reply(done()))
    assert out.status == "done"
    [se] = seen(tmp_path, "se")
    assert se["event"] == "session_end" and se["status"] == "done"
    logged = kinds(s, "hook")
    assert [e["on"] for e in logged][-2:] == ["run_end", "session_end"]
    assert logged[-1]["blocked"] is False and "cannot block" in logged[-1]["error"]


def test_a_follow_up_starts_with_session_start_follow_up(tmp_path, hook):
    entries = [hook("session_start", name="ss")]
    out, _ = run_with(tmp_path, entries, reply(PLAN), reply(done()))
    session = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    run_with(tmp_path, entries, reply(PLAN), reply(done()), session=session, follow_up="and more")
    assert [e["source"] for e in seen(tmp_path, "ss")] == ["startup", "follow_up"]
    assert seen(tmp_path, "ss")[1]["request"] == "and more"


def test_a_resumed_run_says_resume(tmp_path, hook):
    entries = [hook("session_start", name="ss")]
    out, _ = run_with(tmp_path, entries, reply(PLAN), KeyboardInterrupt())
    session = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    run_with(tmp_path, entries, reply(done()), session=session)
    assert [e["source"] for e in seen(tmp_path, "ss")] == ["startup", "resume"]


def test_a_sub_agent_has_no_session_events(tmp_path, hook):
    run_with(tmp_path, [hook("session_start", name="ss"), hook("session_end", name="se"),
                        hook("run_start", name="rs")], reply(PLAN), reply(done()), depth=1)
    assert seen(tmp_path, "ss") == [] and seen(tmp_path, "se") == []
    assert len(seen(tmp_path, "rs")) == 1                   # run_start is as it was: every depth


def test_stop_blocks_the_finish_like_finish_does(tmp_path, hook):
    out, s = run_with(tmp_path, [hook("stop", "once", err="the_report_is_missing", name="stop")],
                      reply(PLAN), reply(done()), reply(done()), checker=Checker(True, True))
    assert out.status == "done"
    assert len(seen(tmp_path, "stop")) == 2 and seen(tmp_path, "stop")[0]["event"] == "finish"
    blocked = [e for e in kinds(s, "verify") if e.get("hook")]
    assert blocked and blocked[0]["reason"] == "the report is missing"
    told = prompts.HOOK_FINISH.format(reason="the report is missing")
    assert any(m.get("content") == told for m in s.messages())


def test_prompt_submit_sees_the_request(tmp_path, hook):
    out, _ = run_with(tmp_path, [hook("prompt_submit", name="ps")], reply(PLAN), reply(done()))
    [ps] = seen(tmp_path, "ps")
    assert ps["event"] == "prompt" and ps["text"] == "find the answer" and out.status == "done"


def test_before_and_after_tool_under_their_names(tmp_path, hook):
    from .test_loop import add
    add("echo")
    out, _ = run_with(tmp_path, [hook("before_tool", match="echo", name="b"), hook("after_tool", match="echo", name="a")],
                      reply(PLAN), reply(("echo", {"text": "hi"})), reply(done()))
    assert seen(tmp_path, "b")[0]["tool"] == "echo" and seen(tmp_path, "a")[0]["result"]["ok"] is True


def test_pre_compact_is_heard_before_compaction_with_keep(tmp_path):
    keep = f'"{sys.executable}" -c "import json; print(json.dumps({{\'keep\': \'the order id\'}}))"'
    ctx = ctx_for(tmp_path, [{"on": "pre_compact", "run": keep}])
    said = hooks.fire("before_compact", ctx, tokens=5)
    assert said.keep == "the order id"
    assert [e["on"] for e in ctx.session.events() if e["type"] == "hook"] == ["before_compact"]
