"""cuse/app/store.py: the home folder, DPAPI keys, settings and rules edited in place."""
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from cuse import config as config_module
from cuse import gate, llm
from cuse.app import store
from cuse.config import Config


def test_a_checkout_is_its_own_home():
    assert config_module.ROOT == config_module.CODE
    assert Config().root == config_module.ROOT and Config().policy_path == config_module.ROOT / "policy.toml"


def test_cuse_home_moves_every_path(tmp_path):
    code = ("from cuse import config; c = config.load(); "
            "print(config.ROOT, c.root, c.policy_path, sep='|')")
    env = {**os.environ, "CUSE_HOME": str(tmp_path)}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                         cwd=config_module.CODE, check=True).stdout.strip()
    root, cfg_root, policy = out.split("|")
    assert Path(root) == Path(cfg_root) == tmp_path.resolve()
    assert Path(policy) == tmp_path.resolve() / "policy.toml"


def test_a_new_home_gets_defaults_and_keeps_existing_files(tmp_path):
    home = tmp_path / "h"
    store.ensure_home(home)
    cfg = config_module.load(home / "cuse.toml")
    assert cfg.models["driver"] == ["deepseek:deepseek-flash"] and cfg.mode == "ask"
    assert gate.load_rules(home / "policy.toml") == {"deny": [], "ask": [], "allow": []}
    (home / "cuse.toml").write_text('mode = "goal"\n', encoding="utf-8")
    store.ensure_home(home)
    assert (home / "cuse.toml").read_text(encoding="utf-8") == 'mode = "goal"\n'


def test_the_server_seeds_shipped_skills_into_a_new_home_only(tmp_path, monkeypatch):
    shipped = tmp_path / "server" / "defaults" / "skills"
    (shipped / "notepad").mkdir(parents=True)
    (shipped / "notepad" / "SKILL.md").write_text("shipped", encoding="utf-8")
    home = tmp_path / "h"
    # A checkout ships nothing: its home is the repository.
    assert store.bundled_skills() is None
    store.ensure_home(home)
    assert not (home / "skills").exists()
    # A built app: ensure_home (the server's own start) copies them.
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "server" / "cuse-server.exe"))
    assert store.bundled_skills() == shipped
    store.ensure_home(home)
    assert (home / "skills" / "notepad" / "SKILL.md").read_text(encoding="utf-8") == "shipped"
    # An existing skills folder is never touched.
    (home / "skills" / "notepad" / "SKILL.md").write_text("mine", encoding="utf-8")
    (shipped / "other").mkdir()
    assert store.seed_skills(home) is False
    assert (home / "skills" / "notepad" / "SKILL.md").read_text(encoding="utf-8") == "mine"
    assert not (home / "skills" / "other").exists()


def test_keys_round_trip_through_dpapi(tmp_path):
    secret = "sk-test-0123456789abcdef"
    store.set_key("deepseek", secret, tmp_path)
    raw = (tmp_path / "keys.dat").read_bytes()
    assert secret.encode() not in raw and b"deepseek" not in raw            # encrypted, names too
    assert store.has_key("deepseek", tmp_path) and store.get_key("deepseek", tmp_path) == secret
    assert not store.has_key("other", tmp_path)
    store.set_key("jev", "jk-1234567", tmp_path)
    assert store.delete_key("deepseek", tmp_path) and not store.has_key("deepseek", tmp_path)
    assert store.get_key("jev", tmp_path) == "jk-1234567"
    assert not store.delete_key("deepseek", tmp_path)


def test_bad_keys_are_refused_without_echoing_them(tmp_path):
    with pytest.raises(ValueError) as e:
        store.set_key("deepseek", "two words", tmp_path)
    assert "two words" not in str(e.value)
    with pytest.raises(ValueError):
        store.set_key("../x", "k", tmp_path)


def test_a_damaged_keys_file_is_no_keys(tmp_path):
    (tmp_path / "keys.dat").write_bytes(b"not dpapi")
    assert store.get_key("deepseek", tmp_path) is None


def test_llm_uses_a_stored_key_when_the_environment_has_none(tmp_path, monkeypatch):
    monkeypatch.delenv("FAKE_KEY_ENV", raising=False)
    monkeypatch.setattr(store, "home", lambda: tmp_path)
    cfg = Config(providers={"p": {"kind": "openai", "url": "http://x", "key_env": "FAKE_KEY_ENV"}})
    model = llm.Model("p:m", cfg)
    with pytest.raises(llm._Failed) as e:
        model._key()
    assert "FAKE_KEY_ENV is not set" in str(e.value)
    store.set_key("p", "stored-key-1", tmp_path)
    assert model._key() == "stored-key-1"
    monkeypatch.setenv("FAKE_KEY_ENV", "env-key")
    assert model._key() == "env-key"                            # the environment comes first


