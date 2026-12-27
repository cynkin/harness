"""cuse/llm.py against a tiny local HTTP server; live tests only with CUSE_LIVE=1."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cuse import llm
from cuse.config import Config, load


class Fake:
    """A server that answers each POST with the next scripted (status, body, delay)."""

    def __init__(self):
        self.script, self.seen = [], []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                fake.seen.append((self.path, body))
                status, reply, delay = fake.script.pop(0) if fake.script else (500, {"error": "no script"}, 0)
                time.sleep(delay)
                data = (reply if isinstance(reply, str) else json.dumps(reply)).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass                    # the client gave up (the timeout test)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(llm, "BACKOFF", (0, 0))
    llm.reset_usage()
    f = Fake()
    yield f
    f.close()


def config(fake, chains, **extra):
    """Two OpenAI-style providers and one Ollama and one Jev, all on the fake server."""
    providers = {
        "a": {"kind": "openai", "url": fake.url, "key_env": "", "timeout": 1},
        "b": {"kind": "openai", "url": fake.url, "key_env": "", "timeout": 1},
        "ol": {"kind": "ollama", "url": fake.url + "/v1", "key_env": "", "timeout": 1, "num_ctx": 32768},
        "jev": {"kind": "jev", "url": fake.url + "/jev", "key_env": "", "timeout": 1},
    }
    for p in providers.values():
        p.update(extra)
    return Config(models=chains, providers=providers)


def completion(content="", tool_calls=None, reasoning=None, usage=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    if reasoning is not None:
        msg["reasoning_content"] = reasoning
    return {"model": "m", "choices": [{"message": msg, "finish_reason": "stop"}],
            "usage": usage or {"prompt_tokens": 10, "completion_tokens": 2}}


def call(name, arguments, id="call_1"):
    return {"id": id, "type": "function", "function": {"name": name, "arguments": arguments}}


USER = [{"role": "user", "content": "hi"}]


def test_reasoning_content_and_usage(fake, monkeypatch):
    monkeypatch.setattr(llm, "peak", lambda at=None, model="": True)   # the peak price, whatever the hour
    fake.script.append((200, completion("", [call("add", '{"a": 2, "b": 3}')], reasoning="think think", usage={
        "prompt_tokens": 100, "completion_tokens": 30, "prompt_cache_hit_tokens": 64,
        "prompt_tokens_details": {"cached_tokens": 64},
        "completion_tokens_details": {"reasoning_tokens": 20}}), 0))
    p = llm.provider("driver", config(fake, {"driver": ["a:deepseek-flash"]}))
    r = p.chat(USER, [{"type": "function", "function": {"name": "add"}}], thinking=False, max_tokens=50)
    assert r.message["reasoning_content"] == "think think"
    assert r.message["tool_calls"][0]["function"]["arguments"] == '{"a": 2, "b": 3}'
    assert r.tool_calls[0].args == {"a": 2, "b": 3} and r.tool_calls[0].error is None
    assert (r.usage.prompt, r.usage.cached, r.usage.completion, r.usage.reasoning) == (100, 64, 30, 20)
    assert r.model == "a:deepseek-flash"
    path, body = fake.seen[0]
    assert path == "/chat/completions"
    assert body["thinking"] == {"type": "disabled"} and body["max_tokens"] == 50
    assert "tool_choice" not in body
    report = llm.usage_report()
    t = report["models"]["a:deepseek-flash"]
    assert t["calls"] == 1 and t["cached"] == 64
    assert t["cost"] == pytest.approx((64 * 0.006 + 36 * 0.30 + 30 * 1.20) / 1e6)
    llm.reset_usage()
    assert llm.usage_report() == {"models": {}, "cost": 0}


def test_cached_tokens_from_details_and_thinking_default(fake):
    fake.script.append((200, completion("ok", usage={"prompt_tokens": 5, "completion_tokens": 1,
                                                     "prompt_tokens_details": {"cached_tokens": 3}}), 0))
    r = llm.provider("driver", config(fake, {"driver": ["a:x"]})).chat(USER)
    assert r.usage.cached == 3 and r.content == "ok" and r.tool_calls == []
    assert "thinking" not in fake.seen[0][1] and "tools" not in fake.seen[0][1]


@pytest.mark.parametrize("raw, args, bad", [
    ('```json\n{"a": 1,}\n```', {"a": 1}, False),
    ('{"a": [1, 2,],}', {"a": [1, 2]}, False),
    ("", {}, False),
    ('{"a": ', {}, True),
    ("[1, 2]", {}, True),
])
def test_bad_json_arguments(fake, raw, args, bad):
    fake.script.append((200, completion("", [call("f", raw)]), 0))
    r = llm.provider("driver", config(fake, {"driver": ["a:x"]})).chat(USER)
    assert r.tool_calls[0].args == args
    assert (r.tool_calls[0].error is not None) == bad


def test_retry_then_fallback_on_503(fake):
    fake.script += [(503, {"error": "busy"}, 0)] * 3 + [(200, completion("from b"), 0)]
    r = llm.provider("driver", config(fake, {"driver": ["a:x", "b:y"]})).chat(USER)
    assert r.content == "from b" and r.model == "b:y"
    assert [b["model"] for _, b in fake.seen] == ["x", "x", "x", "y"]


def test_retry_recovers_on_same_model(fake):
    fake.script += [(429, {"error": "slow down"}, 0), (200, completion("again"), 0)]
    r = llm.provider("driver", config(fake, {"driver": ["a:x", "b:y"]})).chat(USER)
    assert r.model == "a:x" and len(fake.seen) == 2


def test_fallback_on_timeout(fake):
    fake.script += [(200, completion("late"), 1.5), (200, completion("quick"), 0)]
    r = llm.provider("driver", config(fake, {"driver": ["a:x", "b:y"]})).chat(USER)
    assert r.content == "quick" and r.model == "b:y"


def test_all_fail_raises(fake):
    fake.script += [(500, {}, 0)] * 3 + [(401, {"error": "bad key"}, 0)]
    with pytest.raises(llm.ProviderError, match="401"):
        llm.provider("driver", config(fake, {"driver": ["a:x", "b:y"]})).chat(USER)


def test_400_raises_at_once(fake):
    fake.script += [(400, {"error": {"message": "reasoning_content missing" + "x" * 500}}, 0),
                    (200, completion("never"), 0)]
    with pytest.raises(llm.ProviderError, match="reasoning_content missing") as e:
        llm.provider("driver", config(fake, {"driver": ["a:x", "b:y"]})).chat(USER)
    assert len(fake.seen) == 1 and len(str(e.value)) < 400


def test_connection_refused_falls_back(fake, monkeypatch):
    monkeypatch.setattr(llm, "BACKOFF", ())     # a refused connect takes 2 s on Windows; once is enough
    cfg = config(fake, {"driver": ["a:x", "b:y"]})
    cfg.providers["a"]["url"] = "http://127.0.0.1:9"        # nothing listens
    fake.script.append((200, completion("b"), 0))
    assert llm.provider("driver", cfg).chat(USER).model == "b:y"


def test_ollama_native_round_trip(fake):
    fake.script.append((200, {"model": "q", "message": {
        "role": "assistant", "content": "", "thinking": "hm",
        "tool_calls": [{"id": "call_x", "function": {"name": "add", "arguments": {"a": 2, "b": 3}}}]},
        "prompt_eval_count": 150, "prompt_eval_cached_count": 100, "eval_count": 25, "done": True}, 0))
    history = [{"role": "user", "content": [{"type": "text", "text": "look"},
                                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]},
               {"role": "assistant", "content": None, "reasoning_content": "r",
                "tool_calls": [call("add", '{"a": 1}', "c1")]},
               {"role": "tool", "tool_call_id": "c1", "content": "1"}]
    r = llm.provider("helper", config(fake, {"helper": ["ol:qwen3:14b"]})).chat(
        history, [{"type": "function", "function": {"name": "add"}}], thinking=True, max_tokens=99)
    path, body = fake.seen[0]
    assert path == "/api/chat" and body["model"] == "qwen3:14b"
    assert body["options"] == {"temperature": 0.2, "num_ctx": 32768, "num_predict": 99} and body["think"] is True
    sent = body["messages"]
    assert sent[0] == {"role": "user", "content": "look", "images": ["QUJD"]}
    assert sent[1]["tool_calls"] == [{"function": {"name": "add", "arguments": {"a": 1}}}]
    assert "reasoning_content" not in sent[1] and sent[1]["content"] == ""
    assert sent[2] == {"role": "tool", "content": "1", "tool_name": "add"}
    assert r.tool_calls[0].args == {"a": 2, "b": 3} and r.tool_calls[0].id == "call_x"
    assert json.loads(r.message["tool_calls"][0]["function"]["arguments"]) == {"a": 2, "b": 3}
    assert r.message["reasoning_content"] == "hm"
    assert (r.usage.prompt, r.usage.cached, r.usage.completion) == (150, 100, 25)


def test_ollama_error_in_200_falls_back(fake):
    fake.script += [(200, {"error": "model not found"}, 0), (200, completion("b"), 0)]
    r = llm.provider("helper", config(fake, {"helper": ["ol:nope", "b:y"]})).chat(USER)
    assert r.model == "b:y"


def test_ollama_host_resolved(fake, monkeypatch):
    monkeypatch.setenv("HOSTS", "no-such-host.invalid,127.0.0.1")
    monkeypatch.setattr(llm, "_host", {"url": None, "at": -1e9})
    monkeypatch.setattr(llm, "PROBE", 0.5)
    cfg = config(fake, {"helper": ["ol:q"]})
    port = fake.url.rsplit(":", 1)[1]
    cfg.providers["ol"]["url"] = "http://{host}:" + port + "/v1"
    # The probe is a GET to port 11434; stand in for it.
    monkeypatch.setattr(llm._HTTP, "get", lambda url, timeout: _probe(url))
    fake.script.append((200, {"message": {"role": "assistant", "content": "hi"}}, 0))
    r = llm.provider("helper", cfg).chat(USER)
    assert r.content == "hi" and llm._host["url"] == "127.0.0.1"


def _probe(url):
    if "invalid" in url:
        raise llm.requests.ConnectionError("no")
    return type("R", (), {"raise_for_status": lambda self: None})()


def test_jev_skipped_in_a_chat_chain(fake):
    fake.script.append((200, completion("b"), 0))
    assert llm.provider("x", config(fake, {"x": ["jev:jev-latest", "b:y"]})).chat(USER).model == "b:y"


def test_unknown_provider_is_a_config_error(fake):
    with pytest.raises(llm.ProviderError, match="no provider"):
        llm.provider("x", config(fake, {"x": ["nope:m"]}))


# ---------------------------------------------------------------- the checker

def test_checker_jev(fake):
    fake.script.append((200, {"model": "jev-1.14.0", "answers": {"q": {"type": "noul", "noul": 0.2}},
                              "usage": {"input_tokens": 300, "output_tokens": 20}}, 0))
    ans = llm.checker(config(fake, {"checker": ["jev:jev-latest", "b:y"]})).yes_no("Is it met?", "it is not")
    assert ans == (False, pytest.approx(0.8), "")
    path, body = fake.seen[0]
    q = body["questions"]["q"]
    assert path == "/jev" and body["model"] == "jev-latest"
    assert q["type"] == "noul" and q["instructions"] == "Is it met?" and set(q["criteria"]) == {"true", "false"}
    assert llm.usage_report()["models"]["jev:jev-latest"]["prompt"] == 300


def test_checker_falls_to_chat_model(fake):
    fake.script += [(200, {"answers": {}}, 0),
                    (200, completion('```json\n{"answer": "yes", "confidence": 85, "reason": "shown"}\n```'), 0)]
    ans = llm.checker(config(fake, {"checker": ["jev:jev-latest", "b:y"]})).yes_no("Q?", "facts")
    assert ans == (True, 0.85, "shown")
    body = fake.seen[1][1]
    assert body["thinking"] == {"type": "disabled"} and body["response_format"] == {"type": "json_object"}


def test_checker_bad_text_then_none_left(fake):
    fake.script += [(503, {}, 0)] * 3 + [(200, completion("I think so"), 0)]
    with pytest.raises(llm.ProviderError, match="no checker answered"):
        llm.checker(config(fake, {"checker": ["jev:jev-latest", "b:y"]})).yes_no("Q?", "facts")


@pytest.mark.parametrize("text, want", [
    ('{"answer": false, "confidence": 0.9, "reason": "no"}', (False, 0.9, "no")),
    ('Sure: {"answer": true}', (True, 0.5, "")),
    ('{"answer": "maybe", "confidence": 1}', None),
    ("no json", None),
])
def test_parse_verdict(text, want):
    assert llm.parse_verdict(text) == want


# ---------------------------------------------------------------- live (CUSE_LIVE=1)

live = pytest.mark.skipif(not os.getenv("CUSE_LIVE"), reason="live models: set CUSE_LIVE=1")
ADD = [{"type": "function", "function": {
    "name": "add", "description": "Add two numbers.",
    "parameters": {"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                   "required": ["a", "b"]}}}]


@live
def test_live_deepseek_flash_tool_round_trip():
    """Two turns with the default thinking: reasoning_content must go back, and the second
    turn should hit the cache."""
    llm.reset_usage()
    cfg = load()
    cfg.models["t"] = ["deepseek:deepseek-flash"]
    p = llm.provider("t", cfg)
    messages = [{"role": "system", "content": "You are terse. Use tools for arithmetic."},
                {"role": "user", "content": "What is 2+3? Use the add tool."}]
    r1 = p.chat(messages, ADD, max_tokens=400)
    assert r1.tool_calls and r1.tool_calls[0].name == "add" and r1.tool_calls[0].args == {"a": 2, "b": 3}
    messages += [r1.message, {"role": "tool", "tool_call_id": r1.tool_calls[0].id, "content": "5"}]
    r2 = p.chat(messages, ADD, max_tokens=400)
    assert "5" in r2.content
    print(f"\n  deepseek-flash: {r1.seconds:.2f}s, {r2.seconds:.2f}s; reasoning in message: "
          f"{'reasoning_content' in r1.message}; usage {r1.usage} then {r2.usage}; {llm.usage_report()}")


@live
def test_live_jev_yes_no():
    cfg = load()
    cfg.models["checker"] = ["jev:jev-latest"]
    started = time.perf_counter()
    yes = llm.checker(cfg).yes_no("Is the file saved?", "The editor's title bar reads 'notes.txt - saved'.")
    no = llm.checker(cfg).yes_no("Is the order placed?", "The page shows the cart with 2 items and a 'Place order' button.")
    print(f"\n  jev: {yes} {no} in {time.perf_counter() - started:.2f}s")
    assert yes[0] is True and no[0] is False


@live
def test_live_qwen3_14b_native_with_num_ctx():
    """A prompt longer than Ollama's 4k default reaches the model whole: num_ctx is applied."""
    cfg = load()
    cfg.models["t"] = ["ollama:qwen3:14b"]
    words = " ".join(f"item{i}" for i in range(2000))          # about 9,000 tokens
    r = llm.provider("t", cfg).chat(
        [{"role": "user", "content": f"The secret word is PELICAN. {words}\nWhat is the secret word? One word."}],
        max_tokens=20, thinking=False)
    print(f"\n  qwen3:14b: {r.seconds:.2f}s, usage {r.usage}, answer {r.content!r}")
    assert r.usage.prompt > 8000 and "PELICAN" in r.content.upper()
    r = llm.provider("t", cfg).chat([{"role": "user", "content": "What is 2+3? Use the add tool."}], ADD,
                                    thinking=False)
    assert r.tool_calls and r.tool_calls[0].args == {"a": 2, "b": 3}


