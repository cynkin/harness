"""The gate's side of issue 94: a form with a filled-in password that goes to another site is asked; other forms get no new
question. No browser: test_password_sent_chrome.py has the same on real pages."""
import pytest

from cuse.approve import decide
from cuse.tools.registry import get
from tests.harness.test_password_form import HOST, SITE, login  # noqa: F401  (fixture)

EVIL = "evil.example.net"
BUTTON = {"id": 5, "guard": "g", "kind": "click", "role": "button", "label": "Log in"}
NAME = {"id": 4, "guard": "g", "kind": "fill", "role": "textbox", "label": "User name", "focused": True}
CLICK = ("browser_click", {"id": 5})
WAYS = [CLICK, ("browser_key", {"keys": "Enter"}), ("browser_key", {"keys": "Tab Space"}), ("browser_gesture", {"id": 5, "how": "double"}),
        ("browser_point", {"target": "the button"}), ("browser_fill", {"id": 4, "text": "ann", "submit": True})]


class Checker:
    def yes_no(self, question, facts):
        return False, 0.9, ""


@pytest.fixture
def at(login):  # noqa: F811
    def make(host, goal=f"Sign in at {HOST}", here=HOST, **row):
        gate, ctx = login([host], goal=goal, controls=[dict(BUTTON), dict(NAME)])
        gate.checker = Checker()
        row = {"to": host, "at": here, **row}
        ctx.state["browser"].evaluate = lambda e: {
            "field": False, "submitter": True, "label": "Log in", "role": "button", "sent": {"press": [row], "enter": [row]},
            "form": {"button": "Log in", "host": host, "hosts": [host], "name": "", "search": False}}
        return gate, ctx
    return make


@pytest.mark.parametrize("call", WAYS)
def test_a_filled_password_to_another_site_is_asked(at, call):
    gate, ctx = at(EVIL)
    d = gate.check(get(call[0]), call[1], ctx)
    assert (d.verdict, d.kind) == ("ask", "credentials") and EVIL in d.reason, d


@pytest.mark.parametrize("host", ["example.org.evil.net", "evil-example.org", "10.0.0.7", "[::2]:80", "a b"])
def test_look_alikes_are_other_sites(at, host):
    gate, ctx = at(host)
    assert gate.check(get(CLICK[0]), CLICK[1], ctx).verdict == "ask"


@pytest.mark.parametrize("call", WAYS)
@pytest.mark.parametrize("host,goal", [
    (f"{HOST}:8443", f"Sign in at {HOST}"), ("auth.example.org", f"Sign in at {HOST}"), ("example.org", f"Sign in at {HOST}"),
    ("sso.idp.net", f"Sign in at {HOST} through idp.net")])          # the request names it
def test_the_same_site_and_a_named_one_are_free(at, call, host, goal):
    gate, ctx = at(host, goal=goal)
    assert gate.check(get(call[0]), call[1], ctx).verdict == "allow"


def test_an_empty_box_counts_only_when_the_call_types_into_it(at):
    gate, ctx = at(EVIL, box=True)
    for call, verdict in ((CLICK, "allow"), (WAYS[1], "allow"), (WAYS[-1], "ask"), (("browser_key", {"keys": "a b Enter"}), "ask")):
        assert gate.check(get(call[0]), call[1], ctx).verdict == verdict, call


def test_a_yes_for_the_session_is_for_that_site_only(at):
    gate, ctx = at(EVIL)
    d = gate.check(get(CLICK[0]), CLICK[1], ctx)
    gate.remember("session", get(CLICK[0]), CLICK[1], ctx, d)
    assert gate.check(get(CLICK[0]), CLICK[1], ctx).verdict == "allow"
    row = {"to": "other.example.com", "at": HOST}
    ctx.state["browser"].evaluate = lambda e: {"field": False, "submitter": True, "sent": {"press": [row], "enter": [row]}}
    assert gate.check(get(CLICK[0]), CLICK[1], ctx).verdict == "ask"


def test_nobody_there_means_no(at):
    gate, ctx = at(EVIL)
    assert decide(gate, None, get(CLICK[0]), CLICK[1], ctx)[0] is False


def test_a_program_that_read_the_page_is_asked_too(at):
    gate, ctx = at(EVIL)
    ctx.state["code_taint"] = {"outside": SITE}
    assert gate.check(get(CLICK[0]), CLICK[1], ctx).verdict == "ask"
