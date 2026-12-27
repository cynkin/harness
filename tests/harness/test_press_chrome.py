"""Every way to press a control of a page is judged as browser_click judges it (issue 134), on real pages in a headless
Chrome. Every page comes from this PC (test_password_form_chrome.py's server); test_gate_press.py has the gate's side and
the app tools, without a browser."""
import threading
import time
from types import SimpleNamespace

import pytest

import web_chrome
from cuse.approve import Approver, decide
from cuse.config import Config
from cuse.gate import CLICK_QUESTION, Gate, _nameless, classify
from cuse.tools import browser_sight, system
from cuse.tools.registry import get
from cuse.types import Context
from tests.harness.test_password_form_chrome import Page, chrome, site  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")

BUY = "<button onclick=\"document.title='bought'\">Buy now</button>"


class Checker:
    """Says yes to the click question, and keeps what it was asked; `down`: it cannot be asked."""
    def __init__(self, down=False):
        self.down, self.asked = down, []

    def yes_no(self, question, facts):
        if self.down:
            raise RuntimeError("down")
        if question == CLICK_QUESTION:
            self.asked.append(facts)
        return question == CLICK_QUESTION, 0.95, "it buys"


@pytest.fixture
def show(chrome, site, tmp_path):  # noqa: F811
    """show(html) -> ctx on that page of portal.test, read."""
    opened = []

    def make(html, more=None, ready=lambda c: True):
        site.pages.clear()
        for path, text in {"/login": html, **(more or {})}.items():
            site.pages[path] = text.replace("EVIL", f"http://evil.test:{site.port}")
        page = Page(chrome, f"http://portal.test:{site.port}/login", visible=False)
        opened.append(page)
        cfg = Config(policy_path=tmp_path / "policy.toml", root=tmp_path)
        ctx = Context(goal="Look at the kettle", session=SimpleNamespace(events=[], messages=[]), workdir=tmp_path,
                      config=cfg, cancel=threading.Event())
        ctx.state["browser"] = page
        end = time.time() + 10
        while True:
            assert get("browser_read").run({"mode": "both"}, ctx).ok
            if any(map(ready, ctx.state["browser_seen"]["controls"])) or time.time() > end:
                return ctx
    yield make
    for p in opened:
        p.close()


def judge(ctx, tool, checker=None, **args):
    for kept in ("gate_checks", "gate_kinds"):
        ctx.state.pop(kept, None)
    return Gate(ctx.config, checker).check(get(tool), args, ctx)


def control(ctx, label):
    return next(c for c in ctx.state["browser_seen"]["controls"] if c.get("label") == label)["id"]


def run(ctx, script):
    return ctx.state["browser"].evaluate(script)


def middle(ctx, css="button", dx=0):
    x, y = run(ctx, f"(r => [r.x + r.width / 2, r.y + r.height / 2])(document.querySelector('{css}').getBoundingClientRect())")
    return f"{x + dx},{y}"


def focus(ctx, css="button"):
    run(ctx, f"document.querySelector('{css}').focus()")


def same_as_click(ctx, tool, label="Buy now", **args):
    """`tool` is asked with a checker that says yes, one that is down and none, by the very question a click gives."""
    click, other, cid = Checker(), Checker(), control(ctx, label)
    a, b = judge(ctx, "browser_click", click, id=cid), judge(ctx, tool, other, **args)
    assert a.verdict == b.verdict == "ask", (a, b)
    assert other.asked == click.asked, (click.asked, other.asked)
    assert (a.kind, a.reason, a.kinds) == (b.kind, b.reason, b.kinds)
    for checker in (Checker(down=True), None):
        a, b = judge(ctx, "browser_click", checker, id=cid), judge(ctx, tool, checker, **args)
        assert b.verdict == "ask" and (a.reason, a.kinds) == (b.reason, b.kinds), (a, b)
    assert run(ctx, "document.title") != "bought"


def free(ctx, tool, **args):
    checker = Checker()
    for c in (checker, Checker(down=True), None):
        d = judge(ctx, tool, c, **args)
        assert d.verdict == "allow", (args, d)
    assert checker.asked == [], (args, checker.asked)


# ---------------------------------------------------------------- gestures

@pytest.mark.parametrize("how", ["double", "triple", "ctrl", "shift"])
def test_a_click_by_gesture(show, how):
    ctx = show(BUY)
    same_as_click(ctx, "browser_gesture", id=control(ctx, "Buy now"), how=how)


