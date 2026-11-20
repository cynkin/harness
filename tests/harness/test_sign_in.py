"""browser_sign_in (bridge.md 4, tick A): every check, and the secret never in a result."""
import threading
from types import SimpleNamespace

import pytest

from cuse import vault
from cuse.tools import browser as b
from cuse.types import ToolResult

PASSWORD = "Hunter2-very-secret"


class Page:
    visible = True

    def __init__(self, url, frames=None):
        self.url, self.typed = url, []
        self.cdp = SimpleNamespace(call=lambda m, **k: {"targetInfos": [
            {"targetId": f, "url": u} for f, u in (frames or {}).items()]})

    def evaluate(self, expr):
        return self.url

    def act(self, c, text=None):
        self.typed.append(text)
        return True, {"value": text}


def ctx_for(tmp_path, page, controls, **state):
    st = {"browser": page, "browser_seen": {"controls": controls, "text": ""}, "surface_read": lambda: "",
          "security_auto": True, "visible": True}
    st.update(state)
    depth = st.pop("depth", 0)
    return SimpleNamespace(state=st, config=SimpleNamespace(root=tmp_path), cancel=threading.Event(), depth=depth)


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "_report", lambda ctx, page, before, did, extra=(), scrolled=False:
                        ToolResult(did + f" page now shows {page.typed[-1]}"))
    vault.add(tmp_path, "https://shop.example", "ada@mail.example", PASSWORD)
    return tmp_path


PW = {"id": 3, "kind": "fill", "role": "password", "label": "Password", "secret": "a password"}
NAME = {"id": 2, "kind": "fill", "role": "textbox", "label": "Email"}


def sign(tmp, page, c, what="password", **state):
    return b.browser_sign_in({"id": c["id"], "what": what, "user": ""}, ctx_for(tmp, page, [c], **state))


def test_types_the_password_and_never_shows_it(saved):
    page = Page("https://shop.example/login")
    r = sign(saved, page, PW)
    assert r.ok and page.typed == [PASSWORD] and PASSWORD not in r.text


@pytest.mark.parametrize("state,why", [
    ({"security_auto": False}, "has not ticked"),
    ({"visible": False}, "visible browser"),
    ({"scheduled": True}, "scheduled run"),
    ({"remote": True}, "another device"),
    ({"depth": 1}, "sub-agent"),
    ({"locks": {"security_auto": False}}, "organization"),
])
def test_refused_outside_the_tick(saved, state, why):
    page = Page("https://shop.example/login")
    r = sign(saved, page, PW, **state)
    assert not r.ok and why in r.text and page.typed == []


def test_refused_on_another_site(saved):
    page = Page("https://shop.example.evil.test/login")
    r = sign(saved, page, PW)
    assert not r.ok and page.typed == []


def test_refused_in_a_frame_from_another_site(saved):
    page = Page("https://shop.example/login", frames={"F1": "https://ads.test/x"})
    r = sign(saved, page, dict(PW, frame="F1"))
    assert not r.ok and "frame" in r.text and page.typed == []


def test_refused_into_a_field_that_is_not_a_password_field(saved):
    page = Page("https://shop.example/login")
    r = sign(saved, page, NAME, what="password")
    assert not r.ok and "not a password field" in r.text and page.typed == []


def test_the_user_name_goes_into_a_text_field(saved):
    page = Page("https://shop.example/login")
    r = sign(saved, page, NAME, what="user")
    assert r.ok and page.typed == ["ada@mail.example"]
