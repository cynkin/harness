"""ask_user with options (a multiple-choice question), on every surface."""
from types import SimpleNamespace as NS

from cuse.tools import core


def run(args, ask):
    return core.ask_user(args, NS(state={"ask_user": ask}))


def test_options_reach_a_surface_that_takes_them_and_a_number_becomes_the_words():
    seen = {}

    def ask(q, options=None, multi=False):
        seen.update(q=q, options=options, multi=multi)
        return "2"
    r = run({"question": "Which size?", "options": ["Small", "Large"]}, ask)
    assert seen == {"q": "Which size?", "options": ["Small", "Large"], "multi": False}
    assert r.text == "The person answered: Large"


def test_several_picks_and_own_words():
    ask = lambda q, options=None, multi=False: "1, 3"   # noqa: E731
    assert run({"question": "q", "options": ["a", "b", "c"], "multi": True}, ask).text.endswith("a, c")
    own = lambda q, options=None, multi=False: "neither, use blue"   # noqa: E731
    assert run({"question": "q", "options": ["a", "b"]}, own).text.endswith("neither, use blue")


def test_a_text_only_surface_gets_numbered_lines():
    got = []
    r = run({"question": "Pick", "options": ["x", "y"]}, lambda q: got.append(q) or "1")
    assert "1. x" in got[0] and "2. y" in got[0] and r.text.endswith("x")


def test_option_counts_are_checked():
    ask = lambda q, **k: "1"   # noqa: E731
    assert not run({"question": "q", "options": ["only"]}, ask).ok
    assert not run({"question": "q", "options": list("abcdefg")}, ask).ok
