"""Pages whose forms have fields named like the DOM's own members (open issue 96): form.querySelector is
then the field, and document.body an image with that name. Such a page reads, and is acted on, exactly as
the same page with its fields named otherwise. Every name the browser knows is tried, in a headless Chrome."""
import json

import pytest

from agent.web import hidden
from agent.web.page import AIM, Page
from cuse.tools import browser as b

import web_chrome

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")

# A hidden field in each form for every member a form has, and a hidden image for every one of the document's.
FIELDS = """<script>(() => {
  const names = o => { const all = new Set(); while ((o = Object.getPrototypeOf(o))) Object.getOwnPropertyNames(o).forEach(n => all.add(n)); return all; };
  const add = (to, tag, all) => { const f = new DocumentFragment();
    for (const n of all) { const e = document.createElement(tag); e.hidden = true; if (tag === 'input') e.type = 'hidden'; e.setAttribute('name', CLASH ? n : 'plain-' + n); f.append(e); }
    to.append(f); };
  const forms = [...document.querySelectorAll('form')], body = document.body, ofDocument = names(document);
  for (const f of forms) { const all = names(f); add({append: x => Element.prototype.append.call(f, x)}, 'input', all); }
  add(body, 'img', ofDocument);
  window.clobbered = !(forms[0].querySelector instanceof Function) && document.body !== body;
})()</script>"""

# The same inside a frame and a shadow root, where that script does not reach.
INNER = "".join(f"<input type=hidden name=PREFIX{n}>" for n in (
    "querySelector", "parentElement", "parentNode", "closest", "matches", "contains", "getAttribute", "isConnected", "innerText", "shadowRoot",
    "checkVisibility", "getBoundingClientRect", "getRootNode", "tagName", "ownerDocument", "nodeType", "host")) + "".join(
    f"<img hidden name=PREFIX{n}>" for n in ("body", "querySelectorAll", "elementFromPoint", "getElementById", "defaultView", "baseURI"))

PAGES = {
    "a sign-in": """<form action="/in" name="signin" aria-label="Sign in"><h1>Welcome</h1><p>Please sign in here.</p>
        <label>Name <input id="who" value="ann"></label> <label>Password <input type="password" value="x"></label>
        <select aria-label="Role"><option>User</option><option>Admin</option></select>
        <label><input type="checkbox"> Remember me</label><button type="button" onclick="this.textContent = 'Sent'">Send</button></form>""",
    "a fixed form over the page": """<button>Under</button><form style="position:fixed;inset:0;background:#fff"><p>Take our survey</p><button type="button">Later</button></form>""",
    "a dialog": """<button>Under</button><form role="dialog" style="position:fixed;inset:0;background:#fff"><h2>Cookies</h2><button type="button">Accept</button></form>""",
    "forms that are controls": """<form role="button" aria-label="Open"><b>Open it</b></form><form contenteditable="true" aria-label="Note">hello</form>
        <form onclick="1"><b>Pick me</b></form><form title="A tip">Point here</form><form aria-hidden="true"><button>Unseen</button></form>""",
    "cards": "".join(f"""<form class="card"><h3>Hotel number {n}</h3><span>Sponsored</span><p>{n} km away</p><button type="button">Book</button></form>""" for n in (1, 2)),
    "rows of no kind": "".join(f"""<form><p>Hotel number {n} by the sea</p><button type="button">Book</button></form>""" for n in (1, 2)),
    "a list": "<div role='list'>" + "".join(f"""<form role="listitem"><b>Mail {n}</b> <p>Its subject line</p></form>""" for n in (1, 2, 3)) + "</div>",
    "a form that is a list": """<form role="list"><div role="listitem">The first of the mails</div><div role="listitem">The second of the mails</div><div role="listitem">The third of the mails</div></form>""",
    "a panel": """<form style="height:100px;overflow:auto"><h2>Terms</h2><div style="height:900px">Long</div><button type="button">I accept</button></form>""",
    "radio buttons": """<form role="radiogroup" aria-label="Size"><label><input type="radio" name="s"> Small</label><label><input type="radio" name="s"> Large</label></form>""",
    "a frame": """<form><p>Pay here</p><iframe width="400" height="200" srcdoc="<form action=/pay>INNER<label>Card holder <input></label><button>Pay</button></form>"></iframe></form>""",
    "a shadow root": """<form><div id="host"></div></form><script>document.getElementById('host').attachShadow({mode: 'open'}).innerHTML = '<form>INNER<button>Inside</button></form>'</script>""",
    "a drag": """<form draggable="true" style="width:120px;height:40px" ondragstart="window.log = 'start'">Drag me</form>
        <form title="Drop zone" style="width:120px;height:40px" ondragover="event.preventDefault()" ondrop="window.log += ' drop'">Drop here</form>""",
}


