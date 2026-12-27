"""policy.toml's `strict` (internal notes, "Strict rules"): the stricter asks ported from
freefall are off unless it is true, and what keeps a run inside its sandbox holds either way."""
import base64

import pytest

from cuse import gate as gatemod
from cuse import policy as policymod
from tests.harness.test_gate import browser, make, policy, shell, tool  # noqa: F401  (fixtures)


def enc(text):
    return base64.b64encode(text.encode("utf-16-le")).decode()


def strict_on(policy_file):
    text = policy_file.read_text(encoding="utf-8")
    text = text.replace("\nstrict = false", "\nstrict = true", 1) if "\nstrict = false" in text else "strict = true\n" + text
    policy_file.write_text(text, encoding="utf-8")


def keys(app):
    return tool("app_key", "act", lambda a, c: {"app": app, "title": "x", "role": "", "secret": False,
                                                "label": f"keys {a['keys']}"})


def terminal(name="screen_type"):
    extra = {"by_sight": True, "action": "type"} if name.startswith("screen") else {}
    return tool(name, "act", lambda a, c: {"app": "windowsterminal", "title": "Windows PowerShell", "role": "",
                                           "secret": False, "label": "the field with the keyboard focus", **extra})


# ---------------------------------------------------------------- the setting itself

def test_strict_is_off_by_default_and_read_from_the_file():
    assert policymod.from_data({}).strict is False
    assert policymod.from_data({"strict": True}).strict is True
    got = policymod.from_data({"strict": "yes"})
    assert got.strict is False and any("strict" in p for p in got.problems)


def test_strict_says_so_at_run_start():
    assert any("Strict rules are on" in line for line in policymod.from_data({"strict": True}).lines())
    assert not any("Strict" in line for line in policymod.from_data({}).lines())


def test_the_shipped_policy_keeps_strict_off():
    from cuse.config import ROOT
    assert policymod.settings(ROOT / "policy.toml").strict is False


# ---------------------------------------------------------------- off: the run keeps its freedom

def test_a_paying_name_is_left_to_the_checker_when_strict_is_off(make):
    gate, ctx = make(mode="goal")
    call = gatemod.classify(browser("browser_click", label="Place order"), {"id": 1}, ctx)
    assert call.floor is None and not call.offline


@pytest.mark.parametrize("app,combo", [("explorer", "shift+Delete"), ("explorer", "Delete"), ("whatsapp", "Enter")])
def test_keys_are_not_floored_when_strict_is_off(make, app, combo):
    gate, ctx = make()
    call = gatemod.classify(keys(app), {"keys": combo}, ctx)
    assert not ({"delete", "message"} & set(call.kinds)), call.kinds


@pytest.mark.parametrize("command", ["d^el notes.txt", f"powershell -enc {enc('dir')}", "Invoke-Expression $s"])
def test_a_hidden_shell_line_is_not_asked_as_opaque_when_strict_is_off(make, command):
    gate, ctx = make()
    assert "opaque_command" not in gatemod.classify(shell(), {"command": command}, ctx).kinds


def test_strict_on_brings_the_asks_back(make, policy):
    strict_on(policy)
    gate, ctx = make(mode="goal")
    assert gatemod.classify(browser("browser_click", label="Place order"), {"id": 1}, ctx).floor is not None
    assert "opaque_command" in gatemod.classify(shell(), {"command": "d^el notes.txt"}, ctx).kinds
    assert "delete" in gatemod.classify(keys("explorer"), {"keys": "shift+Delete"}, ctx).kinds


# ---------------------------------------------------------------- the sandbox holds either way

@pytest.mark.parametrize("command", ["f^ormat c: /q", "Form`at-Volume -DriveLetter D",
                                     f"powershell -enc {enc('Format-Volume -DriveLetter D')}"])
def test_a_hidden_hard_deny_is_refused_with_strict_off(make, command):
    gate, ctx = make(mode="goal", rules={"allow": ["shell_run", "delete", "system", "opaque_command"]})
    ctx.state["gate_session"] = {("shell_run", k) for k in gatemod.DEFAULT}
    d = gate.check(shell(), {"command": command}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (command, d)


@pytest.mark.parametrize("app", ["consent", "CredentialUIBroker", "LockApp"])
def test_windows_security_prompts_stay_the_persons_with_strict_off(make, app):
    t = tool("app_key", "act", lambda a, c: {"app": app, "title": "User Account Control", "role": "button",
                                             "secret": False, "label": "Yes"})
    gate, ctx = make(mode="goal", rules={"allow": ["app_key"]})
    d = gate.check(t, {"keys": "alt+y"}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


def test_a_line_typed_into_a_terminal_is_judged_fully_with_strict_off(make):
    # A terminal window runs outside the shell sandbox, so its hidden lines ask in every setting.
    gate, ctx = make()
    gatemod._sight_apps(ctx).add("windowsterminal")
    d = gate.check(terminal(), {"text": "d^el notes.txt\n"}, ctx)
    assert d.verdict == "ask" and {"opaque_command", "delete"} <= set(d.kinds), d


def test_a_hard_deny_typed_into_a_terminal_is_refused_with_strict_off(make):
    gate, ctx = make(mode="goal", rules={"allow": ["screen_type"]})
    gatemod._sight_apps(ctx).add("windowsterminal")
    d = gate.check(terminal(), {"text": "Format-Volume -DriveLetter D\n"}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


def test_a_network_path_still_asks_with_strict_off(make):
    gate, ctx = make(mode="goal")
    t = tool("file_read", "read", lambda a, c: {"path": a["path"]})
    d = gate.check(t, {"path": r"\\fileserver\share\notes.txt"}, ctx)
    assert (d.verdict, d.kind) == ("ask", "network_path"), d
