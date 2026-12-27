"""Conversations, context and effort (docs/designs/conversation.md): turns that keep the cached
prefix, per-turn figures, the context figures, drop and compact from the app, effort per style."""
import json
import tomllib

import pytest

from cuse import context, llm, loop
from cuse.app import store
from cuse.config import Config
from cuse.session import Session
from cuse.verify import ProviderError

from .test_context import Helper, long_run
from .test_follow_up import again, first_run
from .test_loop import PLAN, Checker, Driver, Gate, Strong, done, reply


# ---- 1. turns ----------------------------------------------------------------------------------

def test_turn_twos_first_call_begins_with_turn_ones_last_call_byte_for_byte(tmp_path):
    config, out, d1 = first_run(tmp_path)
    _, d2, _, _ = again(tmp_path, config, out, "now the second", reply(PLAN), reply(done("2")))
    last, first = d1.seen[-1]["messages"], d2.seen[0]["messages"]
    assert json.dumps(first[:len(last)]) == json.dumps(last)       # N = all of turn 1's last call
    assert d2.seen[0]["tools"] == d1.seen[-1]["tools"]


def test_each_turn_is_numbered_and_keeps_its_request(tmp_path):
    config, out, _ = first_run(tmp_path)
    again(tmp_path, config, out, "second", reply(PLAN), reply(done()))
    _, _, _, s = again(tmp_path, config, out, "third", reply(PLAN), reply(done()))
    users = [e for e in s.events() if e["type"] == "user"]
    assert [u.get("turn") for u in users] == [1, 2, 3]
    assert [u.get("request") for u in users[1:]] == ["second", "third"]
    ends = [e for e in s.events() if e["type"] == "end"]
    assert len(ends) == 3 and all(e["usage"]["calls"] == 2 for e in ends[1:])     # each turn's own figures


class ScriptChain(llm.Chain):
    """A Chain (so the loop hands it thinking=) that plays a Driver's script."""

    def __init__(self, driver):
        super().__init__([], "driver")
        self.driver, self.thinking = driver, []

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None, on_delta=None, cancel=None, calls=None):
        self.thinking.append(thinking)
        return self.driver.chat(messages, tools, max_tokens=max_tokens)


def test_the_turns_effort_reaches_the_driver_and_is_recorded(tmp_path):
    config = Config(root=tmp_path)
    config.effort = {"driver": "low"}
    chain = ScriptChain(Driver(reply(PLAN), reply(done())))
    out = loop.run("g", config=config, driver=chain, gate=Gate(), checker=Checker(True), toolsets=["test"],
                   strong=Strong())
    assert chain.thinking == ["low", "low"]
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    chain2 = ScriptChain(Driver(reply(PLAN), reply(done())))
    loop.run("x", config=config, session=s, follow_up="more", effort="high", driver=chain2, gate=Gate(),
             checker=Checker(True), toolsets=["test"], strong=Strong())
    assert chain2.thinking == ["high", "high"]
    users = [e for e in Session.load(out.session_id, root=tmp_path / "runs" / "sessions").events() if e["type"] == "user"]
    assert [u.get("effort") for u in users] == ["low", "high"]


# ---- 2. context figures, drop, compact ---------------------------------------------------------

def test_the_figures_add_up_and_name_the_largest_results(tmp_path):
    s = long_run(tmp_path, steps=6)
    s.append("assistant", message={"role": "assistant", "content": "ok"}, usage={"prompt": 1000, "cached": 900})
    r = loop.context_report(s, Config(root=tmp_path))
    assert r["used"] == sum(r["by_kind"].values()) and r["by_kind"]["tool_results"] > 0
    assert len(r["largest"]) == 5 and r["largest"][0]["tokens"] >= r["largest"][-1]["tokens"]
    assert {"seq", "step", "tool", "tokens"} <= set(r["largest"][0])
    assert r["cached_last_call"] == 0.9 and r["cache_hit_session"] == 0.9
    assert r["compactions"] == {"count": 0, "saved": 0} and r["compact_cost"]["tokens"] > 0


