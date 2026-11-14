"""app_open is judged as starting an app, never as a write to the file it opens."""
from types import SimpleNamespace

from cuse.gate import classify
from cuse.types import Tool, ToolResult


def _tool(facts):
    return Tool(name="app_open", description="", parameters={}, toolset="app", effect="act",
                run=lambda a, c: ToolResult(""), facts=lambda a, c: facts)


def test_opening_an_existing_file_in_its_app_is_not_an_overwrite(tmp_path):
    target = tmp_path / "notes.txt"
    target.write_text("mine")
    ctx = SimpleNamespace(workdir=tmp_path, state={}, goal="", session=None)
    call = classify(_tool({"app": "notepad", "path": str(target)}), {"target": str(target)}, ctx)
    assert not call.kinds and not call.backup and not call.hard


def test_a_risky_app_is_asked_as_a_system_call(tmp_path):
    ctx = SimpleNamespace(workdir=tmp_path, state={}, goal="", session=None)
    call = classify(_tool({"app": "regedit", "path": "", "kind": "system", "why": "risky"}), {"target": "regedit"}, ctx)
    assert "system" in call.kinds
