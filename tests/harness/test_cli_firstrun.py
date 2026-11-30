"""First run: key detection, the paste-the-key flow with a fake provider check (no network), the
no-key lines of --plain/--json, and that the key reaches nothing but keys.dat."""
import io
import json
from pathlib import Path

import pytest
from rich.console import Console

from cuse import cli
from cuse import config as config_module
from cuse.app import store
from cuse.config import Config
from cuse.tui import firstrun
from cuse.tui.app import Conversation

DEEPSEEK = "sk-" + "ab12" * 8
ANTHROPIC = "sk-ant-api03-" + "Zq9X" * 20 + "SECRETTAIL"
OPENAI_LEGACY = "sk-" + "A1b2C3" * 8
WRONG = "sk-" + "0f" * 16


@pytest.mark.parametrize("key,provider", [
    (ANTHROPIC, "anthropic"),
    ("sk-or-v1-" + "a" * 64, "openrouter"),
    ("sk-proj-" + "x" * 80, "openai"),
    ("sk-svcacct-" + "x" * 40, "openai"),
    (OPENAI_LEGACY, "openai"),
    (DEEPSEEK, "deepseek"),
    ("  " + DEEPSEEK + "\n", "deepseek"),
    ("sk-" + "ab12" * 7, None),          # 28 hex: not a shape we can tell
    ("sk-xyz", None),
    ("AIzaSyA-not-ours", None),
    ("", None),
])
def test_detect(key, provider):
    assert firstrun.detect(key) == provider


def test_clean_strips_quotes_and_space():
    assert firstrun.clean(' "sk-abc"\r\n') == "sk-abc"


@pytest.fixture
def home(tmp_path, monkeypatch):
    for var in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "JEV_API_KEY",
                "TYPESAFE_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("cuse.app.server._ollama_answers", lambda p: False)
    root = tmp_path / "home"
    store.ensure_home(root)
    cfg = config_module._load_home(root / "cuse.toml")
    cfg.root = root
    cfg.policy_path = root / "policy.toml"
    return cfg


def conversation(cfg):
    out = io.StringIO()
    console = Console(file=out, width=100, force_terminal=False, color_system=None, highlight=False)
    return Conversation(cfg, console=console, show_banner=False, patch=False), out


class Fake:
    """Scripted answers for the key prompt and the one-line prompts, and a fake provider check."""

    def __init__(self, keys, lines=(), results=()):
        self.keys, self.lines, self.results = list(keys), list(lines), list(results)
        self.checked = []

    def secret(self, label):
        return self.keys.pop(0) if self.keys else None

    def line(self, label):
        return self.lines.pop(0) if self.lines else None

    def check(self, provider, key, url=None):
        self.checked.append((provider, url))
        return self.results.pop(0)


def run_flow(cfg, fake, **kw):
    conv, out = conversation(cfg)
    ok = firstrun.flow(conv, secret=fake.secret, line=fake.line, checker=fake.check, **kw)
    return ok, out.getvalue()


def test_needs_key_on_a_fresh_home_and_not_after(home):
    assert firstrun.needs_key(home)
    ok, _ = run_flow(home, Fake([DEEPSEEK], results=[firstrun.Check("ok", 200)]))
    assert ok and not firstrun.needs_key(home)


def test_success_saves_the_key_and_sets_the_driver(home):
    cfg = home
    cfg.models["driver"] = ["deepseek:deepseek-flash"]
    fake = Fake([ANTHROPIC], results=[firstrun.Check("ok", 200)])
    ok, screen = run_flow(cfg, fake)
    assert ok
    assert fake.checked == [("anthropic", None)]            # one check, to the one provider
    assert store.get_key("anthropic", cfg.root) == ANTHROPIC
    assert cfg.models["driver"] == ["anthropic:claude-sonnet-5-5"]
    written = config_module._load_home(Path(cfg.root) / "cuse.toml")
    assert written.models["driver"] == ["anthropic:claude-sonnet-5-5"]
    assert written.providers["anthropic"]["url"] == "https://api.anthropic.com/v1"
    assert "key works" in screen and "Anthropic" in screen and ANTHROPIC not in screen
    assert not firstrun.needs_key(cfg)


def test_an_existing_working_driver_is_left_alone(home):
    store.set_key("deepseek", DEEPSEEK, home.root)
    fake = Fake([ANTHROPIC], results=[firstrun.Check("ok", 200)])
    ok, _ = run_flow(home, fake, replace=True)
    assert ok and home.models["driver"] == ["deepseek:deepseek-flash"]
    assert store.get_key("anthropic", home.root) == ANTHROPIC


def test_driver_flag_is_not_changed(home):
    home.models["driver"] = ["deepseek:deepseek-flash"]
    ok, _ = run_flow(home, Fake([ANTHROPIC], results=[firstrun.Check("ok")]), change_driver=False)
    assert ok and home.models["driver"] == ["deepseek:deepseek-flash"]


def test_wrong_key_asks_again_then_accepts(home):
    fake = Fake([WRONG, DEEPSEEK], results=[firstrun.Check("wrong", 401), firstrun.Check("ok", 200)])
    ok, screen = run_flow(home, fake)
    assert ok and "did not accept that key" in screen
    assert store.get_key("deepseek", home.root) == DEEPSEEK
    assert store.get_key("deepseek", home.root) != WRONG


