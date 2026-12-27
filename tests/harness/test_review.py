"""The reviewer and the finish it judges (docs/designs/verification.md, "Done when")."""
import itertools
import json
from pathlib import Path

import pytest

from cuse import loop, review
from cuse.config import Config
from cuse.session import Session
from cuse.types import Decision, Reply, ToolCall, ToolResult, Usage

GOAL = "Add up the amounts in data.csv and write the total to total.txt. Do not change data.csv."
MARK = "TRANSCRIPT-ONLY-7731"          # text that exists only in the driver's side of the run
_ids = itertools.count()


def reply(*calls, content=""):
    tool_calls = [ToolCall(f"c{next(_ids)}", name, args) for name, args in calls]
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = [{"id": c.id, "type": "function",
                                  "function": {"name": c.name, "arguments": json.dumps(c.args)}} for c in tool_calls]
    return Reply(content, tool_calls, Usage(prompt=10, completion=5), message, "fake")


class Scripted:
    """A model: each item is a Reply or a function of the messages that returns one."""

    def __init__(self, *script):
        self.script, self.seen = list(script), []

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None, **kw):
        self.seen.append([dict(m) for m in messages])
        item = self.script.pop(0)
        return item(messages) if callable(item) else item


class Helper:
    def __init__(self, entry):
        self.entry, self.calls = entry, 0

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None, **kw):
        self.calls += 1
        return Reply(json.dumps(self.entry), [], Usage(), {"role": "assistant"}, "helper")


class Checker:
    def __init__(self):
        self.asked = 0

    def yes_no(self, question, facts):
        self.asked += 1
        return True, 0.9, ""


class Gate:
    def check(self, tool, args, ctx):
        return Decision("allow", "", "")


ENTRY = {"lines": ["total.txt holds the sum of the amounts in data.csv", "data.csv is not changed"],
         "unchanged": ["data.csv"], "exists": [], "outputs": [{"path": "total.txt", "format": "number"}]}
PLAN = ("update_plan", {"steps": [{"text": "add up", "status": "in_progress"}]})


def write(text):
    return ("write_file", {"path": "total.txt", "content": text})


def finish(answer):
    return ("finish", {"status": "done", "answer": answer, "evidence": f"I added the column ({MARK})"})


def recomputing_reviewer():
    """A reviewer that reads the source and the output and does the sum itself, as the prompt asks:
    it never takes the number from the answer."""
    def ask(messages):
        return reply(("read_file", {"path": "data.csv", "offset": 0, "limit": 0}),
                     ("read_file", {"path": "total.txt", "offset": 0, "limit": 0}))

    def judge(messages):
        source, output = [m["content"] for m in messages if m.get("role") == "tool"][-2:]
        amounts = [int(x) for x in __import__("re").findall(r"\|\s*\w+,(\d+)", source)]
        written = int(__import__("re").search(r"\|\s*(\d+)", output).group(1))
        ok = sum(amounts) == written
        return reply(("verdict", {"lines": [
            {"n": 1, "verdict": "met" if ok else "not_met",
             "evidence": f"recomputed {sum(amounts)} from data.csv; total.txt holds {written}"},
            {"n": 2, "verdict": "met", "evidence": "data.csv reads as before"}]}))
    return ask, judge


@pytest.fixture
def work(tmp_path):
    w = tmp_path / "work"
    w.mkdir()
    (w / "data.csv").write_text("name,amount\na,10\nb,20\nc,12\n", encoding="utf-8")
    return w


def go(tmp_path, work, driver_script, reviewer_script, entry=ENTRY):
    config = Config(root=tmp_path)
    driver, rev, helper, checker = Scripted(*driver_script), Scripted(*reviewer_script), Helper(entry), Checker()
    out = loop.run(GOAL, config=config, driver=driver, gate=Gate(), checker=checker, helper=helper,
                   reviewer=rev, toolsets=["files"], workdir=work, memory=False, extra="")
    session = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    return out, driver, rev, helper, checker, session


def tool_texts(session):
    return [e["content"] for e in session.events() if e["type"] == "tool"]


