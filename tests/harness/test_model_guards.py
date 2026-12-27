"""internal notes section 3: the repetition guard, the cost-aware empty retry, cache breakpoints.
Fakes only: a scripted HTTP for llm, the scripted Driver of test_loop for the loop."""
import copy

from cuse import llm
from cuse.config import Config
from cuse.types import Reply, Usage

from .test_loop import Driver, PLAN, done, go, only_core_and_test_tools, reply  # noqa: F401
from .test_streaming import HTTP, MSG, Resp, delta, model, sse, usage_chunk


# ---- repetition guard (llm) -------------------------------------------------------------------

def test_a_looping_stream_is_cut_and_marked(monkeypatch):
    frag = "x" * 19 + "\n"
    chunks = [delta(content=frag) for _ in range(200)]
    resp = Resp(sse(*chunks, usage_chunk()))
    got = []
    r = model(monkeypatch, HTTP(resp)).chat(MSG, on_delta=got.append)
    assert r.repeated is True
    assert r.content.endswith(llm.REPEAT_NOTE) and not r.tool_calls
    assert resp.read < 200 and resp.closed            # the stream was abandoned early
    assert len(got) < 200


def test_a_normal_stream_is_not_cut(monkeypatch):
    chunks = [delta(content=f"word{i} ") for i in range(300)]
    r = model(monkeypatch, HTTP(Resp(sse(*chunks, usage_chunk())))).chat(MSG, on_delta=lambda d: None)
    assert not getattr(r, "repeated", False) and llm.REPEAT_NOTE not in r.content


def test_repeat_times_zero_turns_the_guard_off(monkeypatch):
    chunks = [delta(content="x" * 20) for _ in range(100)]
    m = model(monkeypatch, HTTP(Resp(sse(*chunks, usage_chunk()))))
    m.config = Config(limits={"model.repeat_times": 0})
    assert not getattr(m.chat(MSG, on_delta=lambda d: None), "repeated", False)


# ---- cost-aware empty retry (loop) ------------------------------------------------------------

def empty(tokens):
    r = reply()
    r.usage = Usage(prompt=100, completion=tokens)
    return r


def test_an_expensive_empty_reply_is_retried_once(tmp_path):
    out, driver, _ = go(tmp_path, reply(PLAN), empty(5000), empty(5000), empty(5000), reply(done()),
                        limits={"run.max_silent": 5})
    assert out.status == "gave_up"
    assert len(driver.script) == 2                    # the third empty reply was never asked for


def test_a_cheap_empty_reply_keeps_the_usual_retries(tmp_path):
    out, driver, _ = go(tmp_path, reply(PLAN), empty(5), empty(5), empty(5), reply(done()),
                        limits={"run.max_silent": 5})
    assert out.status != "gave_up" and not driver.script


def test_the_expensive_empty_check_can_be_off(tmp_path):
    out, driver, _ = go(tmp_path, reply(PLAN), empty(5000), empty(5000), empty(5000), reply(done()),
                        limits={"run.max_silent": 5, "model.empty_expensive_tokens": 0})
    assert out.status != "gave_up" and not driver.script


# ---- repeated reply is a failed reply, retried once with a nudge ------------------------------


def cut():
    r = reply(content="la la la" + llm.REPEAT_NOTE)
    r.repeated = True
    return r


def test_a_cut_reply_is_asked_again_once_with_a_nudge(tmp_path):
    out, driver, session = go(tmp_path, reply(PLAN), cut(), reply(done()))
    assert out.status == "done"
    kinds = [e["type"] for e in session.events()]
    assert "repeat_cut" in kinds
    sent = driver.seen[-1]["messages"]
    assert "repeated itself" in str(sent[-1]["content"]) + str(sent[-2]["content"])
    assert not any("la la la" in str(m.get("content")) for m in sent)   # the failed reply is not in the history


def test_a_second_cut_reply_goes_the_usual_way(tmp_path):
    out, driver, session = go(tmp_path, reply(PLAN), cut(), cut(), reply(done()))
    assert [e["type"] for e in session.events()].count("repeat_cut") == 1
    assert out.status == "done"


# ---- cache breakpoints (llm) ------------------------------------------------------------------

SYS = [{"role": "system", "content": "rules"}, {"role": "user", "content": "go"},
       {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]},
       {"role": "tool", "tool_call_id": "1", "content": "result"}]
TOOLS = [{"type": "function", "function": {"name": "a"}}, {"type": "function", "function": {"name": "b"}}]


def sent_body(monkeypatch, **settings):
    http = HTTP(Resp(data={"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 1}}))
    msgs = copy.deepcopy(SYS)
    model(monkeypatch, http, **settings).chat(msgs, TOOLS)
    assert msgs == SYS                                # the caller's messages are untouched
    return http.seen[0][1]


def test_anthropic_cache_puts_breakpoints_on_system_tools_and_last_message(monkeypatch):
    body = sent_body(monkeypatch, cache="anthropic")
    mark = {"type": "ephemeral"}
    assert body["messages"][0]["content"][0]["cache_control"] == mark
    assert body["messages"][-1]["content"][0] == {"type": "text", "text": "result", "cache_control": mark}
    assert body["tools"][-1]["cache_control"] == mark and "cache_control" not in body["tools"][0]
    assert body["messages"][1]["content"] == "go"


def test_other_providers_get_the_same_request_as_before(monkeypatch):
    plain = sent_body(monkeypatch)
    assert plain["messages"] == SYS and plain["tools"] == TOOLS
    assert "cache_control" not in str(plain)
    assert sent_body(monkeypatch, cache="") == plain
    ollama_http = HTTP(Resp(data={"message": {"role": "assistant", "content": "ok"}}))
    model(monkeypatch, ollama_http, kind="ollama", cache="anthropic").chat(copy.deepcopy(SYS), TOOLS)
    assert "cache_control" not in str(ollama_http.seen[0][1])
