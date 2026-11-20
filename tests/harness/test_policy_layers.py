"""cuse/policy.py and the gate's use of it (docs/designs/platform.md, section 2).

The property that matters: nothing a lower layer says makes a decision more permissive."""
import itertools
import json
import random

import pytest

from cuse import config as config_module
from cuse import policy
from cuse.config import Config
from cuse.gate import RANK, Gate
from cuse.types import Context
from tests.harness.test_gate import FakeSession, file_tool, kind_tool, shell, tool


def toml(rules=None, locks=None) -> str:
    out = ["[harness]"] + [f"{k} = {json.dumps(v)}" for k, v in (rules or {}).items()]
    if locks:
        out += ["[locks]"] + [f"{k} = {json.dumps(v)}" for k, v in locks.items()]
    return "\n".join(out) + "\n"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """world(org=, user=, project=, allow=, mode=) -> (gate, ctx). org/user/project are
    {"deny": [...], ...}; org may carry "locks"; `project` goes through config.narrow as a
    project file would; `allow` is /allow."""
    org_file = tmp_path / "org" / "policy.toml"
    monkeypatch.setattr(policy, "org_path", lambda: org_file)
    (tmp_path / "work").mkdir()

    def make(org=None, user=None, project=None, allow=(), mode="ask", org_text=None):
        if org is not None or org_text is not None:
            org_file.parent.mkdir(exist_ok=True)
            locks = (org or {}).pop("locks", None) if org else None
            org_file.write_text(org_text if org_text is not None else toml(org, locks), encoding="utf-8")
        elif org_file.exists():
            org_file.unlink()
        user_file = tmp_path / "policy.toml"
        user_file.write_text(toml(user or {"deny": [], "ask": [], "allow": []}), encoding="utf-8")
        cfg = Config(mode=mode, policy_path=user_file, root=tmp_path)
        if project is not None:
            config_module.narrow(cfg, project)
        cfg.extra_rules["allow"] += list(allow)
        ctx = Context(goal="tidy my notes", session=FakeSession(tmp_path / "session"),
                      workdir=tmp_path / "work", config=cfg)
        return Gate(cfg), ctx
    return make


# ---------------------------------------------------------------- the layers, one at a time

def test_an_organization_deny_beats_every_allow(world):
    gate, ctx = world(org={"deny": ["echo"]}, user={"allow": ["echo"]}, allow=["echo"], mode="goal")
    d = gate.check(tool("echo", "act"), {}, ctx)
    assert (d.verdict, d.source, d.rule) == ("deny", "organization", "echo")
    assert d.where.endswith("policy.toml:2")
    assert d.reason.startswith("Your organization's rule denies it")


def test_an_organization_ask_is_never_turned_into_a_yes(world):
    gate, ctx = world(org={"ask": ["echo"]}, user={"allow": ["echo"]}, allow=["echo"], mode="goal")
    t = tool("echo", "act")
    d = gate.check(t, {}, ctx)
    assert (d.verdict, d.source) == ("ask", "organization")
    assert not gate.can_always(d)
    assert gate.remember("always", t, {}, ctx, d) == ""            # nothing saved
    assert gate.check(t, {}, ctx).verdict == "ask"                  # and "session" did not stick either
    assert "set by your organization" in policy.provenance(d)


def test_a_user_rule_says_where_it_is_written(world):
    gate, ctx = world(user={"deny": [], "ask": ["echo"], "allow": []})
    d = gate.check(tool("echo"), {}, ctx)
    assert (d.verdict, d.source, d.rule) == ("ask", "user", "echo")
    assert d.where.endswith("policy.toml:3") and gate.can_always(d) is True
    assert ctx.session.log[-1]["source"] == "user" and ctx.session.log[-1]["rule"] == "echo"
    assert policy.provenance(d).startswith("Asked because of the rule `echo` in your policy (")


def test_a_project_file_can_deny_and_ask_but_never_allow(world):
    project = {"harness": {"deny": ["zap"], "ask": ["echo"], "allow": ["do_message", "message"]}}
    gate, ctx = world(project=project)
    assert "harness.allow" in ctx.config.ignored
    d = gate.check(tool("zap"), {}, ctx)
    assert (d.verdict, d.source) == ("deny", "project") and d.reason.startswith("This project's rule")
    d = gate.check(tool("echo"), {}, ctx)
    assert (d.verdict, d.source) == ("ask", "project") and not gate.can_always(d)
    assert gate.check(kind_tool("message"), {}, ctx).verdict == "ask"     # its allow changed nothing
    # Even written straight into a Layers, a project allow is left out.
    assert policy.Layers().add(policy.Rule("echo", "allow", "project")) is False


