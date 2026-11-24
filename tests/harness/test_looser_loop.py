"""The loop side of docs/designs/looser-limits.md: budgets with 0 = off and new tokens, the
always-one-guard fallback, the context-overflow retry, plan first optional, the plan reminder
after a compaction, and reads of saved output never cut again."""
import time
from types import SimpleNamespace

from cuse import loop
from cuse.config import Config
from cuse.types import ToolCall, ToolResult, Usage
from cuse.verify import ProviderError

from .test_loop import PLAN, Checker, add, done, go, only_core_and_test_tools, reply  # noqa: F401


def _run(config, cost=0.0, prompt=0, cached=0, steps=0):
    run = SimpleNamespace(ctx=SimpleNamespace(config=config), steps=steps, started=__import__("cuse.awake").awake.clock(),
                          usage=Usage(prompt=prompt, cached=cached), cost=cost, warned=set())
    run.remind = lambda kind, text: None
    run.context_full = lambda: 0
    return run


# ---- budgets ----------------------------------------------------------------------------------

def test_steps_and_seconds_are_off_by_default():
    assert loop.Run.budget(_run(Config(), cost=0.01, prompt=100, steps=10_000)) == ""


def test_a_cap_of_zero_is_off():
    cfg = Config()
    cfg.limits.update(limit_by="both", cost=1.0, tokens=0, steps=0)
    assert loop.Run.budget(_run(cfg, cost=0.5, prompt=50_000_000, steps=500)) == ""


def test_cache_hits_do_not_count_as_tokens():
    cfg = Config()
    cfg.limits.update(limit_by="tokens", tokens=1000)
    assert loop.Run.budget(_run(cfg, prompt=100_000, cached=99_500)) == ""
    assert loop.Run.budget(_run(cfg, prompt=100_000, cached=98_000)) == "tokens"


def test_cost_is_the_default_guard():
    cfg = Config()
    assert cfg.limit_by() == "cost" and cfg.cost_cap() == 2.0
    assert loop.Run.budget(_run(cfg, cost=2.5, prompt=10)) == "cost"


def test_an_unpriced_run_is_still_capped_by_tokens():
    cfg = Config()                              # cost-limited, but a local model costs nothing
    cfg.limits.update(tokens=1000)
    assert loop.Run.budget(_run(cfg, cost=0.0, prompt=5000)) == "tokens"


def test_with_every_cap_off_tokens_fall_back_to_their_default():
    cfg = Config()
    cfg.limits.update(limit_by="tokens", tokens=0)
    assert loop.Run.budget(_run(cfg, prompt=1000)) == ""
    assert loop.Run.budget(_run(cfg, prompt=3_000_000)) == "tokens"


# ---- context overflow -------------------------------------------------------------------------

TOO_LONG = ProviderError("deepseek:x: HTTP 400, our request is wrong: This model's maximum context length "
                         "is 131072 tokens", lasting=True)


def test_an_overflow_compacts_once_and_asks_again(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN), TOO_LONG, reply(done()))
    assert out.status == "done"
    assert [e["type"] for e in s.events()].count("overflow") == 1


def test_a_second_overflow_ends_the_run(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN), TOO_LONG, TOO_LONG)
    assert out.status == "error"
    assert [e["type"] for e in s.events()].count("overflow") == 1


def test_other_lasting_errors_are_not_overflow():
    assert not loop.overflow(ProviderError("HTTP 400: bad tool schema", lasting=True))
    assert not loop.overflow(ProviderError("maximum context length", lasting=False))
    assert loop.overflow(TOO_LONG)


# ---- plan --------------------------------------------------------------------------------------

def test_a_run_may_act_without_a_plan(tmp_path):
    out, _, s = go(tmp_path, reply(("echo", {"text": "hi"})), reply(done()))
    assert out.status == "done"
    first = next(e for e in s.events() if e["type"] == "tool")
    assert first["name"] == "echo" and first["ok"]


def test_plan_first_can_be_switched_on(tmp_path):
    out, _, s = go(tmp_path, reply(("echo", {"text": "hi"})), reply(PLAN), reply(done()),
                   limits={"plan_first": 1})
    first = next(e for e in s.events() if e["type"] == "tool")
    assert first["name"] == "echo" and not first["ok"]


def test_the_plan_is_not_repeated_every_few_steps(tmp_path):
    script = [reply(PLAN)] + [reply(("echo", {"text": str(n)})) for n in range(12)] + [reply(done())]
    out, driver, _ = go(tmp_path, *script)
    shown = [m for m in driver.seen[-1]["messages"] if "Your plan as it stands" in (m.get("content") or "")]
    assert out.status == "done" and not shown


# ---- saved output ------------------------------------------------------------------------------

def test_reading_saved_output_back_is_not_cut(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN), reply(done()))
    run = SimpleNamespace(session=s)
    saved = s.save_output("x" * 100)
    read = ToolCall("c1", "read_file", {"path": str(saved)})
    assert loop.Run.reads_saved(run, read, ToolResult("...", data={"path": str(saved)}))
    other = ToolCall("c2", "read_file", {"path": str(tmp_path / "big.txt")})
    assert not loop.Run.reads_saved(run, other, ToolResult("..."))
    assert not loop.Run.reads_saved(run, ToolCall("c3", "echo", {"path": str(saved)}), ToolResult("..."))
