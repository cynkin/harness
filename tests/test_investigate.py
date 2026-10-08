"""agent/investigate: a read-only investigator that gathers bug evidence for Agent Y."""
import json
import re
from pathlib import Path

import pytest

from agent import investigate
from agent.investigate import agent_y, collect, redact
from agent.investigate.workspace import OutsideWorkspace, Workspace

SOURCE = Path(investigate.__file__).parent

# Anything that runs a program, sends input, changes a window or a process, or
# deletes or moves a file. The investigator only reads.
FORBIDDEN = ["subprocess", "os.system", "Popen", "startfile", "ShellExecute", "shutil", "pyautogui",
             "unlink(", "os.remove", "rmdir", ".rename(", "replace(Path", "SendKeys", "SetValue", ".Click(",
             "Invoke(", ".kill(", ".terminate(", ".suspend(", "PostMessage", "SendMessage", "SendInput",
             "keybd_event", "mouse_event", "SetForegroundWindow", "SetFocus", "clipboard.write",
             "primitives.type_text", "exec(", "eval(", "importlib"]


@pytest.mark.parametrize("path", sorted(SOURCE.glob("*.py")), ids=lambda p: p.name)
def test_the_investigator_has_no_way_to_run_change_or_type(path):
    code = path.read_text(encoding="utf-8")
    assert [word for word in FORBIDDEN if word in code] == []
    # Files are opened to read; only workspace.py writes, and only inside its folder.
    opens = re.findall(r"(?<![\w.])open\(([^)]*)\)", code)      # the builtin: Image.open only reads
    assert all('"rb"' in o for o in opens), opens
    if path.name != "workspace.py":          # a picture encoded for the channel is saved to memory
        assert not re.search(r"write_text|write_bytes|mkdir|\.save\((?!buf,)", code)


def test_the_workspace_writes_nowhere_but_inside_itself(tmp_path):
    ws = Workspace(tmp_path)
    assert ws.write({"a": 1}, "evidence", "x.json").read_text(encoding="utf-8").strip().startswith("{")
    for escape in (("..", "..", "outside.txt"), (str(tmp_path.parent / "elsewhere.txt"),),
                   ("evidence", "..", "..", "..", "x")):
        with pytest.raises(OutsideWorkspace):
            ws.write("no", *escape)
    assert not (tmp_path.parent / "elsewhere.txt").exists()


def test_two_pictures_of_one_thing_are_both_kept(tmp_path):
    from PIL import Image
    ws = Workspace(tmp_path)
    first = ws.save_image(Image.new("RGB", (2, 2)), "evidence", "shot.png")
    second = ws.save_image(Image.new("RGB", (2, 2)), "evidence", "shot.png")
    assert first != second and first.exists() and second.exists()


def test_secrets_never_reach_agent_y():
    env = "DEEPSEEK_API_KEY=sk-abcdefghijklmnopqrstuvwx\nMODEL=deepseek-flash\n"
    assert redact.text(env, Path(".env")) == "DEEPSEEK_API_KEY=<redacted>\nMODEL=<redacted>\n"
    said = redact.text('token: "ghp_abcdefghijklmnopqrstuvwxyz12" and Authorization: Bearer abc.def.ghi.jkl123 '
                       "at https://ana:hunter22@example.com/x, password=hunter22")
    assert "ghp_" not in said and "abc.def" not in said and "hunter22" not in said
    assert "https://<redacted>@example.com/x" in said
    assert redact.text("exporting 42 rows to C:\\data\\report.csv") == "exporting 42 rows to C:\\data\\report.csv"


@pytest.mark.parametrize("path", [r"C:\Users\a\.ssh\id_ed25519", r"C:\certs\server.pem",
                                  r"C:\Users\a\AppData\Local\Google\Chrome\User Data\Default\Login Data",
                                  r"C:\Users\a\AppData\Roaming\Microsoft\Credentials\X"])
def test_files_that_only_hold_secrets_are_never_read(path, tmp_path):
    item = collect.run(Workspace(tmp_path), "evidence/x", "read_file", {"path": path})
    assert item["text"].startswith("Not collected:")


