"""The cuse-hands gate: rules first, Jev only raises, and anything but a clear yes is a no."""
import os

import pytest

from agent import panel
from agent.hands import consent, risk
from agent.panel import edge


def jev(p):
    """decide.ask's stand-in: Jev says yes with probability `p` to the one question."""
    asked = []

    def ask(state, questions):
        asked.append((state, questions))
        return {k: {"noul": p} for k in questions}, {}
    ask.asked = asked
    return ask


def down(state, questions):
    raise RuntimeError("Jev is down")


def test_the_rules_set_the_floor():
    assert risk.by_rules("Get-ChildItem C:\\").level == risk.READ
    assert risk.by_rules("Remove-Item notes.txt").level == risk.HIGH
    assert risk.by_rules("Stop-Process -Id 42").level == risk.HIGH
    assert risk.by_rules("Move-Item a.txt b.txt").level == risk.RISKY
    for system in ("Set-ItemProperty HKCU:\\X -Name Y -Value 1", "winget install foo", "pip install x",
                   "netsh advfirewall set allprofiles state off", "bcdedit /set x"):
        assert risk.by_rules(system).level == risk.HIGH, system


def test_jev_may_only_raise():
    sure = risk.judge("Get-ChildItem", ask=jev(0.02))
    assert sure.level == risk.READ and sure.jev == {"changes": 0.02}
    unsure = risk.judge("Get-ChildItem", ask=jev(0.3))     # not 90% sure it changes nothing
    assert unsure.level == risk.RISKY
    harmless = risk.judge("Move-Item a.txt b.txt", ask=jev(0.0))
    assert harmless.level == risk.RISKY                     # a "no harm" never lowers the rules
    harmful = risk.judge("Move-Item a.txt b.txt", ask=jev(0.7))
    assert harmful.level == risk.HIGH


def test_high_is_not_asked_about_and_jev_down_takes_nothing_on_trust():
    ask = jev(0.0)
    assert risk.judge("Remove-Item x", ask=ask).level == risk.HIGH and not ask.asked
    v = risk.judge("Get-Content x", ask=down)
    assert v.level == risk.RISKY and "Jev could not be asked" in v.why[-1]
    assert risk.judge("Move-Item a b", ask=down).level == risk.RISKY


def test_jev_reads_the_command_and_its_folder(tmp_path):
    ask = jev(0.0)
    (tmp_path / "notes.txt").write_text("hello")
    risk.judge("Get-Content notes.txt missing.txt", cwd=tmp_path, ask=ask)
    state, questions = ask.asked[0]
    assert state["folder"] == str(tmp_path) and list(questions) == ["changes"]
    assert state["paths"] == {"notes.txt": "a file of 5 bytes"}     # what is there, not what is not


def test_what_code_can_see_is_a_rule(tmp_path):
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path / "src.txt").write_text("s")
    empties = risk.by_rules("Get-Content notes.txt | Set-Content notes.txt", tmp_path)
    assert empties.level == risk.HIGH and "empties it" in empties.why[-1]
    assert risk.by_rules("gc notes.txt | sc copy.txt", tmp_path).level == risk.READ   # a new file
    assert risk.by_rules("gc src.txt | sc notes.txt", tmp_path).level == risk.RISKY
    assert risk.by_rules("Copy-Item src.txt notes.txt", tmp_path).why[-1] == "it copies over notes.txt, which is there"


def test_a_write_is_risky_and_in_windows_high(tmp_path):
    assert risk.for_write(tmp_path / "new.txt").level == risk.READ          # a new file is noted, not asked
    (tmp_path / "old.txt").write_text("x")
    assert risk.for_write(tmp_path / "old.txt").level == risk.RISKY
    windows = os.environ.get("SystemRoot", r"C:\Windows")
    assert risk.for_write(os.path.join(windows, "System32", "drivers", "etc", "hosts")).level == risk.HIGH


@pytest.fixture
def card(monkeypatch):
    """The panel's stand-in: answers every card with `card.answer`, keeps what it was sent."""
    sent = []
    monkeypatch.setattr(panel, "connect", lambda start=False: True)

    def put(request, timeout=None):
        sent.append((request, timeout))
        return put.answer
    put.answer, put.sent = True, sent
    monkeypatch.setattr(panel, "put", put)
    return put


def test_risky_is_the_panel_alone(card, monkeypatch):
    monkeypatch.setattr(consent, "hello", lambda m: pytest.fail("Hello is for high only"))
    assert consent.ask(risk.RISKY, "Move-Item a b", "E:\\x", ["it moves files"])[0]
    request, timeout = card.sent[0]
    assert request["danger"] and request["category"] == "hands" and not request["hello"]
    assert timeout == consent.WAIT