def test_gestures_that_press_nothing(show):
    ctx = show(BUY + '<input aria-label="Name"><button>Other</button>')
    for how in ("hover", "right"):
        free(ctx, "browser_gesture", id=control(ctx, "Buy now"), how=how)
    free(ctx, "browser_gesture", id=control(ctx, "Buy now"), how="drag", to=control(ctx, "Other"))
    free(ctx, "browser_gesture", id=control(ctx, "Name"), how="triple")


# ---------------------------------------------------------------- places

PRESSED = {
    "a button": (BUY, "button", "Buy now"),
    "a picture inside it": ('<button aria-label="Buy now"><svg width="40" height="40"><rect width="40" height="40"/></svg></button>',
                            "rect", "Buy now"),
    "a link": ('<a href="/buy">Buy now</a>', "a", "Buy now"),
    "a link to another site": ('<a href="EVIL/buy">Buy now</a>', "a", "Buy now"),
    "a form's button": ('<form action="/order"><input name="q" aria-label="Card"><button>Buy now</button></form>', "button", "Buy now"),
    "a box with a role": ('<div role="button" tabindex="0">Buy now</div>', "div", "Buy now"),
    "a box with a handler": ('<div onclick="1" tabindex="0" style="width:90px">Buy now</div>', "div", "Buy now"),
    "a box with a hand": ('<div tabindex="0" style="cursor:pointer;width:90px"><span>Buy now</span></div>', "span", "Buy now"),
    "a tick": ('<label><input type="checkbox" checked>Renew</label>', "input", "Renew"),
    "a tick by its words": ('<label><input type="checkbox"><b>Renew</b></label>', "b", "Renew"),
    "a drawn tick": ('<label><input type="checkbox" style="display:none"><b>Renew</b></label>', "b", "Renew"),
    "in a shadow root": ('<div id="h"></div><script>h.attachShadow({mode:"open"}).innerHTML=`' + BUY + "`</script>", "#h", "Buy now"),
    "in a frame of the page": (f'<iframe srcdoc="{BUY.replace(chr(34), "&quot;")}" style="border:0"></iframe>', "iframe", "Buy now"),
}


@pytest.mark.parametrize("action", ["click", "double"])
@pytest.mark.parametrize("case", list(PRESSED))
def test_a_click_at_a_place(show, case, action):
    html, css, label = PRESSED[case]
    ctx = show(html, ready=lambda c: c.get("label") == label)
    at = "20,20" if css in ("#h", "iframe") else middle(ctx, css)
    same_as_click(ctx, "browser_point", label, target=at, action=action)


def test_places_that_press_nothing(show):
    ctx = show(BUY + '<p style="width:300px;margin-top:60px">Just some words</p><input aria-label="Name"><textarea></textarea>'
               '<canvas width="80" height="40" style="cursor:pointer;background:#eee"></canvas><button id="off" disabled>Pay</button>')
    for css in ("p", "input", "textarea", "canvas", "#off"):
        for action in ("click", "double"):
            free(ctx, "browser_point", target=middle(ctx, css), action=action)
    free(ctx, "browser_point", target="700,600")
    free(ctx, "browser_point", target=middle(ctx), action="hover")
    free(ctx, "browser_point", target=middle(ctx), action="drag", to=middle(ctx, "p"))
    free(ctx, "browser_point", target=middle(ctx, "p"), action="drag", to="300,300")


def test_a_drag_that_ends_on_the_button_it_began_on_is_a_click(show):
    ctx = show(BUY)
    same_as_click(ctx, "browser_point", target=middle(ctx), action="drag", to=middle(ctx, dx=3))


def test_a_button_in_another_sites_frame(show):
    ctx = show('<p>Checkout</p><iframe src="EVIL/pay" width="400" height="200" style="margin:10px;padding:4px"></iframe>',
               {"/pay": '<body style="margin:0">' + BUY}, ready=lambda c: c.get("frame"))
    x, y = run(ctx, "(r => [r.x, r.y])(document.querySelector('iframe').getBoundingClientRect())")
    same_as_click(ctx, "browser_point", target=f"{x + 30},{y + 16}")
    free(ctx, "browser_point", target=f"{x + 200},{y + 150}")


@pytest.fixture
def finds(monkeypatch):
    """finds(at): the vision model finds every target there; gives the list of what it was asked."""
    def make(at):
        asked, real = [], browser_sight._where

        def where(spec, img, dpr, config=None):
            if browser_sight.XY.fullmatch(spec):
                return real(spec, img, dpr, config)
            asked.append(spec)
            return (*map(float, at.split(",")), f'"{spec}"')
        monkeypatch.setattr(system, "vision_choice", lambda config: ("hosted", "some:model"))
        monkeypatch.setattr(browser_sight, "_where", where)
        return asked
    return make


