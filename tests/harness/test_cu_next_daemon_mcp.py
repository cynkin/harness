"""computer-use-next.md sections 7 and 8: the MCP server, the manifest."""
import asyncio
import sys
from types import SimpleNamespace

import pytest

from cuse import gate
from cuse.config import Config
from cuse.types import Decision, Tool, ToolResult

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="named pipes, Windows")


# ------------------------------------------------------------------ section 8: the manifest

def tool(name, toolset):
    return Tool(name=name, description=name, parameters={}, run=lambda a, c: ToolResult("x"), toolset=toolset)


def test_manifest_parsing_fails_closed(tmp_path):
    m = gate.manifest_from({"toolsets": ["App", "screen"], "apps": [r"C:\Windows\notepad.exe"], "input": "background"})
    assert m == {"toolsets": ["app", "screen"], "apps": [r"c:\windows\notepad.exe"], "input": "background"}
    for bad in ({"shell": True}, {"input": "sometimes"}, {"apps": "notepad"}, {"toolsets": [""]}):
        with pytest.raises(ValueError):
            gate.manifest_from(bad)
    p = tmp_path / "m.toml"
    p.write_text('[manifest]\ntoolsets = ["app"]\n', encoding="utf-8")
    assert gate.load_manifest(p) == {"toolsets": ["app"], "input": "real"}


def test_no_manifest_is_todays_behaviour():
    assert gate.manifest_refusal(None, tool("shell_run", "shell"), {}, None) == ""


def test_manifest_refuses_tool_families_outside_it():
    m = gate.manifest_from({"toolsets": ["app", "screen"]})
    assert "shell" in gate.manifest_refusal(m, tool("shell_run", "shell"), {}, None)
    assert "browser" in gate.manifest_refusal(m, tool("browser_open", "browser"), {}, None)
    assert gate.manifest_refusal(m, tool("finish", "core"), {}, None) == ""
    assert gate.manifest_refusal(m, tool("app_read", "app"), {}, None) == ""


def test_manifest_background_input_refuses_real_input():
    m = gate.manifest_from({"input": "background"})
    assert "background input only" in gate.manifest_refusal(m, tool("screen_click", "screen"), {}, None)
    assert "background input only" in gate.manifest_refusal(m, tool("screen_move", "screen"), {}, None)
    assert gate.manifest_refusal(m, tool("app_click", "app"), {}, None) == ""


def test_manifest_apps_by_executable(monkeypatch):
    from cuse.tools import app
    m = gate.manifest_from({"apps": [r"C:\Windows\System32\notepad.exe"]})
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(pid=lambda h: 7, title=lambda h: "Untitled"))
    ctx = SimpleNamespace(state={"app_current": 5})
    monkeypatch.setattr(gate, "_exe_path", lambda pid: r"c:\windows\system32\notepad.exe")
    assert gate.manifest_refusal(m, tool("app_click", "app"), {"id": 1}, ctx) == ""
    monkeypatch.setattr(gate, "_exe_path", lambda pid: r"c:\windows\regedit.exe")
    assert "does not include" in gate.manifest_refusal(m, tool("app_click", "app"), {"id": 1}, ctx)
    monkeypatch.setattr(gate, "_exe_path", lambda pid: "")
    assert "could not be told" in gate.manifest_refusal(m, tool("app_click", "app"), {"id": 1}, ctx)
    assert gate.manifest_refusal(m, tool("app_list", "app"), {}, ctx) == ""
    assert "one window" in gate.manifest_refusal(m, tool("look", "system"), {"question": "?"}, ctx)


def test_the_gate_refuses_outside_the_manifest_before_anything_else(tmp_path):
    cfg = Config(root=tmp_path)
    cfg.policy_path = tmp_path / "policy.toml"
    cfg.manifest = gate.manifest_from({"toolsets": ["app"]})
    g = gate.Gate(cfg, None)
    d = g.check(tool("shell_run", "shell"), {"command": "dir"}, SimpleNamespace(state={}, session=None))
    assert d.verdict == "deny" and d.kind == "manifest"
    cfg.manifest = {"problem": "cuse.toml's [manifest] cannot be read (x)", "input": "background", "toolsets": []}
    d = g.check(tool("app_read", "app"), {}, SimpleNamespace(state={}, session=None))
    assert d.verdict == "deny" and "cannot be read" in d.reason