def test_wrong_key_three_times_saves_nothing(home):
    fake = Fake([WRONG] * 3, results=[firstrun.Check("wrong", 403)] * 3)
    ok, screen = run_flow(home, fake)
    assert not ok and "three tries" in screen and "cuse key" in screen
    assert store.get_key("deepseek", home.root) is None


def test_no_network_asks_and_saves_when_told(home):
    fake = Fake([DEEPSEEK], lines=["y"], results=[firstrun.Check("network")])
    ok, screen = run_flow(home, fake)
    assert ok and "Could not reach DeepSeek" in screen and "not checked" in screen
    assert store.get_key("deepseek", home.root) == DEEPSEEK


def test_no_network_declined_asks_again(home):
    fake = Fake([DEEPSEEK, None], lines=["n"], results=[firstrun.Check("network")])
    ok, screen = run_flow(home, fake)
    assert not ok and store.get_key("deepseek", home.root) is None
    assert "cuse key" in screen


def test_quota_saves_and_says_so(home):
    ok, screen = run_flow(home, Fake([DEEPSEEK], results=[firstrun.Check("quota", 402)]))
    assert ok and "no credit" in screen and "platform.deepseek.com" in screen
    assert store.get_key("deepseek", home.root) == DEEPSEEK


def test_unknown_shape_asks_one_numbered_choice(home):
    odd = "sk-" + "q" * 20
    fake = Fake([odd], lines=["abc", "2"], results=[firstrun.Check("ok", 200)])
    ok, screen = run_flow(home, fake)
    assert ok and fake.checked[0][0] == "openai" and "Type a number" in screen
    assert store.get_key("openai", home.root) == odd
    assert odd not in screen


def test_escape_leaves_with_one_line(home):
    ok, screen = run_flow(home, Fake([]))
    assert not ok and firstrun.LEAVE_LINE in screen
    assert firstrun.needs_key(home)


def test_the_key_check_goes_only_to_its_provider(monkeypatch):
    seen = []

    class R:
        status_code = 200

    monkeypatch.setattr(firstrun, "_get", lambda url, headers, timeout: seen.append((url, timeout)) or R())
    assert firstrun.check_key("openrouter", "k").status == "ok"
    assert seen == [("https://openrouter.ai/api/v1/auth/key", 10.0)]


@pytest.mark.parametrize("code,status", [(200, "ok"), (401, "wrong"), (403, "wrong"), (402, "quota"),
                                         (429, "quota"), (500, "other")])
def test_check_status_codes(monkeypatch, code, status):
    class R:
        status_code = code

    monkeypatch.setattr(firstrun, "_get", lambda *a: R())
    assert firstrun.check_key("deepseek", "k").status == status


def test_check_without_network(monkeypatch):
    def boom(*a):
        raise OSError("dns failure for the secret url")

    monkeypatch.setattr(firstrun, "_get", boom)
    assert firstrun.check_key("deepseek", "k") == firstrun.Check("network", 0)


# ---- no key, no terminal ----------------------------------------------------------------------

@pytest.mark.parametrize("flags", [["--plain"], ["--json"], ["--quiet"]])
def test_no_key_in_scripts_is_one_line_and_exit_1(home, monkeypatch, capsys, flags):
    monkeypatch.setattr(config_module, "load", lambda path=None, workdir=None: home)
    called = []
    monkeypatch.setattr(cli.loop, "run", lambda *a, **k: called.append(1))
    assert cli.main([*flags, "do a thing"]) == 1
    out = capsys.readouterr()
    assert out.out == "" and out.err.strip() == firstrun.NO_KEY_LINE and not called
    assert "`cuse` with no arguments" in firstrun.NO_KEY_LINE


def test_no_key_never_prompts_when_piped(home, monkeypatch, capsys):
    monkeypatch.setattr(config_module, "load", lambda path=None, workdir=None: home)
    monkeypatch.setattr(firstrun, "read_secret", lambda *a, **k: pytest.fail("prompted"))
    assert cli.main(["do a thing"]) == 1                    # stdin is not a terminal under pytest
    assert capsys.readouterr().err.strip() == firstrun.NO_KEY_LINE


def test_key_subcommand_needs_a_terminal(capsys):
    assert cli.main(["key"]) == 2
    assert "needs a terminal" in capsys.readouterr().err


def test_slash_key_is_a_command(home):
    from cuse.tui import commands
    assert "key" in commands.COMMANDS
    conv, out = conversation(home)
    commands.dispatch(conv, "/key nonsense")
    assert "Providers:" in out.getvalue()


# ---- the key is nowhere but keys.dat ------------------------------------------------------------

def test_the_key_is_in_no_output_history_log_or_file(home, monkeypatch, capsys):
    secret = ANTHROPIC
    conv, out = conversation(home)
    firstrun.flow(conv, secret=Fake([secret]).secret, line=lambda l: None,
                  checker=lambda *a, **k: firstrun.Check("ok", 200))
    conv.console.print("after")
    assert secret not in out.getvalue() and secret not in capsys.readouterr().out
    needle = secret.encode()
    for path in Path(home.root).rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            if path.name == "keys.dat":
                assert needle not in data               # encrypted, not plain
            else:
                assert needle not in data, path
    assert store.get_key("anthropic", home.root) == secret