def test_a_log_is_read_from_its_end_and_lines_found_by_text(tmp_path):
    log = tmp_path / "app" / "app.log"
    log.parent.mkdir()
    log.write_text("\n".join(f"line {n}" for n in range(500)) + "\nERROR boom api_key=abcd1234\n")
    ws = Workspace(tmp_path / "ws")
    tail = collect.run(ws, "e", "read_file", {"path": str(log), "tail": 3})["text"]
    assert tail.endswith("line 498\nline 499\nERROR boom api_key=<redacted>")
    hits = collect.run(ws, "e", "find_text", {"path": str(tmp_path / "app"), "text": "boom"})["text"]
    assert "app.log:501: ERROR boom" in hits
    recent = collect.run(ws, "e", "recent_files", {"path": str(tmp_path / "app"), "minutes": 5})["text"]
    assert "app.log" in recent


def test_a_tool_that_does_not_exist_is_answered_not_run(tmp_path):
    item = collect.run(Workspace(tmp_path), "e", "run_command", {"command": "del C:\\x"})
    assert "only reads" in item["text"] and "never runs commands" in item["text"]


def test_long_evidence_keeps_its_start_and_its_end(tmp_path, monkeypatch):
    monkeypatch.setitem(collect.TOOLS, "big", (lambda ws, f, a: {"text": "A" * 5000 + "B" * 20000 + "C" * 5000},
                                               {}, ""))
    text = collect.run(Workspace(tmp_path), "e", "big", {})["text"]
    assert text.startswith("AAA") and text.endswith("CCC") and "characters cut" in text


def test_agent_y_without_a_status_is_asked_again_without_reasoning(monkeypatch):
    calls = []

    def post(messages, max_tokens, think):
        calls.append(think)
        return ({} if think else {"status": "diagnosed", "diagnosis": "x"}), "{}"

    monkeypatch.setattr(agent_y, "_post", post)
    reply, _ = agent_y.ask([{"role": "user", "content": "hi"}])
    assert calls == [True, False] and reply["status"] == "diagnosed" and reply["requests"] == []


def test_the_rounds_go_on_until_agent_y_diagnoses(tmp_path, monkeypatch):
    replies = iter([
        {"status": "need_more", "analysis": "a log may say", "requests": [
            {"tool": "read_file", "args": {"path": "C:\\app\\app.log"}, "why": "the error"}]},
        {"status": "need_user", "analysis": "need it again", "ask_user": "Click Export again",
         "requests": [{"tool": "screenshot", "args": {"window": "exporter"}}]},
        {"status": "diagnosed", "analysis": "done", "diagnosis": "the folder is missing",
         "solution": "create it", "confidence": 0.9, "requests": []},
    ])
    sent, asked, collected = [], [], []
    monkeypatch.setattr(investigate, "_plan_first", lambda window, path: [("system", {})])
    monkeypatch.setattr(investigate.collect, "run", lambda ws, folder, tool, args: collected.append(
        (folder, tool)) or {"tool": tool, "args": args, "text": f"{tool} says ok", "files": []})
    monkeypatch.setattr(investigate.agent_y, "ask",
                        lambda messages: (sent.append(list(messages)), (r := next(replies)), (r, json.dumps(r)))[-1])
    result = investigate.investigate("Export fails", root=tmp_path, ask_person=lambda q: asked.append(q) or "",
                                     log=lambda *a: None)
    assert result["status"] == "diagnosed" and result["diagnosis"] == "the folder is missing"
    assert collected == [("evidence/initial", "system"), ("evidence/round_01", "read_file"),
                         ("evidence/round_02", "screenshot")]
    assert len(asked) == 1 and "Click Export again" in asked[0]
    assert "The person did what you asked" in sent[2][-1]["content"]          # the screenshot came after
    root = Path(result["workspace"])
    assert root.parent == tmp_path
    for f in ("report.md", "conversation.json", "requests/round_01.json", "responses/round_03.json",
              "evidence/initial/evidence.md", "evidence/round_02/evidence.json"):
        assert (root / f).exists(), f
    assert "the folder is missing" in (root / "report.md").read_text(encoding="utf-8")