def test_drop_from_context_lowers_used_and_the_log_keeps_the_text(tmp_path):
    s = long_run(tmp_path, steps=6)
    cfg = Config(root=tmp_path)
    before = loop.context_report(s, cfg)
    seq = before["largest"][0]["seq"]
    context.drop(s, seq)
    after = loop.context_report(s, cfg)
    assert after["used"] < before["used"] and after["compactions"]["count"] == 1 and after["compactions"]["saved"] > 0
    full = next(e for e in s.events() if e["seq"] == seq)["content"]
    assert full.endswith("x" * 100) and dict(s.entries())[seq]["content"] != full
    with pytest.raises(ValueError):
        context.drop(s, seq)            # already out
    with pytest.raises(ValueError):
        context.drop(s, 0)              # not a tool result


def test_compact_now_asked_while_running_is_taken_at_the_next_step(tmp_path):
    control = {"compact": "the price"}
    helper = Helper()
    config = Config(root=tmp_path)
    driver = Driver(reply(PLAN), reply(done()))
    out = loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True), toolsets=["test"],
                   strong=Strong(), helper=helper, state={"control": control})
    events = Session.load(out.session_id, root=tmp_path / "runs" / "sessions").events()
    assert "compact" not in control and control.get("in_call") is False
    assert out.status == "done"
    # A two-message history has nothing to summarise: the request was taken and nothing broke.
    assert not any(e["type"] == "compaction_short" for e in events)


# ---- 3. effort per style ----------------------------------------------------------------------

def model(tmp_path, kind="openai", style=None, url="https://x"):
    p = {"kind": kind, "url": url, "key_env": ""}
    if style:
        p["effort_style"] = style
    return llm.Model("p:m", Config(root=tmp_path, providers={"p": p}))


@pytest.mark.parametrize("level, want", [
    (None, {}), ("off", {"thinking": {"type": "disabled"}}), (True, {"thinking": {"type": "enabled"}}),
    ("high", {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}),
    ("low", {"thinking": {"type": "enabled"}, "reasoning_effort": "low"})])
def test_thinking_style(tmp_path, level, want):
    body = model(tmp_path, style="thinking")._body_openai([], None, None, level, False)
    assert {k: body[k] for k in ("thinking", "reasoning_effort") if k in body} == want


@pytest.mark.parametrize("level, want", [(None, {}), ("off", {}), (False, {}), ("medium", {"reasoning_effort": "medium"})])
def test_reasoning_effort_style(tmp_path, level, want):
    assert model(tmp_path).effort_style == "thinking"       # the openai kind's default: today's switch
    m = model(tmp_path, style="reasoning_effort")
    body = m._body_openai([], None, None, level, False)
    assert {k: body[k] for k in ("thinking", "reasoning_effort") if k in body} == want


@pytest.mark.parametrize("level, want", [("off", False), (True, True), ("medium", "medium"), ("high", "high")])
def test_think_style_is_ollamas(tmp_path, level, want):
    m = model(tmp_path, kind="ollama", url="http://h:11434")
    assert m.effort_style == "think"
    assert m._body_ollama([], None, None, level, False)["think"] == want


def test_none_style_sends_nothing(tmp_path):
    body = model(tmp_path, style="none")._body_openai([], None, None, "high", False)
    assert "thinking" not in body and "reasoning_effort" not in body


def test_ollama_falls_back_to_true_when_a_level_is_refused(tmp_path, monkeypatch):
    m = model(tmp_path, kind="ollama", url="http://h:11434")
    sent = []

    def fetch(path, body, stream, on_delta, cancel):
        sent.append(body["think"])
        if isinstance(body["think"], str):
            raise ProviderError("HTTP 400", lasting=True)
        return {"message": {"role": "assistant", "content": "hi"}, "prompt_eval_count": 1, "eval_count": 1}

    monkeypatch.setattr(m, "_fetch", fetch)
    assert m.chat([{"role": "user", "content": "x"}], thinking="high").content == "hi"
    assert sent == ["high", True]


def test_a_roles_effort_from_cuse_toml_reaches_its_chain(tmp_path):
    (tmp_path / "c.toml").write_text('[models.driver]\nchain = ["p:m"]\neffort = "High"\n'
                                     '[models.helper]\nchain = ["p:m"]\neffort = "default"\n'
                                     '[providers.p]\nkind = "openai"\nurl = "https://x"\n', encoding="utf-8")
    from cuse.config import load
    cfg = load(tmp_path / "c.toml")
    assert cfg.effort_of("driver") == "high" and cfg.effort_of("helper") is None
    chain = llm.provider("driver", cfg)
    seen = []
    chain.models = [type("M", (), {"chat": lambda self, *a, **k: seen.append(k["thinking"])})()]
    chain.chat([])
    assert seen == ["high"]


