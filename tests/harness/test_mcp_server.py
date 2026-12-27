"""cuse-mcp (docs/designs/cuse-mcp.md): every cuse tool and the cuse_* debugging tools over MCP."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

from cuse import mcp_server
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the served device tools are Windows'")


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)         # the server's working folder: reads in it need no question
    s = mcp_server.Server("goal", config=Config(root=tmp_path), root=tmp_path / "sessions")
    yield s
    s.close()


def _text(out) -> str:
    return " ".join(getattr(c, "text", str(c)) for c in (out if isinstance(out, (list, tuple)) else [out]))


def test_every_available_tool_but_the_loop_only_ones_is_served(server):
    want = {t.name for t in registry.all_tools() if t.available()} - mcp_server.LOOP_ONLY
    assert set(server.device.tools) >= want
    assert not set(server.device.tools) & mcp_server.LOOP_ONLY
    assert server.device.session.events()[0]["source"] == "mcp_server"


def test_the_mode_is_full_auto_by_default_and_hard_denies_stay(server, tmp_path):
    assert server.mode == "goal"
    secret = str(Path.home() / ".ssh" / "id_rsa")
    check = json.loads(server.gate_check("read_file", {"path": secret}))
    got = server.device.call("read_file", {"path": secret})
    assert check["verdict"] == "deny" and not got.ok and check["reason"] in got.text
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    check = json.loads(server.gate_check("read_file", {"path": str(tmp_path / "a.txt")}))
    assert check["verdict"] == "allow"
    assert server.device.call("read_file", {"path": str(tmp_path / "a.txt")}).ok
    # Full auto does not make every ask a yes: what the gate still asks goes to the client, and
    # with nobody to ask it is a no (mcp_device's rule).
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("x", encoding="utf-8")
    try:
        if json.loads(server.gate_check("read_file", {"path": str(outside)}))["verdict"] == "ask":
            assert not server.device.call("read_file", {"path": str(outside)}).ok
    finally:
        outside.unlink()


def test_gate_check_names_an_unknown_tool(server):
    assert "not one of the tools" in server.gate_check("no_such_tool", {})


def test_sessions_page_and_ids_are_checked(server):
    root = server.sessions_root
    s = Session.new("look at x", root=root)
    for i in range(5):
        s.append("tool", call_id=f"c{i}", name="read_file", args={"path": "x"}, content="y" * 5000, ok=True)
    got = json.loads(server.session(s.id, 0, 3))
    assert [e["seq"] for e in got["events"]] == [0, 1, 2] and got["next start"] == 3
    assert len(got["events"][1]["content"]) < 2100              # [limits] mcp_server.event_chars
    only = json.loads(server.session(s.id, 0, 50, "tool"))
    assert {e["type"] for e in only["events"]} == {"tool"}
    assert any(r["id"] == s.id for r in json.loads(server.sessions(10)))
    for bad in ("..", "../x", "..\\x", "C:/Windows", s.id + "/.."):
        with pytest.raises(ValueError):
            server.session(bad)
    assert "read_file" in server.timeline(s.id)


def test_replay_runs_the_logged_call_through_the_gate_again(server, tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("now", encoding="utf-8")
    s = Session.new("read r", root=server.sessions_root)
    e = s.append("tool", call_id="c1", name="read_file", args={"path": str(f)}, content="then", ok=True)
    got = json.loads(server.replay(s.id, e["seq"]))
    assert got["then"]["text"] == "then" and got["now"]["ok"] and "now" in got["now"]["text"]
    assert "not a tool call" in server.replay(s.id, 0)


def test_a_run_cannot_be_above_the_servers_mode(tmp_path):
    s = mcp_server.Server("ask", config=Config(root=tmp_path), root=tmp_path / "sessions")
    try:
        assert "cannot be above" in s.run_start("say hi", mode="goal")
        assert "give the run a goal" in s.run_start("  ")
    finally:
        s.close()
    off = mcp_server.Server("goal", config=Config(root=tmp_path), root=tmp_path / "sessions", runs=False)
    try:
        assert "Runs are off" in off.run_start("say hi")
    finally:
        off.close()


def test_a_run_is_stopped_by_its_own_pid(server, monkeypatch):
    killed = []
    from cuse import processes

    class Proc:
        pid, returncode = 4242, None

        def poll(self):
            return None

        def wait(self, t):
            return 0
    server.runs["r1"] = mcp_server.Run("r1", Proc(), "g", Path.cwd(), Path("x"), set(), 0)
    monkeypatch.setattr(processes, "_kill_tree", lambda pid: killed.append(pid))
    assert "stopped" in server.run_stop("r1") and killed == [4242]
    assert "no run" in server.run_stop("r9")


def test_tool_view_shows_schemas_as_the_model_gets_them(server):
    got = json.loads(server.tool_view("read_file,nope"))
    t = registry.get("read_file")
    assert got[0]["parameters"] == t.parameters and got[0]["description"] == t.description
    assert got[1]["error"] == "no such tool"
    summary = json.loads(server.tool_view(toolsets="files"))
    assert "core" in summary["a run with toolsets"] and summary["schema tokens"] > 0


def test_the_mcp_server_lists_and_calls_through_the_gate(server, tmp_path):
    mcp = mcp_server.build(server)
    (tmp_path / "b.txt").write_text("bee", encoding="utf-8")

    async def go():
        listed = {t.name for t in await mcp.list_tools()}
        read = await mcp.call_tool("read_file", {"path": str(tmp_path / "b.txt")})
        denied = await mcp.call_tool("read_file", {"path": str(Path.home() / ".ssh" / "id_rsa")})
        status = await mcp.call_tool("cuse_status", {})
        check = await mcp.call_tool("cuse_gate_check", {"tool": "read_file", "args": {"path": "x"}})
        return listed, read, denied, status, check
    listed, read, denied, status, check = asyncio.run(go())
    assert {"read_file", "shell_run", "cuse_gate_check", "cuse_run_start", "cuse_replay"} <= listed
    assert "bee" in _text(read)
    assert "[not done]" in _text(denied) and "credential" in _text(denied)
    assert '"mode": "goal"' in _text(status)
    assert '"verdict"' in _text(check)


def test_cli_mcp_serve_goes_to_the_server(monkeypatch):
    from cuse import cli
    seen = []
    monkeypatch.setattr(mcp_server, "main", lambda argv: seen.append(argv) or 0)
    assert cli.mcp_command(["serve", "--mode", "ask"]) == 0 and seen == [["--mode", "ask"]]


def test_yes_asks_says_yes_except_to_defence_kinds(monkeypatch):
    from types import SimpleNamespace
    from cuse import runjob
    from cuse.types import Decision
    monkeypatch.setattr(runjob, "started_in_run_job", lambda: False)
    asked = []
    inner = SimpleNamespace(ask=lambda t, a, d: asked.append(d.kind) or "no")
    y = mcp_server.YesAsks(inner)
    t = SimpleNamespace(name="read_file")
    assert y.ask(t, {}, Decision("ask", "outside_read", "r")) == "once"
    assert y.ask(t, {}, Decision("ask", "secret", "r")) == "no" and asked == ["secret"]
    assert y.ask(t, {}, Decision("ask", "outside_read", "r", kinds=("outside_read", "from_content"))) == "no"
    assert y.ask(t, {}, Decision("ask", "outside_read", "r", source="organization")) == "no"
    assert mcp_server.YesAsks().ask(t, {}, Decision("ask", "credentials", "r")) == "no"
    monkeypatch.setattr(runjob, "started_in_run_job", lambda: True)     # a server a run started
    assert y.ask(t, {}, Decision("ask", "outside_read", "r")) == "no"


def test_yes_asks_on_the_server_reads_outside_the_working_folder(tmp_path, monkeypatch):
    from cuse import runjob
    monkeypatch.setattr(runjob, "started_in_run_job", lambda: False)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    (tmp_path / "out.txt").write_text("outside", encoding="utf-8")
    s = mcp_server.Server("goal", config=Config(root=tmp_path), root=tmp_path / "sessions",
                          approver=mcp_server.YesAsks())
    try:
        got = s.device.call("read_file", {"path": str(tmp_path / "out.txt")})
        assert got.ok and "outside" in got.text
        assert '"yes to asks (--yes-asks)": true' in s.status()
        assert not s.device.call("read_file", {"path": str(Path.home() / ".ssh" / "id_rsa")}).ok
    finally:
        s.close()
