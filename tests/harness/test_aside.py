"""The side chat (docs/designs/side-chats-forks-tasks.md, section 1)."""
import pytest

from cuse import aside
from cuse.session import Session
from cuse.types import Usage


class Reply:
    def __init__(self, content):
        self.content, self.tool_calls, self.usage = content, [], Usage(prompt=10, completion=5)


class Fake:
    def __init__(self, content="It was the blue one."):
        self.content, self.calls = content, []

    def chat(self, messages, tools=None, *, max_tokens=None, **_):
        self.calls.append((messages, tools, max_tokens))
        return Reply(self.content)


def make(root):
    s = Session.new("the goal", root=root)
    s.append("system", content="sys")
    s.append("user", content="Goal: the goal", turn=1)
    s.append("assistant", message={"role": "assistant", "content": "I picked the blue one."})
    return s


def test_answer_saved_beside_the_log_and_only_a_usage_event_appended(tmp_path):
    s = make(tmp_path / "sessions")
    log = s.dir / "events.jsonl"
    before = log.read_bytes()
    messages = s.messages()
    fake = Fake()
    row = aside.ask(s, None, "which one did you pick?", helper=fake)
    assert row["text"] == "It was the blue one." and row["question"] == "which one did you pick?"
    after = log.read_bytes()
    assert after.startswith(before)             # compaction-next.md 2: one usage event, nothing else
    added = [e for e in s.events()[4:]]
    assert [e["type"] for e in added] == ["usage"] and added[0]["source"] == "aside"
    assert added[0]["usage"]["prompt"] == 10 and added[0]["usage"]["completion"] == 5
    assert s.messages() == messages
    assert aside.list_asides(s.dir) == [row]
    aside.ask(s, None, "and why?", helper=fake)
    assert [r["question"] for r in aside.list_asides(s.dir)] == ["which one did you pick?", "and why?"]


def test_model_is_called_with_no_tools_over_the_sessions_messages(tmp_path):
    s = make(tmp_path / "sessions")
    fake = Fake()
    aside.ask(s, None, "what now?", helper=fake)
    messages, tools, _ = fake.calls[0]
    assert tools is None
    assert messages[:-1] == s.messages() and "what now?" in messages[-1]["content"]
    assert "no tools" in messages[-1]["content"]


def test_empty_question_and_empty_answer_are_refused(tmp_path):
    s = make(tmp_path / "sessions")
    with pytest.raises(ValueError):
        aside.ask(s, None, "  ", helper=Fake())
    with pytest.raises(ValueError):
        aside.ask(s, None, "q", helper=Fake(""))
    assert aside.list_asides(s.dir) == []


class Conv:
    def __init__(self, session=None, running=False, run=None):
        self.session, self.running, self._run, self.said, self.sent = session, running, run, [], []

    def say(self, text, style=None, indent=2):
        self.said.append(str(text))

    def echo(self, text):
        pass

    def run(self, text):
        self.sent.append(text)


def test_chain_and_loop_compose_the_delegate_instruction():
    from cuse.tui import commands
    conv = Conv()
    commands.dispatch(conv, "/chain find it || fix {prev} || test it")
    assert 'chain: [{"task": "find it"}, {"task": "fix {prev}"}, {"task": "test it"}]' in conv.sent[0]
    commands.dispatch(conv, "/loop improve the draft until it has no typos max 4")
    assert ('loop: {"task": "improve the draft", "until": "it has no typos", "max_rounds": 4}'
            in conv.sent[1])
    commands.dispatch(conv, "/chain only one")
    commands.dispatch(conv, "/loop no condition here")
    assert len(conv.sent) == 2 and len(conv.said) >= 2


def test_chain_and_loop_ask_for_toolsets_so_the_first_call_is_not_refused():
    """delegate refuses a call without toolsets; one list beside chain or loop serves every step."""
    from cuse.tools import agents
    from cuse.tui import commands
    conv = Conv()
    commands.dispatch(conv, "/chain find it || fix {prev}")
    commands.dispatch(conv, "/loop improve the draft until it has no typos")
    for kind, said in zip(("chain", "loop"), conv.sent):
        assert f"beside {kind}, toolsets" in said
        assert all(name in said for name in agents.TOOLSETS)


def test_tasks_stop_sets_the_tasks_stop_event():
    import threading
    from cuse.tui import commands
    stop = threading.Event()

    class B:
        tasks = {2: {"state": "running", "_stop": stop}}
    conv = Conv(running=True, run={"boards": {"board": B()}})
    commands.dispatch(conv, "/tasks stop 2")
    assert stop.is_set()
    commands.dispatch(conv, "/tasks stop 9")
    assert "running task" in conv.said[-1]


def test_btw_is_allowed_mid_run_and_lists_when_bare(tmp_path):
    from cuse.tui import commands
    assert "btw" in commands.DURING_RUN
    s = make(tmp_path / "sessions")
    aside.ask(s, None, "why?", helper=Fake("because"))
    conv = Conv(session=s, running=True)
    commands.dispatch(conv, "/btw")
    assert any("why?" in x for x in conv.said) and any("because" in x for x in conv.said)
