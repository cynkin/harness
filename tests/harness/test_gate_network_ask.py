"""Paths on another machine are judged from the call's words alone (internal notes, FF-064).

Looking at \\\\server\\share, even to ask whether it exists, makes Windows sign in there as the
person. So the gate reads no fact of such a call and asks; the hard-deny table still applies."""
import pytest

from cuse import gate as gatemod
from cuse import platform_paths, policy as policymod
from cuse.tools import app as apptools
from cuse.tools.registry import get
from tests.harness.test_gate import make, policy, shell, tool  # noqa: F401  (fixtures)


@pytest.mark.parametrize("text,host", [
    (r"\\server\share\a.txt", "server"),
    (r"\\?\UNC\srv\share", "srv"),
    ("file://srv/share/x", "srv"),
    (r'type "\\10.0.0.5\c$\x"', "10.0.0.5"),
    (r"dir \\evil.example\a", "evil.example"),
    (r"\\.\PhysicalDrive0", "device"),
    (r"\\?\GLOBALROOT\Device\x", "device"),
])
def test_network_and_device_paths_are_found(text, host):
    assert platform_paths.network_path(text) == host


@pytest.mark.parametrize("text", [
    r"\\?\C:\a\long\path", r"C:\Users\me\x.txt", "https://example.com/a//b", r"\\wsl$\Ubuntu\home",
    r"\\wsl.localhost\Ubuntu", "file:///C:/x", "echo a//b/c", 'grep -r "//" .', "",
])
def test_local_paths_and_urls_are_not(text):
    assert platform_paths.network_path(text) == ""


def test_slash_form_counts_on_windows_only():
    assert platform_paths.network_path("//server/share/x", windows=True) == "server"
    assert platform_paths.network_path("//server/share/x", windows=False) == ""


@pytest.fixture(autouse=True)
def guarded(network_looks):
    """conftest's guard: any look at a network path is refused, noted and fails the test."""
    return network_looks


@pytest.mark.parametrize("name,args", [
    ("read_file", {"path": r"\\server\share\notes.txt"}),
    ("list_dir", {"path": r"\\server\share"}),
    ("move_file", {"source": "x.txt", "destination": r"\\server\share\x.txt"}),
    ("shell_run", {"command": r"Get-Content \\server\share\notes.txt"}),
    ("app_open", {"target": r"\\server\share\report.docx"}),
])
def test_a_network_path_asks_and_is_never_looked_at(make, name, args):
    gate, ctx = make(mode="goal")
    d = gate.check(get(name), args, ctx)
    assert d.verdict == "ask" and "network_path" in d.kinds, d


def test_a_hard_denied_line_with_a_network_path_is_still_refused(make):
    gate, ctx = make(mode="goal", rules={"allow": ["shell_run"]})
    d = gate.check(shell(), {"command": r"sudo copy \\server\share\x ."}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


@pytest.mark.skipif(not platform_paths.WINDOWS, reason="Windows shares")
def test_this_pcs_own_drive_by_its_share_is_not_another_computer(make):
    """Issue 112: it is judged as the drive it is; any other share of this PC still asks."""
    assert gatemod.args_network_path({"path": r"\\localhost\C$\x"}) == ""
    assert gatemod.args_network_path({"command": r"type \\localhost\C$\x \\nas\o\y"}) == "nas"
    assert gatemod.args_network_path({"path": r"\\localhost\Users\x"}) == "localhost"


def test_text_a_call_writes_is_not_a_path(make):
    gate, ctx = make()
    call = gatemod.classify(tool("write_file", "write", lambda a, c: {"path": a["path"]}),
                            {"path": "notes.md", "content": r"the share is \\server\share"}, ctx)
    assert "network_path" not in call.kinds


def test_the_kind_has_a_policy_key_that_asks_by_default():
    assert gatemod.DEFAULT["network_path"] == "ask"
    assert gatemod.KIND_RULE["network_path"] == "network_paths"
    assert policymod.RULE_KINDS["network_paths"][0] == "ask"


def test_app_open_refuses_a_share_without_looking_at_it(monkeypatch):
    from pathlib import Path
    monkeypatch.setattr(Path, "exists", lambda self: (_ for _ in ()).throw(AssertionError("looked at")))
    spec, why = apptools._resolve(r"\\server\share\report.docx")
    assert spec is None and "another computer" in why


def test_the_loop_does_not_read_facts_to_group_a_network_call():
    from cuse import resources
    def facts(a, c):
        raise AssertionError("the facts of a network path were read")
    t = tool("read_file", "read", facts)
    assert resources.demand(t, {"path": r"\\server\share\x"}, None) == resources.Demand(frozenset({"*"}), exclusive=True)


@pytest.mark.parametrize("command", [
    r"del \\fileserver\c$\Program Files\cuse-keys\x",          # an admin share is read as its drive
    r"type \\fileserver\share\.ssh\id_rsa",                     # a credential folder by its names
])
def test_refusals_the_words_get_on_this_machine_still_hold(make, command):
    gate, ctx = make(mode="goal", rules={"allow": ["shell_run", "delete"]})
    ctx.state["gate_session"] = {("shell_run", k) for k in gatemod.DEFAULT}
    d = gate.check(shell(), {"command": command}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


def test_a_shared_delete_is_a_delete_too(make):
    gate, ctx = make()
    call = gatemod.classify(shell(), {"command": r"Remove-Item \\fileserver\share\old.txt"}, ctx)
    assert {"network_path", "delete"} <= set(call.kinds)


# ---------------------------------------------------------------- //host on Windows (laptop run, 26 Dec)

@pytest.fixture
def on_windows(monkeypatch):
    """The `//host/x` form counts only on Windows; these tests read it as Windows does."""
    monkeypatch.setattr(platform_paths, "WINDOWS", True)


def test_a_web_address_without_its_scheme_is_not_a_share(on_windows):
    assert gatemod.args_network_path({"url": "//example.com/x"}) == ""
    assert gatemod.args_network_path({"path": "//example.com/x"}) == "example.com"
    assert gatemod.args_network_path({"url": r"\\server\share\x"}) == "server"


def test_a_blocked_site_in_the_slash_form_is_still_refused(make, on_windows):
    gate, ctx = make(mode="free")
    text = ctx.config.policy_path.read_text(encoding="utf-8").replace("\nblocked = []", '\nblocked = ["blocked.example"]', 1)
    ctx.config.policy_path.write_text(text, encoding="utf-8")
    t = tool("browser_open", "act", lambda a, c: {"url": a["url"], "opens": True})
    d = gate.check(t, {"url": "//blocked.example/x"}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


def test_a_blocked_site_on_a_share_is_refused(make, on_windows):
    gate, ctx = make(mode="free")
    text = ctx.config.policy_path.read_text(encoding="utf-8").replace("\nblocked = []", '\nblocked = ["blocked.example"]', 1)
    ctx.config.policy_path.write_text(text, encoding="utf-8")
    d = gate.check(get("read_file"), {"path": r"\\blocked.example\share\x"}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d


def test_a_slash_path_in_the_docker_sandbox_is_the_containers_own(make, on_windows, monkeypatch):
    from cuse import sandbox
    monkeypatch.setattr(sandbox, "mode_for", lambda ctx: "docker")
    gate, ctx = make()
    assert gatemod.args_network_path({"command": "echo x > //work/policy.toml"}, ctx) == ""
    assert gatemod.args_network_path({"command": r"type \\server\share\x"}, ctx) == "server"
