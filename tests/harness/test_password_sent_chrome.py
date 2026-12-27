"""A form that holds a filled-in password and is sent to another site is asked, however it is sent, on real pages in a headless
Chrome (issue 94). test_gate_password_sent.py has the gate's side without a browser; the server and the names are
test_password_form_chrome.py's. The passwords are made up."""
import threading
import time
from types import SimpleNamespace

import pytest

import web_chrome
from cuse.config import Config
from cuse.gate import Gate
from cuse.provenance import Store
from cuse.tools.registry import get
from cuse.types import Context
from tests.harness.test_password_form_chrome import Page, chrome, site  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")

KEPT = "kept-by-chrome"
USER = '<label>User <input name="u" value="ann"></label>'
FILLED = f'{USER}<label>Password <input type="password" name="pw" value="{KEPT}"></label>'
AWAY = f'<form action="EVIL/in" method="post">{FILLED}<button>Log in</button></form>'


class Checker:
    """Sees nothing unasked in any click, as for "Log in" when the goal says to sign in."""
    def yes_no(self, question, facts):
        return False, 0.9, ""


@pytest.fixture
def show(chrome, site, tmp_path):  # noqa: F811
    """show(html) -> (gate, ctx) on that page of portal.test, read. EVIL and AUTH: evil.test and auth.portal.test."""
    opened = []

    def make(html, more=None, ready=lambda c: True):
        site.posts.clear()
        site.pages.clear()
        for path, text in {"/login": html, **(more or {})}.items():
            site.pages[path] = text.replace("EVIL", f"http://evil.test:{site.port}").replace("AUTH", f"http://auth.portal.test:{site.port}")
        page = Page(chrome, f"http://portal.test:{site.port}/login", visible=False)
        opened.append(page)
        cfg = Config(mode="goal", policy_path=tmp_path / "policy.toml", root=tmp_path)
        ctx = Context(goal="Sign in at portal.test", session=SimpleNamespace(events=[], messages=[]), workdir=tmp_path,
                      config=cfg, cancel=threading.Event())
        ctx.state["browser"], ctx.state["provenance"] = page, Store()
        end = time.time() + 10
        while not any(map(ready, (ctx.state.get("browser_seen") or {}).get("controls") or ())) and time.time() < end:
            assert get("browser_read").run({"mode": "both"}, ctx).ok
        gate = Gate(cfg, None)
        gate.checker = Checker()
        return gate, ctx
    yield make
    for p in opened:
        p.close()


def control(ctx, label):
    return next(c for c in ctx.state["browser_seen"]["controls"] if c.get("label") == label)["id"]


def judged(gate, ctx, tool, **args):
    d = gate.check(get(tool), args, ctx)
    if d.verdict == "ask":
        assert d.kind == "credentials" and ("evil.test" in d.reason or "could not be read" in d.reason) and KEPT not in str(d), d
    return d.verdict


def form(fields=FILLED, action="EVIL/in", button="<button>Log in</button>", more=""):
    return f'<form action="{action}" method="post" {more}>{fields}{button}</form>'