def test_the_reviewers_first_message_holds_nothing_of_the_transcript(tmp_path, work):
    ask, judge = recomputing_reviewer()
    out, driver, rev, helper, checker, s = go(
        tmp_path, work,
        [reply(PLAN, content=f"thinking {MARK}"), reply(("note", {"text": f"note {MARK}"})),
         reply(write("42")), reply(finish("The total is 42."))],
        [ask, judge])
    assert out.status == "done" and out.verified == "yes"
    first = rev.seen[0]
    assert [m["role"] for m in first] == ["system", "user"]
    briefing = "\n".join(m["content"] for m in first)
    assert MARK not in briefing                         # not the reasoning, the note or the evidence
    assert "update_plan" not in briefing and "add up" not in briefing   # nor the plan
    assert GOAL in briefing and "total.txt holds the sum" in briefing and "The total is 42." in briefing
    assert str(work / "total.txt") in briefing          # the files the run wrote
    assert checker.asked == 0                           # the reviewer replaced the cheap check
    assert helper.calls == 1
    # the driver was shown the acceptance list before its first step
    assert "total.txt holds the sum" in json.dumps(driver.seen[0])
    assert json.loads((s.dir / "acceptance.json").read_text(encoding="utf-8"))["turns"][0]["lines"] == ENTRY["lines"]


def test_a_planted_wrong_number_is_caught_by_recomputation_and_two_rounds_end_doubted(tmp_path, work):
    ask1, judge1 = recomputing_reviewer()
    ask2, judge2 = recomputing_reviewer()
    out, driver, rev, helper, checker, s = go(
        tmp_path, work,
        [reply(PLAN), reply(write("41")), reply(finish("The total is 42.")),     # the answer claims 42
         reply(write("43")), reply(finish("The total is 42."))],
        [ask1, judge1, ask2, judge2])
    refused = [t for t in tool_texts(s) if t.startswith("Not finished")]
    assert len(refused) == 1 and "recomputed 42 from data.csv; total.txt holds 41" in refused[0]
    assert out.status == "doubted"
    assert "total.txt holds 43" in out.verified and out.verified.startswith("doubted: ")
    end = [e for e in s.events() if e["type"] == "end"][-1]
    assert end["status"] == "doubted"


def test_a_fixed_result_passes_on_the_second_round(tmp_path, work):
    ask1, judge1 = recomputing_reviewer()
    ask2, judge2 = recomputing_reviewer()
    out, *_ = go(tmp_path, work,
                 [reply(PLAN), reply(write("41")), reply(finish("41")), reply(write("42")), reply(finish("42"))],
                 [ask1, judge1, ask2, judge2])
    assert (out.status, out.verified) == ("done", "yes")


def test_a_changed_do_not_modify_file_refuses_the_finish_without_a_model_call(tmp_path, work):
    out, driver, rev, helper, checker, s = go(
        tmp_path, work,
        [reply(PLAN), reply(("write_file", {"path": "data.csv", "content": "name,amount\na,1\n"})),
         reply(write("1")), reply(finish("The total is 1.")),
         reply(finish("The total is 1."))],
        [])
    refused = [t for t in tool_texts(s) if t.startswith("Not finished")]
    assert len(refused) == 1 and "data.csv was changed" in refused[0]
    assert rev.seen == [] and checker.asked == 0         # no model judged it
    assert out.status == "doubted"


def test_an_output_that_does_not_parse_is_refused_by_code(tmp_path, work):
    out, driver, rev, helper, checker, s = go(
        tmp_path, work, [reply(PLAN), reply(write("forty-two")), reply(finish("forty-two")),
                         reply(finish("forty-two"))], [])
    assert any("does not hold a single number" in t for t in tool_texts(s))
    assert rev.seen == [] and out.status == "doubted"


def test_a_plain_reading_answer_keeps_the_one_cheap_check(tmp_path, work):
    entry = {"lines": ["the answer names the column headers of data.csv"], "unchanged": [], "exists": [], "outputs": []}
    out, driver, rev, helper, checker, s = go(
        tmp_path, work, [reply(PLAN), reply(("read_file", {"path": "data.csv", "offset": 0, "limit": 0})),
                         reply(finish("name and amount"))], [], entry=entry)
    assert out.status == "done" and rev.seen == [] and checker.asked == 1


def test_an_unreachable_reviewer_falls_back_to_the_cheap_check(tmp_path, work):
    from cuse.llm import ProviderError

    def down(messages):
        raise ProviderError("down")
    out, driver, rev, helper, checker, s = go(
        tmp_path, work, [reply(PLAN), reply(write("42")), reply(finish("42"))], [down])
    assert out.status == "done" and checker.asked == 1