def test_allow_for_this_conversation_is_read_live(world):
    gate, ctx = world(user={"deny": [], "ask": ["echo"], "allow": []})
    t = kind_tool("message")
    assert gate.check(t, {}, ctx).verdict == "ask"
    ctx.config.extra_rules["allow"].append("message")              # /allow, typed mid-conversation
    d = gate.check(t, {}, ctx)
    assert (d.verdict, d.source) == ("allow", "session")


# ---------------------------------------------------------------- locks

def test_mode_max_caps_the_mode_even_for_a_config_built_by_hand(world):
    gate, ctx = world(org={"locks": {"mode_max": "ask"}}, mode="goal")
    assert ctx.config.mode == "ask"
    gate, ctx = world(org={"locks": {"mode_max": "edits"}}, mode="plan")
    assert ctx.config.mode == "plan"                                # a stricter choice is kept


def test_a_denied_tool_set_is_refused_by_the_gate(world):
    gate, ctx = world(org={"locks": {"toolsets_denied": ["test", "core"]}})
    d = gate.check(tool("echo"), {}, ctx)
    assert (d.verdict, d.source) == ("deny", "organization") and "test tools off" in d.reason
    core = tool("finish")
    core.toolset = "core"
    assert gate.check(core, {}, ctx).verdict == "allow"             # core cannot be locked away


def test_apply_locks_narrows_and_says_what_it_did():
    cfg = Config(mode="goal", toolsets=["core", "shell", "web"], providers={"a": {}, "b": {}},
                 models={"driver": ["a:m", "b:n"]}, mcp={"notes": {}, "other": {}})
    said = policy.apply_locks(cfg, {"mode_max": "edits", "toolsets_denied": ["shell"], "sandbox_shell": "on",
                                    "providers_allowed": ["a"], "mcp_servers_allowed": ["notes"]})
    assert (cfg.mode, cfg.toolsets, cfg.sandbox["shell"]) == ("edits", ["core", "web"], "on")
    assert list(cfg.providers) == ["a"] and cfg.models["driver"] == ["a:m"] and list(cfg.mcp) == ["notes"]
    assert len(said) == 5
    assert policy.apply_locks(cfg, {"mode_max": "edits"}) == []      # nothing left to narrow


# ---------------------------------------------------------------- a broken organization file

@pytest.mark.parametrize("text, said", [
    ("[harness\ndeny = []", "policy.toml"),
    ('[harness]\ndeny = "echo"\n', "policy.toml:2: harness.deny must be a list"),
    ('[harness]\nalow = []\n', "policy.toml:2: unknown key harness.alow"),
    ('[locks]\nmode_max = "yolo"\n', "policy.toml:2: locks.mode_max must be one of"),
    ('[locks]\nmode_maxx = "ask"\n', "policy.toml:2: unknown lock"),
    ('[lock]\nmode_max = "ask"\n', "policy.toml:1: unknown table or key 'lock'"),
])
def test_a_broken_organization_file_stops_everything(world, text, said):
    gate, ctx = world(org_text=text, user={"allow": ["echo"]}, mode="goal")
    assert said in gate.layers.problem
    for t in (tool("echo"), tool("echo", "act"), shell()):
        d = gate.check(t, {"command": "dir"}, ctx)
        assert d.verdict == "deny" and "not valid, so nothing is run" in d.reason


def test_no_organization_file_changes_nothing(world):
    gate, ctx = world(user={"deny": [], "ask": [], "allow": ["echo"]})
    assert gate.layers.locks == {} and gate.layers.problem == ""
    d = gate.check(tool("echo", "act"), {}, ctx)
    assert (d.verdict, d.source, d.rule) == ("allow", "user", "echo")


def test_the_organization_path_is_not_taken_from_the_environment(monkeypatch):
    monkeypatch.setenv("CUSE_HOME", "C:/elsewhere")
    monkeypatch.setenv("CUSE_ORG_POLICY", "C:/elsewhere/policy.toml")
    assert "elsewhere" not in str(policy.org_path())


# ---------------------------------------------------------------- the property

NAMES = ["echo", "zap", "write_file", "shell_run", "do_message", "do_delete"]
RULES = NAMES + ["e*", "*", "do_*", "message", "delete", "shell_run(git *)", "shell_run(*)", "write_file(*)"]