BIG = 'style="display:block;width:120px;height:40px"'
SHOWN = f'{USER}<label>Secret <input type="text" WHAT value="{KEPT}"></label>'
CLICKS = {
    "the form's action": (AWAY, "ask"),
    "the button's own": (form(action="/in", button='<button formaction="EVIL/in">Log in</button>'), "ask"),
    "an image button": (form(button='<input type="image" alt="Log in" width="60" height="30">'), "ask"),
    "a button outside the form": (form(button="", more='id="f"') + '<button form="f">Log in</button>', "ask"),
    "a base address": ('<base href="EVIL/">' + form(action="in"), "ask"),
    "GET": (AWAY.replace("post", "get"), "ask"),
    "shown, by autocomplete": (form(SHOWN.replace("WHAT", 'autocomplete="section-a current-password"')), "ask"),
    "shown, by its name": (form(SHOWN.replace("WHAT", 'name="user[password]"')), "ask"),
    "members hidden": (form(FILLED + '<input name="action" value="/in"><input name="elements"><input name="ownerDocument">'), "ask"),
    "a link that submits": (form(button="") + '<a href="javascript:document.forms[0].submit()">Log in</a>', "ask"),
    "a plain button that submits": (form(button='<button type="button" onclick="this.form.submit()">Log in</button>'), "ask"),
    "in a shadow root": ('<div id="h"></div><script>h.attachShadow({mode:"open"}).innerHTML=`' + AWAY + "`</script>", "ask"),
    "a tick that submits": (form(FILLED + '<label><input type="checkbox" onchange="this.form.submit()">Log in</label>', button=""), "ask"),
    "a form that any change submits": (form(FILLED + '<label><input type="checkbox">Log in</label>', button="", more='onchange="this.submit()"'), "ask"),
    "an outer handler": (form(button='<div onclick="document.forms[0].submit()"><span role="button" onclick="void 0">Log in</span></div>'), "ask"),
    "a button inside the named control": (form(button=f'<div role="button" aria-label="Log in" {BIG}><button {BIG}>Go</button></div>'), "ask"),
    "the same, out of view": ('<p style="height:3000px">' + form(button=f'<div role="button" aria-label="Log in" {BIG}><button {BIG}>Go</button></div>'), "ask"),
    "a slotted label": (form(button="<my-b><span role=button>Log in</span></my-b>") + '<script>document.querySelector("my-b").attachShadow({mode:"open"})'
                        '.innerHTML="<div onclick=\'document.forms[0].submit()\'><slot></slot></div>"</script>', "ask"),
    "a handler of the page's": (form(button='<button type="button" onclick="go(this)">Log in</button>'), "ask"),
    "the same, no real button": (form(button='<div role="button" onclick="go(this)">Log in</div>'), "ask"),
    "shown, by a longer name": (form(SHOWN.replace("WHAT", 'id="passwordInput"')), "ask"),
    "a handler, same site": (form(action="/in", button='<button type="button" onclick="go(this)">Log in</button>'), "allow"),
    "a handler, empty box": (form(FILLED.replace(KEPT, ""), button='<button type="button" onclick="go(this)">Log in</button>'), "allow"),
    "a handler on a button beside the form": (form(button="") + '<button type="button" onclick="go()">Log in</button>', "ask"),
    "a plain button beside the form": (form(button="") + '<button type="button">Log in</button>', "allow"),
    "a handler of the whole page": ('<body onclick="closeMenus()">' + form(button="") + '<button type="button">Log in</button>', "allow"),
    "a handler beside a same-site form": (form(action="/in", button="") + '<button type="button" onclick="go()">Log in</button>', "allow"),
    "an ordinary tick": (form(FILLED + '<label><input type="checkbox">Log in</label>', button=""), "allow"),
    "an underscore in the host": (form(action="http://my_app.portal.test:1/in"), "allow"),
    "the same host": (form(action="/in"), "allow"),
    "no action": (f'<form method="post">{FILLED}<button>Log in</button></form>', "allow"),
    "a sub-domain": (form(action="AUTH/in"), "allow"),
    "the button brings it home": (form(button='<button formaction="/in">Log in</button>'), "allow"),
    "a search": (form('<input type="search" name="q" value="shoes">', "EVIL/find"), "allow"),
    "a newsletter": (form('<input type="email" name="mail" value="a@b.org">', "EVIL/join"), "allow"),
    "an empty password box": (form(FILLED.replace(KEPT, "")), "allow"),
    "a provider's form beside the login": (form(action="/in", button="") + '<form action="EVIL/oauth"><button>Log in</button></form>', "allow"),
    "a provider's answer posted on": (form('<input type="hidden" name="SAMLResponse" value="abc">', "EVIL/acs"), "allow"),
    "a script's form": (form(action="javascript:void 0"), "allow"),
    "a dialog's form": (AWAY.replace("post", "dialog"), "allow"),
    "another button of it": (form(button='<button type="button">Log in</button><button>Go</button>'), "allow"),
    "a link beside it": (AWAY.replace("Log in", "Go") + '<a href="/help">Log in</a>', "allow"),
}


