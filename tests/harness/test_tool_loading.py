"""Lazy tool loading (docs/designs/local-harness.md section 3): the lists sent before and after
use_tools, the cached prefix, the hint for a tool not yet offered, resume, and the rule off."""
import json

import pytest

from cuse import loop, prompts
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_loop import PLAN, Checker, Driver, Gate, Strong, done, reply, results


class Copying(Driver):
    """The scripted model, keeping a serialized copy of each tool list (the run appends to one list)."""

    def chat(self, messages, tools=None, **kw):
        out = super().chat(messages, tools, **kw)
        self.seen[-1]["wire"] = json.dumps(tools)
        return out


@pytest.fixture(autouse=True)
def core_and_two_sets(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    for name, toolset, text in (("read_file", "files", "Read a text file"), ("write_file", "files", "Write a file"),
                                ("web_search", "web", "Search the web for pages")):
        registry.register(Tool(name=name, description=f"{text}. More words.", parameters=params({"text": {"type": "string"}}),
                               run=lambda a, c, n=name: ToolResult(f"{n} {a.get('text', '')}"), toolset=toolset))


def go(tmp_path, *script, loading="lazy", profiles=None, session=None, follow_up=None):
    if profiles is None and loading == "lazy":      # these tests are about the local, appending list
        profiles = {"m": {"max_tools": 12}}         # (a hosted profile gets a fixed list: test_tool_list_fixed.py)
    config = Config(root=tmp_path, models={"driver": ["d:m"]}, providers={"d": {"kind": "openai", "url": "https://x"}},
                    profiles=profiles or {})
    config.limits["bot_checks"] = 0         # the first message is checked without the bot-check line
    if loading:
        config.limits["tool_loading"] = loading
    driver = Copying(*script)
    out = loop.run("find it", config=config, driver=driver, gate=Gate(), checker=Checker(True, True),
                   strong=Strong(), toolsets=["files", "web"], session=session, follow_up=follow_up)
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def names(tools):
    return [t["function"]["name"] for t in tools]


from cuse import code as _code
RUN_CODE = _code.available()[0]          # run_code is offered (on by default) where the sandbox is
CORE = ["ask_user", "do_steps", "finish", "note", "process_list", "process_stop", "replay", *(["run_code"] if RUN_CODE else []), "run_plan", "tool_search", "update_plan", "use_tools", "wait"]


def test_lazy_starts_with_core_and_the_set_list(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out, driver, s = go(tmp_path, reply(PLAN), reply(done()))
    assert names(driver.seen[0]["tools"]) == CORE
    first = driver.seen[0]["messages"][1]["content"]
    assert first.endswith("Tool sets you can open with use_tools: files — read and write files; web — search, fetch, crawl and scrape.")


def test_use_tools_appends_and_the_prefix_holds(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN, ("use_tools", {"set": "files"})),
                        reply(("read_file", {"text": "a"})), reply(("use_tools", {"set": "web"})), reply(done()))
    lists = [d["wire"] for d in driver.seen]
    assert names(json.loads(lists[1])) == CORE + ["read_file", "write_file"]
    assert names(json.loads(lists[3])) == CORE + ["read_file", "write_file", "web_search"]
    for before, after in zip(lists, lists[1:]):          # appended, never re-sorted: a common prefix
        assert after.startswith(before[:-1])
    assert "read_file a" in results(s)[2]["content"] and results(s)[2]["ok"] and out.status == "done"


def test_opening_twice_is_a_plain_no_op(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN, ("use_tools", {"set": "files"})),
                        reply(("use_tools", {"set": "files"})), reply(("use_tools", {"set": "nope"})), reply(done()))
    r = results(s)
    assert r[2]["ok"] and "already open" in r[2]["content"]
    assert not r[3]["ok"] and "files, web" in r[3]["content"]
    assert driver.seen[2]["wire"] == driver.seen[1]["wire"]