def test_a_bad_manifest_in_cuse_toml_fails_closed(tmp_path):
    from cuse import config
    p = tmp_path / "cuse.toml"
    p.write_text('[manifest]\ninput = "maybe"\n', encoding="utf-8")
    cfg = config.load(p)
    assert cfg.manifest["problem"] and cfg.manifest["toolsets"] == []


def test_background_manifest_keeps_app_windows_from_borrowing_input(monkeypatch):
    from cuse.tools import app

    class W:
        pass
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(window=lambda h: W()))
    ctx = SimpleNamespace(state={}, config=SimpleNamespace(manifest={"input": "background"}))
    assert app._surface(ctx, 5).no_real_input is True


# ------------------------------------------------------------------ section 7: the MCP server

class AskingGate:
    """A gate that asks before app_click and allows the rest."""

    def check(self, tool, args, ctx):
        return Decision("ask" if tool.name == "app_click" else "allow", "by_sight", "it presses a button")

    def backup_paths(self, tool, args, ctx):
        return []

    def remember(self, *a):
        return ""


def _device(tmp_path, monkeypatch, approver=None):
    from cuse import mcp_device
    from cuse.tools import registry
    ran = []
    tools = [Tool(name="app_read", description="Read a window", parameters={
                 "type": "object", "properties": {"window": {"type": "integer"}, "since": {"type": "integer"}},
                 "required": ["window"], "additionalProperties": False},
                 run=lambda a, c: ran.append(("app_read", a)) or ToolResult("WINDOW x"), toolset="app", effect="read"),
             Tool(name="app_click", description="Click", parameters={
                 "type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"],
                 "additionalProperties": False},
                 run=lambda a, c: ran.append(("app_click", a)) or ToolResult("clicked", changed=True),
                 toolset="app", effect="act")]
    monkeypatch.setattr(registry, "load", lambda: None)
    monkeypatch.setattr(registry, "tools_for", lambda sets: [t for t in tools if t.toolset in sets])
    monkeypatch.setattr(registry, "get", lambda n: None)
    dev = mcp_device.Device("ask", "", ("app",), config=Config(root=tmp_path), root=tmp_path / "sessions",
                            approver=approver)
    dev.ctx.gate = AskingGate()
    return dev, ran


def test_mcp_device_calls_pass_the_gate_and_an_ask_without_a_person_is_a_no(tmp_path, monkeypatch):
    dev, ran = _device(tmp_path, monkeypatch)
    assert dev.ctx.state["admin_auto"] is False                  # never the administrator helper
    assert dev.call("app_read", {"window": 0}).text == "WINDOW x"
    r = dev.call("app_click", {"id": 3})
    assert not r.ok and "Not run" in r.text and ("app_click", {"id": 3}) not in ran
    assert not dev.call("shell_run", {"command": "dir"}).ok


def test_mcp_device_lists_the_same_parameters_and_runs_through_the_server(tmp_path, monkeypatch):
    from cuse import mcp_device
    dev, ran = _device(tmp_path, monkeypatch, approver=SimpleNamespace(ask=lambda t, a, d: "once"))
    server = mcp_device.build(dev)

    async def go():
        listed = {t.name: t for t in await server.list_tools()}
        out = await server.call_tool("app_click", {"id": 4})
        return listed, out
    listed, out = asyncio.run(go())
    t = listed["app_read"]
    schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema")
    assert set(schema["properties"]) == {"window", "since"} and schema["required"] == ["window"]
    assert ("app_click", {"id": 4}) in ran
    assert "clicked" in str(out)


def test_elicit_approver_says_no_without_a_client_answer():
    from cuse import mcp_device
    a = mcp_device.ElicitApprover(asyncio.new_event_loop())
    assert a.ask(SimpleNamespace(name="app_click"), {}, Decision("ask", "x", "y")) == "no"
