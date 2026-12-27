"""The administrator helper switched on (21 Nov): reached only through shell_run(admin=true),
only with the tick, never from a child, and always judged as a change to Windows."""
from threading import Event
from types import SimpleNamespace as NS

from cuse import elevated
from cuse.tools import shell


def ctx(tmp_path, mode="ask", approver=None, **state):
    return NS(state=dict(state), cancel=Event(), depth=0, workdir=tmp_path, session=NS(dir=tmp_path),
              config=NS(mode=mode), approver=approver)


def test_other_modes_ask_once_and_a_no_is_said_plainly(tmp_path, monkeypatch):
    from cuse.approve import AutoApprover
    assert elevated.ENABLED
    started = []
    monkeypatch.setattr(elevated.Helper, "run", lambda *a, **k: started.append(1) or {})
    no = AutoApprover("no")
    c = ctx(tmp_path, approver=no, visible=True)
    r = shell.shell_run({"command": "whoami", "admin": True}, c)
    assert not r.ok and "said no" in r.text and not started
    shell.shell_run({"command": "whoami", "admin": True}, c)
    assert len(no.asked) == 1                    # asked once a session, never again after a no


def test_other_modes_a_yes_is_kept_for_the_session(tmp_path):
    from cuse.approve import AutoApprover
    yes = AutoApprover("once")
    c = ctx(tmp_path, approver=yes, visible=True)
    assert elevated.ask_once(c, c.state, 0, {}, "ask") == ""
    assert elevated.ask_once(c, c.state, 0, {}, "ask") == "" and len(yes.asked) == 1


def test_nobody_to_ask_is_not_a_silent_refusal(tmp_path):
    c = ctx(tmp_path, visible=True)
    assert "nobody can be asked" in elevated.ask_once(c, c.state, 0, {}, "ask")


def test_another_harness_or_the_device_daemon_never_gets_it_even_in_full_auto(tmp_path):
    why = elevated.may_start({"no_admin": True}, 0, {}, mode="goal")
    assert why and "another harness" in why


def test_an_unattended_run_says_nobody_can_be_asked_and_keeps_no_no(tmp_path):
    from cuse.approve import DenyApprover
    c = ctx(tmp_path, approver=DenyApprover(), visible=True)
    why = elevated.ask_once(c, c.state, 0, {}, "ask")
    assert "nobody can be asked" in why and not c.state.get("admin_said_no")


def test_the_one_question_goes_in_the_approval_log(tmp_path):
    from cuse.approve import AutoApprover
    logged = []
    c = ctx(tmp_path, approver=AutoApprover("once"), visible=True)
    c.session = NS(dir=tmp_path, append=lambda event, **kw: logged.append((event, kw)))
    assert elevated.ask_once(c, c.state, 0, {}, "ask") == ""
    assert logged and logged[0][0] == "approval" and logged[0][1]["answer"] == "once"


def test_full_auto_allows_it_everywhere(tmp_path):
    for state, depth in (({"scheduled": True}, 0), ({"remote": True}, 0), ({}, 0), ({"visible": True}, 1)):
        assert elevated.may_start(state, depth, {}, mode="goal") == "", state
    assert "organization" in elevated.may_start({}, 0, {"admin_helper": False}, mode="goal")


def test_a_child_never_gets_it_outside_full_auto(tmp_path):
    c = ctx(tmp_path, admin_auto=True)
    c.depth = 1
    assert "only the main agent" in shell.shell_run({"command": "whoami", "admin": True}, c).text


def test_scheduled_remote_and_hidden_runs_ask_instead_of_refusing(tmp_path):
    from cuse.approve import AutoApprover
    for state in ({"scheduled": True}, {"remote": True}, {}):
        assert elevated.may_start(dict(state), 0, {}, mode="ask") == elevated.NEEDS_YES, state
        yes = AutoApprover("once")
        c = ctx(tmp_path, approver=yes, **state)
        assert elevated.ask_once(c, c.state, 0, {}, "ask") == "" and len(yes.asked) == 1, state


class _Slow:
    """An approver nobody answers: it waits its seconds, then no."""
    attended = True

    def __init__(self):
        self.seconds, self.waited = 300.0, []

    def ask(self, tool, args, decision):
        import time
        self.waited.append(self.seconds)
        time.sleep(self.seconds)
        return "no"


def test_the_owners_timeout_is_used_and_a_timeout_is_not_a_lasting_no(tmp_path, monkeypatch):
    from cuse import limits
    real = limits.value
    monkeypatch.setattr(limits, "value", lambda cfg, key: 0.6 if key == "elevated.ask_seconds" else real(cfg, key))
    slow = _Slow()
    c = ctx(tmp_path, approver=slow)
    why = elevated.ask_once(c, c.state, 0, {}, "ask")
    assert "in time" in why and slow.waited == [0.6] and slow.seconds == 300.0
    assert not c.state.get("admin_said_no")      # asked again next time


def test_the_timeout_reaches_the_real_approver_behind_the_hooks(tmp_path, monkeypatch):
    from cuse import limits
    from cuse.loop import _HookedApprover
    real = limits.value
    monkeypatch.setattr(limits, "value", lambda cfg, key: 0.6 if key == "elevated.ask_seconds" else real(cfg, key))
    slow = _Slow()
    hooked = _HookedApprover(slow, NS(hook=lambda *a, **k: NS(blocked=False, notes=[], reason="")))
    c = ctx(tmp_path, approver=hooked)
    assert "in time" in elevated.ask_once(c, c.state, 0, {}, "ask")
    assert slow.waited == [0.6] and slow.seconds == 300.0 and "seconds" not in vars(hooked)


