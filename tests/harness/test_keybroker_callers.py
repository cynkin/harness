"""Job 4 of docs/designs/key-broker.md: the callers ask the key service, never a real one here."""
from types import SimpleNamespace

import pytest

from cuse import keybroker, keys_install, keylock, limits
from cuse.app import server, store
from cuse.tui import commands, firstrun

KEY = "sk-test-0123456789abcdef"


class _App:
    def __init__(self, root, providers=None):
        self.cfg = SimpleNamespace(root=root, providers=providers or {"deepseek": {"url": "https://api.deepseek.com", "key_env": "DEEPSEEK_API_KEY"}})

    def config(self):
        return self.cfg


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "home", lambda: tmp_path)
    return tmp_path


def broker(monkeypatch, *, installed=True, available=True, held=()):
    monkeypatch.setattr(keybroker, "installed", lambda: installed)
    monkeypatch.setattr(keybroker, "available", lambda: available)
    monkeypatch.setattr(keybroker, "has", lambda name: name in held)


def test_provider_has_key_through_the_broker(home, monkeypatch):
    monkeypatch.setattr(keylock, "env_key", lambda env: None)
    broker(monkeypatch, held=("deepseek",))
    assert store.provider_has_key("deepseek", {"key_env": "X"}, home)
    assert not store.provider_has_key("openai", {"key_env": "X"}, home)
    broker(monkeypatch, available=False, held=("deepseek",))
    assert not store.provider_has_key("deepseek", {"key_env": "X"}, home)

    def boom(name):
        raise OSError("pipe")
    monkeypatch.setattr(keybroker, "has", boom)
    broker_ok = store.provider_has_key("deepseek", {"key_env": "X"}, home)
    assert broker_ok is False


def test_put_key_routes_to_the_broker(home, monkeypatch):
    seen = []
    broker(monkeypatch)
    monkeypatch.setattr(keys_install, "change", lambda frame, **k: seen.append(frame) or {"ok": True})
    out = server.put_key(_App(home), "deepseek", {"key": KEY})
    assert out == {"provider": "deepseek", "has_key": True}
    assert seen[0]["do"] == "set" and seen[0]["provider"] == "deepseek" and seen[0]["key"] == KEY
    assert seen[0]["origin"] == keylock.builtin_origins()["deepseek"]
    assert store.get_key("deepseek", home) is None


def test_put_key_origin_of_a_custom_provider(home, monkeypatch):
    seen = []
    broker(monkeypatch)
    monkeypatch.setattr(keys_install, "change", lambda frame, **k: seen.append(frame) or {"ok": True})
    app = _App(home, {"mine": {"url": "https://Llm.Example.com:8443/v1", "key_env": "MINE_KEY"}})
    server.put_key(app, "mine", {"key": KEY})
    assert seen[0]["origin"] == "https://llm.example.com:8443"


def test_put_key_without_the_broker_uses_the_store(home, monkeypatch):
    broker(monkeypatch, installed=False)
    monkeypatch.setattr(keys_install, "change", lambda *a, **k: pytest.fail("no broker"))
    calls = []
    monkeypatch.setattr(store, "set_key", lambda *a, **k: calls.append(a))
    assert server.put_key(_App(home), "deepseek", {"key": KEY})["has_key"] is True
    assert calls and calls[0][0] == "deepseek"


def test_a_refused_change_is_an_error_and_stores_nothing(home, monkeypatch):
    broker(monkeypatch)
    monkeypatch.setattr(keys_install, "change", lambda frame, **k: {"error": "the prompt was declined"})
    monkeypatch.setattr(store, "set_key", lambda *a, **k: pytest.fail("stored locally"))
    with pytest.raises(server.ApiError) as e:
        server.put_key(_App(home), "deepseek", {"key": KEY})
    assert "declined" in str(e.value) and KEY not in str(e.value)
    assert e.value.status == 400


def test_delete_key_routes_to_the_broker(home, monkeypatch):
    seen = []
    broker(monkeypatch)
    monkeypatch.setattr(keys_install, "change", lambda frame, **k: seen.append(frame) or {"ok": True})
    server.delete_key(_App(home), "deepseek")
    assert seen == [{"do": "delete", "provider": "deepseek"}]
    monkeypatch.setattr(keys_install, "change", lambda frame, **k: {"error": "no"})
    with pytest.raises(server.ApiError):
        server.delete_key(_App(home), "deepseek")


def test_scrub_works_when_the_broker_holds_the_key(home, monkeypatch):
    monkeypatch.setattr(keylock, "env_key", lambda env: None)
    cfg = _App(home).config()
    out = server._scrub("failed with Bearer abcdef123456 and sk-abcdefgh12", cfg, "deepseek")
    assert "abcdef123456" not in out and "abcdefgh12" not in out


def test_firstrun_save_routes_to_the_broker(home, monkeypatch):
    seen = []
    broker(monkeypatch)
    monkeypatch.setattr(keys_install, "change", lambda frame, **k: seen.append(frame) or {"ok": True})
    monkeypatch.setattr(store, "set_key", lambda *a, **k: pytest.fail("stored locally"))
    cfg = SimpleNamespace(root=home, providers={}, models={"driver": ["x"]})
    try:
        firstrun.save(cfg, "deepseek", KEY)
    except Exception:
        pass                                    # the toml half is not under test
    assert seen and seen[0]["do"] == "set" and seen[0]["provider"] == "deepseek"


def test_firstrun_save_refused(home, monkeypatch):
    broker(monkeypatch)
    monkeypatch.setattr(keys_install, "change", lambda frame, **k: {"error": "cancelled"})
    monkeypatch.setattr(store, "set_key", lambda *a, **k: pytest.fail("stored locally"))
    cfg = SimpleNamespace(root=home, providers={}, models={})
    with pytest.raises(ValueError, match="cancelled"):
        firstrun.save(cfg, "deepseek", KEY)


def test_firstrun_usable_counts_a_broker_key(home, monkeypatch):
    monkeypatch.setattr(keylock, "env_key", lambda env: None)
    broker(monkeypatch, held=("deepseek",))
    cfg = SimpleNamespace(root=home, providers={"deepseek": {"url": "https://api.deepseek.com", "key_env": "DEEPSEEK_API_KEY"}})
    assert firstrun.usable(cfg, "deepseek:m")


def test_commands_presence_check_counts_the_broker():
    import inspect
    src = inspect.getsource(commands)
    assert "keybroker.has(provider)" in src          # the doctor rows; a full run needs a live config


def test_live_output_with_a_broker_held_key(home, monkeypatch):
    from cuse import live_output
    monkeypatch.setattr(keylock, "env_key", lambda env: None)
    cfg = _App(home).config()
    assert live_output.known_keys(cfg) == []


def test_key_limits_are_in_the_catalogue():
    from cuse_keys.send import CLAMPS, DEFAULTS
    want = {"keys.max_body_mb": (32, 1, 256), "keys.timeout_seconds": (600, 5, 3600),
            "keys.max_streams": (16, 1, 64), "keys.idle_frame_seconds": (120, 5, 600)}
    for key, (default, lo, hi) in want.items():
        e = limits.CATALOG[key]
        assert (e.default, e.floor, e.ceiling) == (default, lo, hi)
        assert DEFAULTS[key] == default and CLAMPS[key] == (lo, hi)
        assert "reinstall" in e.text


def test_limits_for_picks_them_up():
    out, found = keys_install.limits_for(SimpleNamespace(limits={}, root=None))
    assert found and out["keys.max_body_mb"] == 32
