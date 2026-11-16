"""W5 (parity F9, F10): the `edits` mode, /allow for one conversation, and a project
.cuse/cuse.toml that may only narrow the home settings."""
from pathlib import Path

import pytest

from cuse import config as config_module
from cuse import gate as gatemod
from cuse.config import MODES, Config
from cuse.tui import commands

from .test_gate import FakeChecker, browser, file_tool, kind_tool, make, policy, shell, tool  # noqa: F401


def move_tool():
    """move_file's facts: a write to the new path and a delete of the old one, as tools/files.py gives."""
    def facts(a, c):
        src, dst = Path(c.workdir) / a["from"], Path(a["to"])
        dst = dst if dst.is_absolute() else Path(c.workdir) / dst
        write = {"path": str(dst), "exists": dst.exists()}
        return dict(write, parts=[({}, write), ({}, {"path": str(src), "exists": src.exists(), "deletes": True})])
    return tool("move_file", "write", facts)


def both(make, tool_, args, prepare=None):
    """(ask-mode decision, edits-mode decision) for the same call."""
    out = []
    for mode in ("ask", "edits"):
        gate, ctx = make(mode=mode)
        if prepare:
            prepare(ctx)
        out.append(gate.check(tool_, args, ctx))
    return out


# ---------------------------------------------------------------- the strictness order

def test_modes_strictest_first():
    assert MODES == ("plan", "ask", "edits", "goal")


# ---------------------------------------------------------------- edits mode

def test_edits_allows_an_overwrite_in_the_working_folder_and_backs_it_up(make):
    gate, ctx = make(mode="edits")
    (ctx.workdir / "notes.txt").write_text("old", encoding="utf-8")
    t = file_tool()
    d = gate.check(t, {"path": "notes.txt"}, ctx)
    assert d.verdict == "allow"
    assert gate.backup_paths(t, {"path": "notes.txt"}, ctx) == [str(ctx.workdir / "notes.txt")]
    ask_gate, ask_ctx = make(mode="ask")
    assert ask_gate.check(t, {"path": "notes.txt"}, ask_ctx).verdict == "ask"


def test_edits_allows_creating_and_editing_a_new_file(make):
    gate, ctx = make(mode="edits")
    t = file_tool()
    assert gate.check(t, {"path": "a.txt"}, ctx).verdict == "allow"
    assert gate.check(file_tool("edit_file"), {"path": "a.txt"}, ctx).verdict == "allow"


def test_edits_allows_a_move_inside_the_working_folder(make, tmp_path):
    gate, ctx = make(mode="edits")
    (ctx.workdir / "a.txt").write_text("x", encoding="utf-8")
    assert gate.check(move_tool(), {"from": "a.txt", "to": "b.txt"}, ctx).verdict == "allow"
    ask_gate, ask_ctx = make(mode="ask")
    assert ask_gate.check(move_tool(), {"from": "a.txt", "to": "b.txt"}, ask_ctx).verdict == "ask"


def test_edits_still_asks_a_move_out_of_the_working_folder(make, tmp_path):
    gate, ctx = make(mode="edits")
    (ctx.workdir / "a.txt").write_text("x", encoding="utf-8")
    d = gate.check(move_tool(), {"from": "a.txt", "to": str(tmp_path / "elsewhere.txt")}, ctx)
    assert d.verdict == "ask"


def test_edits_still_asks_a_delete(make):
    def prep(ctx):
        (ctx.workdir / "old.txt").write_text("x", encoding="utf-8")
    ask, edits = both(make, file_tool("delete_file", deletes=True), {"path": "old.txt"}, prep)
    assert (edits.verdict, edits.kind) == (ask.verdict, ask.kind) == ("ask", "delete")


def test_edits_still_asks_a_write_outside_the_working_folder(make, tmp_path):
    ask, edits = both(make, file_tool(), {"path": str(tmp_path / "outside.txt")})
    assert (edits.verdict, edits.kind) == (ask.verdict, ask.kind)
    assert edits.verdict == "ask"


