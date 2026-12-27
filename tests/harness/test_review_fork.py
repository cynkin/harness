"""review.review_forked: the review as the finish call's result in the driver's own conversation."""
import threading
from types import SimpleNamespace as NS

from cuse import review
from cuse.config import Config
from cuse.session import Session
from cuse.types import Context


def _ctx(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    return Context(goal="g", session=Session.new("g", root=tmp_path / "s", workdir=work), workdir=work,
                   config=Config(root=tmp_path), cancel=threading.Event()), work


HISTORY = [{"role": "system", "content": "sys"}, {"role": "user", "content": "make a.txt"},
           {"role": "assistant", "content": "", "tool_calls": [{"id": "f1", "type": "function",
                                                               "function": {"name": "finish", "arguments": "{}"}}]},
           {"role": "tool", "tool_call_id": "f1", "content": "(not run)"}]


class Driver:
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def chat(self, messages, tools=None, **kw):
        self.seen.append((list(messages), tools))
        return self.replies.pop(0)


def say(text):
    return NS(message={"role": "assistant", "content": text}, tool_calls=[], usage={}, model="m", text=text)


def test_the_prefix_is_unchanged_and_the_brief_is_the_finish_result():
    out = review.forked_messages(HISTORY, "f1", "BRIEF")
    assert out[:3] == HISTORY[:3] and out[3]["content"] == "BRIEF" and len(out) == 4


def test_a_json_verdict_ends_the_review(tmp_path):
    ctx, work = _ctx(tmp_path)
    d = Driver(say('{"lines": [{"n": 1, "verdict": "met", "evidence": "a.txt line 1"}]}'))
    v = review.review_forked("make a.txt", ["a.txt exists"], [], "done", driver=d, history=HISTORY,
                             schemas=[{"x": 1}], finish_id="f1", ctx=ctx)
    assert v.ran and v.lines[0]["verdict"] == "met" and v.steps == 1
    sent, tools = d.seen[0]
    assert sent[:3] == HISTORY[:3] and tools == [{"x": 1}]      # same prefix, the driver's own tools
    assert "REVIEWER" in sent[3]["content"] and "a.txt exists" in sent[3]["content"]


def test_a_writing_tool_is_refused(tmp_path):
    ctx, work = _ctx(tmp_path)
    call = NS(id="c1", name="write_file", args={"path": "a.txt", "content": "x"}, error=None)
    d = Driver(NS(message={"role": "assistant", "content": ""}, tool_calls=[call], usage={}, model="m", text=""),
               say('{"lines": [{"n": 1, "verdict": "not_met", "evidence": "no a.txt"}]}'))
    v = review.review_forked("make a.txt", ["a.txt exists"], [], "done", driver=d, history=HISTORY,
                             schemas=[], finish_id="f1", ctx=ctx)
    assert v.lines[0]["verdict"] == "not_met" and not (work / "a.txt").exists()
    assert "Refused" in d.seen[1][0][-1]["content"]


def test_a_history_without_that_finish_cannot_fork(tmp_path):
    ctx, _ = _ctx(tmp_path)
    assert review.review_forked("x", ["l"], [], "a", driver=Driver(), history=HISTORY[:2], schemas=[],
                                finish_id="f1", ctx=ctx) is None


def test_the_brief_lets_only_the_logged_answers_of_the_person_count(tmp_path):
    ctx, _ = _ctx(tmp_path)

    def brief():
        d = Driver(say('{"lines": [{"n": 1, "verdict": "met", "evidence": "asked"}]}'))
        review.review_forked("ask me", ["asks Markdown or CSV"], [], "done", driver=d, history=HISTORY,
                             schemas=[], finish_id="f1", ctx=ctx)
        return d.seen[0][0][3]["content"]
    before = brief()
    assert "nor earlier tool results. Check each line" in before and "exception" not in before
    ctx.session.append("tool", name="ask_user", args={"question": "Markdown or CSV?"}, ok=True,
                       content="The person answered: CSV")
    after = brief()
    assert 'The agent asked: "Markdown or CSV?"; the person answered: "CSV"' in after
    assert f"nor earlier tool results.{review.FORK_ASKED} Check each line" in after
