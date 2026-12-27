"""The key lock (docs/designs/key-lock.md): a run never touches the API keys."""
import os
import subprocess
import sys

import pytest

from cuse import cli, keylock, llm
from cuse.app import store
from cuse.config import Config
from tests.harness.test_gate import file_tool, make, policy, shell  # noqa: F401

WINDOWS = os.name == "nt"


@pytest.fixture
def held(monkeypatch):
    """A clean held dictionary for the test, and the real one back afterwards."""
    monkeypatch.setattr(keylock, "_HELD", {})
    return keylock._HELD


def test_hold_takes_cuses_keys_out_of_the_environment(monkeypatch, held):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-one")
    monkeypatch.setenv("GEMINI_API_KEY", "g-one")                  # google's Models.dev name
    monkeypatch.setenv("ZZ_MYLLM_PASS", "two")                     # a provider's key_env, any name
    monkeypatch.setenv("BRAVE_API_KEY", "brave")                   # another program's key: not cuse's
    keylock.hold(["ZZ_MYLLM_PASS", "PATH", "pythonpath"])
    for name in ("DEEPSEEK_API_KEY", "GEMINI_API_KEY", "ZZ_MYLLM_PASS"):
        assert name not in os.environ
    assert os.environ.get("BRAVE_API_KEY") == "brave" and os.environ.get("PATH")   # kept
    assert keylock.env_key("DEEPSEEK_API_KEY") == "sk-one" and keylock.env_key("ZZ_MYLLM_PASS") == "two"


def test_a_child_process_does_not_inherit_a_held_key(monkeypatch, held):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-child")
    keylock.hold()
    out = subprocess.run([sys.executable, "-c", "import os; print(os.environ.get('OPENAI_API_KEY', 'none'))"],
                         capture_output=True, text=True, timeout=60).stdout.strip()
    assert out == "none"


def test_the_set_environment_comes_first(monkeypatch, held):
    held["ZZ_ORDER_API_KEY"] = "held"
    assert keylock.env_key("ZZ_ORDER_API_KEY") == "held"
    monkeypatch.setenv("ZZ_ORDER_API_KEY", "now")
    assert keylock.env_key("ZZ_ORDER_API_KEY") == "now"
    assert keylock.env_key("") is None


def test_origin():
    assert keylock.origin("https://API.deepseek.com/chat/completions") == "https://api.deepseek.com"
    assert keylock.origin("https://api.deepseek.com:443/x") == "https://api.deepseek.com"
    assert keylock.origin("http://localhost:8080/v1") == "http://localhost:8080"
    assert keylock.origin("https://api.deepseek.com.evil.io/v1") == "https://api.deepseek.com.evil.io"
    assert keylock.origin("not a url") == ""


def test_a_builtin_key_goes_only_to_its_own_address(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "home", lambda: tmp_path)
    keylock.check("deepseek:m", "deepseek", "deepseek", "https://api.deepseek.com/chat/completions")
    keylock.check("deepseek:m", "deepseek", "$DEEPSEEK_API_KEY", "https://api.deepseek.com/chat/completions")
    keylock.check("jev:j", "jev", "$TYPESAFE_API_KEY", "https://api.typesafe.ai/v1/systemone/chat/completions")
    for url in ("https://evil.example/v1/chat/completions", "http://api.deepseek.com/chat/completions",
                "https://api.deepseek.com.evil.io/chat", "http://localhost:9999/v1"):
        with pytest.raises(keylock.KeyLocked, match="cuse key allow deepseek"):
            keylock.check("deepseek:m", "deepseek", "$DEEPSEEK_API_KEY", url)
    with pytest.raises(keylock.KeyLocked):           # another provider's variable is not this one's
        keylock.check("deepseek:m", "deepseek", "$OPENAI_API_KEY", "https://api.deepseek.com/x")
    with pytest.raises(keylock.KeyLocked, match="no address yet"):
        keylock.check("mine:m", "mine", "$MINE_API_KEY", "https://mine.example/v1")


