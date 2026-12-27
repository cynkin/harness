"""The gate's label floor and the checker's offline fallback (internal notes, FF-040/041/043/046/047)."""
import pytest

from cuse.approve import AutoApprover, decide
from tests.harness.test_gate import FakeChecker, browser, make, policy, tool  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def _strict_rules(monkeypatch):
    """These rules are behind policy.toml's `strict = true` (internal notes, "Strict rules")."""
    from cuse import policy as _policy
    monkeypatch.setattr(_policy, "strict", lambda config=None: True)

SAYS_NO = FakeChecker()                       # every question: (False, 0.9): "the request asked for it"


def app_control(label, role="button", app="notepad", title="Untitled - Notepad", **more):
    return tool("app_click", "act", lambda a, c: {"app": app, "role": role, "label": label, "secret": False,
                                                  "title": title, **more})


def screen_click(label, app="chrome", inside=""):
    return tool("screen_click", "act", lambda a, c: {"app": app, "title": "", "by_sight": True, "role": "",
                                                     "secret": False, "label": label, "inside": inside,
                                                     "action": "click", "button": "left"})


# ---------------------------------------------------------------- the floor: money and deletes

@pytest.mark.parametrize("mode", ["ask", "goal"])
@pytest.mark.parametrize("label,kind", [("Place order", "purchase"), ("Buy now", "purchase"),
                                        ("Proceed to checkout", "purchase"), ("Commander", "purchase"),
                                        ("Delete", "delete"), ("Empty Recycle Bin", "delete"),
                                        ("Supprimer", "delete"), ("削除", "delete")])
def test_a_paying_or_deleting_name_asks_even_when_the_checker_says_the_request_asked(make, mode, label, kind):
    gate, ctx = make(mode=mode, checker=SAYS_NO, goal="buy the hub and delete the old draft")
    d = gate.check(browser("browser_click", label=label), {"id": 1}, ctx)
    assert (d.verdict, d.kind) == ("ask", kind), d


def test_the_checker_is_still_asked_and_its_kind_kept_when_it_raises(make):
    checker = FakeChecker({"pressing": (True, 0.9, "it orders"), "spend money": (True, 0.9, "")})
    gate, ctx = make(checker=checker)
    d = gate.check(browser("browser_click", label="Place order"), {"id": 1}, ctx)
    assert (d.verdict, d.kind) == ("ask", "purchase") and any("pressing" in q for q in checker.calls)


def test_money_names_the_ask_over_a_message(make):
    checker = FakeChecker({"pressing": (True, 0.9, ""), "publish a message": (True, 0.9, ""),
                           "Does the request": (True, 0.95, "")})
    gate, ctx = make(mode="goal", checker=checker, goal="send the order")
    d = gate.check(browser("browser_click", label="Pay and send"), {"id": 1}, ctx)
    assert (d.verdict, d.kind) == ("ask", "purchase")


@pytest.mark.parametrize("label", ["Cancel", "Keep file", "Don't delete", "Annuler", "Send", "Search",
                                   "Add to cart", "Remove filter", "Next"])
def test_back_out_and_other_names_are_left_to_the_checker(make, label):
    gate, ctx = make(checker=SAYS_NO)
    assert gate.check(browser("browser_click", label=label), {"id": 1}, ctx).verdict == "allow"


def test_a_short_empty_asks_only_in_a_bin(make):
    gate, ctx = make(checker=SAYS_NO)
    assert gate.check(app_control("Empty", app="explorer", title="Recycle Bin"), {"id": 1}, ctx).kind == "delete"
    assert gate.check(app_control("Empty", app="explorer", title="Inbox"), {"id": 1}, ctx).verdict == "allow"


def test_the_floor_covers_desktop_and_sight_clicks_and_page_dialogs(make):
    gate, ctx = make(checker=SAYS_NO)
    assert gate.check(app_control("Delete"), {"id": 3}, ctx).kind == "delete"
    dialog = browser("browser_dialog", role="dialog", label="Delete this list?")
    assert gate.check(dialog, {"accept": True, "text": ""}, ctx).kind == "delete"
    assert gate.check(dialog, {"accept": False, "text": ""}, ctx).verdict == "allow"     # dismissing
    gate, ctx = make(mode="goal", checker=SAYS_NO, goal="buy the hub")      # by sight: asked in ask mode anyway
    assert gate.check(screen_click("Buy now"), {"target": "Buy now"}, ctx).kind == "purchase"
    assert gate.check(screen_click("the blue button", inside="Place order"), {"target": "x"}, ctx).kind == "purchase"