def test_a_tool_not_offered_gets_the_hint_and_is_no_stall(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN, ("web_search", {"text": "x"})), reply(done()))
    r = results(s)
    assert not r[1]["ok"] and r[1]["content"] == prompts.NOT_OFFERED.format(name="web_search", set="web")
    assert "use_tools('web')" in r[1]["content"]


def test_the_hint_does_not_feed_the_failed_call_count(tmp_path):
    run_ = loop.Run.__new__(loop.Run)        # watch() is skipped only the first time per tool
    seen = []
    run_.unoffered_calls, run_.hinted, run_.planned = {"c1", "c2"}, set(), True
    run_.session = type("S", (), {"append": lambda *a, **k: None})()
    run_.result_chars, run_.masked, run_.ctx = 10_000, set(), None
    run_.log_args, run_.gate_seconds, run_.splits, run_.journal_keys = {}, {}, {}, {}
    run_.watch = lambda call, result: seen.append(call.id)
    run_.hook = lambda *a, **k: None
    from cuse.types import ToolCall
    for cid in ("c1", "c2"):
        run_.record(ToolCall(cid, "web_search", {}), ToolResult("no", ok=False))
    assert seen == ["c2"]


def test_tool_search_offers_matches(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN, ("tool_search", {"words": "search web"})),
                        reply(("web_search", {"text": "q"})), reply(done()))
    r = results(s)
    assert r[1]["content"].startswith("Found") and "web_search (web): Search the web for pages" in r[1]["content"]
    assert names(driver.seen[1]["tools"])[-1] == "web_search" and r[2]["ok"]


def test_search_scores_name_over_description():
    tools = [registry.get(n) for n in ("read_file", "write_file", "web_search")]
    assert [t.name for t in registry.search(tools, "file")] == ["read_file", "write_file"]
    assert registry.search(tools, "nothing") == []


def test_a_follow_up_rebuilds_the_opened_sets(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN, ("use_tools", {"set": "web"})), reply(done()))
    out2, driver2, _ = go(tmp_path, reply(PLAN), reply(done()), session=s, follow_up="again")
    assert driver2.seen[0]["wire"] == driver.seen[1]["wire"]


def test_auto_follows_max_tools_and_all_forces_off(tmp_path):
    _, d, _ = go(tmp_path, reply(PLAN), reply(done()), loading=None, profiles={"m": {"max_tools": 12}})
    assert "use_tools" in names(d.seen[0]["tools"])
    _, d, _ = go(tmp_path, reply(PLAN), reply(done()), loading="all", profiles={"m": {"max_tools": 12}})
    assert "use_tools" not in names(d.seen[0]["tools"])


def test_off_is_todays_list_and_messages(tmp_path, monkeypatch):
    """Default limits, a hosted profile: the small list is under the threshold, so nothing changes."""
    monkeypatch.chdir(tmp_path)
    _, auto, _ = go(tmp_path, reply(PLAN), reply(done()), loading=None)
    _, off, _ = go(tmp_path, reply(PLAN), reply(done()), loading="all")
    assert auto.seen[0]["wire"] == off.seen[0]["wire"]
    assert auto.seen[0]["messages"] == off.seen[0]["messages"]
    assert names(off.seen[0]["tools"]) == ["ask_user", "do_steps", "finish", "note", "process_list", "process_stop", "read_file", "replay", *(["run_code"] if RUN_CODE else []), "run_plan", "update_plan",
                                           "wait", "web_search", "write_file"]


def test_the_shipped_tool_list_is_under_the_threshold(monkeypatch):
    """The whole default list for a hosted model stays eager (measured 5988 tokens on 16 Nov)."""
    monkeypatch.undo()
    from cuse.config import DEFAULT_TOOLSETS
    full = [t for t in registry.tools_for(set(DEFAULT_TOOLSETS)) if t.name not in registry.LOADERS
            and getattr(t.run, "__module__", "").startswith("cuse.")]    # not tools other tests added
    assert not registry.lazy_wanted(full, {"tier": "large"}, "auto")
