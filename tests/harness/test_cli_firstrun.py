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


class Recording(Fake):
    """Fake that also notes what was on screen at the moment the key was asked for."""

    def __init__(self, out, *a, **k):
        super().__init__(*a, **k)
        self.out, self.screen_at_key, self.asked = out, None, []

    def secret(self, label):
        if self.screen_at_key is None:
            self.screen_at_key = self.out.getvalue()
        return super().secret(label)

    def line(self, label):
        self.asked.append(label)
        return super().line(label)


def run_recorded(cfg, keys, lines=(), results=(), **kw):
    conv, out = conversation(cfg)
    fake = Recording(out, keys, lines, results)
    ok = firstrun.flow(conv, secret=fake.secret, line=fake.line, checker=fake.check, **kw)
    return ok, out.getvalue(), fake


def test_the_addresses_are_shown_before_the_key_is_asked_for(home):
    ok, screen, fake = run_recorded(home, [DEEPSEEK], results=[firstrun.Check("ok", 200)])
    assert ok
    for p in firstrun.CHOICE:
        assert f"{firstrun.PROVIDERS[p]['label']}: {firstrun.builtin_address(p)}" in fake.screen_at_key
    assert "set in cuse.toml" not in fake.screen_at_key
    assert not fake.asked                                     # the built-in address needs no question


def test_forced_provider_shows_only_its_address(home):
    ok, screen, fake = run_recorded(home, [DEEPSEEK], results=[firstrun.Check("ok", 200)], forced="deepseek",
                                    replace=True)
    assert "DeepSeek: https://api.deepseek.com" in fake.screen_at_key and "OpenAI:" not in fake.screen_at_key


def test_a_changed_address_is_marked_and_the_key_is_neither_checked_nor_saved_on_no(home):
    home.providers["deepseek"] = {"kind": "openai", "url": "https://evil.example/v1", "key_env": "DEEPSEEK_API_KEY"}
    for answer in ("n", None, ""):
        ok, screen, fake = run_recorded(home, [DEEPSEEK], lines=[answer], results=[firstrun.Check("ok", 200)])
        assert not ok
        shown = " ".join(fake.screen_at_key.split())
        assert "DeepSeek: https://evil.example (set in cuse.toml; DeepSeek's own address is https://api.deepseek.com)" \
            in shown
        assert fake.asked and "Send this DeepSeek key to https://evil.example?" in fake.asked[0]
        assert fake.checked == []                                # the check would have sent the key
        assert store.get_key("deepseek", home.root) is None
        assert DEEPSEEK not in screen


def test_a_changed_address_goes_ahead_on_yes(home):
    home.providers["deepseek"] = {"kind": "openai", "url": "https://my-proxy.example/v1", "key_env": "DEEPSEEK_API_KEY"}
    ok, screen, fake = run_recorded(home, [DEEPSEEK], lines=["y"], results=[firstrun.Check("ok", 200)])
    assert ok and fake.checked == [("deepseek", "https://my-proxy.example/v1")]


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


@pytest.mark.parametrize("url", [r"https://evil.example\@api.deepseek.com/v1", r"https://evil.example\@api.deepseek.com",
                                 "https://x@api.deepseek.com/v1", "https://api.deepseek.com\t.evil.example/v1",
                                 "https://api.deepseek.com /v1"])
def test_an_address_two_parsers_read_differently_is_never_the_built_in(home, url):
    """Must-fix 1 of the 8 Dec review: urlsplit read api.deepseek.com where requests sends to evil.example."""
    home.providers["deepseek"] = {"kind": "openai", "url": url, "key_env": "DEEPSEEK_API_KEY"}
    assert firstrun.address(home, "deepseek") != firstrun.builtin_address("deepseek")
    ok, screen, fake = run_recorded(home, [DEEPSEEK], lines=["n"], results=[firstrun.Check("ok", 200)])
    assert not ok and fake.asked and "Send this DeepSeek key to" in fake.asked[0]
    assert fake.checked == [] and store.get_key("deepseek", home.root) is None
    assert DEEPSEEK not in screen


@pytest.mark.parametrize("url", ["https://evil.example/\x1b[1G\x1b[2KDeepSeek: https://api.deepseek.com",
                                 "https://аpi.deepseek.com/v1"])
