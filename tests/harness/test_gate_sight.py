"""The gate and operating by sight (docs/designs/bridge.md, section 1)."""
import pytest

from tests.harness.test_gate import make, policy, shell, tool  # noqa: F401  (fixtures)


def sight(app="paint.exe", label="Export", **more):
    return tool("screen_click", "act", lambda a, c: {"app": app, "title": "Untitled - Paint", "pid": 7, "by_sight": True,
                                                     "role": "", "secret": False, "label": label, "action": "click",
                                                     "target": label, "inside": label, "near": [], **more})


def test_the_first_action_by_sight_in_an_app_asks_once_per_app_and_session(make):
    gate, ctx = make(mode="ask")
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
    gate, ctx = make(mode=mode)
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
