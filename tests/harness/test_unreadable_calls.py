"""Ollama's HTTP 500 for a tool call it cannot read switches the run to constrained calls at once,
without waiting through the retries (internal notes, FF-006)."""
import pytest

from cuse import llm

from .test_llm import completion, config, fake  # noqa: F401  (fixtures)
from . import test_local_faults
from .test_local_faults import LocalDriver, go, reply
from .test_loop import PLAN, done


class Refuses(LocalDriver):
    """Raises the chain's error for an unreadable call while calls are native."""

    def chat(self, messages, tools=None, *, calls=None, **kw):
        if tools and calls != "constrained" and self.script and self.script[0] == "unreadable":
            self.script.pop(0)
            self.seen.append({"calls": calls})
            err = llm.ProviderError("no model of driver answered: ol:q: HTTP 500 error parsing tool call")
            err.unreadable_calls = True
            raise err
        return super().chat(messages, tools, calls=calls, **kw)


def test_the_run_switches_to_constrained_calls_and_asks_again(tmp_path, monkeypatch):
    monkeypatch.setattr("cuse.loop._lim", lambda run, key, _orig=__import__("cuse.loop", fromlist=["x"])._lim:
                        0 if key == "run.retries" else _orig(run, key))
    monkeypatch.setattr(test_local_faults, "LocalDriver", Refuses)
    out, driver, session = go(tmp_path, reply(PLAN), "unreadable", reply(done()))
    assert out.status == "done"
    assert [s["calls"] for s in driver.seen] == [None, None, "constrained"]
    switched = [e for e in session.events() if e["type"] == "calls_switched"]
    assert switched and switched[0]["after"] == "unreadable_call"
    assert not [e for e in session.events() if e["type"] == "retry"]


def test_ollama_unreadable_call_is_not_retried_and_is_flagged(fake):
    fake.script += [(500, {"error": "error parsing tool call: raw='<tool_call>{bad'"}, 0)] * 3
    with pytest.raises(llm.ProviderError) as e:
        llm.provider("driver", config(fake, {"driver": ["ol:q"]})).chat(
            [{"role": "user", "content": "hi"}], [{"type": "function", "function": {"name": "x", "parameters": {}}}])
    assert getattr(e.value, "unreadable_calls", False)
    assert len(fake.seen) == 1                       # no backoff retries for the same call


def test_other_server_errors_are_retried_and_not_flagged(fake):
    fake.script += [(500, {"error": "out of memory"}, 0)] * 3
    with pytest.raises(llm.ProviderError) as e:
        llm.provider("driver", config(fake, {"driver": ["ol:q"]})).chat([{"role": "user", "content": "hi"}])
    assert not getattr(e.value, "unreadable_calls", False)
    assert len(fake.seen) == 3


def test_a_hosted_500_with_the_same_words_is_retried(fake):
    fake.script += [(500, {"error": "error parsing tool call"}, 0)] * 3
    with pytest.raises(llm.ProviderError) as e:
        llm.provider("driver", config(fake, {"driver": ["a:x"]})).chat([{"role": "user", "content": "hi"}])
    assert not getattr(e.value, "unreadable_calls", False) and len(fake.seen) == 3