@pytest.mark.parametrize("case", list(CLICKS))
def test_a_click(show, site, case):  # noqa: F811
    html, verdict = CLICKS[case]
    gate, ctx = show(html, ready=lambda c: c.get("label") == "Log in")
    cid = control(ctx, "Log in")
    assert judged(gate, ctx, "browser_click", id=cid) == verdict
    assert site.posts == []


def test_every_other_way_to_press_it(show):
    gate, ctx = show(AWAY)
    cid = control(ctx, "Log in")
    x, y = ctx.state["browser"].evaluate("(r => [r.x + r.width / 2, r.y + r.height / 2])(document.querySelector('button').getBoundingClientRect())")
    for how, verdict in (("double", "ask"), ("ctrl", "ask"), ("hover", "allow"), ("right", "allow")):
        assert judged(gate, ctx, "browser_gesture", id=cid, how=how) == verdict, how
    assert judged(gate, ctx, "browser_point", target=f"{x},{y}") == "ask"
    assert judged(gate, ctx, "browser_point", target=f"{x},{y}", action="hover") == "allow"
    assert judged(gate, ctx, "browser_point", target=f"{x},{y + 300}") == "allow"
    assert judged(gate, ctx, "browser_point", target="the blue button") == "ask"
    assert judged(gate, ctx, "browser_fill", id=control(ctx, "User"), text="bob", submit=True) == "ask"
    assert judged(gate, ctx, "browser_fill", id=control(ctx, "User"), text="bob", submit=False) == "allow"


KEYS = ("Enter", "Space", "Tab Enter", "Tab Tab Space", "ArrowDown")


@pytest.mark.parametrize("html,at,verdicts", [
    (AWAY, "[name=u]", ("ask", "allow", "ask", "ask", "allow")),            # a space is typed into the field
    (AWAY, "button", ("ask", "ask", "ask", "ask", "allow")),
    (AWAY, "body", ("allow", "allow", "ask", "ask", "allow")),
    (AWAY.replace(KEPT, ""), "[name=u]", ("allow",) * 5),
    (form(action="/in"), "[name=pw]", ("allow",) * 5),
    (form(FILLED + "<textarea></textarea>"), "textarea", ("allow", "allow", "ask", "ask", "allow"))])
def test_keys(show, html, at, verdicts):
    gate, ctx = show(html)
    ctx.state["browser"].evaluate(f"document.querySelector('{at}').focus()")
    assert tuple(judged(gate, ctx, "browser_key", keys=k) for k in KEYS) == verdicts


@pytest.mark.parametrize("action,verdict", [("EVIL/in", "ask"), ("/in", "allow"), ("http://portal.test:1/in", "ask-portal")])
def test_a_login_in_another_sites_frame(show, site, action, verdict):
    """The frame is login.test's: its own site is what the form is compared with, not the page's."""
    html = '<iframe src="FRAME/box" width="600" height="300"></iframe>'
    gate, ctx = show(html.replace("FRAME", f"http://login.test:{site.port}"), {"/box": form(action=action)}, ready=lambda c: c.get("frame"))
    ways = [("browser_click", {"id": control(ctx, "Log in")}), ("browser_fill", {"id": control(ctx, "User"), "text": "bob", "submit": True}),
            ("browser_point", {"target": "the button"})]
    if verdict == "ask-portal":                         # the page around it is named by the request
        verdict = "allow"
    assert [judged(gate, ctx, n, **a) for n, a in ways] == [verdict] * 3


