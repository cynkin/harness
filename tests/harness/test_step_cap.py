"""The cap on the driver's reply (parity O11): limits.step_tokens goes as max_tokens on each
step, and a reply cut at the cap with broken arguments gets a plain reminder."""
import pytest

from cuse import prompts
from cuse.config import DEFAULT_LIMITS
from cuse.tools import registry
from cuse.types import Usage

from .test_loop import PLAN, Driver, add, done, go, reminders, reply


@pytest.fixture(autouse=True)
def only_core_and_test_tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    add("echo")


class Recording(Driver):
    def __init__(self, *script):
        super().__init__(*script)
        self.caps = []

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        self.caps.append(max_tokens)
        return super().chat(messages, tools, max_tokens=max_tokens, thinking=thinking)


def run(tmp_path, monkeypatch, *script, limits=None):
    import cuse.loop
    holder = {}
    real = cuse.loop.run

    def wrapped(goal, **kw):
        holder["driver"] = kw["driver"] = Recording(*kw["driver"].script)
        return real(goal, **kw)
    monkeypatch.setattr(cuse.loop, "run", wrapped)
    out, _, s = go(tmp_path, *script, limits=limits)
    return out, holder["driver"], s


def test_the_default_cap_is_16000():       # looser-limits.md: room for thinking
    assert DEFAULT_LIMITS["step_tokens"] == 16000


def test_every_step_carries_the_cap(tmp_path, monkeypatch):
    out, driver, _ = run(tmp_path, monkeypatch, reply(PLAN), reply(done()), limits={"step_tokens": 1234})
    assert out.status == "done" and driver.caps == [1234, 1234]


def cut_reply(completion):
    r = reply(("echo", {}, "Unterminated string"))
    r.usage = Usage(prompt=100, completion=completion)
    return r


def test_a_reply_cut_at_the_cap_gets_the_reminder(tmp_path, monkeypatch):
    out, driver, s = run(tmp_path, monkeypatch, reply(PLAN), cut_reply(500), reply(done()),
                         limits={"step_tokens": 500})
    assert out.status == "done"
    [r] = [r for r in reminders(s) if "cut" in r["kinds"]]
    assert r["content"] == prompts.REPLY_CUT.format(cap=500)
    assert prompts.REPLY_CUT.format(cap=500) in driver.seen[2]["messages"][-1]["content"]


def test_a_bad_reply_under_the_cap_is_not_called_cut(tmp_path, monkeypatch):
    _, _, s = run(tmp_path, monkeypatch, reply(PLAN), cut_reply(100), reply(done()),
                  limits={"step_tokens": 500})
    assert not any("cut" in r["kinds"] for r in reminders(s))
