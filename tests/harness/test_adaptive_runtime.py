"""Adaptive mode exercises real dispatch with a scripted driver, never a live provider."""
from types import SimpleNamespace

from cuse import config, loop
from cuse.session import Session
from cuse.tools import registry
from cuse.types import Context, Decision, Tool, ToolResult
from .test_loop import PLAN, Checker, Driver, Gate, done, reply


def attempt(root, *script, gate=None, criteria=None):
    cfg = config.Config(root=root, adaptive={"strategies": True, "verification": True})
    out = loop.run("inspect", config=cfg, workdir=root, extra="", toolsets=["files", "test"],
                   driver=Driver(reply(PLAN), *script), gate=gate or Gate(), checker=Checker(True, True),
                   state={"success_criteria": criteria} if criteria else {})
    return out, Session.load(out.session_id, root=root / "runs" / "sessions").events()


def test_home_only(tmp_path):
    home = tmp_path / "config.toml"
    home.write_text('[adaptive]\nrouting="on"\nstrategies=true\nprefer=["read_file"]')
    project = tmp_path / config.PROJECT_FILE
    project.parent.mkdir()
    project.write_text("[adaptive]\nprocedures=true")
    assert config.load(home, tmp_path).adaptive == {"strategies": True, "prefer": ["read_file"]}


def test_memory_disabled_keeps_strategy_feedback_in_run(tmp_path, monkeypatch):
    from cuse import strategy
    def unexpected(*args, **kwargs):
        raise AssertionError("accessed persistent history")
    monkeypatch.setattr(strategy, "manage", unexpected)
    for memory in (True, False):
        ctx = Context("", None, tmp_path, config.Config(root=tmp_path, memory=memory))
        ctx.state["no_procedures"] = memory
        resolver = strategy.Resolver(ctx)
        option = strategy.Option("scope", "read_file", "filesystem", "read")
        for _ in range(2):
            resolver.observe(option, False, .01)
        resolver.flush()
        assert resolver.best([option]) is None


def test_learned_edit_rejects_new_trailing_newline(tmp_path):
    from .test_procedures import run, read
    goal = "Replace `blue` with `red` in `a.txt`."
    for _ in range(2):
        (tmp_path / "a.txt").write_bytes(b"blue")
        run(tmp_path, goal, reply(read("a.txt")),
            reply(("edit_file", {"path": "a.txt", "old": "blue", "new": "red", "edits": []})),
            reply(done("edited")))
    (tmp_path / "a.txt").write_bytes(b"blue\n")
    _, calls, events = run(tmp_path, goal, reply(done("stopped")))
    assert calls and (tmp_path / "a.txt").read_bytes() == b"blue\n"
    assert any(e.get("action") == "fallback" for e in events)


def test_model_alone_cannot_verify(tmp_path):
    out, log = attempt(tmp_path, reply(done()))
    assert out.verified == "unverified"
    assert log[-1]["completion"] == "unverified"


def test_proof_checked_again_after_checker(tmp_path):
    def erase(*a):
        (tmp_path / "result.txt").unlink()
        return reply(done())
    out, log = attempt(tmp_path, reply(("write_file", {"path": "result.txt", "content": "42"})),
                       erase, reply(done()))
    assert out.status == "doubted"
    assert any(e.get("completion") == "partial" for e in log)


def test_goal_contract_requires_every_clause_and_matching_answer(tmp_path):
    criteria = [{"tool": "write_file", "path": "result.txt"}, {"answer": "42"}]
    action = ("write_file", {"path": "result.txt", "content": "42"})
    out, log = attempt(tmp_path, reply(action), reply(done("wrong")), reply(done()), criteria=criteria)
    assert out.answer == "42" and out.verified == "yes"
    assert log[-1]["completion"] == "verified"
    assert [e["met"] for e in log if e["type"] == "criteria"] == [1, 2]