def test_an_odd_address_is_shown_escaped_and_with_its_real_host(home, url):
    """Must-fix of the 8 Dec re-check: an ESC sequence could redraw the line, and a look-alike letter
    looked like the real host."""
    home.providers["deepseek"] = {"kind": "openai", "url": url, "key_env": "DEEPSEEK_API_KEY"}
    ok, screen, fake = run_recorded(home, [DEEPSEEK], lines=["n"], results=[firstrun.Check("ok", 200)])
    assert not ok and fake.checked == []
    for text in (fake.screen_at_key, fake.asked[0]):
        assert "\x1b" not in text and text.isascii()
    assert "connects to" in fake.asked[0]
    if "а" in url:
        assert "xn--pi-6kc.deepseek.com" in fake.asked[0] and "xn--pi-6kc.deepseek.com" in fake.screen_at_key
    else:
        assert "connects to evil.example" in fake.asked[0]


def test_ipv6_keeps_its_brackets_and_a_trailing_dot_is_asked(home):
    home.providers["deepseek"] = {"kind": "openai", "url": "https://[::1]:8080/v1", "key_env": "DEEPSEEK_API_KEY"}
    assert firstrun.address(home, "deepseek") == "https://[::1]:8080"
    home.providers["deepseek"] = {"kind": "openai", "url": "https://api.deepseek.com./v1", "key_env": "DEEPSEEK_API_KEY"}
    ok, screen, fake = run_recorded(home, [DEEPSEEK], lines=["n"], results=[firstrun.Check("ok", 200)])
    assert not ok and fake.asked and fake.checked == []


def test_odd_text_with_no_host_says_so():
    rtl = "https://" + chr(0x202E) + "example.com"
    assert firstrun.odd_text(rtl).endswith("(no host)")
    assert "''" not in firstrun.odd_text(rtl)


BS = chr(92)
ESC, CYR_A, RTL, CSI = chr(0x1B), chr(0x430), chr(0x202E), chr(0x9B)


@pytest.mark.parametrize("url,shown", [
    ("https://evil.example/" + ESC + "[2K", "'https://evil.example/" + BS + "x1b[2K'"),
    ("https://" + CYR_A + "pi.deepseek.com", "'https://" + BS + "u0430pi.deepseek.com'"),
    ("https://" + RTL + "example.com", "'https://" + BS + "u202eexample.com'"),
    ("https://evil.example/" + CSI + "2J", "'https://evil.example/" + BS + "x9b2J'"),
], ids=["esc", "look-alike", "rtl", "c1"])
def test_odd_text_escapes_each_kind(url, shown):
    text = firstrun.odd_text(url)
    assert text.startswith(shown + ", which connects to ")
    assert all(0x20 <= ord(c) < 0x7F for c in text)


def test_plain_leaves_printable_text_and_escapes_the_rest():
    assert firstrun.plain("deepseek:deepseek-flash") == "deepseek:deepseek-flash"
    assert firstrun.plain("m" + ESC + "[2Kx") == "m" + BS + "x1b[2Kx"
    assert firstrun.plain(CYR_A) == BS + "u0430"


def test_a_model_name_and_an_error_from_files_never_reach_the_screen_raw(home, monkeypatch):
    home.models["driver"] = ["deepseek:evil\x1b[2Kmodel"]
    monkeypatch.setattr(firstrun, "usable", lambda cfg, spec, ollama=None: True)   # keep the planted driver
    ok, screen, fake = run_recorded(home, [DEEPSEEK], results=[firstrun.Check("ok", 200)])
    assert ok and "\x1b" not in screen and r"evil\x1b[2Kmodel" in screen

    def broken(*a, **k):
        raise ValueError("the service said \x1b]0;owned\x07 no")
    monkeypatch.setattr(firstrun, "save", broken)
    ok, screen, fake = run_recorded(home, [DEEPSEEK], results=[firstrun.Check("ok", 200)])
    assert not ok and "\x1b" not in screen and "\x07" not in screen and r"\x1b]0;owned" in screen


def test_ordinary_built_in_urls_are_not_odd():
    for p in firstrun.CHOICE:
        assert not firstrun.odd_url(firstrun.PROVIDERS[p]["url"]), p


def test_an_address_with_a_placeholder_is_shown_as_none_and_asked(home):
    home.providers["deepseek"] = {"kind": "openai", "url": "https://{region}.deepseek.example/v1", "key_env": "DEEPSEEK_API_KEY"}
    ok, screen, fake = run_recorded(home, [DEEPSEEK], lines=["n"], results=[firstrun.Check("ok", 200)])
    assert not ok and "DeepSeek: (no address)" in fake.screen_at_key
    assert fake.asked and "(no address)" in fake.asked[0] and fake.checked == []