TOML = """\
# my settings
mode = "ask"            # ask | goal | plan
toolsets = ["core", "web"]

[models.driver]
chain = ["deepseek:deepseek-flash"]   # the main one

[providers.deepseek]
kind = "openai"
url = "https://api.deepseek.com"
key_env = "DEEPSEEK_API_KEY"

[limits]
steps = 60
# keep this comment

[browser]
use = "own"
"""


def test_settings_round_trip_and_keep_comments(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text(TOML, encoding="utf-8")
    cfg = config_module.load(path)
    store.save_settings({"mode": "goal", "memory": False, "toolsets": ["web", "files"],
                         "limits": {"steps": 30, "seconds": 120}, "browser": {"use": "headless"},
                         "models": {"driver": ["deepseek:deepseek-v4-pro"], "checker": ["deepseek:deepseek-flash"]},
                         "providers": {"ollama": {"kind": "ollama", "url": "http://localhost:11434"}}},
                        cfg, path)
    text = path.read_text(encoding="utf-8")
    for kept in ("# my settings", "# ask | goal | plan", "# keep this comment"):
        assert kept in text
    new = config_module.load(path)
    assert store.settings(new) == {
        "mode": "goal", "yolo": False, "toolsets": ["core", "files", "web"], "memory": False, "desktop": {"handover": "off", "handover_key": "alt+x", "browser_takeover": "ctrl+alt+pause"},
        "limits": {**config_module.DEFAULT_LIMITS, "steps": 30, "seconds": 120, "limit_by": "cost", "cost": 2.0},
        "browser": {"use": "headless"},
        "models": {"driver": ["deepseek:deepseek-v4-pro"], "checker": ["deepseek:deepseek-flash"]},
        "effort": {"driver": None, "strong": None, "checker": None, "helper": None},
        "ui": {"layout": None}, "sandbox": {"shell": "off"}, "screen": {"passwords": "censored"},
        "unpriced": [], "control": {"use": "off"}, "monitor": {"use": "off", "access": "activity"}}
    assert new.providers["ollama"]["url"] == "http://localhost:11434"


def test_ui_layout_saves_reads_and_forgets(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text(TOML, encoding="utf-8")
    layout = {"split": "row", "sizes": [62, 38], "panes": [{"module": "screen"}, {"module": "files", "note": "a \"quote\""}]}
    store.save_settings({"ui": {"layout": layout}}, config_module.load(path), path)
    assert "# keep this comment" in path.read_text(encoding="utf-8")
    assert store.settings(config_module.load(path))["ui"] == {"layout": layout}
    store.save_settings({"ui": {"layout": None}}, config_module.load(path), path)
    assert "layout" not in tomllib.loads(path.read_text(encoding="utf-8")).get("ui", {})
    assert store.settings(config_module.load(path))["ui"] == {"layout": None}


@pytest.mark.parametrize("body", [
    {"mode": "yolo"}, {"limits": {"steps": -1}}, {"limits": {"nope": 3}}, {"toolsets": ["rm"]},
    {"models": {"driver": ["nobody:m"]}}, {"browser": {"use": "chrome"}}, {"memory": "yes"},
    {"limits": {"limit_by": "money"}}, {"limits": {"cost": 0}}, {"limits": {"cost": "5"}},
    {"ui": "wide"}, {"ui": {"theme": "dark"}}, {"ui": {"layout": [1, 2]}},
    {"ui": {"layout": {"x": "y" * 30_000}}},
])
def test_wrong_settings_write_nothing(tmp_path, body):
    path = tmp_path / "cuse.toml"
    path.write_text(TOML, encoding="utf-8")
    with pytest.raises(ValueError):
        store.save_settings(body, config_module.load(path), path)
    assert path.read_text(encoding="utf-8") == TOML


def test_policy_round_trip_keeps_comments_and_drops_removed_always_answers(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text("[other]\nx = 1\n\n" + store.DEFAULT_POLICY, encoding="utf-8")
    gate.save_allow(path, "shell_run(git status*)", "system")
    gate.save_allow(path, "write_file(E:\\notes\\*)", "overwrite")
    assert store.policy(path)["allow"] == ["shell_run(git status*)", "write_file(E:\\notes\\*)"]
    store.save_policy(path, {"deny": ["purchase"], "ask": ["browser_*"],
                             "allow": ["write_file(E:\\notes\\*)", "web_fetch"]})
    assert store.policy(path) == {"deny": ["purchase"], "ask": ["browser_*"],
                                  "allow": ["web_fetch", "write_file(E:\\notes\\*)"]}
    text = path.read_text(encoding="utf-8")
    assert "# The gate's rules" in text and '"shell_run(git status*)"\n' not in text and tomllib.loads(text)["other"] == {"x": 1}
    with pytest.raises(ValueError):
        store.save_policy(path, {"deny": "purchase"})
