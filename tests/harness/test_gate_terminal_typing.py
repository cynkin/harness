"""Keys and text typed into a terminal window are judged as the shell line they run
(internal notes, FF-038)."""
import pytest

from cuse import gate as gatemod
from tests.harness.test_gate import make, policy, tool  # noqa: F401  (fixtures)


def typing(name, app="windowsterminal", title="Windows PowerShell"):
    if name in ("app_key", "screen_key"):
        label = lambda a: f"keys {a.get('keys', '')}"                       # noqa: E731
    else:
        label = lambda a: "the field with the keyboard focus"               # noqa: E731
    extra = {"by_sight": True, "action": "type" if name == "screen_type" else "key"} if name.startswith("screen") else {}
    return tool(name, "act", lambda a, c: {"app": app, "title": title, "role": "", "secret": False,
                                           "label": label(a), **extra})


def run(gate, ctx, name, args, yes=False, **where):
    """Check a call and, when allowed, keep what it typed (as the loop does after approve). `yes`: the
    person approves it when it is asked (a command is asked where it is typed, before any Enter)."""
    t = typing(name, **where)
    gatemod._sight_apps(ctx).add(where.get("app", "windowsterminal"))   # operating it by sight: agreed
    d = gate.check(t, args, ctx)
    if yes:
        assert d.verdict == "ask", d
        gate.approved(t, args, ctx)
    return d


@pytest.mark.parametrize("name,args", [
    ("screen_type", {"text": "Remove-Item notes.txt\n"}),
    ("app_fill", {"text": "del notes.txt\r\n"}),
    ("app_key", {"keys": "d e l space n . t x t Enter"}),
])
def test_a_delete_typed_into_a_terminal_asks_as_a_delete(make, name, args):
    gate, ctx = make()
    d = run(gate, ctx, name, args)
    assert (d.verdict, d.kind) == ("ask", "delete"), d


def test_a_hard_denied_line_typed_into_a_terminal_is_refused(make):
    gate, ctx = make(mode="goal")
    d = run(gate, ctx, "screen_type", {"text": "format c: /q\n"})
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


def test_text_without_enter_is_kept_and_judged_at_the_enter(make):
    gate, ctx = make()
    run(gate, ctx, "screen_type", {"text": "Remove-Item notes.txt"}, yes=True)
    d = run(gate, ctx, "screen_key", {"keys": "Enter"})
    assert (d.verdict, d.kind) == ("ask", "delete"), d


def test_a_denied_call_keeps_nothing(make):
    gate, ctx = make(mode="goal")
    assert run(gate, ctx, "screen_type", {"text": "echo a"}).verdict == "allow"
    assert run(gate, ctx, "screen_type", {"text": "\nformat c: /q"}).verdict == "deny"      # before any Enter
    assert ctx.state["terminal_typed"][("windowsterminal", "Windows PowerShell")] == ("echo a", False)
    gate.approved(typing("screen_type"), {"text": " "}, ctx)       # an approved call is kept
    assert ctx.state["terminal_typed"][("windowsterminal", "Windows PowerShell")][0] == "echo a "


def test_a_hard_denied_line_kept_from_before_is_refused_at_the_enter(make):
    gate, ctx = make(mode="goal")
    ctx.state["terminal_typed"] = {("windowsterminal", "Windows PowerShell"): ("format c: /q", False)}
    assert run(gate, ctx, "screen_key", {"keys": "Enter"}).verdict == "deny"


def test_app_type_is_kept_and_judged_as_the_other_typing_tools(make):
    gate, ctx = make()
    assert run(gate, ctx, "app_type", {"text": "echo a"}).verdict == "allow"
    assert ctx.state["terminal_typed"][("windowsterminal", "Windows PowerShell")] == ("echo a", False)
    d = run(gate, ctx, "app_type", {"text": "\nd^el notes.txt\n"})
    assert d.verdict == "ask" and {"opaque_command", "delete"} <= set(d.kinds), d


def test_earlier_text_cannot_make_the_line_look_harmless(make):
    gate, ctx = make()
    assert run(gate, ctx, "screen_type", {"text": "echo "}).verdict == "allow"
    d = run(gate, ctx, "screen_type", {"text": "Remove-Item notes.txt\n"})
    assert (d.verdict, d.kind) == ("ask", "delete"), d


def test_escape_clears_the_kept_line(make):
    gate, ctx = make()
    run(gate, ctx, "screen_type", {"text": "Remove-Item notes.txt"})
    run(gate, ctx, "screen_key", {"keys": "Escape"})
    d = run(gate, ctx, "screen_type", {"text": "dir\n"})
    assert "delete" not in gatemod.classify(typing("screen_type"), {"text": "dir\n"}, ctx).kinds
    assert d.verdict == "allow", d


@pytest.mark.parametrize("keys", ["R e m o v e - I Tab Enter", "Up Enter", "ctrl+v Enter"])
def test_a_line_finished_by_completion_history_or_paste_asks(make, keys):
    gate, ctx = make()
    d = run(gate, ctx, "app_key", {"keys": keys})
    assert d.verdict == "ask" and "opaque_command" in d.kinds, d


def test_an_opaque_line_typed_into_a_terminal_asks(make):
    gate, ctx = make()
    d = run(gate, ctx, "screen_type", {"text": "d^el notes.txt\n"})
    assert d.verdict == "ask" and {"opaque_command", "delete"} <= set(d.kinds), d


def test_a_line_too_long_to_judge_asks(make):
    gate, ctx = make()
    d = run(gate, ctx, "screen_type", {"text": "echo " + "a" * 5000 + "\n"})
    assert d.verdict == "ask" and d.kind == "opaque_command", d


def test_a_harmless_line_in_a_terminal_is_allowed(make):
    gate, ctx = make()
    assert run(gate, ctx, "screen_type", {"text": "dir\n"}).verdict == "allow"


@pytest.mark.parametrize("app", ["notepad", "winword", "chrome"])
def test_typing_into_other_apps_keeps_no_terminal_line(make, app):
    gate, ctx = make()
    call = gatemod.classify(typing("screen_type", app=app, title="x"), {"text": "Remove-Item notes.txt\n"}, ctx)
    assert call.terminal is None


def test_each_window_keeps_its_own_line(make):
    gate, ctx = make()
    run(gate, ctx, "screen_type", {"text": "Remove-Item notes.txt"}, yes=True, title="one")
    d = run(gate, ctx, "screen_key", {"keys": "Enter"}, title="two")
    assert d.verdict == "allow", d
    d = run(gate, ctx, "screen_key", {"keys": "Enter"}, title="one")
    assert (d.verdict, d.kind) == ("ask", "delete"), d