def test_when_the_rounds_run_out_agent_y_is_asked_for_its_diagnosis(tmp_path, monkeypatch):
    replies = iter([{"status": "need_more", "requests": [{"tool": "system"}]}] * 2
                   + [{"status": "stuck", "diagnosis": "best guess", "requests": []}])
    monkeypatch.setattr(investigate, "_plan_first", lambda window, path: [])
    monkeypatch.setattr(investigate.collect, "run", lambda *a: {"tool": a[2], "args": {}, "text": "", "files": []})
    monkeypatch.setattr(investigate.agent_y, "ask", lambda m: (r := next(replies), json.dumps(r)))
    result = investigate.investigate("bug", rounds=2, root=tmp_path, log=lambda *a: None)
    assert result["status"] == "stuck" and result["diagnosis"] == "best guess" and result["rounds"] == 3


def test_the_first_sweep_reads_the_bug_window_and_any_error_window_not_every_app(monkeypatch):
    shown = [{"title": "Chat - Messenger", "class": "Chrome_WidgetWin_1", "minimised": False, "not_responding": False},
             {"title": "Mail", "class": "Chrome_WidgetWin_1", "minimised": False, "not_responding": False},
             {"title": "Report exporter", "class": "#32770", "minimised": False, "not_responding": False},
             {"title": "Editor", "class": "Notepad", "minimised": False, "not_responding": True}]
    monkeypatch.setattr(collect, "all_windows", lambda: shown)
    read = [a["window"] for t, a in investigate._plan_first() if t == "window_text"]
    assert read == ["Chat - Messenger", "Report exporter", "Editor"]           # the front one, the odd ones
    read = [a["window"] for t, a in investigate._plan_first(window="exporter") if t == "window_text"]
    assert read == ["exporter", "Report exporter", "Editor"]
    whole = next(a for t, a in investigate._plan_first() if t == "screenshot" and a.get("name") == "screen")
    assert whole["unread"]                                   # kept for the person, its text not sent


# ------------------------------------------------------------------ the live channel (MCP)

def _call(tool, args=None):
    import asyncio
    from mcp.client import Client
    from agent.investigate.server import server

    async def go():
        async with Client(server) as client:
            if tool is None:
                return (await client.list_tools()).tools
            return await client.call_tool(tool, args or {})
    return asyncio.run(go())


def test_every_tool_on_the_channel_is_read_only():
    tools = _call(None)
    assert {t.name for t in tools} >= set(collect.TOOLS) | {"start_investigation", "ask_person",
                                                            "finish_investigation"}
    assert all(t.annotations.read_only_hint and not t.annotations.destructive_hint for t in tools)


def test_a_call_on_the_channel_is_collected_saved_and_pictures_come_back_as_images(tmp_path, monkeypatch):
    from PIL import Image
    from agent.investigate import server
    monkeypatch.setattr(server, "session", server.Session())
    monkeypatch.setattr(server.session, "ws", Workspace(tmp_path))
    picture = tmp_path / "shot.png"
    Image.new("RGB", (3000, 1000)).save(picture)
    monkeypatch.setitem(collect.TOOLS, "screenshot", (lambda ws, f, a: {"text": f"pictured {a}",
                                                                        "files": [picture]}, {}, ""))
    result = _call("screenshot", {"window": "exporter"})
    assert [c.type for c in result.content] == ["text", "image"]
    assert result.content[0].text == "pictured {'window': 'exporter'}"      # no region: not passed on
    root = server.session.ws.root
    assert json.loads((root / "requests" / "live_001.json").read_text())["args"] == {"window": "exporter"}
    assert (root / "evidence" / "live_001" / "evidence.json").exists()
    said = _call("finish_investigation", {"diagnosis": "the folder is missing", "solution": "create it"})
    assert "report.md" in said.content[0].text
    assert "the folder is missing" in (root / "report.md").read_text(encoding="utf-8")