def test_a_yes_run_never_reaches_the_helper(tmp_path):
    from types import SimpleNamespace
    from cuse import cli
    from cuse.approve import AutoApprover
    args = SimpleNamespace(yes=True, sign_ins=False, admin=False, bot_checks=None)
    state = cli.run_state(args)
    assert state.get("no_admin")
    c = ctx(tmp_path, approver=AutoApprover("once"), **{k: v for k, v in state.items() if k != "ask_user"})
    assert "another harness" in elevated.ask_once(c, c.state, 0, {}, "ask")
    assert not cli.run_state(SimpleNamespace(yes=False, sign_ins=False, admin=False, bot_checks=None)).get("no_admin")


def test_a_program_answers_only_when_the_owner_switches_it_on(tmp_path, monkeypatch):
    from cuse import limits
    from cuse.loop import _HookedApprover
    from cuse.sdk import _CallbackApprover
    from cuse.rpc import _RpcApprover
    assert _RpcApprover.answers_itself
    real = limits.value
    for on in (0, 1):
        monkeypatch.setattr(limits, "value", lambda cfg, key, on=on: on if key == "elevated.program_yes" else real(cfg, key))
        prog = _CallbackApprover(lambda q, f: True)
        hooked = _HookedApprover(prog, NS(hook=lambda *a, **k: NS(blocked=False, notes=[], reason="")))
        c = ctx(tmp_path, approver=hooked)
        why = elevated.ask_once(c, c.state, 0, {}, "ask")
        if on:
            assert why == "" and len(prog.asked) == 1
        else:
            assert "program_yes" in why and not prog.asked and not c.state.get("admin_said_no")
    monkeypatch.setattr(limits, "value", real)
    assert limits.value(None, "elevated.program_yes") == 0      # off unless the owner turns it on


def test_an_sdk_callers_own_approver_is_marked_as_a_program(tmp_path, monkeypatch):
    from cuse import sdk, loop
    from cuse.approve import AutoApprover
    seen = {}
    monkeypatch.setattr(loop, "run", lambda goal, **kw: seen.setdefault("a", kw["approver"]))
    mine = AutoApprover("once")
    sdk.run("x", approver=mine, workdir=tmp_path, config=NS(mode="ask"), session=NS())
    assert seen["a"] is mine and getattr(mine, "answers_itself", False)
    logged = []
    c = ctx(tmp_path, approver=mine)
    c.session = NS(dir=tmp_path, append=lambda event, **kw: logged.append(kw))
    assert "program_yes" in elevated.ask_once(c, c.state, 0, {}, "ask") and not mine.asked
    assert logged and logged[0]["answer"] == "no"


def test_the_ask_wait_is_not_handed_to_the_helper():
    assert "elevated.program_yes" not in elevated.passed_keys()
    assert "elevated.ask_seconds" not in elevated.passed_keys()


def test_off_keeps_the_runs_usual_wait(tmp_path):
    from cuse.approve import AutoApprover
    yes = AutoApprover("once")
    yes.seconds = 300.0
    c = ctx(tmp_path, approver=yes)
    assert elevated.ask_once(c, c.state, 0, {}, "ask") == "" and yes.seconds == 300.0


def test_the_gate_always_asks_about_an_admin_command(tmp_path):
    from cuse import gate
    facts = shell.shell_facts({"command": "Get-Date", "admin": True}, ctx(tmp_path))
    assert facts["admin"] is True
    assert "admin" not in shell.shell_facts({"command": "Get-Date"}, ctx(tmp_path))


def test_reading_cuses_own_source_asks_but_its_work_folder_does_not(tmp_path):
    from pathlib import Path
    from cuse import gate
    c = NS(workdir=tmp_path, session=None, state={})
    assert "cuse's own program folder" in gate.outside_read_place(gate.SOURCE / "bench" / "fixtures" / "sites.py", c)
    assert gate.outside_read_place(Path(__import__("sys").prefix) / "Lib" / "os.py", c) == ""
    inside = NS(workdir=gate.SOURCE / "work", session=None, state={})
    assert gate.outside_read_place(gate.SOURCE / "work" / "a.txt", inside) == ""


def test_netsh_show_is_a_read_and_saved_wifi_passwords_are_refused():
    from cuse import gate
    assert not gate._changes_system("netsh wlan show interfaces", ".")
    assert gate._changes_system("netsh advfirewall set allprofiles state off", ".")
    assert gate._changes_system("netsh wlan show profiles; netsh wlan delete profile x", ".")
    assert gate.cred_store("netsh wlan show profile name=Home key=clear")
    assert not gate.cred_store("netsh wlan show profiles")


def test_a_read_only_run_keeps_the_cheap_check():
    from cuse import review
    reads = [{"type": "tool", "ok": True, "name": "shell_run", "args": {"command": "Get-NetAdapter | Format-List"}}]
    writes = [{"type": "tool", "ok": True, "name": "shell_run", "args": {"command": "Remove-Item x.txt"}}]
    assert not review.needed(reads, "Use Wi-Fi: 192.168.1.6")
    assert review.needed(writes, "done")
    assert review.needed([], "it is 42")