@pytest.fixture(scope="module")
def chrome():
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture
def both(chrome, tmp_path):
    """both(name) -> that page with harmlessly named fields, and with the DOM's names, at one address."""
    pages = []

    def make(name):
        file = tmp_path / "page.html"
        for clash in ("false", "true"):
            html = PAGES[name].replace("INNER", INNER.replace("PREFIX", "" if clash == "true" else "plain-"))
            file.write_text(f"<!doctype html><meta charset=utf-8><title>A page</title><body>{html}{FIELDS.replace('CLASH', clash)}", encoding="utf-8")
            pages.append(Page(chrome, file.as_uri(), visible=False))
        assert pages[-1].evaluate("window.clobbered") is True, "the fields took no member's place"
        return pages
    yield make
    for p in pages:
        p.close()


@pytest.mark.parametrize("name", list(PAGES))
def test_the_page_is_read_and_checked_as_with_other_names(both, name):
    said = []
    for page in both(name):
        state = page.observe()
        ids = [c["id"] for c in state["controls"]]
        said.append({
            "state": state, "title": page.run("title"), "loaded": page.run("loaded"), "pulse": page.run("pulse")[0],
            "holds": page.run("holds", ["e", "not there"]), "whole": hidden.whole_text(page), "text": page.evaluate(f"({b.TEXT_JS})([4000, false])"),
            "find": page.evaluate(f"({b.FIND_JS})({json.dumps(['e', ids])})"),
            "form": [page.evaluate(f"({b.FORM_JS})([{i}])") for i in ids], "box": [page.run("box", i) for i in ids],
            "aim": [page.evaluate(f"({AIM})({json.dumps({'id': c['id'], 'guard': c['guard'], 'gesture': True})})") for c in state["controls"]],
            "gesture": [page.run("gesture", {"id": c["id"], "guard": c["guard"], "how": "hover", "to": None}) for c in state["controls"]],
            "scrolled": [page.run("scroll_in", [s["id"], way]) for s in state["scrollables"] for way in ("down", "end", "up")]})
    plain, clobbered = said
    assert plain["state"]["controls"] or plain["state"]["list"]
    for part in plain:
        assert clobbered[part] == plain[part], part


def control(state, label):
    return next(c for c in state["controls"] if c["label"] == label)


def test_a_field_is_filled_and_a_button_clicked(both):
    page = both("a sign-in")[1]
    state = page.observe()
    ok, detail = page.act(control(state, "Name"), text="bob")
    assert ok and detail["value"] == "bob"
    assert page.fill_many([(control(page.observe(), "Name"), "eve")])[0][0]
    assert page.act(control(page.observe(), "Role"), option={"value": "Admin"})[0]
    assert page.act(control(page.observe(), "Send"))[0]
    assert control(page.observe(), "Sent")


def test_a_form_itself_is_typed_into(both):
    page = both("forms that are controls")[1]
    ok, detail = page.act(control(page.observe(), "Note"), text="new words")
    assert ok and detail["value"].strip() == "new words"


def test_a_form_is_dropped_on_a_form(both):
    page = both("a drag")[1]
    state = page.observe()
    ok, detail = page.gesture(control(state, "Drag me"), "drag", to=control(state, "Drop here"))
    assert ok and detail.get("dropped") and page.evaluate("window.log") == "start drop"


def test_a_changed_form_is_still_refused(both):
    """The guard sees a form's own name and state, not the fields that stand in their place."""
    page = both("forms that are controls")[1]
    form = control(page.observe(), "Open")
    page.evaluate("Element.prototype.setAttribute.call(Document.prototype.querySelector.call(document, 'form'), 'aria-label', 'Pay')")
    assert page.act(form) == (False, {"ok": False, "why": "changed"})


def test_the_page_sees_nothing_of_it(both):
    page = both("a sign-in")[1]
    seen = ("JSON.stringify([Node, Element, HTMLElement, HTMLFormElement, Document, HTMLDocument]"
            ".map(k => Reflect.ownKeys(k.prototype).map(String)).concat([Reflect.ownKeys(window).map(String).filter(k => k !== '__cuse')]))")
    before = page.evaluate(seen)
    page.observe()
    assert page.evaluate(seen) == before