def test_settings_save_effort_per_role(tmp_path):
    cfg = Config(root=tmp_path, policy_path=tmp_path / "policy.toml")
    (tmp_path / "cuse.toml").write_text(store.DEFAULT_TOML, encoding="utf-8")
    store.save_settings({"effort": {"driver": "high", "checker": "default"}}, cfg)
    data = tomllib.loads((tmp_path / "cuse.toml").read_text(encoding="utf-8"))
    assert data["models"]["driver"]["effort"] == "high" and data["models"]["checker"]["effort"] == "default"
    with pytest.raises(ValueError):
        store.save_settings({"effort": {"driver": "max"}}, cfg)


# ---- the app's routes ----------------------------------------------------------------------------

from tests.harness.test_app_controls import held  # noqa: E402
from tests.harness.test_app_runs import wait_for  # noqa: E402
from tests.harness.test_app_server import make  # noqa: E402,F401


def test_compact_while_running_is_queued_between_steps_and_refused_during_a_call(make, monkeypatch):
    import threading
    go_on = threading.Event()
    c = make([reply(PLAN), held(go_on, reply(("echo", {"text": "a"}))), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/compact", {})
    assert status == 409 and "answering" in body["error"]
    live = c.h.runs.live[sid]
    live.control["in_call"] = False         # as between steps
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/compact", {"keep": "x"})
    assert status == 202 and body == {"queued": True} and live.control["compact"] == "x"
    go_on.set()
    c.h.finished(sid)


def test_drop_route(make):
    c = make([reply(PLAN), reply(done())])
    small = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    assert c.h.finished(small) == "done"
    tiny = c.call("GET", f"/api/sessions/{small}/context")[1]["largest"][0]["seq"]
    assert c.call("POST", f"/api/sessions/{small}/drop", {"seq": tiny})[0] == 400     # shorter than its stub
    sid = long_run(c.h.tmp / "runs" / "sessions", steps=4).id
    seq = c.call("GET", f"/api/sessions/{sid}/context")[1]["largest"][0]["seq"]
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/drop", {"seq": seq})
    assert status == 200 and body["after"] < body["before"]
    assert c.call("POST", f"/api/sessions/{sid}/drop", {"seq": seq})[0] == 400
    assert c.call("POST", f"/api/sessions/{sid}/drop", {"seq": "x"})[0] == 400


def test_follow_up_with_effort_is_kept_for_the_turns_after(make):
    c = make([reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "job", "effort": "low"})[1]["id"]
    assert c.h.finished(sid) == "done"
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "more", "effort": "high"})[0] == 200
    wait_for(lambda: sum(e["type"] == "end" for e in c.h.runs.events(sid)) == 2)
    users = [e for e in c.h.runs.events(sid) if e["type"] == "user"]
    assert [u.get("effort") for u in users] == ["low", "high"]
    assert c.call("GET", f"/api/sessions/{sid}/context")[1]["effort"] == "high"
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "x", "effort": "max"})[0] == 400


def test_thinking_back_on_gives_earlier_replies_without_reasoning_an_empty_one(tmp_path):
    """think "plan" turns thinking off for routine replies; DeepSeek then refused the next
    thinking request (HTTP 400, 10 Dec) for an assistant turn with no reasoning_content."""
    msgs = [{"role": "user", "content": "go"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "a"}]},
            {"role": "tool", "content": "x", "tool_call_id": "a"},
            {"role": "assistant", "content": "", "reasoning_content": "kept", "tool_calls": [{"id": "b"}]}]
    m = model(tmp_path, style="thinking")
    body = m._body_openai(msgs, None, None, True, False)
    assert [x.get("reasoning_content") for x in body["messages"] if x["role"] == "assistant"] == ["", "kept"]
    assert "reasoning_content" not in msgs[1]                       # the history itself is untouched
    assert m._body_openai(msgs, None, None, False, False)["messages"] is msgs
