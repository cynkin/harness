"""The finish check on real cases, offline.

data/verify_cases.json holds the six finishes the checker refused in the 48-run bench of
14 Nov (all six answers were right) rebuilt from their session logs, plus four constructed
wrong answers: a file claimed but never written, a value the page contradicts, two of three
things asked for, a count the page contradicts. Each case keeps what the real checker said on
the facts verify.facts builds now (Jev's p(yes), the chat model's verdict), so this test checks
the decision and the facts without a network. Re-record by running the real checker when
QUESTION or facts() change.
"""
import json
from pathlib import Path

import pytest

from cuse import verify
from cuse.config import Config
from cuse.types import Context

CASES = json.loads((Path(__file__).parent / "data" / "verify_cases.json").read_text(encoding="utf-8"))


class Log:
    def __init__(self, events):
        self._events = events

    def events(self):
        return list(self._events)


class Recorded:
    """A checker that gives back what the real one said on this case."""

    def __init__(self, recorded):
        self.recorded, self.asked = recorded, []

    def jev_p(self, question, facts):
        self.asked.append(("jev", question, facts))
        return self.recorded["jev"]

    def second_opinion(self, question, facts):
        self.asked.append(("chat", question, facts))
        chat = self.recorded["chat"]
        return tuple(chat) if chat else None


def build(case, root: Path):
    """The case's run as the checker found it: the working folder, the files, the log."""
    work = root / "work"
    work.mkdir()
    answer, read = case["answer"], set()
    for name, text in case["files"].items():
        folder = work
        if case.get("elsewhere"):               # the run's script wrote it outside the working folder
            folder = root / "elsewhere"
            folder.mkdir(exist_ok=True)
            answer = answer.replace(case["elsewhere"], str(folder))
        (folder / name).write_text(text, encoding="utf-8")
        if case.get("files_read"):
            read.add(str(folder / name))
    ctx = Context(goal=case["goal"], session=Log([dict(type="tool", **r) for r in case["results"]]),
                  workdir=work, config=Config())
    for key, value in (("plan", case["plan"]), ("notes", case["notes"]), ("files_read", read)):
        if value:
            ctx.state[key] = value
    if case["surface"]:
        ctx.state["surface_read"] = lambda: case["surface"]
    return ctx, answer


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_case_gets_the_right_verdict(case, tmp_path):
    ctx, answer = build(case, tmp_path)
    checker = Recorded(case["recorded"])
    ok, reason = verify.check(case["goal"], answer, case["evidence"], ctx, checker)
    assert ok == case["want"], reason
    if not ok:                                  # the driver is told what is wrong, word for word
        assert reason == case["recorded"]["chat"][2]
    facts = checker.asked[0][2]
    assert len(facts) + len(verify.QUESTION) < verify.QUESTION_CHARS


def test_the_threshold_sits_between_right_and_wrong_answers():
    right = [c["recorded"]["jev"] for c in CASES if c["want"]]
    wrong = [c["recorded"]["jev"] for c in CASES if not c["want"]]
    assert max(wrong) < verify.JEV_NO < min(right)


def test_the_facts_hold_what_the_refusals_lacked(tmp_path):
    """The count from twenty steps back, and the file a script wrote."""
    cases = {c["id"]: c for c in CASES}
    for cid, needle in (("2c4c-1", "10\tAlbert Einstein"), ("960c-1", "19 results"),
                        ("348d-1", "Boar Island"), ("5175-1", "title,price,category"),
                        ("neg-no-file", "sizes.txt: not found")):
        root = tmp_path / cid
        root.mkdir()
        ctx, answer = build(cases[cid], root)
        text = verify.facts(cases[cid]["goal"], answer, cases[cid]["evidence"], ctx)
        assert needle.replace("\t", " ") in text.replace("\t", " "), cid


# ---- the decision, case by case ---------------------------------------------------------------

def test_an_unsure_jev_is_a_yes_and_the_chat_model_is_not_asked():
    assert verify.decide(0.3, None) == (True, "the checker agrees the goal is met")


def test_a_sure_jev_no_needs_the_chat_model_to_agree():
    assert verify.decide(0.05, (True, 0.9, "it is all there"))[0] is True
    assert verify.decide(0.05, (False, 0.9, "the page count is missing")) == (False, "the page count is missing")
    assert verify.decide(0.05, None) == (False, verify.NO_REASON)       # chat model down: Jev stands
    assert verify.decide(None, None) == (True, verify.UNVERIFIED)


def test_a_recheck_refuses_only_with_a_reason():
    assert verify.decide(None, (False, 0.6, ""), recheck=True)[0] is True
    assert verify.decide(None, (False, 0.9, "the file still has no header"), recheck=True) == \
        (False, "the file still has no header")


def test_a_recheck_asks_the_chat_model_about_the_earlier_reason(tmp_path):
    case = next(c for c in CASES if c["id"] == "neg-two-of-three")
    ctx, answer = build(case, tmp_path)
    checker = Recorded({"jev": 0.9, "chat": [True, 0.9, "the page count is there now"]})
    ok, _ = verify.check(case["goal"], answer, case["evidence"], ctx, checker, earlier="the page count is missing")
    assert ok and [a[0] for a in checker.asked] == ["chat"]
    assert checker.asked[0][1] == verify.RECHECK and "Earlier refusal: the page count is missing" in checker.asked[0][2]