@pytest.mark.parametrize("name", [".env", ".env.local"])
def test_edits_keeps_secret_files_refused(make, name):
    gate, ctx = make(mode="edits")
    d = gate.check(file_tool(), {"path": name}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny")


def test_edits_keeps_the_harness_settings_refused(make):
    gate, ctx = make(mode="edits")
    d = gate.check(file_tool(), {"path": str(ctx.config.policy_path)}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny")


@pytest.mark.parametrize("command", ["Remove-Item notes.txt", "Move-Item a.txt b.txt",
                                     "Set-Content notes.txt 'x'", "taskkill /PID 4321"])
def test_edits_gives_a_shell_command_exactly_the_ask_verdict(make, command):
    def prep(ctx):
        for n in ("notes.txt", "a.txt"):
            (ctx.workdir / n).write_text("x", encoding="utf-8")
    ask, edits = both(make, shell(), {"command": command}, prep)
    assert (edits.verdict, edits.kind) == (ask.verdict, ask.kind)


@pytest.mark.parametrize("kind", ["purchase", "message", "download", "account", "install", "system"])
def test_edits_gives_other_kinds_exactly_the_ask_verdict(make, kind):
    ask, edits = both(make, kind_tool(kind), {})
    assert (edits.verdict, edits.kind) == (ask.verdict, ask.kind)


def test_edits_gives_a_tool_that_does_not_say_where_it_writes_the_ask_verdict(make):
    ask, edits = both(make, tool("mystery_write", "write"), {"x": "y"})
    assert (edits.verdict, edits.kind) == (ask.verdict, ask.kind) == ("ask", "overwrite")


# ---------------------------------------------------------------- /allow for this conversation

def allow(make, rule, mode="ask"):
    gate, ctx = make(mode=mode)
    ctx.config.extra_rules["allow"].append(rule)
    return gate, ctx


def test_allow_rule_allows_what_it_names(make):
    gate, ctx = allow(make, "download")
    d = gate.check(kind_tool("download"), {}, ctx)
    assert d.verdict == "allow" and d.reason.startswith("/allow")
    gate2, ctx2 = make()
    assert gate2.check(kind_tool("download"), {}, ctx2).verdict == "ask"


@pytest.mark.parametrize("kind", ["purchase", "credentials", "secret", "account", "system"])
def test_allow_rule_never_allows_the_never_kinds(make, kind):
    for rule in (kind, f"do_{kind}", "*"):
        gate, ctx = allow(make, rule)
        assert gate.check(kind_tool(kind), {}, ctx).verdict != "allow", (kind, rule)


def test_allow_rule_never_beats_a_hard_deny(make):
    gate, ctx = allow(make, "shell_run")
    ctx.config.extra_rules["allow"] += ["shell_run(*)", "delete", "system"]
    for command in ("format c: /q", "cmdkey /add:server /user:me /pass:x", "Remove-Item -Recurse -Force C:\\"):
        d = gate.check(shell(), {"command": command}, ctx)
        assert (d.verdict, d.kind) == ("deny", "hard_deny"), command


def test_allow_rule_never_covers_a_click_the_checker_judges(make):
    checker = FakeChecker({"cannot be undone": (True, 0.9, "it buys"), "spend money": (True, 0.9, "")})
    gate, ctx = make(checker=checker)
    ctx.config.extra_rules["allow"].append("browser_click")
    d = gate.check(browser("browser_click", label="Place order"), {}, ctx)
    assert (d.verdict, d.kind) == ("ask", "purchase")


def test_slash_allow_refuses_never_kinds_and_keeps_others():
    class Conv:
        def __init__(self):
            self.cfg, self.said = Config(), []

        def say(self, text, style="muted"):
            self.said.append(str(text))
    conv = Conv()
    for kind in ("purchase", "credentials", "secret", "account", "system", "hard_deny"):
        commands.c_allow(conv, kind)
    assert conv.cfg.extra_rules["allow"] == []
    commands.c_allow(conv, "shell_run(git *)")
    assert conv.cfg.extra_rules["allow"] == ["shell_run(git *)"]


def test_slash_allow_is_not_saved_to_policy(make, policy):
    before = policy.read_text(encoding="utf-8")
    gate, ctx = allow(make, "download")
    gate.check(kind_tool("download"), {}, ctx)
    assert policy.read_text(encoding="utf-8") == before


# ---------------------------------------------------------------- the project file

def project(tmp_path, text, home="") -> Config:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "home.toml").write_text(home, encoding="utf-8")
    work = tmp_path / "w"
    (work / ".cuse").mkdir(parents=True)
    (work / ".cuse" / "cuse.toml").write_text(text, encoding="utf-8")
    return config_module.load(tmp_path / "home.toml", workdir=work)


def test_project_file_can_narrow(tmp_path):
    cfg = project(tmp_path, 'mode = "plan"\ntoolsets = ["files", "web"]\nmemory = false\n'
                            '[limits]\nsteps = 10\n[harness]\ndeny = ["shell_run"]\nask = ["download"]\n')
    assert cfg.mode == "plan" and cfg.toolsets == ["core", "files", "web"] and cfg.memory is False
    assert cfg.limit("steps") == 10
    assert cfg.extra_rules["deny"] == ["shell_run"] and cfg.extra_rules["ask"] == ["download"]
    assert cfg.ignored == []


def test_project_file_cannot_widen_and_every_ignored_key_is_named(tmp_path):
    cfg = project(tmp_path, 'mode = "goal"\ntoolsets = ["files", "evil"]\n'
                            '[limits]\nsteps = 100000\n'
                            '[harness]\nallow = ["shell_run"]\n'
                            '[[hooks]]\nwhen = "before_tool"\nrun = "python x.py"\n'
                            '[mcp.x]\ncommand = "x.exe"\n',
                  home='mode = "ask"\n')
    assert cfg.mode == "ask"
    assert cfg.limit("steps") == config_module.DEFAULT_LIMITS["steps"]
    assert cfg.extra_rules["allow"] == [] and cfg.hooks == [] and cfg.mcp == {}
    assert "evil" not in cfg.toolsets
    line = config_module.ignored_line(cfg)
    assert "\n" not in line
    for named in ("mode = 'goal'", "limits.steps", "harness.allow", "'evil'"):
        assert named in line, named
    # Hooks and servers are not "ignored" any more: they wait for the person's yes (platform.md, 0).
    assert cfg.project_hooks == [] and cfg.project_mcp == {}
    assert [u["kind"] for u in cfg.untrusted] == ["project-hooks", "project-mcp"]
    assert "hooks (not trusted yet)" in config_module.untrusted_line(cfg)


def test_project_mode_may_only_be_stricter(tmp_path):
    assert project(tmp_path / "a", 'mode = "edits"\n', home='mode = "goal"\n').mode == "edits"
    cfg = project(tmp_path / "b", 'mode = "edits"\n', home='mode = "ask"\n')
    assert cfg.mode == "ask" and cfg.ignored


def test_project_deny_rule_reaches_the_gate(tmp_path, make):
    gate, ctx = make()
    ctx.config.extra_rules["deny"].append("echo_tool")
    gate = gatemod.Gate(ctx.config)
    assert gate.check(tool("echo_tool"), {}, ctx).verdict == "deny"


def test_ignored_line_is_logged_at_run_start(tmp_path):
    from tests.harness.test_loop import PLAN, Driver, Gate, done, reply
    from cuse import loop
    from cuse.session import Session
    cfg = Config(root=tmp_path)
    cfg.ignored = ["mode = 'goal'"]
    out = loop.run("g", config=cfg, driver=Driver(reply(PLAN), reply(done())), gate=Gate(),
                   checker=type("C", (), {"yes_no": lambda s, q, f: (True, 0.9, "")})(), toolsets=["core"],
                   strong=None)
    events = Session.load(out.session_id, root=tmp_path / "runs" / "sessions").events()
    notes = [e for e in events if e["type"] == "project_settings"]
    assert len(notes) == 1 and "mode = 'goal'" in notes[0]["note"]