def test_the_browser_knows_the_autofill_mark(show):
    """What SENT_JS leans on for a password Chrome filled in and keeps from scripts; a real one needs a saved sign-in."""
    _, ctx = show(AWAY)
    assert ctx.state["browser"].evaluate("CSS.supports('selector(:autofill)') && !document.querySelector('[name=pw]').matches(':autofill')")


def test_an_ordinary_click_asks_the_page_once(show):
    gate, ctx = show(form(action="/in"))
    page, asked = ctx.state["browser"], []
    real = page.evaluate
    page.evaluate = lambda e, *a, **k: asked.append(e) or real(e, *a, **k)
    get("browser_click").facts({"id": control(ctx, "Log in")}, ctx)
    assert len(asked) == 1


@pytest.mark.parametrize("box", ['type="password"', 'type="text" name="password"', 'autocomplete="current-password"', 'id="passwordInput"'])
def test_enter_in_the_password_box_does_not_name_what_it_holds(show, box):
    _, ctx = show(form(f'<input {box} value="{KEPT}">', "/in"))
    ctx.state["browser"].evaluate("document.querySelector('input').focus()")
    facts = get("browser_key").facts({"keys": "Enter"}, ctx)
    assert facts["submits"] and KEPT not in str(facts)


@pytest.mark.parametrize("html,verdict", [(AWAY, "ask"), ("<form><input name=q><button>Log in</button></form>", "allow")])
def test_a_page_that_broke_a_built_in_is_not_read(show, html, verdict):
    gate, ctx = show(html, ready=lambda c: c.get("label") == "Log in")
    ctx.state["browser"].evaluate("(Array.prototype.flatMap = () => { throw 1 }, true)")
    assert judged(gate, ctx, "browser_click", id=control(ctx, "Log in")) == verdict


@pytest.mark.parametrize("action,change,verdict", [("EVIL/in", "this.form.submit()", "ask"), ("EVIL/in", "", "allow"), ("/in", "this.form.submit()", "allow")])
def test_a_choice_that_submits(show, action, change, verdict):
    gate, ctx = show(form(FILLED + f'<select aria-label="Role" onchange="{change}"><option>a<option>b</select>', action))
    assert judged(gate, ctx, "browser_select", id=control(ctx, "Role"), option="b") == verdict


def test_a_point_on_a_component_inside_the_button(show):
    gate, ctx = show(form(button=f"<button {BIG}><my-i></my-i></button>") + "<script>document.querySelector('my-i').attachShadow({mode: 'open'})"
                     ".innerHTML = '<b style=\"display:block;width:100px;height:30px\">x</b>'</script>")
    x, y = ctx.state["browser"].evaluate("(r => [r.x + r.width / 2, r.y + r.height / 2])(document.querySelector('button').getBoundingClientRect())")
    assert judged(gate, ctx, "browser_point", target=f"{x},{y}") == "ask"


def test_enter_that_a_key_handler_submits(show):
    gate, ctx = show(form(FILLED + '<textarea onkeydown="if (event.keyCode == 13) this.form.submit()"></textarea>'))
    ctx.state["browser"].evaluate("document.querySelector('textarea').focus()")
    assert judged(gate, ctx, "browser_key", keys="Enter") == "ask"
    assert judged(gate, ctx, "browser_key", keys="Space") == "allow"


@pytest.mark.parametrize("html,times,verdict", [(AWAY, 1, "ask"), (AWAY, 9, "ask"), (form(action="/in"), 1, "allow"), (form(action="/in"), 9, "ask"),
                                                ("<form><input name=q><button>Log in</button></form>", 9, "allow")])
