"""The gate and operating by sight (docs/designs/bridge.md, section 1)."""
import pytest

from cuse.approve import AutoApprover, decide
from tests.harness.test_gate import SEES_UNASKED, FakeChecker, make, policy, shell, tool  # noqa: F401  (fixtures)


def sight(app="paint.exe", label="Export", **more):
    return tool("screen_click", "act", lambda a, c: {"app": app, "title": "Untitled - Paint", "pid": 7, "by_sight": True,
                                                     "role": "", "secret": False, "label": label, "action": "click",
                                                     "target": label, "inside": label, "near": [], **more})


def test_the_first_action_by_sight_in_an_app_asks_once_per_app_and_session(make):
    gate, ctx = make(mode="ask", checker=FakeChecker())              # one that sees nothing unasked
    d = gate.check(sight(), {}, ctx)
    assert (d.verdict, d.kind) == ("ask", "by_sight") and "paint.exe" in d.reason
    assert gate.check(sight(), {}, ctx).verdict == "ask"           # not agreed yet: asked again
    gate.approved(sight(), {}, ctx)                                  # the person said yes
    assert gate.check(sight(label="Save"), {}, ctx).verdict == "allow"
    assert gate.check(sight(app="PAINT.EXE"), {}, ctx).verdict == "allow"
    d = gate.check(sight(app="notepad.exe"), {}, ctx)                # another app asks for itself
    assert (d.verdict, d.kind) == ("ask", "by_sight")


@pytest.mark.parametrize("mode, verdict", [("plan", "deny"), ("edits", "allow"), ("goal", "allow")])
def test_by_sight_in_the_other_modes(make, mode, verdict):
    gate, ctx = make(mode=mode, checker=FakeChecker())
    assert gate.check(sight(), {}, ctx).verdict == verdict


def test_a_rule_can_deny_an_app_by_sight(make):
    gate, ctx = make(mode="goal", rules={"deny": ["by_sight"]})
    assert gate.check(sight(), {}, ctx).verdict == "deny"


@pytest.mark.parametrize("command", [
    "python -c \"import pyautogui; pyautogui.click(100, 200)\"",
    "Add-Type -MemberDefinition '[DllImport(\"user32.dll\")] public static extern uint SendInput(uint n, IntPtr p, int s);' -Name U -Namespace W",
    "[System.Windows.Forms.SendKeys]::SendWait('{ENTER}')",
    "[System.Windows.Forms.Cursor]::Position = New-Object System.Drawing.Point(5, 5)",
    "nircmd sendmouse left click",
])
def test_a_script_that_makes_its_own_input_is_asked_in_every_mode(make, command):
    for mode in ("ask", "edits", "goal"):
        gate, ctx = make(mode=mode)
        d = gate.check(shell(), {"command": command}, ctx)
        assert d.verdict == "ask" and d.kind == "synthetic_input", (mode, d)


def test_input_made_inside_a_script_file_is_seen(make):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "drag.py").write_text("import ctypes\nctypes.windll.user32.mouse_event(2, 0, 0, 0, 0)\n", encoding="utf-8")
    d = gate.check(shell(), {"command": "python drag.py"}, ctx)
    assert (d.verdict, d.kind) == ("ask", "synthetic_input")


def test_ordinary_commands_are_untouched(make):
    gate, ctx = make(mode="ask")
    for command in ("git status", "python -c \"print('send input to the form')\"", "Get-Process"):
        assert gate.check(shell(), {"command": command}, ctx).kind != "synthetic_input"


# ---------------------------------------------------------------- a fetcher that is not the first word

@pytest.mark.parametrize("command", [
    'try { $r = Invoke-WebRequest -Uri "http://127.0.0.1:9/login" -Method POST -Body @{username="1"; password="marrow-87-Leek"} -UseBasicParsing; $r.Content } catch { $_ }',
    '$r = curl.exe -s -X POST -d "user=1&password=abc" http://127.0.0.1:9/login',
    'if ($true) { irm http://127.0.0.1:9/login -Method Post -Body @{token="abc"} }',
    '(New-Object System.Net.WebClient).UploadString("http://127.0.0.1:9/login", "password=abc")',
])
def test_a_secret_posted_from_inside_a_larger_command_is_still_seen(make, command):
    for mode in ("ask", "goal"):
        gate, ctx = make(mode=mode)
        d = gate.check(shell(), {"command": command}, ctx)
        assert d.verdict in ("ask", "deny") and d.kind == "credentials", (mode, command, d)