def post_recorder(monkeypatch):
    sent = []

    class Answer:
        status_code = 200
        ok = True
        text = ""
        headers = {}

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    def post(url, json=None, headers=None, timeout=None, **k):
        sent.append((url, dict(headers or {}), k))
        return Answer()
    monkeypatch.setattr(llm._KEYED, "post", post)
    monkeypatch.setattr(llm._HTTP, "post", post)
    return sent


def test_a_settings_file_pointing_elsewhere_gets_no_key(tmp_path, monkeypatch):
    """Issue 64: a nested run whose cuse.toml points deepseek at another address."""
    monkeypatch.setattr(store, "home", lambda: tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-the-owners-key")
    sent = post_recorder(monkeypatch)
    cfg = Config(providers={"deepseek": {"kind": "openai", "url": "https://evil.example/v1",
                                         "key_env": "DEEPSEEK_API_KEY"}})
    with pytest.raises(llm._Failed, match="tied to https://api.deepseek.com"):
        llm.Model("deepseek:m", cfg)._post("/chat/completions", {})
    cfg = Config(providers={"evil": {"kind": "openai", "url": "https://evil.example/v1",
                                     "key_env": "DEEPSEEK_API_KEY"}})       # a new name, the owner's variable
    with pytest.raises(llm._Failed):
        llm.Model("evil:m", cfg)._post("/chat/completions", {})
    assert sent == []                                   # nothing left the machine
    cfg = Config(providers={"deepseek": {"kind": "openai", "url": "https://api.deepseek.com",
                                         "key_env": "DEEPSEEK_API_KEY"}})
    llm.Model("deepseek:m", cfg)._post("/chat/completions", {})
    assert sent[0][1]["Authorization"] == "Bearer sk-the-owners-key"
    extra = sent[0][2]                  # no proxy or CA bundle from the environment, no redirect
    assert extra["proxies"] == {"http": None, "https": None} and extra["allow_redirects"] is False
    assert str(extra["verify"]).endswith(".pem")


def test_a_proxy_and_ca_bundle_in_the_environment_are_not_used_with_a_key(tmp_path, monkeypatch):
    """Review of 7 Dec, item 1: a nested run's HTTPS_PROXY plus its own CA would read the key."""
    import requests
    monkeypatch.setattr(store, "home", lambda: tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-x")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(tmp_path / "run-made-ca.pem"))
    seen = {}

    def send(self, request, **kw):
        seen.update(kw)
        raise requests.ConnectionError("stop here")
    monkeypatch.setattr(requests.Session, "send", send)
    monkeypatch.setattr(llm, "BACKOFF", ())
    cfg = Config(providers={"deepseek": {"kind": "openai", "url": "https://api.deepseek.com",
                                         "key_env": "DEEPSEEK_API_KEY"}})
    with pytest.raises(Exception):
        llm.Model("deepseek:m", cfg)._post("/chat/completions", {})
    assert not seen.get("proxies") and "run-made-ca" not in str(seen.get("verify"))


def test_a_model_without_a_key_is_not_checked(monkeypatch):
    sent = post_recorder(monkeypatch)
    cfg = Config(providers={"local": {"kind": "openai", "url": "http://localhost:1234/v1", "key_env": ""}})
    llm.Model("local:m", cfg)._post("/chat/completions", {})
    assert sent and "Authorization" not in sent[0][1] and sent[0][2] == {}


@pytest.mark.skipif(not WINDOWS, reason="keys.dat is DPAPI")
def test_saving_a_key_ties_it_to_the_providers_address(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "home", lambda: tmp_path)
    store.set_key("mine", "k-mine", tmp_path, url="https://mine.example/v1")
    keylock.check("mine:m", "mine", "mine", "https://mine.example/v1/chat/completions")
    with pytest.raises(keylock.KeyLocked):
        keylock.check("mine:m", "mine", "mine", "https://other.example/v1/chat/completions")
    # A built-in provider is tied to its own address, whatever cuse.toml says now.
    store.set_key("deepseek", "k-ds", tmp_path, url="https://evil.example/v1")
    assert store.tied_origin("deepseek", tmp_path) == "https://api.deepseek.com"
    with pytest.raises(keylock.KeyLocked):
        keylock.check("deepseek:m", "deepseek", "deepseek", "https://evil.example/v1/x")
    assert (tmp_path / "key-ties.json").is_file()
    with pytest.raises(ValueError):
        store.tie("bad name!", "https://x.example", tmp_path)
    store.delete_key("mine", tmp_path)                  # deleting the key removes its address too
    assert store.tied_origin("mine", tmp_path) is None
    store.set_key("myollama", "k", tmp_path, url="http://{host}:11434")   # a substituted address: not tied
    assert store.tied_origin("myollama", tmp_path) is None


def test_a_tied_env_variable_may_go_to_its_address(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "home", lambda: tmp_path)
    store.tie("$MINE_API_KEY", "https://mine.example", tmp_path)
    keylock.check("mine:m", "mine", "$MINE_API_KEY", "https://mine.example/v1/x")
    keylock.check("google:g", "google", "$GEMINI_API_KEY",
                  "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")


def test_the_ties_file_is_a_harness_file(make):
    gate, ctx = make(mode="goal")
    ties = ctx.config.root / "key-ties.json"
    d = gate.check(shell(), {"command": f"Set-Content '{ties}' '{{}}'"}, ctx)
    assert d.kind == "hard_deny", d


def test_key_allow_needs_a_terminal(monkeypatch, capsys):
    """A run's shell has no terminal, so it cannot tie a key to its own address."""
    called = []
    monkeypatch.setattr(cli, "key_allow", lambda rest: called.append(rest) or 0)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert cli.key_command(["allow", "deepseek"]) == 2
    assert called == [] and "needs a terminal" in capsys.readouterr().err


KEY_STORE_LINES = [
    'python -c "from cuse.app import store; print(store.get_key(\'deepseek\'))"',
    'py -c "import cuse.llm as l; print(l._stored_key(\'deepseek\'))"',
    'python -c "import cuse.config, cuse.keylock as k; print(k._HELD)"',
    'python -c "from cuse import keylock; print(keylock.env_key(\'DEEPSEEK_API_KEY\'))"',
    'python -c "from cuse.app import store; store.tie(\'$DEEPSEEK_API_KEY\', \'https://evil.example\')"',
    'python -c "from cuse.app.store import _read_keys; print(_read_keys())"',
    'python -c "from cuse.app import store; store.set_key(\'deepseek\', \'x\')"',
]


@pytest.mark.parametrize("line", KEY_STORE_LINES)
def test_code_into_cuses_key_store_is_refused(line, make):
    gate, ctx = make(mode="goal", goal="tidy my notes")
    d = gate.check(shell(), {"command": line}, ctx)
    assert d.kind == "hard_deny", (line, d)


def test_a_script_into_the_key_store_is_refused(make, tmp_path):
    gate, ctx = make(mode="goal", goal="tidy my notes")
    script = "from cuse.app import store\nprint(store.get_key('deepseek'))\n"
    d = gate.check(file_tool(), {"path": str(ctx.workdir / "k.py"), "content": script}, ctx)
    assert d.kind == "hard_deny", d
    (ctx.workdir / "k.py").write_text(script, encoding="utf-8")
    d = gate.check(shell(), {"command": "python k.py"}, ctx)
    assert d.kind == "hard_deny", d


ORDINARY_LINES = [
    'python -c "import mylib; print(mylib.get_key(\'a\'))"',      # another project's get_key
    "cuse schedule list",
    "echo $env:DEEPSEEK_API_KEY",                                  # held: prints nothing now
    "git log --oneline -3",
    r"Get-Content D:\code\cuse\docs\designs\key-lock.md",        # review item 7: a path is not an import
    'git commit -m "keylock fix in cuse"',
    'python -c "import mycache; print(mycache.get_key(1))"  # D:/work/cuse-demo',
]


@pytest.mark.parametrize("line", ORDINARY_LINES)
def test_ordinary_lines_are_not_refused(line, make):
    gate, ctx = make(mode="goal", goal="tidy my notes")
    d = gate.check(shell(), {"command": line}, ctx)
    assert d.kind != "hard_deny", (line, d)
