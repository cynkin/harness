"""Small items folded into W5: the refusal after an unasked change, a goal secret masked in the
log, web_fetch's helper tokens in the run's usage, and the home-folder finding on a one-account PC."""
from pathlib import Path

from cuse import doctor, prompts
from cuse.config import Config
from cuse.tools.registry import params
from cuse.types import Decision, ToolResult

from tests.harness.test_loop import (PLAN, Approver, Gate, add, done, go, only_core_and_test_tools,  # noqa: F401
                                     reply, results)


class RealishGate:
    """Has backup_paths, so the loop takes the approve.decide path, as with cuse.gate.Gate."""

    def __init__(self, kind, verdict="ask"):
        self.kind, self.verdict = kind, verdict

    def check(self, tool, args, ctx):
        if tool.name != "echo":
            return Decision("allow", "", "")
        return Decision(self.verdict, self.kind, "Not asked for: it empties the cart.")

    def backup_paths(self, tool, args, ctx):
        return []


# ---- (a) an unasked change the person refused ---------------------------------------------------

def test_unasked_change_no_says_ask_or_stop_through_approve(tmp_path):
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "x"})), reply(done()),
                         gate=RealishGate("unasked_change"), approver=Approver("no"))
    text = results(session)[1]["content"]
    assert text == prompts.UNASKED_REFUSED.format(reason="Not asked for: it empties the cart.")
    assert "another way" not in text and "ask_user" in text and "another tool" in text


def test_unasked_change_no_says_ask_or_stop_with_a_plain_gate(tmp_path):
    class G(Gate):
        def check(self, tool, args, ctx):
            return Decision("ask" if tool.name == "echo" else "allow", "unasked_change", "it does more")
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "x"})), reply(done()),
                         gate=G(), approver=Approver("no"))
    text = results(session)[1]["content"]
    assert "another way" not in text and "ask_user" in text


def test_other_refusals_keep_their_words(tmp_path):
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "x"})), reply(done()),
                         gate=RealishGate("delete"), approver=Approver("no"))
    assert "take another way" in results(session)[1]["content"]


# ---- (b) a goal secret is masked in the log ---------------------------------------------------

def test_goal_secret_text_is_masked_in_the_tool_event_only(tmp_path):
    out, driver, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "hunter2"})), reply(done()),
                              gate=RealishGate("goal_secret", "allow"))
    tool_event = results(session)[1]
    assert tool_event["args"] == {"text": "•••"}
    assert "echo hunter2" in tool_event["content"]          # the tool itself got the real text
    # The assistant message stays verbatim: it is what is sent back to the provider, call ids paired.
    sent = driver.seen[-1]["messages"]
    calls = [m for m in sent if m["role"] == "assistant" and m.get("tool_calls")]
    assert "hunter2" in calls[1]["tool_calls"][0]["function"]["arguments"]
    assert [m["tool_call_id"] for m in sent if m["role"] == "tool"][1] == calls[1]["tool_calls"][0]["id"]
    assert "hunter2" not in str([e.get("args") for e in session.events() if e["type"] in ("tool", "approval")])


def test_goal_secret_masked_with_a_plain_gate_too(tmp_path):
    class G(Gate):
        def check(self, tool, args, ctx):
            return Decision("allow" if tool.name != "echo" else "ask", "goal_secret" if tool.name == "echo" else "", "r")
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "hunter2"})), reply(done()),
                         gate=G(), approver=Approver("once"))
    assert results(session)[1]["args"] == {"text": "•••"}
    assert "hunter2" not in str([e for e in session.events() if e["type"] == "approval"])


def test_other_calls_keep_their_text(tmp_path):
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "plain"})), reply(done()))
    assert results(session)[1]["args"] == {"text": "plain"}


# ---- (c) web_fetch's helper tokens -------------------------------------------------------------

