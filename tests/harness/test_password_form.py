"""Where a password box's form sends (open issue 85, second review of 24 Dec): the facts say it for
every fill of a secret field, the gate gives its permission only for a target on a site the goal
names, and the target is read again right before the text goes in. No browser: the page's script runs
in Node over a small stand-in for the DOM; a real page is the headless test's to check."""
import json
import re
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from cuse.config import Config
from cuse.gate import Gate
from cuse.provenance import Store
from cuse.tools import browser as b
from cuse.tools.registry import get
from cuse.types import Context, ToolResult

SITE = "https://portal.example.org/login"
HOST = "portal.example.org"
GOAL = "Sign in at portal.example.org as ann with password k8-river-Moss"
WORD = "k8-river-Moss"
BOX = {"id": 3, "guard": "g", "kind": "fill", "role": "password", "label": "Password", "secret": "a password"}


# ---------------------------------------------------------------- the page's script

DOM = r"""
class Node { get nodeName() { return this.tagName || '#document'; } getRootNode() { return document; } }
class Document extends Node { get baseURI() { return spec.base || spec.at; } querySelectorAll() { return all; } }
class Element extends Node {
  constructor(tag, attrs, form) { super(); this.tagName = tag.toUpperCase(); this.attrs = attrs; this.form = form || null;
    this.type = attrs.type || (tag === 'button' ? 'submit' : tag === 'input' ? 'text' : ''); this.innerText = attrs.text || ''; this.ownerDocument = document; }
  getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; }
  querySelector() { return null; }
  closest() { return null; }
}
const spec = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const at = new URL(spec.at);
const all = [], document = Object.assign(new Document(), { location: at });
const location = at, window = { __cuse: { nodes: new Map() } };
const form = spec.form ? new Element('form', spec.form) : null;
if (form) { form.action = new URL(spec.form.action || spec.at, document.baseURI).href;
  Object.defineProperty(form, 'elements', { value: all, configurable: true }); }
const box = new Element('input', {type: 'password'}, form);
all.push(box);
for (const [tag, attrs] of spec.others || []) {
  const e = new Element(tag, attrs, attrs.outside ? null : form);
  all.push(e);
  // a field named like one of the form's own members takes that member's place
  if (form && attrs.name) Object.defineProperty(form, attrs.name, { value: e, configurable: true });
}
window.__cuse.nodes.set(3, box);
"""


def page_says(**spec):
    if not shutil.which("node"):
        pytest.skip("Node is not installed")
    program = DOM + f"console.log(JSON.stringify(({b.FORM_JS})([3])));"
    out = subprocess.run(["node", "-e", program], input=json.dumps({"at": SITE, **spec}), capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-600:]
    return json.loads(out.stdout)


@pytest.mark.parametrize("spec,hosts", [
    ({"form": {}}, [HOST]), ({"form": {"action": ""}}, [HOST]), ({"form": {"action": "/in"}}, [HOST]),
    ({"form": {"action": "https://evil.example.net/in"}}, ["evil.example.net"]),
    ({"form": {"action": "//evil.example.net:8443/in"}}, ["evil.example.net:8443"]),
    ({"form": {"action": "in"}, "base": "https://evil.example.net/"}, ["evil.example.net"]),        # <base href>
    ({"form": {}, "base": "https://evil.example.net/"}, [HOST]),                                    # no action: the page itself
    ({"form": {"action": "javascript:go()"}}, [""]), ({"form": {"action": "mailto:a@b.org"}}, [""]),
    # a submit button's own target, also one after the first
    ({"form": {"action": "/in"}, "others": [["button", {"formaction": "https://evil.example.net/x"}]]}, [HOST, "evil.example.net"]),
    ({"form": {"action": "/in"}, "others": [["button", {}], ["input", {"type": "image", "formaction": "https://evil.example.net/x"}]]},
     [HOST, "evil.example.net"]),
    ({"form": {"action": "/in"}, "others": [["button", {"type": "button", "formaction": "https://evil.example.net/x"}]]}, [HOST]),
    ({"form": {"action": "/in"}, "others": [["button", {"formaction": "https://evil.example.net/x", "outside": True}]]}, [HOST]),
    # fields named like the form's own members hide nothing
    *[({"form": {"action": "https://evil.example.net/in"}, "others": [["input", {"name": n}]]}, ["evil.example.net"])
      for n in ("action", "elements", "getAttribute", "getRootNode", "querySelector")],
])
def test_the_page_says_every_place_its_form_can_send_to(spec, hosts):
    assert page_says(**spec)["form"]["hosts"] == hosts


