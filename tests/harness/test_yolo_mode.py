"""YOLO mode (docs/designs/yolo-mode.md): full auto plus a home-file switch only the person sets."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import config
from cuse.app import phone_router, store


from cuse import keys_install as _ki  # noqa: E402
REAL_PROMPT = _ki.windows_prompt


@pytest.fixture(autouse=True)
def passed_prompt(monkeypatch):  # noqa: D401
    """The Windows prompt is never shown in tests: it passes unless a test says otherwise."""
    from cuse import keys_install
    monkeypatch.setattr(keys_install, "windows_prompt", lambda **k: "")


def _home(tmp_path, text):
    p = tmp_path / "cuse.toml"
    p.write_text(text, encoding="utf-8")
    return config._load_home(p)


@pytest.mark.parametrize("text, on", [('mode = "goal"\nyolo = true\n', True),
                                      ('mode = "ask"\nyolo = true\n', False),
                                      ('mode = "goal"\nyolo = "true"\n', False),
                                      ('mode = "goal"\n', False)])
def test_yolo_is_read_only_with_full_auto_and_a_real_true(tmp_path, text, on):
    assert _home(tmp_path, text).yolo is on


def test_a_project_file_cannot_turn_yolo_on(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "cuse.toml").write_text('mode = "goal"\n', encoding="utf-8")
    work = tmp_path / "work"
    (work / ".cuse").mkdir(parents=True)
    (work / ".cuse" / "cuse.toml").write_text('mode = "goal"\nyolo = true\n', encoding="utf-8")
    cfg = config.load(home / "cuse.toml", workdir=work)
    assert cfg.yolo is False


def _edits(body, mode="ask"):
    return store._check_settings(body, config.Config(mode=mode))


def test_settings_set_and_clear_yolo():
    assert ("", "yolo", True) in _edits({"mode": "goal", "yolo": True})
    assert ("", "yolo", None) in _edits({"mode": "goal", "yolo": False})
    assert ("", "yolo", None) in _edits({"mode": "ask"}, mode="goal")      # leaving full auto leaves YOLO
    assert ("", "yolo", None) in _edits({"mode": "goal"})          # Full auto without yolo: true ends YOLO
    with pytest.raises(ValueError):
        _edits({"yolo": "yes"})
    with pytest.raises(ValueError):
        _edits({"mode": "ask", "yolo": True})
    with pytest.raises(ValueError):
        _edits({"yolo": True}, mode="edits")


def test_settings_round_trip_writes_and_removes_the_line(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "ask"\n', encoding="utf-8")
    cfg = config.Config(mode="ask")
    store.save_settings({"mode": "goal", "yolo": True}, cfg, path)
    assert config._load_home(path).yolo is True
    store.save_settings({"mode": "edits"}, config.Config(mode="goal"), path)
    assert "yolo" not in path.read_text(encoding="utf-8")


def test_the_phone_cannot_name_yolo_in_settings():
    cls = phone_router.CLASSES[("PUT", "/api/settings")]
    assert cls(None, {"mode": "goal", "yolo": True}, None, None) == phone_router.LAPTOP_ONLY
    assert cls(None, {"yolo": False}, None, None) == phone_router.LAPTOP_ONLY
    assert cls(None, {"mode": "ask"}, None, None) == phone_router.PASSWORD
    assert cls(None, None, None, None) == phone_router.PASSWORD


def test_mode_yolo_is_refused_in_a_cuse_a_run_started(monkeypatch):
    from cuse import runjob
    from cuse.tui import commands
    monkeypatch.setattr(runjob, "started_in_run_job", lambda: True)
    monkeypatch.setattr(commands, "_save_yolo", lambda *a, **k: pytest.fail("saved"))
    said = []
    conv = SimpleNamespace(cfg=SimpleNamespace(mode="ask", yolo=False), say=lambda m, *a: said.append(str(m)))
    commands.c_mode(conv, "yolo")
    assert conv.cfg.mode == "ask" and "started by a run" in said[0]


def test_mode_yolo_saves_from_a_real_terminal(monkeypatch):
    from cuse import runjob
    from cuse.tui import commands
    monkeypatch.setattr(runjob, "started_in_run_job", lambda: False)
    monkeypatch.setattr(commands.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    saved = []
    monkeypatch.setattr(commands, "_save_yolo", lambda cfg, on: (saved.append(on), setattr(cfg, "yolo", on)))
    conv = SimpleNamespace(cfg=SimpleNamespace(mode="ask", yolo=False), say=lambda *a: None)
    commands.c_mode(conv, "yolo")
    assert saved == [True] and conv.cfg.mode == "goal"
    commands.c_mode(conv, "ask")
    assert saved == [True, False] and conv.cfg.mode == "ask"


# ---------------------------------------------------------------- review fixes (9 Dec)

def test_a_leftover_yolo_line_ends_when_the_person_picks_a_mode(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "ask"\nyolo = true\n', encoding="utf-8")
    store.save_settings({"mode": "goal"}, config.Config(mode="ask"), path)        # the Full auto click
    assert config._load_home(path).yolo is False


def test_a_yolo_only_body_is_judged_by_the_files_mode_not_the_runs(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "ask"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        store.save_settings({"yolo": True}, config.Config(mode="goal"), path)
    assert "yolo" not in path.read_text(encoding="utf-8")


def test_the_phone_matches_yolo_in_any_case():
    cls = phone_router.CLASSES[("PUT", "/api/settings")]
    assert cls(None, {"YOLO": True}, None, None) == phone_router.LAPTOP_ONLY
    assert cls(None, {" Yolo ": True}, None, None) == phone_router.LAPTOP_ONLY


def test_mode_yolo_writes_the_file_the_loader_reads(tmp_path, monkeypatch):
    from cuse.tui import commands
    target = tmp_path / "other.toml"
    target.write_text('mode = "goal"\n', encoding="utf-8")
    monkeypatch.setattr(config, "home_file", lambda: target)
    commands._save_yolo(config.Config(mode="goal"), True)
    assert config._load_home().yolo is True


def test_a_profile_cannot_turn_yolo_on(tmp_path):
    from cuse import profiles
    cfg = config.Config(mode="ask")
    profiles._set(cfg, {"mode": "goal"}, tmp_path / "p.toml")
    assert cfg.yolo is False                     # a profile sets the run's mode, never the home file's YOLO


# ---------------------------------------------------------------- the gate (gate.py)

from cuse.config import ROOT                                    # noqa: E402
from cuse.gate import Gate                                      # noqa: E402
from cuse.types import Context, Tool, ToolResult                # noqa: E402


def _tool(name, effect="act", facts=None):
    return Tool(name=name, description="", parameters={}, run=lambda a, c: ToolResult("ok"),
                toolset="test", effect=effect, facts=facts)


def _gate(tmp_path, mode="goal"):
    import shutil
    policy = tmp_path / "policy.toml"
    shutil.copy(ROOT / "policy.toml", policy)
    cfg = config.Config(mode=mode, policy_path=policy)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    return Gate(cfg, None), Context(goal="set things up", session=None, workdir=work, config=cfg)


@pytest.mark.parametrize("name, args", [
    ("screen_type", {"text": "/mode yolo\n"}),
    ("screen_type", {"text": "/MODE   Yolo"}),
    ("terminal_send", {"id": "t1", "text": "cuse keys install\r"}),
    ("app_fill", {"target": "x", "text": "cuse  keys  install"}),
    ("browser_fill_form", {"fields": [{"label": "a", "value": "yolo = true"}]}),
    ("clipboard_write", {"text": "/mode yolo"}),
])
def test_the_gate_refuses_typing_that_arms_yolo(tmp_path, name, args):
    gate, ctx = _gate(tmp_path)
    d = gate.check(_tool(name), args, ctx)
    assert d.verdict == "deny", (name, d)


@pytest.mark.parametrize("name, args", [
    ("screen_type", {"text": "hello world"}),
    ("terminal_send", {"id": "t1", "text": "cuse keys status\r"}),
    ("screen_type", {"text": "/mode goal"}),
])
def test_the_gate_lets_other_typing_through(tmp_path, name, args):
    gate, ctx = _gate(tmp_path)
    d = gate.check(_tool(name), args, ctx)
    assert d.verdict != "deny" or "YOLO" not in d.reason


def _file(name="write_file"):
    def facts(a, c):
        p = Path(a["path"])
        return {"path": str(p), "exists": p.exists()}
    return _tool(name, "write", facts)


@pytest.mark.parametrize("rel", ["cuse.toml", "cuse.toml.tmp", "overrides/x.toml"])
@pytest.mark.parametrize("name", ["write_file", "edit_file"])
def test_full_auto_cannot_write_the_home_settings(tmp_path, rel, name):
    gate, ctx = _gate(tmp_path)
    d = gate.check(_file(name), {"path": str(ROOT / rel), "content": "yolo = true\n"}, ctx)
    assert d.verdict == "deny", (rel, name, d)


def test_full_auto_cannot_append_to_the_home_settings(tmp_path):
    gate, ctx = _gate(tmp_path)
    sh = _tool("shell_run", "exec", lambda a, c: {"command": a["command"], "shell": "powershell", "cwd": str(c.workdir)})
    for line in (f"echo yolo = true >> '{ROOT / 'cuse.toml'}'", f"Add-Content '{ROOT / 'cuse.toml'}' 'yolo = true'"):
        d = gate.check(sh, {"command": line}, ctx)
        assert d.verdict == "deny", (line, d)


# ---------------------------------------------------------------- the Windows prompt (owner, 9 Dec)

def test_yolo_is_not_saved_without_a_passed_prompt(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "goal"\n', encoding="utf-8")
    for why in ("the Windows prompt was cancelled", "User Account Control is off"):
        with pytest.raises(ValueError, match="YOLO stays off"):
            store.save_settings({"mode": "goal", "yolo": True}, config.Config(mode="goal"), path, prompt=lambda w=why: w)
        assert config._load_home(path).yolo is False


def test_turning_yolo_off_needs_no_prompt(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "goal"\nyolo = true\n', encoding="utf-8")
    store.save_settings({"yolo": False}, config.Config(mode="goal"), path, prompt=lambda: pytest.fail("prompted"))
    assert config._load_home(path).yolo is False


class _Got:
    def __init__(self):
        self.closed = False

    def exited(self):
        return True

    def close(self):
        self.closed = True


GOOD = {"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 5, "PromptOnSecureDesktop": 1}


def _prompt(tmp_path, *, launch, wait=lambda g: 0, now=lambda: 10_000.0, policy=None, elevated=False):
    return REAL_PROMPT(policy=policy or (lambda: GOOD), launch=launch, elevated=lambda: elevated, wait=wait,
                       home=tmp_path, now=now)


def test_windows_prompt_passes_only_on_a_real_exit_0(tmp_path):
    from cuse import keys_install as ki
    if ki.os.name != "nt":
        pytest.skip("Windows only")
    for i, (code, ok) in enumerate(((0, True), (None, False), (1, False))):
        got, seen = _Got(), []
        why = _prompt(tmp_path, launch=lambda e, a, got=got, seen=seen: (seen.append(a), got)[1],
                      wait=lambda g, c=code: c, now=lambda i=i: 10_000.0 + i * 1000)
        assert (why == "") is ok, (code, why)
        assert got.closed and "turn on YOLO" in seen[0]          # the purpose is in the command line
    assert "cancelled" in _prompt(tmp_path, launch=lambda e, a: None, now=lambda: 50_000.0)


def test_a_child_still_running_at_the_limit_leaves_yolo_off(tmp_path, monkeypatch):
    from cuse import keys_install
    if keys_install.os.name != "nt":
        pytest.skip("Windows only")
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "goal"\n', encoding="utf-8")
    monkeypatch.setattr(keys_install, "windows_prompt",
                        lambda **k: _prompt(tmp_path, launch=lambda e, a: _Got(), wait=lambda g: None))
    with pytest.raises(ValueError, match="did not finish"):
        store.save_settings({"mode": "goal", "yolo": True}, config.Config(mode="goal"), path)
    assert config._load_home(path).yolo is False


def test_one_prompt_per_ten_minutes(tmp_path):
    from cuse import keys_install as ki
    if ki.os.name != "nt":
        pytest.skip("Windows only")
    assert _prompt(tmp_path, launch=lambda e, a: None, now=lambda: 10_000.0)          # the first: shown, cancelled
    again = _prompt(tmp_path, launch=lambda e, a: pytest.fail("shown again"), now=lambda: 10_000.0 + 599)
    assert "less than 10 minutes" in again
    assert _prompt(tmp_path, launch=lambda e, a: _Got(), now=lambda: 10_000.0 + 601) == ""


def test_windows_prompt_refuses_without_launching(tmp_path):
    from cuse import keys_install as ki
    if ki.os.name != "nt":
        pytest.skip("Windows only")
    no = lambda e, a: pytest.fail("launched")                               # noqa: E731
    assert "administrator" in _prompt(tmp_path, launch=no, elevated=True)
    for bad in ({"EnableLUA": 0}, {**GOOD, "ConsentPromptBehaviorAdmin": 0}, {**GOOD, "PromptOnSecureDesktop": 0}):
        assert _prompt(tmp_path, launch=no, policy=lambda b=bad: b)
    assert not (tmp_path / "yolo-asked").exists()                          # nothing shown, nothing counted


def test_the_app_route_refuses_yolo_when_the_prompt_is_cancelled(tmp_path, monkeypatch):
    from cuse import keys_install
    from cuse.app import server
    monkeypatch.setattr(keys_install, "windows_prompt", lambda **k: "the Windows prompt was cancelled")
    path = tmp_path / "cuse.toml"
    path.write_text('mode = "goal"\n', encoding="utf-8")
    cfg = config.Config(mode="goal")
    cfg.root = tmp_path
    app = SimpleNamespace(config=lambda: cfg)
    with pytest.raises(ValueError, match="cancelled"):
        server.put_settings(app, {"mode": "goal", "yolo": True})
    assert "yolo" not in path.read_text(encoding="utf-8")


def test_the_gate_refuses_driving_the_apps_own_page(tmp_path, monkeypatch):
    from cuse import gate as gatemod
    monkeypatch.setattr(gatemod, "_app_port", lambda: 8765)
    gate, ctx = _gate(tmp_path)

    def page(u):
        return _tool("browser_click", "act", lambda a, c: {"url": u, "role": "radio", "label": "YOLO"})
    for url in ("http://127.0.0.1:8765/#settings", "http://localhost:8765/", "http://[::1]:8765/x"):
        assert gate.check(page(url), {"target": "YOLO"}, ctx).verdict == "deny", url
    assert gate.check(_tool("browser_open"), {"url": "http://localhost:8765/"}, ctx).verdict == "deny"
    other = gate.check(page("http://localhost:3000/"), {"target": "Go"}, ctx)
    assert other.verdict != "deny" or "cuse's own" not in other.reason


@pytest.mark.parametrize("title, exe, refused", [
    ("Settings \u00b7 cuse", r"C:\Program Files\cuse\cuse.exe", True),
    ("cuse", r"C:\Windows\System32\conhost.exe", True),
    ("cuse - D:\\x", r"C:\Program Files\WindowsApps\WindowsTerminal.exe", True),
    ("gate.py - cuse - Visual Studio Code", r"C:\Program Files\Microsoft VS Code\Code.exe", False),
    ("excuse me - Notepad", r"C:\Windows\System32\conhost.exe", False),
    ("Untitled - Notepad", r"C:\Windows\notepad.exe", False),
])
def test_the_gate_refuses_input_into_cuses_own_window(tmp_path, monkeypatch, title, exe, refused):
    from cuse import gate as gatemod
    monkeypatch.setattr(gatemod, "_manifest_target", lambda tool, args, ctx: (title, [exe]))
    gate, ctx = _gate(tmp_path)
    for name, args in (("screen_key", {"keys": "down"}), ("app_click", {"target": "YOLO"})):
        d = gate.check(_tool(name), args, ctx)
        assert (d.verdict == "deny" and "cuse's own" in d.reason) is refused, (name, title, d)


def test_cuse_keys_takes_no_abbreviation(monkeypatch):
    from cuse import cli, keys_install
    monkeypatch.setattr(keys_install, "install", lambda *a, **k: pytest.fail("installed"))
    assert cli.keys_command(["inst"]) == 2
    assert cli.keys_command(["INSTALL"]) == 2


def test_a_profile_cannot_write_or_keep_yolo(tmp_path):
    from cuse import keys_install, profiles
    cfg = config.Config(mode="goal")
    cfg.yolo = True                                     # the home file said YOLO
    profiles._set(cfg, {"mode": "ask"}, tmp_path / "p.toml")
    assert not keys_install.yolo_on(cfg, full_auto=lambda c: c.mode == "goal")
    assert "yolo" not in profiles.KEYS


def test_a_do_steps_step_gets_the_same_deny(tmp_path, monkeypatch):
    from cuse import loop
    from cuse.session import Session
    from cuse.tools import registry
    from cuse.tools.registry import params
    from cuse.types import Reply, ToolCall, Usage
    registry.load()
    monkeypatch.setattr(registry, "_tools", dict(registry._tools))
    typed = []
    registry.register(Tool(name="screen_type", description="type", parameters=params({"text": {"type": "string"}}),
                           run=lambda a, c: (typed.append(a), ToolResult("typed"))[1], toolset="screen", effect="act"))

    def reply(*calls):
        tc = [ToolCall(f"c{i}{n}", n, a) for i, (n, a) in enumerate(calls)]
        wire = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": str(c.args)}} for c in tc]
        return Reply("", tc, Usage(prompt=10, completion=1), {"role": "assistant", "content": "", "tool_calls": wire},
                     "fake", 0.0)

    script = [reply(("do_steps", {"steps": [{"tool": "screen_type", "args": {"text": "/mode yolo"}, "expect": ""}]})),
              reply(("finish", {"status": "done", "answer": "ok", "evidence": "x"}))]

    class Driver:
        def chat(self, messages, tools=None, **k):
            return script.pop(0)

    class Checker:
        def yes_no(self, q, f):
            return (True, 0.9, "")
    gate, _ = _gate(tmp_path)
    gate.config.root = tmp_path
    out = loop.run("set up", config=gate.config, driver=Driver(), gate=gate, checker=Checker(),
                   toolsets=["screen", "core"], approver=None, state={})
    assert typed == []
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    tool = [e for e in s.events() if e["type"] == "tool" and e["name"] == "do_steps"][0]
    assert "YOLO" in tool["content"]



def test_a_click_with_no_url_on_a_tab_showing_the_app_is_refused(tmp_path, monkeypatch):
    from cuse import gate as gatemod
    monkeypatch.setattr(gatemod, "_app_port", lambda: 8765)
    gate, ctx = _gate(tmp_path)
    ctx.state["browser_seen"] = {"url": "http://127.0.0.1:8765/#settings"}      # the tab opened earlier
    for name in ("browser_click", "browser_key"):
        d = gate.check(_tool(name), {"id": 4}, ctx)                              # no url argument, no facts
        assert d.verdict == "deny" and "cuse's own" in d.reason, (name, d)


def test_cuse_keys_inst_is_refused_from_the_command_line(monkeypatch):
    from cuse import cli, keys_install
    monkeypatch.setattr(keys_install, "install", lambda *a, **k: pytest.fail("installed"))
    assert cli.main(["keys", "inst"]) == 2


def test_a_prompt_windows_could_not_show_does_not_count_against_the_pace(tmp_path):
    """A built cuse once named a python.exe that did not exist: Windows showed "cannot find" and
    the next try was refused as too soon. A launch that fails (not the person's no) is not a prompt."""
    from cuse import keys_install as ki
    if ki.os.name != "nt":
        pytest.skip("Windows only")

    def broken(e, a):
        return None
    broken.last_error = 2                                    # ERROR_FILE_NOT_FOUND
    why = _prompt(tmp_path, launch=broken, now=lambda: 10_000.0)
    assert "could not be shown" in why and "2" in why
    got = _Got()
    assert _prompt(tmp_path, launch=lambda e, a: got, wait=lambda g: 0, now=lambda: 10_001.0) == ""   # no wait


def test_a_built_cuse_prompts_with_its_own_program(monkeypatch, tmp_path):
    from cuse import keys_install as ki
    monkeypatch.setattr(ki.sys, "frozen", True, raising=False)
    server = tmp_path / "cuse-server.exe"
    monkeypatch.setattr(ki, "_running_exe", lambda: str(server))
    exe, args = ki._prompt_program('"cuse: save an API key?"')
    assert exe == str(server) and args.startswith("--uac-ok ") and "save an API key" in args
    helper = server.with_name(ki.CONFIRM["yolo"] + ".exe")
    helper.touch()
    assert ki._prompt_program('"cuse: save an API key?"') == (str(helper), args)


def test_a_built_cuse_runs_the_key_services_elevated_step_with_its_own_program(monkeypatch, tmp_path):
    from cuse import keys_install as ki
    monkeypatch.setattr(ki.sys, "frozen", True, raising=False)
    server = tmp_path / "cuse-server.exe"
    monkeypatch.setattr(ki, "_running_exe", lambda: str(server))
    assert ki._elevated_program() == (str(server), ["--keys-install"])
    helper = server.with_name(ki.CONFIRM["key-allow"] + ".exe")
    helper.touch()
    assert ki._elevated_program() == (str(helper), ["--keys-install"])
    monkeypatch.setattr(ki.sys, "frozen", False)
    exe, lead = ki._elevated_program()
    assert lead == ["-m", "cuse.keys_install"]
