"""Lone update_plan replies (docs/designs/gaps.md, item 2), and the loop's side of local
models (docs/designs/local-models.md, faults 1 and 3): the context limit from the driver's
window, and a provider's own default toolsets and result cap."""
import pytest

from cuse import loop, prompts
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_loop import PLAN, Checker, Driver, Gate, Strong, add, done, go, reply

PLAN2 = ("update_plan", {"steps": [{"text": "look", "status": "done"}, {"text": "answer", "status": "in_progress"}]})


@pytest.fixture(autouse=True)
def only_core_and_test_tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    add("echo")


def alone_reminders(session):
    return [e for e in session.events() if e["type"] == "reminder" and "plan_alone" in e["kinds"]]


# ---- update_plan sent alone ----------------------------------------------------------------------

def test_two_lone_plan_updates_in_a_row_get_one_reminder(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN), reply(PLAN2), reply(("echo", {"text": "x"})), reply(done()))
    assert out.status == "done"
    [r] = alone_reminders(s)
    assert r["content"] == prompts.PLAN_ALONE
    assert driver.seen[2]["messages"][-1]["content"] == prompts.PLAN_ALONE


def test_the_count_starts_again_after_the_reminder_and_after_an_action(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN), reply(PLAN2), reply(PLAN2), reply(PLAN2), reply(done()))
    assert len(alone_reminders(s)) == 2                 # after the 2nd and the 4th
    out, _, s = go(tmp_path, reply(PLAN), reply(("echo", {"text": "x"})), reply(PLAN2),
                   reply(("echo", {"text": "y"})), reply(PLAN2), reply(done()))
    assert alone_reminders(s) == []


def test_a_plan_update_with_an_action_is_not_alone(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN, ("echo", {"text": "x"})), reply(PLAN2, ("echo", {"text": "y"})),
                   reply(PLAN2, done()))
    assert out.status == "done" and alone_reminders(s) == []


def test_the_prompt_and_the_tool_say_so():
    assert "same reply as your next action" in prompts.SYSTEM
    assert "same reply as your next action" in registry.get("update_plan").description


# ---- the context limit from the driver's window --------------------------------------------------

class Windowed(Driver):
    def __init__(self, *script, window=None, **kw):
        super().__init__(*script, **kw)
        self.window = window

    def context_limit(self):
        if isinstance(self.window, BaseException):
            raise self.window
        return self.window


def limit_for(tmp_path, driver, context_tokens=60_000):
    config = Config(root=tmp_path)
    config.limits["context_tokens"] = context_tokens
    session = Session.new("g", root=tmp_path / "s")
    ctx = loop.Context(goal="g", session=session, workdir=tmp_path, config=config)
    return loop.Run(ctx, {}, driver=driver, checker=None, strong=None, helper=None).context_limit()


@pytest.mark.parametrize("window, want", [(32768, 26214), (200_000, 60_000), (None, 60_000), (0, 60_000),
                                          ("big", 60_000), (True, 60_000), (RuntimeError("down"), 60_000)])
def test_the_context_limit_is_the_smaller_of_the_setting_and_most_of_the_window(tmp_path, window, want):
    assert limit_for(tmp_path, Windowed(window=window)) == want


def test_a_driver_without_context_limit_keeps_the_setting(tmp_path):
    assert limit_for(tmp_path, Driver()) == 60_000


def test_a_small_window_makes_the_run_compact(tmp_path):
    add("dump", run=lambda a, c: ToolResult(a["text"] * 1000))
    script = [reply(PLAN)] + [reply(("dump", {"text": c})) for c in "abcdefghijklmn"] + [reply(done())]
    config = Config(root=tmp_path)
    driver = Windowed(*script, window=3000, real_counts=True)
    out = loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True), toolsets=["test"],
                   strong=Strong(), helper=Strong("SUMMARY"))
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    assert out.status == "done" and any(e["type"] == "compaction" for e in s.events())
    # The system prompt and the goal are still the first two messages the model is sent.
    last = driver.seen[-1]["messages"]
    assert last[0]["content"] == prompts.system(None) and last[1]["content"].startswith("Goal: g")


# ---- a provider's own toolsets and result cap ----------------------------------------------------

def local_config(tmp_path, **provider):
    registry.register(Tool(name="other", description="another set's tool", parameters=params({}),
                           run=lambda a, c: ToolResult("other"), toolset="other"))
    return Config(root=tmp_path, models={"driver": ["ollama:qwen3:14b", "deepseek:deepseek-flash"]},
                  providers={"ollama": {"kind": "ollama", **provider}, "deepseek": {"kind": "openai"}},
                  toolsets=["other"], limits={"tool_loading": "all"})   # qwen3's max_tools would load lazily


def names(driver):
    return [t["function"]["name"] for t in driver.seen[0]["tools"]]


def test_the_driver_providers_toolsets_are_the_default(tmp_path):
    config = local_config(tmp_path, toolsets=["test"])
    driver = Driver(reply(PLAN), reply(done()))
    loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True), strong=Strong())
    assert "echo" in names(driver) and "other" not in names(driver)


def test_toolsets_the_caller_passes_win(tmp_path):
    config = local_config(tmp_path, toolsets=["test"])
    driver = Driver(reply(PLAN), reply(done()))
    loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True), strong=Strong(),
             toolsets=["other"])
    assert "other" in names(driver) and "echo" not in names(driver)


def test_without_provider_toolsets_the_config_ones_are_used(tmp_path):
    config = local_config(tmp_path)
    driver = Driver(reply(PLAN), reply(done()))
    loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True), strong=Strong())
    assert "other" in names(driver) and "echo" not in names(driver)


def test_only_the_first_model_of_the_chain_counts(tmp_path):
    config = local_config(tmp_path)
    config.models["driver"].reverse()
    config.providers["deepseek"]["toolsets"] = []
    config.providers["ollama"]["toolsets"] = ["test"]
    driver = Driver(reply(PLAN), reply(done()))
    loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True), strong=Strong())
    assert "other" in names(driver)


def test_the_driver_providers_result_cap(tmp_path):
    config = local_config(tmp_path, result_chars=300)
    add("dump", run=lambda a, c: ToolResult("x" * 2000))
    driver = Driver(reply(PLAN), reply(("dump", {"text": ""})), reply(done()))
    out = loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True), strong=Strong(),
                   toolsets=["test"])
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    [dump] = [e for e in s.events() if e["type"] == "tool" and e["name"] == "dump"]
    assert dump["saved"] and len(dump["content"]) < 600


def test_a_plan_step_marked_done_closes_its_milestone_without_crashing(tmp_path):
    """22 Nov: sync_milestones used `milestones` without importing it; every plan update that
    marked a step done ended the run with a NameError."""
    with_check = ("update_plan", {"steps": [{"text": "look", "status": "done", "done_when": "notes.txt exists"},
                                            {"text": "answer", "status": "in_progress"}]})
    out, _, s = go(tmp_path, reply(with_check), reply(("echo", {"text": "x"})), reply(done()))
    assert out.status == "done"
    assert not [e for e in s.events() if e["type"] == "end" and e.get("status") == "error"]