def test_web_fetch_helper_tokens_are_in_the_run_usage(tmp_path):
    add("web_fetch", run=lambda a, c: ToolResult("ANSWER", data={
        "usage": {"prompt": 5000, "cached": 1000, "completion": 200, "reasoning": 0}, "model": "fake"}),
        props={"url": {"type": "string"}})
    out, _, _ = go(tmp_path, reply(PLAN), reply(("web_fetch", {"url": "https://example.com"})), reply(done()))
    base, _, _ = go(tmp_path / "b", reply(PLAN), reply(("echo", {"text": "x"})), reply(done()))
    assert out.usage["prompt"] - base.usage["prompt"] == 5000
    assert out.usage["completion"] - base.usage["completion"] == 200
    assert out.usage["calls"] == base.usage["calls"] + 1


def test_a_paid_tool_cost_is_in_the_run_cost(tmp_path):
    """multimodal.md 3: speech and OCR price their own calls in data["cost"]."""
    add("paid", run=lambda a, c: ToolResult("spoken", data={"cost": 0.25}), props={"text": {"type": "string"}})
    out, _, _ = go(tmp_path, reply(PLAN), reply(("paid", {"text": "x"})), reply(done()))
    assert out.usage["cost"] >= 0.25
    assert out.usage["models"]["tool:paid"]["cost"] == 0.25


# ---- (d) the home folder on a one-account PC --------------------------------------------------

def test_home_writable_is_low_with_builtin_groups_and_one_account(tmp_path):
    cfg = Config(root=tmp_path)
    [f] = doctor.home_writable(cfg, writers=["nt authority\\authenticated users"], users=1)
    assert f.severity == "low" and "only if someone else uses the PC" in f.what


def test_home_writable_stays_high_otherwise(tmp_path):
    cfg = Config(root=tmp_path)
    assert doctor.home_writable(cfg, writers=["nt authority\\authenticated users"], users=2)[0].severity == "high"
    assert doctor.home_writable(cfg, writers=["nt authority\\authenticated users"], users=None)[0].severity == "high"
    assert doctor.home_writable(cfg, writers=["builtin\\users", "pc\\guest2"], users=1)[0].severity == "high"
    assert doctor.home_writable(cfg, writers=[], users=1) == []


def test_other_writers_reads_icacls(tmp_path):
    out = (f"{tmp_path} NT AUTHORITY\\Authenticated Users:(I)(M)\n"
           "                 BUILTIN\\Users:(I)(RX)\n"
           "                 BUILTIN\\Administrators:(I)(F)\n"
           "Successfully processed 1 files; Failed processing 0 files\n")
    assert doctor.other_writers(tmp_path, icacls=out) == ["nt authority\\authenticated users"]


# ---- (e) the shell sandbox in cuse doctor -----------------------------------------------------
# internal notes, 9 Dec: it is on by default on Windows, so a broken one would show up
# only as every shell command refusing.

def test_doctor_flags_the_shell_sandbox_being_off():
    [f] = doctor.shell_sandbox(Config(sandbox={"shell": "off"}))
    assert f.severity == "low" and "run as you" in f.what and "Settings › Permissions" in f.fix
    assert doctor.shell_sandbox(Config(sandbox={"shell": "on"})) == []
    assert doctor.shell_sandbox(Config(sandbox={"shell": "docker"})) == []


def test_doctor_row_says_which_shell_sandbox_runs(monkeypatch):
    from cuse.tui import commands
    name, ok, detail = commands.sandbox_row(Config(sandbox={"shell": "off"}))
    assert (name, ok) == ("sandbox", None) and "off" in detail
    monkeypatch.setattr("cuse.sandbox.available", lambda: (True, ""))
    name, ok, detail = commands.sandbox_row(Config(sandbox={"shell": "on"}))
    assert ok is True and "native" in detail
    monkeypatch.setattr("cuse.sandbox.available", lambda: (False, "bubblewrap is not installed"))
    name, ok, detail = commands.sandbox_row(Config(sandbox={"shell": "on"}))
    assert ok is False and "bubblewrap is not installed" in detail