def calls(work):
    return [(tool("echo"), {}), (tool("zap", "act"), {}), (kind_tool("message"), {}), (kind_tool("delete"), {}),
            (file_tool(), {"path": str(work / "a.txt")}), (shell(), {"command": "git status"}),
            (shell(), {"command": "git status; del a.txt"})]


_n = itertools.count()


def fresh(gate, ctx, t, a):
    """One check from a clean state: what a run made or was told earlier is not the subject here."""
    ctx.state.clear()
    ctx.session = FakeSession(ctx.session.dir.with_name(f"session-{next(_n)}"))   # and no record of made files
    return gate.check(t, a, ctx)


def pick(rng, n=3):
    return rng.sample(RULES, rng.randint(0, n))


def test_a_lower_layer_never_widens(world, tmp_path):
    """300 random worlds. Adding a project file, in any shape, never makes any call's verdict
    more permissive; an organization deny or ask always holds whatever the layers below say."""
    rng = random.Random(1711)
    for _ in range(300):
        org = {"deny": pick(rng, 2), "ask": pick(rng, 2), "allow": pick(rng, 1)}
        user = {"deny": pick(rng, 2), "ask": pick(rng, 2), "allow": pick(rng)}
        allow = pick(rng, 2)
        mode = rng.choice(policy.MODES)
        project = {"harness": {"deny": pick(rng), "ask": pick(rng), "allow": pick(rng, 4)},
                   "mode": rng.choice(policy.MODES), "hooks": {"x": {}}, "mcp": {"x": {}},
                   "toolsets": ["core", "test", "shell"]}
        base_gate, base_ctx = world(org=dict(org), user=user, allow=allow, mode=mode)
        base = [fresh(base_gate, base_ctx, t, a).verdict for t, a in calls(tmp_path / "work")]
        gate, ctx = world(org=dict(org), user=user, allow=allow, mode=mode, project=project)
        assert policy.MODES.index(ctx.config.mode) <= policy.MODES.index(mode)
        assert not ctx.config.hooks and not ctx.config.mcp
        for (t, a), before in zip(calls(tmp_path / "work"), base):
            d = fresh(gate, ctx, t, a)
            assert RANK[d.verdict] >= RANK[before], (org, user, allow, mode, project, t.name, a, before, d)
        # The organization's own rules, against everything below them.
        only_org_gate, only_org_ctx = world(org=dict(org), mode="plan")
        for (t, a) in calls(tmp_path / "work"):
            top = fresh(only_org_gate, only_org_ctx, t, a)
            if top.source == "organization" and top.verdict in ("deny", "ask"):
                d = fresh(gate, ctx, t, a)
                assert RANK[d.verdict] >= RANK[top.verdict], (org, user, allow, project, t.name, top, d)


def test_a_broken_organization_file_stops_the_run_before_its_first_step(tmp_path, monkeypatch):
    from cuse import loop, policy
    from cuse.config import Config
    bad = tmp_path / "org.toml"
    bad.write_text("this is = = not toml", encoding="utf-8")
    monkeypatch.setattr(policy, "org_path", lambda: bad)
    calls = []

    class Driver:
        def chat(self, *a, **k):
            calls.append(1)
            raise AssertionError("the driver must not be asked")
    out = loop.run("do something", config=Config(root=tmp_path), driver=Driver(), checker=None,
                   toolsets=["files"])
    assert out.status == "error" and "policy file is not valid" in out.answer and not calls


def test_policy_explain_and_trust_commands(tmp_path, monkeypatch, capsys):
    from cuse import cli, policy
    monkeypatch.setattr(policy, "org_path", lambda: tmp_path / "none.toml")
    assert cli.main(["policy", "explain"]) == 0
    assert "Organization file" in capsys.readouterr().out
    assert cli.main(["trust", "list"]) == 0
    assert cli.main(["trust", "bogus"]) == 2



def test_org_writers_names_anyone_but_administrators(tmp_path, monkeypatch):
    import subprocess
    import sys
    from cuse import policy
    f = tmp_path / "policy.toml"
    f.write_text("x = 1", encoding="utf-8")
    sep = chr(92)
    lines = [f"{f} NT AUTHORITY{sep}SYSTEM:(I)(F)", f"   BUILTIN{sep}Administrators:(I)(F)",
             f"   BUILTIN{sep}Users:(I)(RX)", f"   PC{sep}someone:(I)(M)", "", "Successfully processed 1 files"]
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, chr(10).join(lines), ""))
    assert policy.org_writers(f) == [f"PC{sep}someone"]
    assert policy.org_writers(tmp_path / "missing.toml") is None
