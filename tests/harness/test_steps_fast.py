"""speed-screen.md 13, parts 2 and 3 in do_steps: the check line after read_after, and a list that
carries on into a dialog the list opened."""
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_steps import PLAN, done, go, of, reply
from .test_steps import tools   # noqa: F401  (autouse fixture: core and test tools only)


def test_read_after_says_it_is_the_check(tmp_path):
    registry.register(Tool(name="app_read", description="r",
                           parameters=params({"window": {"type": "integer"}, "mode": {"type": "string"}}),
                           run=lambda a, c: ToolResult("WINDOW after"), toolset="test", effect="read"))
    registry.register(Tool(name="app_fill", description="f", parameters=params({"id": {"type": "integer"}}),
                           run=lambda a, c: ToolResult("filled", changed=True), toolset="test", effect="act"))
    steps = [{"tool": "app_fill", "args": {"id": 1}, "expect": ""}]
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps, "read_after": True})), reply(done()))
    tool = [e for e in of(s, "tool") if e["name"] == "do_steps"][0]
    assert "This is the check: no need to read again." in tool["content"]


def test_a_list_carries_on_into_a_dialog_when_the_next_step_names_a_label(tmp_path):
    ran = []

    def opens(a, ctx):
        return ToolResult("it opened a dialog", changed=True, data={"surprise": "it opened a dialog"})

    registry.register(Tool(name="opener", description="o", parameters=params({}), run=opens, toolset="test",
                           effect="act"))
    registry.register(Tool(name="app_tap", description="c", parameters=params(
        {"label": {"type": "string"}, "id": {"type": "integer"}}, optional=("label", "id")),
        run=lambda a, c: ran.append(a) or ToolResult("clicked", changed=True), toolset="test", effect="act"))
    by_label = [{"tool": "opener", "args": {}, "expect": ""},
                {"tool": "app_tap", "args": {"label": "Save"}, "expect": ""}]
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": by_label})), reply(done()))
    tool = [e for e in of(s, "tool") if e["name"] == "do_steps"][0]
    assert "All 2 steps ran." in tool["content"] and ran == [{"label": "Save"}]
    by_id = [{"tool": "opener", "args": {}, "expect": ""}, {"tool": "app_tap", "args": {"id": 3}, "expect": ""}]
    ran.clear()
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": by_id})), reply(done()))
    tool = [e for e in of(s, "tool") if e["name"] == "do_steps"][0]
    assert "it opened a dialog" in tool["content"] and "Stopped" in tool["content"] and ran == []


def test_a_list_carries_on_into_a_dialog_with_a_step_on_the_window_worked_in(tmp_path):
    """speed-screen.md 14: a file dialog step names no control at all; another window's does stop."""
    ran = []
    registry.register(Tool(name="opener", description="o", parameters=params({}), toolset="test", effect="act",
                           run=lambda a, c: ToolResult("it opened a dialog", changed=True,
                                                       data={"surprise": "it opened a dialog"})))
    registry.register(Tool(name="app_save_to", description="s", parameters=params(
        {"path": {"type": "string"}, "window": {"type": "integer"}}, optional=("window",)),
        run=lambda a, c: ran.append(a) or ToolResult("saved", changed=True), toolset="test", effect="act"))
    steps = [{"tool": "opener", "args": {}, "expect": ""}, {"tool": "app_save_to", "args": {"path": "a.txt"}, "expect": ""}]
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps})), reply(done()))
    assert ran == [{"path": "a.txt"}]
    ran.clear()
    steps[1] = {"tool": "app_save_to", "args": {"path": "a.txt", "window": 2}, "expect": ""}
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps})), reply(done()))
    assert ran == []


def test_a_step_that_changed_nothing_lets_the_list_go_on_only_when_switched_on(tmp_path, monkeypatch):
    """speed-screen.md 16: no expect and not the last step; an expect or the last step still stops."""
    from cuse import limits
    ran = []
    registry.register(Tool(name="app_tap", description="c", parameters=params({"label": {"type": "string"}}),
                           run=lambda a, c: ran.append(a) or ToolResult("clicked: nothing changed",
                                                                         changed=a["label"] != "Clear"),
                           toolset="test", effect="act"))
    steps = [{"tool": "app_tap", "args": {"label": "Clear"}, "expect": ""},
             {"tool": "app_tap", "args": {"label": "One"}, "expect": ""}]
    real = limits.get
    monkeypatch.setattr(limits, "get", lambda c, k: 0 if k == "steps.unchanged_goes_on" else real(c, k))
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps})), reply(done()))
    assert "changed nothing" in of(s, "tool")[-2]["content"] and ran == [{"label": "Clear"}]
    monkeypatch.setattr(limits, "get", lambda c, k: 1 if k == "steps.unchanged_goes_on" else real(c, k))
    ran.clear()
    _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": steps})), reply(done()))
    tool = [e for e in of(s, "tool") if e["name"] == "do_steps"][0]
    assert "All 2 steps ran." in tool["content"] and "the list went on" in tool["content"] and len(ran) == 2
    for stops in ([dict(steps[0], expect="0"), steps[1]], [steps[1], steps[0]]):
        ran.clear()
        _, _, s = go(tmp_path, reply(PLAN, ("do_steps", {"steps": stops})), reply(done()))
        tool = [e for e in of(s, "tool") if e["name"] == "do_steps"][0]
        assert "Stopped" in tool["content"], stops