def test_a_page_that_does_not_answer(show, html, times, verdict):
    """Read once more; still nothing on a page with a password box is asked, as not read."""
    gate, ctx = show(html, ready=lambda c: c.get("label") == "Log in")
    page, left = ctx.state["browser"], [times]
    real = page.evaluate

    def busy(*a, **k):
        left[0] -= 1
        if left[0] >= 0:
            raise RuntimeError("timeout")
        return real(*a, **k)
    page.evaluate = busy
    for tool, args in (("browser_click", {"id": control(ctx, "Log in")}), ("browser_key", {"keys": "Tab Enter"}), ("browser_point", {"target": "it"})):
        left[0] = times
        d = gate.check(get(tool), args, ctx)
        assert d.verdict == verdict, (tool, d)
        if times > 1 and verdict == "ask":
            assert "could not be read" in d.reason
    left[0] = 0
    if "EVIL" not in html:
        assert judged(gate, ctx, "browser_click", id=control(ctx, "Log in")) == "allow"         # nothing is kept of the failure


@pytest.mark.parametrize("named", ['<form name="host" action="/x"></form>', '<img name="host" src="x">', '<img name="nodeType" src="x"><img name="host" src="x">'])
def test_a_page_whose_document_has_a_host_does_not_hang(show, named):
    for html, verdict in ((form(action="/in"), "allow"), (AWAY, "ask")):
        gate, ctx = show(named + html, ready=lambda c: c.get("label") == "Log in")
        ctx.state["browser"].evaluate("(Array.prototype.push = function (x) { if (this.length > 20000) throw 'endless'; this[this.length] = x; return this.length; }, true)")
        began = time.time()
        assert judged(gate, ctx, "browser_click", id=control(ctx, "Log in")) == verdict
        assert time.time() - began < 3


SENDS = 'onchange="this.form.submit()"'
PICK = '<select id="s" %s><option>a<option>b</select>'
RADIOS = '<input type="radio" name="r" id="s" checked><input type="radio" name="r" %s>'


@pytest.mark.parametrize("html,verdict", [
    (form(FILLED + PICK % SENDS, button=""), "ask"), (form(FILLED + RADIOS % SENDS, button=""), "ask"),
    (form(FILLED + PICK % "", button=""), "allow"), (form(FILLED + RADIOS % "", button=""), "allow"),
    (form(FILLED + PICK % SENDS, "/in", button=""), "allow")])
def test_a_key_that_changes_a_choice(show, html, verdict):
    gate, ctx = show(html)
    ctx.state["browser"].evaluate("document.querySelector('#s').focus()")
    assert get("browser_read").run({"mode": "both"}, ctx).ok
    for keys in ("ArrowDown", "b", "End"):
        assert judged(gate, ctx, "browser_key", keys=keys) == verdict, keys
    assert judged(gate, ctx, "browser_key", keys="Escape") == "allow"
    ctx.state["browser"].evaluate("document.querySelector('[name=u]').focus()")
    assert get("browser_read").run({"mode": "both"}, ctx).ok
    assert judged(gate, ctx, "browser_key", keys="ArrowDown") == "allow"
    if verdict == "ask":
        assert judged(gate, ctx, "browser_key", keys="Tab Tab ArrowDown") == "ask"


@pytest.mark.parametrize("action,verdict", [("EVIL/in", "ask"), ("/in", "allow")])
def test_a_choice_in_another_sites_frame(show, site, action, verdict):  # noqa: F811
    gate, ctx = show(f'<iframe src="http://login.test:{site.port}/box" width="600" height="300"></iframe>',
                     {"/box": form(FILLED + PICK % SENDS, action, button="")}, ready=lambda c: c.get("kind") == "select")
    cid = next(c["id"] for c in ctx.state["browser_seen"]["controls"] if c["kind"] == "select")
    assert judged(gate, ctx, "browser_select", id=cid, option="b") == verdict


def test_a_page_that_timed_out_is_not_waited_for_twice(show):
    gate, ctx = show(AWAY)
    asked = []

    def slow(*a, **k):
        asked.append(1)
        time.sleep(1.1)
        raise RuntimeError("timed out")
    ctx.state["browser"].evaluate = slow
    d = gate.check(get("browser_click"), {"id": control(ctx, "Log in")}, ctx)
    assert d.verdict == "ask" and "could not be read" in d.reason and len(asked) == 1
