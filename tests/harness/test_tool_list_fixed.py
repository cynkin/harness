"""A hosted profile gets one fixed tool list (docs/designs/cache-forks.md B3): everything up front
to 40k tokens, stubs above it, and use_tools never changes the list."""
import json

from cuse import prompts
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_loop import PLAN, done, reply, results
from .test_tool_loading import core_and_two_sets, go, names  # noqa: F401  (the autouse fixture)


def add_big(chars: int):
    registry.register(Tool(name="big_tool", description="Does a big thing. " + "word " * (chars // 5),
                           parameters=params({"text": {"type": "string"}}),
                           run=lambda a, c: ToolResult("big"), toolset="files"))


def test_hosted_20k_list_is_not_lazy(tmp_path):
    add_big(80_000)                                     # ~20k tokens
    _, d, _ = go(tmp_path, reply(PLAN), reply(done()), loading=None)
    got = names(d.seen[0]["tools"])
    assert "use_tools" not in got and {"read_file", "write_file", "web_search", "big_tool"} <= set(got)


def test_hosted_over_40k_is_lazy_with_a_fixed_list(tmp_path):
    add_big(200_000)                                    # ~50k tokens
    _, d, _ = go(tmp_path, reply(PLAN), reply(done()), loading=None)
    assert "use_tools" in names(d.seen[0]["tools"])


def test_the_list_is_byte_identical_and_stubs_are_refused_until_opened(tmp_path):
    out, d, s = go(tmp_path, reply(PLAN, ("read_file", {"text": "a"})),
                   reply(("use_tools", {"set": "files"})), reply(("read_file", {"text": "b"})),
                   reply(("use_tools", {"set": "web"})), reply(done()), profiles={})
    lists = [x["wire"] for x in d.seen]
    assert len(set(lists)) == 1
    tools = {t["function"]["name"]: t["function"] for t in json.loads(lists[0])}
    assert tools["read_file"]["parameters"] == {"type": "object"}
    assert tools["read_file"]["description"] == "Read a text file. Open its set with use_tools for its parameters."
    assert "properties" in tools["use_tools"]["parameters"]            # core keeps its schema
    assert list(tools) == sorted(tools)
    r = results(s)
    assert not r[1]["ok"] and r[1]["content"] == prompts.NOT_OFFERED.format(name="read_file", set="files")
    assert r[2]["ok"] and "read_file:" in r[2]["content"] and '"text":{"type":"string"}' in r[2]["content"]
    assert "write_file:" in r[2]["content"]
    assert r[3]["ok"] and "read_file b" in r[3]["content"] and out.status == "done"


def test_tool_search_returns_parameters_and_arguments_are_checked(tmp_path):
    out, d, s = go(tmp_path, reply(PLAN, ("tool_search", {"words": "search web"})),
                   reply(("web_search", {"wrong": 1})), reply(done()), profiles={})
    r = results(s)
    assert "web_search:" in r[1]["content"] and '"text"' in r[1]["content"]
    assert not r[2]["ok"]                                   # checked against the real schema, not the stub
    assert d.seen[0]["wire"] == d.seen[1]["wire"]


def test_a_local_max_tools_profile_still_appends(tmp_path):
    _, d, _ = go(tmp_path, reply(PLAN, ("use_tools", {"set": "files"})), reply(done()),
                 profiles={"m": {"max_tools": 12}})
    assert d.seen[0]["wire"] != d.seen[1]["wire"]
    assert names(d.seen[1]["tools"])[-2:] == ["read_file", "write_file"]
    assert "Parameters:" not in json.dumps(results_text(d))


def results_text(d):
    return [m.get("content") for m in d.seen[1]["messages"] if m.get("role") == "tool"]
