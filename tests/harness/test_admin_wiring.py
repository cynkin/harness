"""The administrator helper switched on (21 Nov): reached only through shell_run(admin=true),
only with the tick, never from a child, and always judged as a change to Windows."""
from types import SimpleNamespace as NS

from cuse import elevated
from cuse.tools import shell


def ctx(tmp_path, **state):
    return NS(state=dict(state), depth=0, workdir=tmp_path, session=NS(dir=tmp_path))


def test_it_is_on_but_the_tick_is_still_needed(tmp_path, monkeypatch):
    assert elevated.ENABLED
    started = []
    monkeypatch.setattr(elevated.Helper, "run", lambda *a, **k: started.append(1) or {})
    r = shell.shell_run({"command": "whoami", "admin": True}, ctx(tmp_path))
    assert not r.ok and "has not ticked" in r.text and not started


def test_a_child_or_a_scheduled_run_never_gets_it(tmp_path):
    c = ctx(tmp_path, admin_auto=True)
    c.depth = 1
    assert "only the main agent" in shell.shell_run({"command": "whoami", "admin": True}, c).text
    assert "scheduled" in shell.shell_run({"command": "whoami", "admin": True},
                                          ctx(tmp_path, admin_auto=True, scheduled=True)).text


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