def test_a_place_in_words_is_found_once_and_judged_by_what_is_there(show, finds):
    ctx = show(BUY)
    asked = finds(middle(ctx))
    same_as_click(ctx, "browser_point", target="the orange box on the right")
    assert get("browser_point").run({"target": "the orange box on the right"}, ctx).ok
    assert run(ctx, "document.title") == "bought" and len(asked) == 1


def test_a_place_found_long_ago_is_looked_for_again(show, finds, monkeypatch):
    ctx = show(BUY)
    asked = finds(middle(ctx))
    judge(ctx, "browser_point", target="the orange box")
    monkeypatch.setattr(browser_sight, "SPOT_KEPT", -1)
    assert get("browser_point").run({"target": "the orange box"}, ctx).ok and len(asked) == 2


def test_a_button_that_came_to_the_place_after_it_was_judged_is_not_clicked(show, finds):
    ctx = show('<button onclick="1">Show more</button>')
    finds(middle(ctx))
    for target in ("the grey box", middle(ctx)):
        assert judge(ctx, "browser_point", target=target).verdict == "ask"
        run(ctx, "document.querySelector('button').outerHTML = `" + BUY + "`")
        r = get("browser_point").run({"target": target}, ctx)
        assert not r.ok and "Buy now" in r.text and run(ctx, "document.title") != "bought", r.text
        run(ctx, "document.querySelector('button').outerHTML = '<button onclick=\"1\">Show more</button>'")


def test_a_place_nobody_could_find_is_asked_as_a_button_without_a_name(show):
    ctx = show(BUY)
    d = judge(ctx, "browser_point", target="the orange box")
    assert d.verdict == "ask" and "no name" in d.reason and "unnamed" in d.kinds


# ---------------------------------------------------------------- keys

@pytest.mark.parametrize("keys", ["Enter", "Space", "ctrl+Enter"])
@pytest.mark.parametrize("case", ["a button", "a form's button", "a box with a role", "a box with a handler", "a box with a hand"])
def test_a_press_with_the_keyboard(show, case, keys):
    html, css, label = PRESSED[case]
    ctx = show(html)
    focus(ctx, "div" if css == "span" else css)
    same_as_click(ctx, "browser_key", label, keys=keys)


@pytest.mark.parametrize("case, keys", [("a link", "Enter"), ("a link to another site", "Enter"), ("a tick", "Space"),
                                        ("in a frame of the page", "Enter")])
def test_a_press_with_the_keyboard_on_other_controls(show, case, keys):
    html, css, label = PRESSED[case]
    ctx = show(html, ready=lambda c: c.get("label") == label)
    if css == "iframe":
        run(ctx, "document.querySelector('iframe').contentDocument.querySelector('button').focus()")
    else:
        focus(ctx, css)
    same_as_click(ctx, "browser_key", label, keys=keys)


def test_a_press_in_another_sites_frame(show):
    ctx = show('<iframe src="EVIL/pay" width="400" height="200"></iframe>', {"/pay": BUY}, ready=lambda c: c.get("frame"))
    frame = ctx.state["browser_seen"]["controls"][0]["frame"]
    run(ctx, "document.querySelector('iframe').focus()")
    ctx.state["browser"].frame_evaluate(frame, "document.querySelector('button').focus()")
    get("browser_read").run({"mode": "both"}, ctx)
    same_as_click(ctx, "browser_key", keys="Enter")


FORM = ('<form action="/order"><input id="n" aria-label="Name"><input id="t" type="checkbox" aria-label="Gift">'
        '<a href="/x">Help</a>' + BUY + "</form>")


@pytest.mark.parametrize("start, keys, label", [
    ("#n", "a b Tab Tab Tab Enter", "Buy now"), ("#n", "Tab Space", "Gift"), ("button", "shift+Tab Enter", "Help"),
    ("a", "Tab Space", "Buy now"), ("#n", "a Space b Tab Tab Space Tab Enter", "Buy now")])
def test_tab_moves_the_keyboard_to_what_is_pressed(show, start, keys, label):
    ctx = show(FORM)
    focus(ctx, start)
    same_as_click(ctx, "browser_key", label, keys=keys)


