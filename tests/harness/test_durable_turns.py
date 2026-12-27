"""Durable turns (agents-next.md 5): a resume of a session cut after a reply replays that reply
from the log. Off by default. Scripted models only."""
from cuse import loop
from cuse.config import Config
from cuse.prompts import INTERRUPTED
from cuse.session import NOT_RUN, Session

from .test_loop import GOAL, PLAN, Checker, Driver, Gate, Strong, add, done, only_core_and_test_tools, reply  # noqa: F401


def _counted(name, effect, box):
    def run(a, c):
        box[name] = box.get(name, 0) + 1
        from cuse.types import ToolResult
        return ToolResult(f"{name} {a.get('text', '')}")
    add(name, run=run, effect=effect)


def _cut_session(tmp_path, durable, box):
    """A run that called look (read) and poke (act) in one reply, cut just after that reply."""
    _counted("look", "read", box)
    _counted("poke", "act", box)
    config = Config(root=tmp_path)
    if durable:
        config.limits["run.durable"] = 1
    out = loop.run(GOAL, config=config, driver=Driver(reply(PLAN), reply(("look", {"text": "a"}), ("poke", {"text": "b"})),
                                                      reply(done())),
                   gate=Gate(), checker=Checker(True), strong=Strong(), toolsets=["test"])
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    seq = next(e["seq"] for e in s.events() if e["type"] == "assistant"
               and any((c.get("function") or {}).get("name") == "poke" for c in e["message"].get("tool_calls") or []))
    return config, s, s.fork(seq)


def _resume(config, cut):
    return loop.run(GOAL, config=config, session=cut, driver=Driver(reply(done())), gate=Gate(),
                    checker=Checker(True), strong=Strong(), toolsets=["test"])


def test_reads_run_again_and_the_rest_are_marked_interrupted(tmp_path):
    box = {}
    config, whole, cut = _cut_session(tmp_path, True, box)
    assert [e["name"] for e in whole.events() if e["type"] == "started"][-3:] == ["look", "poke", "finish"]
    assert box == {"look": 1, "poke": 1}
    out = _resume(config, cut)
    assert out.status == "done"
    assert box == {"look": 2, "poke": 1}                 # the read ran again; the act did not
    s = Session.load(cut.id, root=tmp_path / "runs" / "sessions")
    replayed = [e for e in s.events() if e["type"] == "replayed"]
    assert replayed and len(replayed[0]["rerun"]) == 1 and len(replayed[0]["interrupted"]) == 1
    poke = [e for e in s.events() if e["type"] == "tool" and e["name"] == "poke"]
    assert poke and poke[-1]["content"] == INTERRUPTED and poke[-1]["ok"] is False
    assert not any(m.get("content") == NOT_RUN for m in s.messages())


def test_off_by_default_nothing_is_replayed(tmp_path):
    box = {}
    config, whole, cut = _cut_session(tmp_path, False, box)
    assert not any(e["type"] == "started" for e in whole.events())
    _resume(config, cut)
    assert box == {"look": 1, "poke": 1}
    s = Session.load(cut.id, root=tmp_path / "runs" / "sessions")
    assert not any(e["type"] == "replayed" for e in s.events())
    assert any(m.get("content") == NOT_RUN for m in s.messages())


def test_a_session_that_moved_on_is_not_replayed(tmp_path):
    box = {}
    config, whole, _ = _cut_session(tmp_path, True, box)
    out = _resume(config, Session.load(whole.id, root=tmp_path / "runs" / "sessions"))
    assert box == {"look": 1, "poke": 1}
    s = Session.load(whole.id, root=tmp_path / "runs" / "sessions")
    assert not any(e["type"] == "replayed" for e in s.events()) and out.status in ("done", "error", "stopped", "gave_up")


def test_journal_confirmation_survives_crash_before_result(tmp_path):
    from cuse.journal import Journal, key

    box = {}
    config, _, cut = _cut_session(tmp_path, True, box)
    last = next(e for e in reversed(cut.events()) if e["type"] == "assistant")
    call = last["message"]["tool_calls"][1]
    k = key("poke", {"text": "b"})
    j = Journal(cut.dir)
    j.claim(k, "poke", "poke b", 2)
    cut.append("started", name="poke", call_id=call["id"], effect="act", action_key=k)
    j.done(k)
    _resume(config, cut)
    recovered = next(e for e in cut.events() if e["type"] == "tool" and e["name"] == "poke")
    assert recovered["ok"] and recovered["outcome"] == "success" and not recovered["uncertain"]
    assert box["poke"] == 1