def test_ranked_plan_dispatches_only_one_and_stops_on_denial(tmp_path, monkeypatch):
    registry.load()
    seen = []
    for name in ("slow", "fast"):
        tool = Tool(name, "", registry.params({}),
                    lambda a,c,n=name: seen.append(n) or ToolResult("42", confidence="verified"), "test")
        monkeypatch.setitem(registry._tools, name, tool)
    plan = ("run_plan", {"plan": {"steps": [{"choose": [{"call": "slow"}, {"call": "fast"}],
                                               "expect": "42"}]}, "check": False})
    out, log = attempt(tmp_path, reply(plan), reply(done()))
    assert len(seen) == 1
    assert [e["name"] for e in log if e["type"] == "substep"] == seen
    seen.clear()
    class Deny(Gate):
        def check(self, tool, args, ctx):
            if tool.toolset == "test":
                return Decision("deny", "protected")
            return super().check(tool, args, ctx)
    _, log = attempt(tmp_path, reply(plan), reply(done()), gate=Deny())
    assert seen == []
    assert sum(e["type"] == "substep" for e in log) == 1


def test_no_retry_after_ambiguous_or_committed_effect(tmp_path, monkeypatch):
    registry.load()
    seen = []
    monkeypatch.setitem(registry._tools, "deliver", Tool("deliver", "", registry.params({}),
        lambda a,c: seen.append(1) or ToolResult("accepted", changed=True), "test", effect="external"))
    plan = {"steps": [{"call": "deliver", "expect": "missing", "retry": 2}]}
    attempt(tmp_path, reply(("run_plan", {"plan": plan, "check": False})), reply(done()))
    assert seen == [1]
    # Even a late invalid alternative must be rejected before the first effect.
    plan = {"steps": [{"call": "deliver"}, {"choose": [{"call": "deliver"}], "expect": "ok"}]}
    attempt(tmp_path, reply(("run_plan", {"plan": plan, "check": False})), reply(done()))
    assert seen == [1]


def test_recovery_refreshes_only_stale_controls(tmp_path, monkeypatch):
    registry.load()
    seen = []
    for name in ("browser_click", "browser_read"):
        def run(a, ctx, n=name):
            seen.append(n)
            return (ToolResult("control changed since the last read", ok=False, changed=False)
                    if n == "browser_click" else ToolResult("fresh"))
        props = {} if name == "browser_click" else {"mode": {"type": "string"}}
        monkeypatch.setitem(registry._tools, name, Tool(name, "", registry.params(props), run, "browser",
                                                       effect="read" if props else "act"))
    cfg = config.Config(root=tmp_path, adaptive={"strategies": True})
    for denied in (False, True):
        seen.clear()
        driver = Driver(reply(PLAN), reply(("browser_click", {})), reply(done()))
        loop.run("test", config=cfg, driver=driver, checker=Checker(True), extra="", workdir=tmp_path,
                 gate=Gate({"browser_click": "deny"} if denied else {}), toolsets=["browser"],
                 state={"browser_seen": {"url": "https://fixture.invalid"}})
        assert seen == ([] if denied else ["browser_click", "browser_read"])


def test_ocr_reuses_identical_pixels_but_not_changed_surface(tmp_path, monkeypatch):
    from PIL import Image
    from cuse.tools import screen, app
    from agent.native import sight
    ctx = Context("", None, tmp_path, config.Config(root=tmp_path, adaptive={"strategies": True}))
    image = Image.new("RGB", (8, 8))
    shot = SimpleNamespace(image=image, words=None, hwnd=7, rect=(0,0,8,8))
    calls = []
    monkeypatch.setattr(app, "_guard", lambda *a: None)
    monkeypatch.setattr(screen, "_capture", lambda *a,**kw: shot)
    monkeypatch.setattr(screen, "_on", lambda *a: [])
    monkeypatch.setattr(sight, "ocr_regions", lambda im: calls.append(1) or [])
    for _ in range(2):
        screen._look(ctx, 7)
    image.putpixel((0, 0), (5, 0, 0))
    screen._look(ctx, 7)
    assert len(calls) == 2