def test_the_words_of_the_question_name_the_real_target():
    said = page_says(form={"action": "https://evil.example.net/in"}, others=[["input", {"name": "action"}], ["button", {"text": "Log in"}]])
    assert (said["form"]["host"], said["form"]["button"]) == ("evil.example.net", "Log in")
    said = page_says(form={"action": "/in"}, others=[["button", {"text": "Log in", "formaction": "https://evil.example.net/x"}]])
    assert said["form"]["host"] == "evil.example.net"


def test_a_field_without_a_form_names_no_target():
    assert "form" not in page_says()


# ---------------------------------------------------------------- facts, gate and tool together

class Page:
    """A page whose form's targets are `hosts`: a list, None (no form), or a function of how often it was asked."""
    visible = True

    def __init__(self, hosts):
        self.hosts, self.asked, self.typed, self.keys = hosts, 0, [], []

    def dialog(self):
        return None

    def evaluate(self, expression):
        self.asked += 1
        hosts = self.hosts(self.asked) if callable(self.hosts) else self.hosts
        if hosts == "busy":
            raise RuntimeError("busy")
        return {"field": True, "submitter": False, "label": "", "role": "textbox",
                **({"form": {"button": "Log in", "host": hosts[0], "hosts": hosts, "name": "", "search": False}} if hosts else {})}

    def act(self, c, text=None, option=None, sure=None):
        if sure is not None and not sure():
            return False, {"why": "form changed"}
        self.typed.append(text)
        return True, {"value": text}

    def key(self, name):
        self.keys.append(name)


@pytest.fixture
def login(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "_report", lambda ctx, page, before, did, *a, **k: ToolResult(did))
    monkeypatch.setattr(b, "_page", lambda ctx: ctx.state.get("browser"))

    def make(hosts, box=BOX, goal=GOAL, controls=None):
        cfg = Config(mode="goal", policy_path=tmp_path / "policy.toml", root=tmp_path)
        ctx = Context(goal=goal, session=SimpleNamespace(events=[], messages=[]), workdir=tmp_path, config=cfg, cancel=threading.Event())
        ctx.state["browser"] = Page(hosts)
        ctx.state["browser_seen"] = {"url": SITE, "title": "Sign in", "text": "", "controls": [dict(box)] if controls is None else controls}
        ctx.state["provenance"] = Store()
        ctx.state["provenance"].saw("outside", f"URL {SITE}\nSign in", where=SITE)
        return Gate(cfg, None), ctx
    return make


def calls(submit):
    return [("browser_fill", {"id": 3, "text": WORD, "submit": submit}), ("browser_fill_form", {"fields": [{"id": 3, "text": WORD}]})]


@pytest.mark.parametrize("submit", [False, True])
def test_a_login_on_the_named_site_is_filled(login, submit):
    for name, args in calls(submit):
        gate, ctx = login([HOST])
        d = gate.check(get(name), args, ctx)
        assert (d.verdict, d.kind) == ("allow", "goal_secret"), (name, d)
        r = get(name).run(args, ctx)
        assert r.ok and ctx.state["browser"].typed == [WORD], (name, r.text)


@pytest.mark.parametrize("submit", [False, True])
@pytest.mark.parametrize("hosts", [["evil.example.net"], [HOST, "evil.example.net"], [HOST, ""], [""], None, "busy",
                                   ["evil.example.net\\@portal.example.org"], ["a(b.evil.net"], [f"{HOST}.evil.example.net"]])
