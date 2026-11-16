"""O1 streaming in cuse/llm.py: SSE for openai, NDJSON for ollama, against a fake _HTTP (no network)."""
import json
import threading

import pytest
import requests

from cuse import llm
from cuse.config import Config


class Resp:
    def __init__(self, lines=None, data=None, status=200, broken_after=None):
        self.lines, self.data, self.status_code = lines or [], data, status
        self.ok, self.text, self.closed, self.read = status < 400, "", False, 0
        self.broken_after = broken_after

    def json(self):
        return self.data

    def iter_lines(self):
        for i, line in enumerate(self.lines):
            if self.broken_after is not None and i >= self.broken_after:
                raise requests.exceptions.ChunkedEncodingError("cut")
            self.read += 1
            yield line.encode()

    def close(self):
        self.closed = True


class HTTP:
    """Answers each post with the next scripted Resp; keeps what was sent."""

    def __init__(self, *responses):
        self.responses, self.seen = list(responses), []

    def post(self, url, json=None, headers=None, timeout=None, stream=False):
        self.seen.append((url, json, stream))
        return self.responses.pop(0)


def model(monkeypatch, http, kind="openai", **settings):
    monkeypatch.setattr(llm, "_HTTP", http)
    url = "http://x:11434" if kind == "ollama" else "http://x"
    p = {"kind": kind, "url": url, "key_env": "", **settings}
    return llm.Model("p:m", Config(models={"driver": ["p:m"]}, providers={"p": p}))


def sse(*chunks, done=True):
    lines = [f"data: {json.dumps(c)}" for c in chunks]
    return lines + (["data: [DONE]"] if done else [])


def delta(**d):
    return {"choices": [{"index": 0, "delta": d}]}


USAGE = {"prompt_tokens": 100, "completion_tokens": 7, "prompt_cache_hit_tokens": 60}


def usage_chunk(u=USAGE):
    return {"choices": [], "usage": u}


def plain(message):
    return Resp(data={"choices": [{"message": message}], "usage": USAGE})


def same(a, b):
    assert a.content == b.content and a.message == b.message and a.usage == b.usage
    assert [(c.id, c.name, c.args, c.error) for c in a.tool_calls] == \
           [(c.id, c.name, c.args, c.error) for c in b.tool_calls]


MSG = [{"role": "user", "content": "hi"}]


def test_text_only_matches_the_non_stream_reply(monkeypatch):
    got = []
    m = model(monkeypatch, HTTP(Resp(sse(delta(role="assistant", content="hel"), delta(content="lo"), usage_chunk()))))
    r = m.chat(MSG, on_delta=got.append)
    body = llm._HTTP.seen[0][1]
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert "tool_choice" not in body
    assert [g["text"] for g in got] == ["hel", "lo"]
    m2 = model(monkeypatch, HTTP(plain({"role": "assistant", "content": "hello"})))
    same(r, m2.chat(MSG))
    assert r.usage.cached == 60


def test_one_tool_call_in_five_pieces(monkeypatch):
    args = '{"path": "a.txt"}'
    parts = [args[i:i + 4] for i in range(0, len(args), 4)][:4]
    parts.append(args[16:])
    assert "".join(parts) == args
    chunks = [delta(role="assistant", content=None, tool_calls=[{"index": 0, "id": "c1", "type": "function",
                                                                 "function": {"name": "read_file", "arguments": ""}}])]
    chunks += [delta(tool_calls=[{"index": 0, "function": {"arguments": p}}]) for p in parts]
    got = []
    r = model(monkeypatch, HTTP(Resp(sse(*chunks, usage_chunk())))).chat(MSG, on_delta=got.append)
    assert r.tool_calls[0].name == "read_file" and r.tool_calls[0].args == {"path": "a.txt"}
    assert {g["name"] for g in got} == {"read_file"} and all(g["kind"] == "tool" for g in got)
    expect = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": args}}]}
    same(r, model(monkeypatch, HTTP(plain(expect))).chat(MSG))


def test_two_tool_calls(monkeypatch):
    chunks = [delta(tool_calls=[{"index": 0, "id": "a", "function": {"name": "f", "arguments": '{"x":'}}]),
              delta(tool_calls=[{"index": 1, "id": "b", "function": {"name": "g", "arguments": '{}'}}]),
              delta(tool_calls=[{"index": 0, "function": {"arguments": ' 1}'}}]), usage_chunk()]
    r = model(monkeypatch, HTTP(Resp(sse(*chunks)))).chat(MSG, on_delta=lambda d: None)
    assert [(c.id, c.name, c.args) for c in r.tool_calls] == [("a", "f", {"x": 1}), ("b", "g", {})]


def test_reasoning_then_text_keeps_reasoning_content(monkeypatch):
    chunks = [delta(role="assistant", content=None, reasoning_content="think "),
              delta(content=None, reasoning_content="more"), delta(content="done", reasoning_content=None),
              usage_chunk()]
    got = []
    r = model(monkeypatch, HTTP(Resp(sse(*chunks)))).chat(MSG, thinking=True, on_delta=got.append)
    assert r.message["reasoning_content"] == "think more" and r.content == "done"
    assert [g["kind"] for g in got] == ["reasoning", "reasoning", "text"]
    plain_r = model(monkeypatch, HTTP(plain({"role": "assistant", "content": "done",
                                             "reasoning_content": "think more"}))).chat(MSG, thinking=True)
    same(r, plain_r)