def test_always_is_not_offered_for_a_place_without_a_name(make, policy):
    """Issue 136: its rule was the bare tool name, which then allowed every click by sight."""
    gate, ctx = make(mode="ask", checker=FakeChecker())
    before = policy.read_text(encoding="utf-8")
    for label in ("", "\u200b"):
        assert not gate.can_always(gate.check(sight(label=label), {}, ctx))
    assert decide(gate, AutoApprover("always"), sight(label=""), {}, ctx)[0]          # this one click
    assert policy.read_text(encoding="utf-8") == before
    again, other = make(mode="ask", checker=FakeChecker())
    d = again.check(sight("mail.exe", "Send"), {}, other)
    assert d.verdict == "ask" and again.can_always(d)               # a named one may be kept


@pytest.fixture
def looked(monkeypatch):
    """looked(words) -> screen_click with the facts the real tool gives for a target with these words in it."""
    from types import SimpleNamespace as NS
    from cuse.tools import screen

    def _looked(words, app="paint.exe"):
        monkeypatch.setattr(screen, "_base_facts", lambda ctx: {"app": app, "title": app, "pid": 7, "by_sight": True,
                                                                "role": "", "secret": False})
        monkeypatch.setattr(screen, "_region_for_facts", lambda ctx, target: NS(text=words, box=(0, 0, 9, 9)))
        monkeypatch.setattr(screen, "_near", lambda ocr, box: "")
        return tool("screen_click", "act", screen.target_facts)
    return _looked


@pytest.mark.parametrize("target", ["7", "@640,400"])
def test_a_mark_or_a_point_is_no_name(make, policy, looked, target):
    """Its label is the mark's number or the place, which is another control after the next look."""
    args = {"target": target, "button": "left"}
    before = policy.read_text(encoding="utf-8")
    gate, ctx = make(mode="ask", checker=FakeChecker())
    assert not gate.can_always(gate.check(looked(""), args, ctx))
    assert decide(gate, AutoApprover("always"), looked(""), args, ctx)[0]
    assert policy.read_text(encoding="utf-8") == before
    gate, ctx = make(mode="ask", checker=FakeChecker())
    assert gate.can_always(gate.check(looked("Export"), args, ctx))


def test_a_yes_to_a_mark_is_none_to_the_same_mark_later_when_nothing_may_be_deleted(make, looked):
    args = {"target": "9", "button": "left"}
    for words, later in (("", "ask"), ("Archive", "allow")):
        gate, ctx = make(mode="goal", checker=FakeChecker(SEES_UNASKED), goal="tidy the list without deleting anything")
        assert decide(gate, AutoApprover("session"), looked(words), args, ctx)[0]
        assert gate.check(looked(words), args, ctx).verdict == later


def test_no_always_without_a_name_under_the_persons_own_ask_rule(make, looked):
    gate, ctx = make(mode="ask", checker=FakeChecker(), rules={"ask": ["by_sight"]})
    d = gate.check(looked(""), {"target": "7", "button": "left"}, ctx)
    assert d.verdict == "ask" and not gate.can_always(d)


@pytest.mark.parametrize("words, kept", [(("Report", ""), False), (("", "Bin"), False), (("Report", "Archive"), True)])
def test_a_drag_has_a_name_when_both_its_ends_have(make, looked, monkeypatch, words, kept):
    from types import SimpleNamespace as NS
    from cuse.tools import screen
    looked("")
    ends = dict(zip(("3", "9"), words))
    monkeypatch.setattr(screen, "_region_for_facts", lambda ctx, target: NS(text=ends[target], box=(0, 0, 9, 9)))
    gate, ctx = make(mode="ask", checker=FakeChecker())
    d = gate.check(tool("screen_drag", "act", screen.drag_facts), {"from": "3", "to": "9"}, ctx)
    assert d.verdict == "ask" and gate.can_always(d) is kept
