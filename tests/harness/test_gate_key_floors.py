"""Keys judged by what they do where they go, and Windows' security prompts left to the person
(internal notes, FF-039, FF-044, FF-045)."""
import pytest

from cuse import gate as gatemod
from tests.harness.test_gate import make, policy, tool  # noqa: F401  (fixtures)



@pytest.fixture(autouse=True)
def _strict_rules(monkeypatch):
    """These rules are behind policy.toml's `strict = true` (internal notes, "Strict rules")."""
    from cuse import policy as _policy
    monkeypatch.setattr(_policy, "strict", lambda config=None: True)

def keys(app, name="app_key"):
    return tool(name, "act", lambda a, c: {"app": app, "title": "x", "role": "", "secret": False,
                                           "label": f"keys {a.get('keys', '')}"})


def kinds(make, t, args):
    gate, ctx = make()
    return gatemod.classify(t, args, ctx)


@pytest.mark.parametrize("combo", ["shift+Delete", "Shift + Del", "ctrl+shift+delete", "rshift+forwarddelete"])
@pytest.mark.parametrize("app", ["explorer", "notepad"])
def test_shift_delete_is_a_delete_anywhere(make, combo, app):
    assert "delete" in kinds(make, keys(app), {"keys": combo}).kinds


@pytest.mark.parametrize("combo", ["Delete", "Del", "ctrl+d", "Down Delete"])
def test_delete_in_file_explorer_is_a_delete(make, combo):
    assert "delete" in kinds(make, keys("explorer"), {"keys": combo}).kinds


@pytest.mark.parametrize("app", ["notepad", "winword", "chrome"])
def test_delete_in_an_editor_is_not_a_file_delete(make, app):
    assert "delete" not in kinds(make, keys(app), {"keys": "Delete"}).kinds


@pytest.mark.parametrize("app", ["whatsapp", "slack", "teams", "outlook", "olk", "Discord.exe"])
@pytest.mark.parametrize("combo", ["Enter", "ctrl+Enter", "alt+s"])
def test_sending_keys_in_a_chat_or_mail_app_are_a_message(make, app, combo):
    assert "message" in kinds(make, keys(app), {"keys": combo}).kinds


def test_a_line_break_typed_into_a_chat_app_is_a_message(make):
    t = tool("screen_type", "act", lambda a, c: {"app": "whatsapp", "title": "x", "role": "", "secret": False,
                                                 "label": "the field with the keyboard focus", "action": "type"})
    assert "message" in kinds(make, t, {"text": "on my way\n"}).kinds
    assert "message" not in kinds(make, t, {"text": "on my way"}).kinds


def test_enter_elsewhere_is_not_a_message(make):
    assert "message" not in kinds(make, keys("notepad"), {"keys": "Enter"}).kinds


@pytest.mark.parametrize("app", ["consent", "consent.exe", "CredentialUIBroker", "logonui", "LockApp"])
@pytest.mark.parametrize("name,args", [("app_key", {"keys": "alt+y"}), ("app_click", {"id": 1}),
                                       ("screen_type", {"text": "hunter2"}), ("app_fill", {"text": "x"})])
def test_windows_security_prompts_are_the_persons(make, app, name, args):
    t = tool(name, "act", lambda a, c: {"app": app, "title": "User Account Control", "role": "button",
                                        "secret": False, "label": "Yes"})
    gate, ctx = make(mode="goal", rules={"allow": ["app_key", "app_click", "screen_type", "app_fill"]})
    d = gate.check(t, args, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


def test_reading_a_security_prompt_is_not_refused(make):
    t = tool("app_read", "read", lambda a, c: {"app": "consent", "title": "User Account Control", "role": "",
                                               "secret": False, "label": ""})
    gate, ctx = make()
    assert gate.check(t, {}, ctx).verdict != "deny"