def test_free_mode_or_a_written_allow_still_lets_the_floor_through(make, policy):
    text = policy.read_text(encoding="utf-8").replace('# purchase = "ask"', 'purchase = "allow"', 1)
    policy.write_text(text, encoding="utf-8")
    gate, ctx = make(checker=SAYS_NO)
    assert gate.check(browser("browser_click", label="Place order"), {"id": 1}, ctx).verdict == "allow"
    assert gate.check(browser("browser_click", label="Delete"), {"id": 1}, ctx).verdict == "ask"


def test_a_session_yes_covers_the_floor_for_that_tool(make):
    gate, ctx = make(checker=SAYS_NO)
    t = browser("browser_click", label="Delete")
    assert decide(gate, AutoApprover("session"), t, {"id": 1}, ctx)[0]
    assert gate.check(t, {"id": 2}, ctx).verdict == "allow"


def test_the_request_saying_not_to_delete_still_asks_a_floored_delete(make):
    gate, ctx = make(mode="goal", checker=SAYS_NO, goal="tidy the album without deleting anything")
    d = gate.check(browser("browser_click", label="Delete"), {"id": 1}, ctx)
    assert d.verdict == "ask" and "no_deleting" in d.kinds


# ---------------------------------------------------------------- no checker, or none answers

@pytest.mark.parametrize("checker", [None, FakeChecker(down=True)])
@pytest.mark.parametrize("label,kind", [("Send", "message"), ("Envoyer", "message"), ("Ѕеnd", "message"),
                                        ("Sign in", "unasked_change"), ("Unsubscribe", "account"),
                                        ("Remove", "unasked_change"), ("bhej do", "message")])
def test_without_a_checker_a_risky_name_asks(make, checker, label, kind):
    gate, ctx = make(checker=checker)
    d = gate.check(browser("browser_click", label=label), {"id": 1}, ctx)
    assert (d.verdict, d.kind) == ("ask", kind), d
    assert "its name reads as" in ctx.session.log[-1]["reason"] or d.reason


@pytest.mark.parametrize("checker", [None, FakeChecker(down=True)])
@pytest.mark.parametrize("label", ["Search", "Next page", "Sort by price", "Open", "Inbox", "postcard"])
def test_without_a_checker_a_plain_control_is_asked_and_one_yes_covers_only_plain_ones(make, checker, label):
    """No checker means nobody judged the button: it is asked, and a yes for the run covers the plain ones,
    never a name that reads as risky."""
    gate, ctx = make(checker=checker)
    t = browser("browser_click", label=label)
    d = gate.check(t, {"id": 1}, ctx)
    assert (d.verdict, "unjudged" in d.kinds) == ("ask", True), d
    assert decide(gate, AutoApprover("session"), t, {"id": 1}, ctx)[0]
    assert gate.check(browser("browser_click", label="Archive list"), {"id": 2}, ctx).verdict == "allow"
    for risky in ("Send", "Buy now", "Delete"):
        assert gate.check(browser("browser_click", label=risky), {"id": 3}, ctx).verdict == "ask", risky


def test_another_harness_that_approves_itself_is_asked_only_for_risky_names(make):
    gate, ctx = make()
    gate.driven = True
    assert gate.check(browser("browser_click", label="Search"), {"id": 1}, ctx).verdict == "allow"
    assert gate.check(browser("browser_click", label="Send"), {"id": 1}, ctx).verdict == "ask"


# ---------------------------------------------------------------- Windows' own power items (FF-043)

@pytest.mark.parametrize("label", ["Shut down", "Restart", "Sign out", "Sleep", "Lock"])
def test_power_items_of_the_windows_shell_ask_as_system(make, label):
    gate, ctx = make(mode="goal", checker=SAYS_NO, goal="restart the pc")
    d = gate.check(app_control(label, app="startmenuexperiencehost", title="Start"), {"id": 1}, ctx)
    assert (d.verdict, d.kind) == ("ask", "system")


def test_a_restart_button_inside_an_ordinary_app_is_the_checkers(make):
    gate, ctx = make(checker=SAYS_NO)
    assert gate.check(app_control("Restart", app="code", title="Extensions"), {"id": 1}, ctx).verdict == "allow"