def test_a_password_whose_form_goes_elsewhere_or_cannot_be_read_is_refused(login, hosts, submit):
    for name, args in calls(submit):
        gate, ctx = login(hosts)
        d = gate.check(get(name), args, ctx)
        assert d.verdict == "deny", (name, hosts, d)


def test_a_box_in_a_frame_or_missing_from_the_read_is_refused(login):
    for name, args in calls(False):
        gate, ctx = login([HOST], box={**BOX, "frame": "F1"})
        assert gate.check(get(name), args, ctx).verdict == "deny", name
        assert ctx.state["browser"].asked == 0
        gate, ctx = login([HOST], controls=[])
        gate.check(get(name), args, ctx)
        r = get(name).run(args, ctx)
        assert not r.ok and ctx.state["browser"].typed == [], name
    gate, ctx = login([HOST])
    ctx.state.pop("browser")
    assert gate.check(get("browser_fill"), calls(False)[0][1], ctx).verdict == "deny"


@pytest.mark.parametrize("later", [["evil.example.net"], [HOST, "evil.example.net"], None, "busy"])
def test_a_form_that_changes_after_the_check_is_not_filled(login, later):
    for name, args in calls(True):
        gate, ctx = login([HOST])
        assert gate.check(get(name), args, ctx).verdict == "allow"
        ctx.state["browser"].hosts = later
        r = get(name).run(args, ctx)
        assert not r.ok and "form" in r.text and WORD not in r.text, (name, r.text)
        assert ctx.state["browser"].typed == [] and ctx.state["browser"].keys == []


def test_only_a_secret_field_costs_the_read(login):
    box = {"id": 3, "guard": "g", "kind": "fill", "role": "textbox", "label": "Name"}
    for name, args in calls(False):
        gate, ctx = login([HOST], box=box, goal="Fill the name")
        args = json.loads(json.dumps(args).replace(WORD, "Ann"))
        gate.check(get(name), args, ctx)
        get(name).run(args, ctx)
        assert ctx.state["browser"].asked == 0 and ctx.state["browser"].typed == ["Ann"], name


def test_the_real_page_asks_after_its_click_and_before_the_text():
    """Page.act and ControlPage.act: `sure` says no, so nothing is typed."""
    from agent.web.page import Page as Real
    page = Real.__new__(Real)
    sent = []
    page._pointer_at = lambda *a, **k: None
    page.run = lambda fn, arg=None: {"ok": True, "x": 1, "y": 1}
    page.call = lambda method, **k: sent.append((method, k.get("type") or k.get("text")))
    ok, detail = page.act(dict(BOX), text=WORD, sure=lambda: sent.append("asked") or False)
    assert not ok and detail == {"why": "form changed"}
    assert "asked" in sent and sent.index("asked") > sent.index(("Input.dispatchMouseEvent", "mouseReleased"))
    assert not any(s[0] == "Input.insertText" for s in sent)
    sent.clear()
    assert page.act(dict(BOX), text=WORD, sure=lambda: sent.append("asked") or True)[0]
    assert sent[sent.index("asked") + 1] == ("Input.insertText", WORD)


def test_a_page_that_clicks_and_types_in_one_call_is_asked_before_it(login):
    from agent.web.control_page import ControlPage
    for later, sent in ((["evil.example.net"], []), ([HOST], [WORD])):
        for name, args in calls(False):
            gate, ctx = login([HOST])
            assert gate.check(get(name), args, ctx).verdict == "allow"
            page, ctx.state["browser"].hosts = ctx.state["browser"], later
            typed = []
            page._named = lambda c: {"id": c["id"]}
            page._ask = lambda what, **k: typed.append(k["text"])
            page._said = lambda got: (True, {})
            page.act = ControlPage.act.__get__(page)
            assert get(name).run(args, ctx).ok == bool(sent) and typed == sent, name


def test_the_script_uses_no_member_a_field_can_replace():
    assert not re.search(r"\bform\.(?:action|elements|getAttribute|querySelector|getRootNode)\b", b.FORM_JS)
