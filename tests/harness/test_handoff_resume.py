"""Hand-off and resume (docs/designs/free-mode.md, "Step 4"): after the person answers, the run is
told where its browser tab is now; a hidden tab nobody can see is said to be so."""
from types import SimpleNamespace as NS

from cuse.tools import core


class Tab:
    def __init__(self, url="http://127.0.0.1:8000/after", title="Signed in", visible=True, fail=False):
        self.url, self.title, self.visible, self.fail = url, title, visible, fail

    def run(self, fn, arg=None):
        if self.fail:
            raise RuntimeError("tab gone")
        return {"href": self.url, "title": self.title}[fn]


def ask_with(state):
    seen = {}

    def ask(q):
        seen["q"] = q
        return "done"
    out = core.ask_user({"question": "Please solve the check, then say done."}, NS(state={"ask_user": ask, **state}))
    return out, seen["q"]


def test_an_answer_with_a_tab_says_where_the_tab_is_now():
    out, q = ask_with({"browser": Tab()})
    assert out.text.startswith("The person answered: done")
    assert "http://127.0.0.1:8000/after" in out.text and "Signed in" in out.text
    assert "read it again" in out.text
    assert core.UNREACHABLE not in q          # a visible tab: nothing added to the question


def test_no_tab_leaves_the_result_as_before():
    out, q = ask_with({})
    assert out.text == "The person answered: done"
    assert q == "Please solve the check, then say done."


def test_a_hidden_tab_with_no_pane_is_said_to_the_person():
    _, q = ask_with({"browser": Tab(visible=False)})
    assert q.endswith(core.UNREACHABLE)


def test_a_hidden_tab_the_app_pane_shows_adds_nothing():
    _, q = ask_with({"browser": Tab(visible=False), "pane_box": {}})
    assert core.UNREACHABLE not in q


def test_a_tab_that_cannot_be_read_does_not_break_the_answer():
    out, _ = ask_with({"browser": Tab(fail=True)})
    assert out.text == "The person answered: done"