def test_high_needs_the_panel_and_the_windows_prompt(card, monkeypatch):
    monkeypatch.setattr(consent, "uac", lambda m: (False, "refused: the Windows prompt was cancelled"))
    assert consent.ask(risk.HIGH, "Remove-Item x", "", ["it deletes"]) == \
        (False, "refused: the Windows prompt was cancelled")
    assert card.sent[0][0]["hello"]                 # the card says a Windows prompt comes next
    monkeypatch.setattr(consent, "uac", lambda m: (True, ""))
    assert consent.ask(risk.HIGH, "Remove-Item x", "", ["it deletes"])[0]


@pytest.mark.parametrize("answer", [False, None, panel.NOBODY, panel.TIMED_OUT])
def test_anything_but_a_yes_is_a_no(card, monkeypatch, answer):
    monkeypatch.setattr(consent, "uac", lambda m: pytest.fail("no Windows prompt after a no"))
    card.answer = answer
    allowed, how = consent.ask(risk.HIGH, "Remove-Item x", "", ["it deletes"])
    assert not allowed and how.startswith("refused")


def test_no_panel_is_a_no(monkeypatch):
    monkeypatch.setattr(panel, "connect", lambda start=False: False)
    assert consent.ask(risk.RISKY, "Move-Item a b", "", []) == (False, "refused: no cuse panel to ask the person in")


def test_the_edges_run_red_while_hands_asks():
    hands = {"kind": "ask", "request": {"kind": "approval", "danger": True}}
    assert edge.state_of(hands, None, False) == ("danger", False)
    assert edge.state_of({"kind": "answered"}, "danger", False) == (None, False)
    assert edge.state_of(hands, "working", True) == ("danger", True)
    assert edge.state_of({"kind": "answered"}, "danger", True) == ("working", True)
    assert edge.state_of({"kind": "ask", "request": {}}, "working", True) == ("waiting", True)
    assert "danger" in edge.DEFAULTS


def test_screen_edge_overlay_is_opt_in():
    """A desktop-wide visual effect must never appear without a person's choice."""
    assert edge.DEFAULTS["edge"] is False


def test_the_hook_backs_up_on_a_yes_and_denies_on_a_no(tmp_path, monkeypatch):
    from agent.hands import hook
    monkeypatch.setattr(hook, "BACKUPS", tmp_path / "backups")
    monkeypatch.setattr(risk.decide, "ask", jev(0.0))
    (tmp_path / "notes.txt").write_text("keep me")
    event = {"tool_name": "PowerShell", "cwd": str(tmp_path),
             "tool_input": {"command": "Copy-Item src.txt notes.txt"}}
    said = hook.decide(event, ask=lambda *a: (True, "allowed by the person"))["hookSpecificOutput"]
    assert said["permissionDecision"] == "allow"
    change = next((tmp_path / "backups").iterdir())
    assert (change / "0_notes.txt").read_text() == "keep me"
    said = hook.decide(event, ask=lambda *a: (False, "refused by the person"))["hookSpecificOutput"]
    assert said["permissionDecision"] == "deny" and "ask the person" in said["permissionDecisionReason"]
    edit = {"tool_name": "Edit", "cwd": str(tmp_path),
            "tool_input": {"file_path": "notes.txt", "old_string": "keep", "new_string": "lose"}}
    seen = []
    hook.decide(edit, ask=lambda *a: seen.append(a) or (False, "no"))
    assert seen[0][0] == risk.RISKY and "keep\n->\nlose" in seen[0][2]


def test_the_hook_is_silent_on_reads_and_other_tools(tmp_path, monkeypatch):
    from agent.hands import hook
    monkeypatch.setattr(risk.decide, "ask", jev(0.0))
    never = lambda *a: pytest.fail("a read is not asked about")
    assert hook.decide({"tool_name": "Bash", "cwd": str(tmp_path), "tool_input": {"command": "git status"}},
                       ask=never) is None
    assert hook.decide({"tool_name": "Read", "tool_input": {"file_path": "x"}}, ask=never) is None


def test_the_hook_failing_is_a_no(monkeypatch, capsys):
    from agent.hands import hook
    import io, json, sys
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    hook.main()
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_a_new_file_is_noted_with_its_size(tmp_path, monkeypatch):
    from agent.hands import hook
    said = hook.decide({"tool_name": "Write", "cwd": str(tmp_path),
                        "tool_input": {"file_path": "report.csv", "content": "x" * 2048}},
                       ask=lambda *a: pytest.fail("a new file is not asked about"))
    assert said == {"systemMessage": f"cuse-hands: new file {tmp_path / 'report.csv'}, 2.0 KB"}
    assert risk.by_rules("Copy-Item a.txt b.txt", tmp_path).level == risk.READ