# internal notes, FF-047: a score that cannot be used is no answer, never clamped into range
@pytest.mark.parametrize("text, want", [
    ('{"answer": true, "confidence": NaN}', None),
    ('{"answer": true, "confidence": "NaN"}', None),
    ('{"answer": true, "confidence": Infinity}', None),
    ('{"answer": true, "confidence": "inf"}', None),
    ('{"answer": true, "confidence": true}', None),
    ('{"answer": true, "confidence": -0.2}', None),
    ('{"answer": true, "confidence": 250}', None),
    ('{"answer": true, "confidence": "high"}', None),
    ('{"answer": true, "confidence": "85%"}', (True, 0.85, "")),
    ('{"answer": true, "confidence": "0.7"}', (True, 0.7, "")),
    ('{"answer": false, "confidence": 85}', (False, 0.85, "")),
    ('{"answer": false, "confidence": 0}', (False, 0.0, "")),
])
def test_parse_verdict_unusable_scores(text, want):
    assert llm.parse_verdict(text) == want


@pytest.mark.parametrize("noul", [True, float("nan"), 1.5, "0.9"])
def test_checker_jev_unusable_noul_goes_to_the_next_model(fake, noul):
    fake.script += [(200, {"answers": {"q": {"type": "noul", "noul": noul}}}, 0),
                    (200, completion('{"answer": "no", "confidence": 0.9, "reason": "r"}'), 0)]
    ans = llm.checker(config(fake, {"checker": ["jev:jev-latest", "b:y"]})).yes_no("Q?", "facts")
    assert ans == (False, 0.9, "r")