def test_usage_at_the_end_is_counted(monkeypatch):
    llm.reset_usage()
    model(monkeypatch, HTTP(Resp(sse(delta(content="x"), usage_chunk())))).chat(MSG, on_delta=lambda d: None)
    t = llm.usage_report()["models"]["p:m"]
    assert (t["prompt"], t["cached"], t["completion"]) == (100, 60, 7)


def test_no_usage_falls_back_to_one_plain_call(monkeypatch):
    http = HTTP(Resp(sse(delta(content="x"))), plain({"role": "assistant", "content": "x"}))
    r = model(monkeypatch, http).chat(MSG, on_delta=lambda d: None)
    assert r.usage.prompt == 100 and len(http.seen) == 2
    assert http.seen[1][2] is False and "stream" not in http.seen[1][1]
    assert "stream_options" not in http.seen[1][1]


def test_a_broken_stream_falls_back(monkeypatch):
    http = HTTP(Resp(sse(delta(content="a"), delta(content="b"), usage_chunk()), broken_after=1),
                plain({"role": "assistant", "content": "ab"}))
    r = model(monkeypatch, http).chat(MSG, on_delta=lambda d: None)
    assert r.content == "ab" and len(http.seen) == 2


def test_cancel_stops_reading(monkeypatch):
    cancel = threading.Event()
    resp = Resp(sse(*[delta(content=str(i)) for i in range(10)], usage_chunk()))

    def on(d):
        if d["text"] == "2":
            cancel.set()
    http = HTTP(resp)
    chain = llm.Chain([model(monkeypatch, http)])
    with pytest.raises(llm.ProviderError, match="stopped"):
        chain.chat(MSG, on_delta=on, cancel=cancel)
    assert resp.closed and resp.read < 6 and len(http.seen) == 1


def test_stream_false_in_the_provider(monkeypatch):
    http = HTTP(plain({"role": "assistant", "content": "x"}))
    model(monkeypatch, http, stream=False).chat(MSG, on_delta=lambda d: None)
    assert http.seen[0][2] is False and "stream" not in http.seen[0][1]


def test_without_a_listener_nothing_streams(monkeypatch):
    http = HTTP(plain({"role": "assistant", "content": "x"}))
    model(monkeypatch, http).chat(MSG)
    assert http.seen[0][2] is False


def nd(*objs):
    return [json.dumps(o) for o in objs]


def test_ollama_ndjson(monkeypatch):
    lines = nd({"message": {"role": "assistant", "content": "", "thinking": "hm"}, "done": False},
               {"message": {"role": "assistant", "content": "ok"}, "done": False},
               {"message": {"role": "assistant", "content": "", "tool_calls": [
                   {"function": {"name": "f", "arguments": {"a": 1}}}]}, "done": False},
               {"message": {"role": "assistant", "content": ""}, "done": True,
                "prompt_eval_count": 50, "eval_count": 5})
    got = []
    http = HTTP(Resp(lines))
    r = model(monkeypatch, http, kind="ollama").chat(MSG, on_delta=got.append)
    assert http.seen[0][1]["stream"] is True and http.seen[0][2] is True
    assert [g["kind"] for g in got] == ["reasoning", "text", "tool"]
    whole = {"message": {"role": "assistant", "content": "ok", "thinking": "hm",
                         "tool_calls": [{"function": {"name": "f", "arguments": {"a": 1}}}]},
             "done": True, "prompt_eval_count": 50, "eval_count": 5}
    same(r, model(monkeypatch, HTTP(Resp(data=whole)), kind="ollama").chat(MSG))


def test_ollama_cut_off_falls_back(monkeypatch):
    lines = nd({"message": {"content": "o"}, "done": False})
    whole = {"message": {"role": "assistant", "content": "ok"}, "done": True, "prompt_eval_count": 1, "eval_count": 1}
    http = HTTP(Resp(lines), Resp(data=whole))
    r = model(monkeypatch, http, kind="ollama").chat(MSG, on_delta=lambda d: None)
    assert r.content == "ok" and http.seen[1][1]["stream"] is False


# ---- the listeners: the terminal's live line and the app's stream

def test_renderer_live_line_shows_streamed_text_and_tool():
    from rich.console import Console
    from cuse.tui.render import Renderer
    from cuse.tui.theme import make as theme
    r = Renderer(Console(file=__import__("io").StringIO()), theme())
    r.delta({"kind": "text", "text": "x" * 100 + " the end", "name": ""})
    doing, _ = r.status()
    assert doing.endswith("the end") and len(doing) == 60
    r.delta({"kind": "tool", "text": "{", "name": "read_file"})
    assert r.status()[0] == "calling read_file"
    r.event({"type": "assistant", "message": {"role": "assistant", "content": ""}, "usage": {}})
    assert r.status()[0] == "Thinking"


def test_deltas_are_coalesced_to_twenty_a_second():
    from cuse.app.runs import Deltas

    class Hub:
        def __init__(self):
            self.sent = []

        def publish(self, m):
            self.sent.append(m)
    now = [0.0]
    hub = Hub()
    d = Deltas(hub, "s1", clock=lambda: now[0])
    for piece in "abcde":
        d({"kind": "text", "text": piece})
    now[0] = 0.06
    d({"kind": "text", "text": "f"})
    now[0] = 0.2
    d({"kind": "tool", "text": "{", "name": "f"})
    assert [(m["kind"], m["text"]) for m in hub.sent] == [("text", "a"), ("text", "bcdef"), ("tool", "f")]
    assert all(m["type"] == "delta" and m["session"] == "s1" for m in hub.sent)