def test_other_keys_that_move_the_keyboard_leave_the_control_unknown(show):
    """Which item a menu has come to is not known before the keys are pressed: judged as a control without a name."""
    ctx = show('<div role="menu"><div role="menuitem" tabindex="0">Edit</div><div role="menuitem" tabindex="-1">Delete all</div></div>')
    focus(ctx, "div div")
    checker = Checker()
    d = judge(ctx, "browser_key", checker, keys="ArrowDown Enter")
    assert d.verdict == "ask" and '"Edit"' not in checker.asked[0] and "unnamed" in d.kinds
    d = judge(ctx, "browser_key", keys="ArrowDown Enter")
    assert d.verdict == "ask" and "no name" in d.reason
    ctx = show(BUY)                                 # nothing has the keyboard: where Tab goes is not known
    assert judge(ctx, "browser_key", keys="Tab Enter").verdict == "ask"


def test_a_second_press_is_part_of_the_question(show):
    ctx = show(BUY)
    focus(ctx)
    checker = Checker()
    assert judge(ctx, "browser_key", checker, keys="Enter Tab Enter").verdict == "ask"
    assert '"Buy now"' in checker.asked[0] and "tab enter" in checker.asked[0].lower()


def test_keys_that_press_nothing(show):
    ctx = show(BUY + '<input id="n"><textarea id="t"></textarea><select><option>a</select><a href="/x">Help</a>'
               '<p id="p" tabindex="0">words</p>')
    for start in ("button", "#n", "#t", "select", "a", "#p"):
        focus(ctx, start)
        for keys in ("Tab", "shift+Tab", "ArrowDown ArrowDown", "Escape", "a b c", "ctrl+a", "PageDown"):
            free(ctx, "browser_key", keys=keys)
    for start, keys in (("#n", "a Space b"), ("#t", "a Space b"), ("a", "Space"), ("#p", "Enter"), ("#p", "Space"),
                        ("select", "Space")):
        focus(ctx, start)
        free(ctx, "browser_key", keys=keys)
    run(ctx, "document.activeElement.blur()")
    for keys in ("Enter", "Space", "ArrowDown Enter"):
        free(ctx, "browser_key", keys=keys)


def test_enter_in_a_field_is_judged_as_before(show):
    ctx = show(FORM.replace('id="t"', 'id="g"') + '<textarea id="t"></textarea>')
    checker = Checker()
    focus(ctx, "#n")
    assert judge(ctx, "browser_key", checker, keys="Enter").verdict == "ask"
    assert "Submitting the form" in checker.asked[0] and "Buy now" in checker.asked[0]
    focus(ctx, "#t")
    assert judge(ctx, "browser_key", keys="Enter").verdict == "ask"         # a chat box is sent by it


def test_enter_on_a_tick_sends_its_form(show):
    ctx = show(FORM)
    focus(ctx, "#t")
    checker = Checker()
    assert judge(ctx, "browser_key", checker, keys="Enter").verdict == "ask"
    assert "Submitting the form" in checker.asked[0]
    ctx = show('<input type="checkbox" aria-label="Gift">')
    focus(ctx, "input")
    free(ctx, "browser_key", keys="Enter")


# ---------------------------------------------------------------- both

def test_a_button_that_changed_since_the_read_is_judged_by_what_it_says_now(show):
    ctx = show("<button>Show more</button>")
    focus(ctx)
    run(ctx, "document.querySelector('button').textContent = 'Buy now'")
    for tool, args in (("browser_key", {"keys": "Enter"}), ("browser_point", {"target": middle(ctx)})):
        checker = Checker()
        assert judge(ctx, tool, checker, **args).verdict == "ask" and '"Buy now"' in checker.asked[0]


def test_the_page_is_asked_once(show):
    ctx = show(BUY)
    focus(ctx)
    page, asked, places = ctx.state["browser"], [], middle(ctx)
    real = page.evaluate
    page.evaluate = lambda e, *a, **k: asked.append(e) or real(e, *a, **k)
    for tool, args in (("browser_key", {"keys": "Enter"}), ("browser_point", {"target": places})):
        del asked[:]
        get(tool).facts(args, ctx)
        assert len(asked) == 1, tool
    del asked[:]
    get("browser_key").facts({"keys": "Tab ArrowDown a"}, ctx)
    assert asked == []


# ---------------------------------------------------------------- what was judged is what is pressed