def test_the_reviewer_cannot_write_and_its_tools_only_read(tmp_path, work):
    def tries(messages):
        return reply(("write_file", {"path": "total.txt", "content": "999"}))

    def gives_up(messages):
        assert "No tool 'write_file'" in messages[-1]["content"]
        return reply(("verdict", {"lines": [{"n": 1, "verdict": "met", "evidence": "read it"},
                                            {"n": 2, "verdict": "met", "evidence": "same"}]}))
    out, *_ = go(tmp_path, work, [reply(PLAN), reply(write("42")), reply(finish("42"))], [tries, gives_up])
    assert (work / "total.txt").read_text(encoding="utf-8") == "42"
    assert out.status == "done"


def test_the_reviewers_tool_list(tmp_path, work):
    from cuse.types import Context
    config = Config(root=tmp_path)
    ctx = Context(goal="g", session=Session.new("g", root=tmp_path / "s", workdir=work), workdir=work, config=config)
    tools = review.tools_for(ctx)
    off = tools["run_check"].run({"command": "dir"}, ctx)
    assert not off.ok and "not available" in off.text    # the sandbox is off: no command at all
    assert {"read_file", "list_dir", "find_files", "search_text"} <= set(tools)
    assert all(t.effect == "read" for t in tools.values())
    config.sandbox = {"shell": "on"}
    on = review.tools_for(ctx)
    assert "not available" not in on["run_check"].description
    assert list(on) == list(tools)                       # same names, same order: the cache prefix holds
    from cuse.tools import registry
    schema = lambda ts: json.dumps(registry.schemas(list(ts.values())), sort_keys=True)
    assert schema(on) == schema(tools)                   # and the same bytes: only a call says "not available"
    ctx.state["surface_read"] = lambda: "page"
    assert schema(review.tools_for(ctx)) == schema(tools)


def test_a_missing_verdict_line_is_cannot_tell():
    lines = review._parse({"lines": [{"n": 1, "verdict": "met", "evidence": "x"}]}, ["a", "b"])
    assert [v["verdict"] for v in lines] == ["met", "cannot_tell"]


def test_the_briefing_holds_the_questions_to_the_person_and_still_no_transcript(tmp_path, work):
    """Widened on purpose: a fifth thing, from cuse's log, that no file can show."""
    ask, judge = recomputing_reviewer()
    rev = Scripted(ask, judge)
    driver = Scripted(reply(PLAN, content=f"thinking {MARK}"),
                      reply(("ask_user", {"question": "Markdown or CSV?", "options": ["Markdown", "CSV"], "multi": False})),
                      reply(("ask_user", {"question": "Password?", "options": [], "multi": False})),
                      reply(("note", {"text": f"note {MARK}"})), reply(write("42")), reply(finish("The total is 42.")))
    out = loop.run(GOAL, config=Config(root=tmp_path), driver=driver, gate=Gate(), checker=Checker(), helper=Helper(ENTRY),
                   reviewer=rev, toolsets=["files"], workdir=work, memory=False, extra="",
                   state={"ask_user": lambda q, **k: "CSV" if k else "Hunter2!"})
    assert out.status == "done"
    briefing = "\n".join(m["content"] for m in rev.seen[0])
    assert '1. The agent asked: "Markdown or CSV?"; choices offered: "Markdown / CSV"; the person answered: "CSV"' in briefing
    assert "(a secret, not shown)" in briefing and "Hunter2" not in briefing
    assert MARK not in briefing and "update_plan" not in briefing and "add up" not in briefing


def test_the_briefing_without_a_question_is_what_it_was():
    said = dict(workdir="W", background="old")
    before = ("The person's request:\nr\n\nAn earlier request of the same conversation, already handled (background only):\nold\n"
              "\nWorking folder: W\n\nThe acceptance list (made from the request alone, before the work started):\n1. l\n\n"
              "Files the run wrote or changed:\n(none)\n\nThe agent's answer:\na\n")
    assert review.first_message("r", ["l"], [], "a", **said) == before
    assert review.first_message("r", ["l"], [], "a", asked="ASKED {x}", **said) == before.replace(
        "old\n\nWorking", "old\n\nASKED {x}\n\nWorking")
