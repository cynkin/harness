"""Cache stats per physical model (docs/designs/cache.md): the run's end usage and /cost."""
from cuse import llm
from cuse.tui.commands import model_lines
from cuse.types import Usage
from tests.harness.test_loop import PLAN, done, go, reply  # noqa: F401
from tests.harness.test_loop import only_core_and_test_tools  # noqa: F401


def test_model_lines_one_per_model_dearest_first():
    lines = model_lines({"a:cheap": {"calls": 2, "prompt": 1000, "cached": 950, "completion": 10, "cost": 0.001},
                         "b:dear": {"calls": 1, "prompt": 0, "cached": 0, "completion": 5, "cost": 0.5}})
    assert lines[0].startswith("b:dear: 1 calls") and "no input" in lines[0]
    assert lines[1].startswith("a:cheap: 2 calls") and "95% cached" in lines[1]


def test_the_end_of_a_run_has_its_models(tmp_path):
    llm.reset_usage()
    llm._count("deepseek:deepseek-flash", Usage(prompt=100, cached=90, completion=5), 0.1)
    out, _, s = go(tmp_path, reply(PLAN), reply(done()))
    models = [e for e in s.events() if e["type"] == "end"][0]["usage"].get("models")
    assert models is not None
    llm.reset_usage()


# ---- the warmer (cache.md, 2) -------------------------------------------------------------------

import time  # noqa: E402

from cuse import loop  # noqa: E402
from cuse.config import Config  # noqa: E402
from cuse.session import Session  # noqa: E402
from cuse.types import Reply  # noqa: E402
from tests.harness.test_loop import Approver, Checker, Driver, Gate, Strong, add  # noqa: E402


class WarmDriver(Driver):
    """The scripted model; a one-token call is a cache ping and is only counted."""
    def __init__(self, *script):
        super().__init__(*script, real_counts=True)
        self.pings = 0

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        if max_tokens == 1:
            self.pings += 1
            return Reply("", [], Usage(prompt=9000, cached=8800, completion=1), {"role": "assistant"}, "driver")
        return super().chat(messages, tools, max_tokens=max_tokens, thinking=thinking)


class SlowApprover(Approver):
    def ask(self, tool, args, decision):
        time.sleep(0.5)
        return super().ask(tool, args, decision)


def warm_run(tmp_path, url, limits):
    add("send", effect="external")
    cfg = Config(root=tmp_path)
    cfg.providers = {"p": {"kind": "openai", "url": url}}
    cfg.models = {"driver": ["p:m"]}
    cfg.limits.update({"cache.warm_min_tokens": 10, **limits})
    big = "x" * 20000
    d = WarmDriver(reply(PLAN, content=big), reply(("send", {"text": "hi"})), reply(done()))
    out = loop.run("send it", config=cfg, driver=d, gate=Gate({"send": "ask"}), approver=SlowApprover("once"),
                   checker=Checker(True), strong=Strong(), toolsets=["test"])
    return d, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def test_the_warmer_pings_while_an_approval_waits(tmp_path):
    d, s = warm_run(tmp_path, "https://api.openai.com/v1", {"cache.warm_seconds": 0.1, "cache.warm_max": 3})
    assert 1 <= d.pings <= 3
    assert any(e["type"] == "cache_warm" for e in s.events())


def test_the_warmer_is_off_by_default_and_never_for_deepseek(tmp_path):
    d, _ = warm_run(tmp_path / "a", "https://api.openai.com/v1", {})
    assert d.pings == 0
    d, _ = warm_run(tmp_path / "b", "https://api.deepseek.com", {"cache.warm_seconds": 0.1})
    assert d.pings == 0


def test_prompt_cache_key_only_when_the_provider_asks(tmp_path):
    from cuse import llm as L
    def body(extra, msgs):
        p = {"kind": "openai", "url": "https://x", "key_env": "", **extra}
        return L.Model("p:m", Config(root=tmp_path, providers={"p": p}))._body_openai(msgs, [{"t": 1}], None, None, False)
    first = [{"role": "system", "content": "s"}]
    assert "prompt_cache_key" not in body({}, first)
    a = body({"prompt_cache_key": True}, first + [{"role": "user", "content": "1"}])
    b = body({"prompt_cache_key": True}, first + [{"role": "user", "content": "2"}, {"role": "user", "content": "3"}])
    assert a["prompt_cache_key"] == b["prompt_cache_key"] and len(a["prompt_cache_key"]) == 32