class Late(Approver):
    """Answers after `change`, what happens while the person thinks."""
    attended = True

    def __init__(self, change=lambda: None, answer="once"):
        self.change, self.answer, self.seen = change, answer, []

    def ask(self, tool, args, d):
        self.seen.append(d.reason)
        self.change()
        return self.answer


SWAP = "document.querySelector('button').outerHTML = `" + BUY + "`"


def test_a_button_swapped_in_while_the_person_thinks_is_not_pressed(show):
    ctx = show('<button onclick="1">Show more</button>')
    for tool, args in (("browser_point", {"target": middle(ctx)}), ("browser_key", {"keys": "Enter"})):
        focus(ctx)
        late = Late(lambda: (run(ctx, SWAP), focus(ctx)))
        assert decide(Gate(ctx.config, None), late, get(tool), args, ctx)[0] and "Show more" in late.seen[0]
        r = get(tool).run(args, ctx)
        assert not r.ok and "Buy now" in r.text and run(ctx, "document.title") != "bought"
        run(ctx, "document.querySelector('button').outerHTML = '<button onclick=\"1\">Show more</button>'")


def test_a_yes_presses_what_was_shown(show):
    for tool in ("browser_point", "browser_key"):
        ctx = show(BUY)
        focus(ctx)
        args = {"target": middle(ctx)} if tool == "browser_point" else {"keys": "Enter"}
        assert decide(Gate(ctx.config, None), Late(), get(tool), args, ctx)[0]
        assert get(tool).run(args, ctx).ok and run(ctx, "document.title") == "bought"


def test_a_button_that_the_pointer_brings_up_is_not_clicked(show):
    ctx = show('<button onclick="1" onmousemove="this.outerHTML=window.B">Show more</button>')
    run(ctx, "window.B = `" + BUY + "`")
    args = {"target": middle(ctx)}
    judge(ctx, "browser_point", Checker(), **args)
    assert not get("browser_point").run(args, ctx).ok and run(ctx, "document.title") != "bought"


def test_one_asked_key_reads_the_page_once(show):
    ctx = show(BUY)
    focus(ctx)
    page, asked = ctx.state["browser"], []
    real = page.evaluate
    page.evaluate = lambda e, *a, **k: asked.append(1) or real(e, *a, **k)
    decide(Gate(ctx.config, None), Late(), get("browser_key"), {"keys": "Enter"}, ctx)
    assert len(asked) == 1


@pytest.mark.parametrize("field, keys", [
    ('<input id="n" aria-label="Search">', "Enter Tab Enter"), ('<form action="javascript:0"><input id="n" aria-label="Search"></form>', "a Enter Tab Enter"),
    ('<input id="n" aria-label="Search">', "a Enter Tab Space"), ('<textarea id="n" aria-label="Message"></textarea>', "h i Enter Tab Enter")])
def test_the_question_names_the_fields_enter_and_the_press_after_it(show, field, keys):
    ctx = show(field + BUY)
    focus(ctx, "#n")
    checker = Checker()
    judge(ctx, "browser_key", checker, keys=keys)
    said = checker.asked[0].split("Action:")[1]
    assert "Submitting" in said and keys.split("Enter", 1)[1].strip().lower() in said


def test_a_button_in_a_text_that_is_edited_is_a_button(show):
    ctx = show('<div contenteditable="true"><p>some words</p> ' + BUY + ' <a href="/x">a link</a></div>')
    checker = Checker()
    assert judge(ctx, "browser_point", checker, target=middle(ctx)).verdict == "ask" and '"Buy now"' in checker.asked[0]
    for css in ("p", "a"):
        free(ctx, "browser_point", target=middle(ctx, css))


def test_a_slider_moved_along_its_track_is_no_press(show):
    ctx = show('<div style="cursor:pointer;width:300px;height:20px;background:#ccc"><div id="h" style="width:20px;height:20px;background:red"></div></div>')
    free(ctx, "browser_point", target=middle(ctx, "#h"), action="drag", to=middle(ctx, "#h", dx=150))


# ---------------------------------------------------------------- names

ICON = '<button onclick="1" style="width:40px;height:30px"></button>'
NO_DELETING = "Tidy the page without deleting anything"


def ways(ctx, css="button", n=0):
    cid = ctx.state["browser_seen"]["controls"][n]["id"]
    return {"browser_key": {"keys": "Enter"}, "browser_point": {"target": middle(ctx, css)}, "browser_click": {"id": cid},
            "browser_gesture": {"id": cid, "how": "double"}}


