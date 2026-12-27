"""Fixes from the hard bench: network blips, compaction that cannot get under its limit, waiting
for a page, the no-answer message, and the memory switch. Offline, scripted models."""
import threading

import pytest
import requests

from cuse import context, llm, loop, prompts, skills
from cuse.config import Config
from cuse.session import Session
from cuse.tools import core, registry
from cuse.tools.registry import params
from cuse.types import Context, Tool, ToolResult, Usage

from .test_loop import (PLAN, Driver, Strong, add, done, go, reminders, reply, results,
                        only_core_and_test_tools)   # noqa: F401  (autouse: core and test tools only)


# ---- network: the chain waits, the loop retries ------------------------------------------------

class Answer:
    status_code, ok, text = 200, True, ""

    def json(self):
        return {"choices": [{"message": {"role": "assistant", "content": "back"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


def chain(monkeypatch, failures, error=requests.ConnectionError("Failed to resolve 'api.example'")):
    """A one-model chain whose first `failures` posts raise `error`; the sleeps it took."""
    monkeypatch.setattr(llm, "BACKOFF", (0, 0))
    slept = []
    monkeypatch.setattr(llm, "_sleep", slept.append)
    left = [failures]

    def post(*a, **k):
        if left[0]:
            left[0] -= 1
            raise error
        return Answer()
    monkeypatch.setattr(llm._HTTP, "post", post)
    cfg = Config(models={"driver": ["a:m"]}, providers={"a": {"kind": "openai", "url": "http://a", "key_env": ""}})
    return llm.provider("driver", cfg), slept


def test_a_dns_failure_is_waited_out(monkeypatch):
    p, slept = chain(monkeypatch, 5)        # one whole round of three tries fails, then two more
    assert p.chat([{"role": "user", "content": "hi"}]).content == "back"
    assert slept == [0, 0, llm.NETWORK_BACKOFF[0], 0, 0]


def test_a_network_that_stays_down_gives_up_after_about_a_minute(monkeypatch):
    p, slept = chain(monkeypatch, 10_000)
    with pytest.raises(llm.ProviderError, match="could not connect") as e:
        p.chat([{"role": "user", "content": "hi"}])
    waits = [s for s in slept if s]
    assert 45 <= sum(waits) <= llm.NETWORK_WAIT and not e.value.lasting


def test_a_failure_that_is_not_the_network_is_not_waited_on(monkeypatch):
    p, slept = chain(monkeypatch, 3, error=requests.exceptions.InvalidURL("bad"))
    with pytest.raises(llm.ProviderError):
        p.chat([{"role": "user", "content": "hi"}])
    assert not [s for s in slept if s]


@pytest.mark.parametrize("first, second, lasting", [
    (401, None, True), (402, None, True), (403, None, True), (404, None, True),       # the key, the balance, the model
    (401, 401, True), (401, 503, False), (503, 401, False), (429, None, False)])
def test_a_refused_key_is_said_at_once_and_not_tried_again(monkeypatch, first, second, lasting):
    """A wrong key was retried three times, 90 seconds of "Starting" before the app named it."""
    monkeypatch.setattr(llm, "BACKOFF", (0, 0))
    monkeypatch.setattr(llm, "_sleep", lambda s: None)

    def post(url, *a, **k):
        r = requests.Response()
        r.status_code, r._content = (first if "//a" in url else second), b'{"error": "no"}'
        return r
    monkeypatch.setattr(llm._HTTP, "post", post)
    names = ["a"] + (["b"] if second else [])
    cfg = Config(models={"driver": [f"{n}:m" for n in names]},
                 providers={n: {"kind": "openai", "url": f"http://{n}", "key_env": ""} for n in names})
    with pytest.raises(llm.ProviderError, match=str(first)) as e:
        llm.provider("driver", cfg).chat([{"role": "user", "content": "hi"}])
    assert e.value.lasting is lasting


def test_the_loop_retries_a_provider_error_and_logs_nothing_partial(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, "RETRY_WAIT", 0)
    blip = llm.ProviderError("no model of driver answered: could not connect")
    out, driver, s = go(tmp_path, reply(PLAN), blip, blip, reply(done()))
    assert out.status == "done" and len(driver.seen) == 4
    assert [e["attempt"] for e in s.events() if e["type"] == "retry"] == [1, 2]
    assert len([e for e in s.events() if e["type"] == "assistant"]) == 2


def test_a_lasting_provider_error_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, "RETRY_WAIT", 0)
    out, driver, _ = go(tmp_path, reply(PLAN), llm.ProviderError("HTTP 400, our request is wrong", lasting=True))
    assert out.status == "error" and len(driver.seen) == 2


def test_a_stop_during_the_retry_wait_stops_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, "RETRY_WAIT", 30)
    cancel = threading.Event()

    def fail(messages, tools):
        threading.Timer(0.2, cancel.set).start()
        raise llm.ProviderError("could not connect")
    out, _, _ = go(tmp_path, reply(PLAN), fail, cancel=cancel)
    assert out.status == "stopped" and out.seconds < 10


# ---- compaction that cannot get under the limit ---------------------------------------------------

class Overhead(Driver):
    """Real-looking prompt counts: the history plus a fixed part (system prompt, schemas) that
    no compaction can shrink."""

    def chat(self, messages, tools=None, **kw):
        r = super().chat(messages, tools, **kw)
        r.usage = Usage(prompt=context.estimate(messages) + 2500, completion=10)
        return r


def test_compaction_does_not_repeat_every_step_when_it_cannot_get_under(tmp_path):
    add("dump", run=lambda a, c: ToolResult(a["text"] * 1500))
    script = [reply(PLAN)] + [reply(("dump", {"text": c})) for c in "abcdefghij"]
    script += [reply(("echo", {"text": str(n)})) for n in range(14)] + [reply(done())]
    config = Config(root=tmp_path)
    config.limits["context_tokens"] = 2000
    out = loop.run("g", config=config, driver=Overhead(*script), gate=None, checker=None,
                   strong=Strong(), helper=Strong("SUMMARY"), toolsets=["test"], extra="")
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    assert out.status == "done"
    # The fixed part alone is over the limit, so every step is "too big". While the history grows
    # by a few small results, nothing is compacted again; without the guard it was every step.
    compactions = [e["seq"] for e in s.events() if e["type"] == "compaction"]
    last_dump = max(e["seq"] for e in results(s) if e["name"] == "dump")
    assert compactions and len([c for c in compactions if c > last_dump]) <= 2
    assert len([e for e in s.events() if e["type"] == "compaction_short"]) == 1


# ---- wait ------------------------------------------------------------------------------------------

def look_tool():
    add("look", run=lambda a, c: ToolResult("the page, loading", signature="same"))


def test_reading_the_same_unchanged_page_three_times_is_a_stall(tmp_path):
    look_tool()
    out, _, s = go(tmp_path, reply(PLAN), *[reply(("look", {"text": ""}))] * 3, reply(done()))
    assert any("stall" in r["kinds"] for r in reminders(s))


def test_wait_then_read_is_not_a_stall(tmp_path):
    look_tool()
    script = [reply(PLAN), reply(("look", {"text": ""})), reply(("look", {"text": ""})),
              reply(("wait", {"seconds": 1})), reply(("look", {"text": ""})), reply(done())]
    out, _, s = go(tmp_path, *script)
    assert out.status == "done" and not any("stall" in r["kinds"] for r in reminders(s))
    assert results(s)[3]["content"] == "Waited 1 s; read the surface again."


def test_wait_takes_one_to_thirty_seconds_and_a_stop_ends_it():
    ctx = Context(goal="g", session=None, workdir=".", config=Config())
    assert not core.wait({"seconds": 0}, ctx).ok and not core.wait({"seconds": 31}, ctx).ok
    ctx.cancel.set()
    assert "stopped" in core.wait({"seconds": 30}, ctx).text
    assert "wait" in prompts.SYSTEM and len(prompts.SYSTEM.split()) < 530


# ---- no answer from the person ---------------------------------------------------------------------

def test_no_answer_says_finish_cannot_and_never_look_for_it():
    ctx = Context(goal="g", session=None, workdir=".", config=Config())
    nobody = core.ask_user({"question": "What is the password?"}, ctx)
    ctx.state["ask_user"] = lambda q: ""
    silent = core.ask_user({"question": "What is the password?"}, ctx)
    for r in (nobody, silent):
        assert 'finish with status "cannot"' in r.text and "Never look for it on this PC" in r.text
        assert "password" in r.text
    assert "saved logins" in prompts.SYSTEM and "never search for, read, guess or reuse" in prompts.SYSTEM


# ---- the memory switch -----------------------------------------------------------------------------

BODY = "## When to use\nA.\n## Procedure\nB.\n## Pitfalls\nC.\n## Verification\nD."


def first_message(tmp_path, config, toolsets):
    driver = Driver(reply(PLAN), reply(done()))
    loop.run("g", config=config, driver=driver, gate=None, checker=None, strong=Strong(), toolsets=toolsets)
    return driver.seen[0]["messages"][1]["content"]


def test_config_memory_off_and_no_index_without_skill_view(tmp_path):
    registry.register(Tool(name="skill_view", description="read a skill", parameters=params({"name": {"type": "string"}}),
                           run=lambda a, c: ToolResult(""), toolset="memory"))
    skills.remember(tmp_path, "the reports folder is D:/reports")
    skills.save(tmp_path, "save-pdf", "Printing a page to PDF.", BODY)
    config = Config(root=tmp_path)
    assert config.memory is True
    text = first_message(tmp_path, config, ["test", "memory"])
    assert "reports folder" in text and "save-pdf" in text
    config.memory = False
    text = first_message(tmp_path, config, ["test", "memory"])
    assert "reports folder" not in text and "save-pdf" in text
    text = first_message(tmp_path, config, ["test"])
    assert "save-pdf" not in text
