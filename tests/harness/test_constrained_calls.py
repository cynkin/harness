"""Constrained tool calls on Ollama (docs/designs/local-harness.md, section 2): no `tools`, the
list in the system message, the reply forced into {thought, tool, args}, a second call for
arguments that fail the tool's schema, and the same Reply shape as a native call."""
import json
import threading

import pytest

from cuse import llm, prompts

from .test_llm import config, fake  # noqa: F401  (fake is a fixture)

TOOLS = [
    {"type": "function", "function": {"name": "read_file", "description": "Read a file.\nMore text.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "lines": {"type": "integer"}},
                    "required": ["path"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "finish", "description": "End the run.",
     "parameters": {"type": "object", "properties": {"status": {"type": "string", "enum": ["done", "cannot"]}},
                    "required": ["status"]}}},
]
HISTORY = [{"role": "system", "content": "You are an agent."}, {"role": "user", "content": "read a.txt"}]


def answer(obj, prompt=50, completion=20):
    return {"message": {"role": "assistant", "content": json.dumps(obj) if not isinstance(obj, str) else obj},
            "done": True, "prompt_eval_count": prompt, "eval_count": completion}


def model(fake, **profile):
    c = config(fake, {"driver": ["ol:q"]})
    c.profiles = {"q": {"calls": "constrained", **profile}}
    return llm.provider("driver", c)


def test_the_body_sent_in_constrained_mode(fake):
    fake.script.append((200, answer({"thought": "read it", "tool": "read_file", "args": {"path": "a.txt"}}), 0))
    r = model(fake).chat(HISTORY, TOOLS, max_tokens=300, on_delta=lambda d: None, cancel=threading.Event())
    path, body = fake.seen[0]
    assert path == "/api/chat" and "tools" not in body and body["stream"] is False
    assert body["format"]["properties"]["tool"]["enum"] == ["read_file", "finish"]
    assert body["format"]["required"] == ["thought", "tool", "args"]
    system = body["messages"][0]["content"]
    assert system.startswith("You are an agent.") and "- read_file(path: string, lines?: integer): Read a file." in system
    assert "- finish(status: done|cannot): End the run." in system and "More text" not in system
    assert body["options"]["num_predict"] == 300
    assert len(body["messages"]) == 2 and HISTORY[0]["content"] == "You are an agent."   # not changed in place
    assert [(c.name, c.args, c.error) for c in r.tool_calls] == [("read_file", {"path": "a.txt"}, None)]
    assert r.content == "read it"
    assert r.message == {"role": "assistant", "content": "read it", "tool_calls": [
        {"id": "call_0", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'}}]}


def test_bad_arguments_get_a_second_call_with_the_tools_schema(fake):
    fake.script += [(200, answer({"thought": "t", "tool": "read_file", "args": {"file": "a.txt"}}), 0),
                    (200, answer({"path": "a.txt"}, prompt=70, completion=5), 0)]
    r = model(fake).chat(HISTORY, TOOLS)
    assert len(fake.seen) == 2
    second = fake.seen[1][1]
    assert second["format"] == TOOLS[0]["function"]["parameters"]
    assert second["messages"][-1] == {"role": "user", "content": prompts.CONSTRAINED_ARGS.format(tool="read_file")}
    assert second["messages"][-2]["role"] == "assistant"
    assert r.tool_calls[0].args == {"path": "a.txt"}
    assert (r.usage.prompt, r.usage.completion) == (120, 25)


def test_good_arguments_make_one_call(fake):
    fake.script.append((200, answer({"thought": "", "tool": "finish", "args": {"status": "done"}}), 0))
    model(fake).chat(HISTORY, TOOLS)
    assert len(fake.seen) == 1


def test_a_reply_outside_the_schema_is_a_reply_without_a_call(fake):
    fake.script.append((200, answer("not json"), 0))
    r = model(fake).chat(HISTORY, TOOLS)
    assert r.tool_calls == [] and r.content == "not json"


def test_without_tools_or_with_native_the_call_is_native(fake):
    fake.script += [(200, answer("hi"), 0), (200, {"message": {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "finish", "arguments": {"status": "done"}}}]}, "done": True}, 0)]
    m = model(fake)
    m.chat(HISTORY)                                 # no tools: a plain chat
    assert "format" not in fake.seen[0][1]
    native = model(fake, calls="native")
    native.chat(HISTORY, TOOLS)
    assert fake.seen[1][1]["tools"] == TOOLS


def test_the_loop_can_switch_a_native_profile(fake):
    fake.script.append((200, answer({"thought": "", "tool": "finish", "args": {"status": "done"}}), 0))
    r = model(fake, calls="native").chat(HISTORY, TOOLS, calls="constrained")
    assert "tools" not in fake.seen[0][1] and r.tool_calls[0].name == "finish"


def test_a_stop_while_waiting_ends_the_chain(fake):
    stop = threading.Event()
    stop.set()
    fake.script.append((200, answer({"thought": "", "tool": "finish", "args": {"status": "done"}}), 0))
    with pytest.raises(llm.ProviderError):
        model(fake).chat(HISTORY, TOOLS, cancel=stop)


def test_history_from_a_constrained_reply_goes_back_to_ollama(fake):
    """The stored message is OpenAI-shaped, so it converts like a native one."""
    fake.script.append((200, answer({"thought": "t", "tool": "finish", "args": {"status": "done"}}), 0))
    r = model(fake).chat(HISTORY, TOOLS)
    back = llm._to_ollama([r.message, {"role": "tool", "tool_call_id": "call_0", "content": "Finished."}])
    assert back[0]["tool_calls"] == [{"function": {"name": "finish", "arguments": {"status": "done"}}}]
    assert back[1]["tool_name"] == "finish"