def test_a_control_that_only_has_its_role_has_no_name(show):
    named = [ICON.replace("<button", "<button " + a) for a in ('aria-label="Archive"', 'title="Archive"')] + [
        '<button><img alt="Archive" width="20" height="20"></button>', BUY]
    for html, want in [(ICON, True), *((n, False) for n in named)]:
        ctx = show(html)
        focus(ctx)
        for tool, args in ways(ctx).items():
            assert _nameless(classify(get(tool), args, ctx)) is want, (html, tool)


@pytest.mark.parametrize("goal, answer", [("Look", "always"), (NO_DELETING, "session")])
@pytest.mark.parametrize("tool", ["browser_key", "browser_point", "browser_click", "browser_gesture"])
def test_a_yes_to_one_nameless_button_is_none_to_another(show, tool, goal, answer):
    ctx = show(ICON + ICON.replace("<button", '<button id="b"'))
    ctx.goal = goal
    focus(ctx)
    gate, late = Gate(ctx.config, Checker()), Late(answer=answer)
    assert decide(gate, late, get(tool), ways(ctx)[tool], ctx)[0] and late.seen
    focus(ctx, "#b")
    assert gate.check(get(tool), ways(ctx, "#b", 1)[tool], ctx).verdict == "ask" and gate.rules["allow"] == []


@pytest.mark.parametrize("goal, answer", [("Look", "always"), (NO_DELETING, "session")])
def test_a_yes_to_several_presses_is_none_to_other_ones_later(show, goal, answer):
    ctx = show('<button onclick="1">Archive</button><button id="b">Next</button>')
    ctx.goal = goal
    focus(ctx)
    gate, args = Gate(ctx.config, Checker()), {"keys": "Enter Tab Enter"}
    assert decide(gate, Late(answer=answer), get("browser_key"), args, ctx)[0]
    run(ctx, "document.querySelector('#b').textContent = 'Delete all'")
    assert gate.check(get("browser_key"), args, ctx).verdict == "ask"


def test_letters_on_a_control_are_no_typing_in_a_field(show):
    """Only a Tab can have left for a field: letters in a menu go to an item, which Space then presses."""
    ctx = show(BUY)
    focus(ctx)
    for keys in ("x y Space", "ArrowDown x Space"):
        assert judge(ctx, "browser_key", keys=keys).verdict == "ask", keys


@pytest.mark.parametrize("tool", ["browser_key", "browser_point"])
def test_a_tick_that_was_turned_while_the_person_thought_is_left_alone(show, tool):
    ctx = show('<label><input type="checkbox" checked>Renew</label>')
    focus(ctx, "input")
    args = {"browser_key": {"keys": "Space"}, "browser_point": {"target": middle(ctx, "input")}}[tool]
    late = Late(lambda: run(ctx, "document.querySelector('input').checked = false"))
    assert decide(Gate(ctx.config, None), late, get(tool), args, ctx)[0]
    assert not get(tool).run(args, ctx).ok and run(ctx, "document.querySelector('input').checked") is False
    checker = Checker()                             # what the question says is how it is now, not at the last read
    judge(ctx, tool, checker, **args)
    assert "it is off now" in checker.asked[0]


def test_a_letter_after_a_tab_that_cannot_be_followed_hides_no_press(show):
    ctx = show('<input id="n" aria-label="Name">' + BUY + '<div id="h"></div><script>h.attachShadow({mode:"open"}).innerHTML="<p>x</p>"</script>')
    focus(ctx, "#n")
    for keys in ("Tab x Space", "Tab ctrl+a Space", "Tab x Enter"):
        checker = Checker()
        assert judge(ctx, "browser_key", checker, keys=keys).verdict == "ask" and keys.lower() in checker.asked[0], keys


def test_lines_typed_in_one_text_area_are_one_question(show):
    ctx = show('<textarea id="n" aria-label="Message"></textarea>' + BUY)
    focus(ctx, "#n")

    class No(Checker):
        def yes_no(self, question, facts):
            super().yes_no(question, facts)
            return False, 0.9, ""
    checker = No()
    gate = Gate(ctx.config, checker)
    for keys in ("1 2 Enter 3 4 Enter", "5 6 Enter 7 8 Enter", "1 Enter"):
        gate.check(get("browser_key"), {"keys": keys}, ctx)
    assert len(checker.asked) == 1
    gate.check(get("browser_key"), {"keys": "1 Enter 2 Tab Enter"}, ctx)       # leaves it: what it comes to is named
    assert len(checker.asked) == 2 and "2 tab enter" in checker.asked[1]
