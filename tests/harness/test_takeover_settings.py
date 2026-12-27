"""The two take-over keys are the person's to choose (docs/designs/island.md, "The keys"): saved in Settings,
used by the running app at once, and told to the island."""
import ctypes
import sys
import tomllib

import pytest

from agent import presence
from cuse import config as config_module
from cuse import island, schema
from cuse.app import store

WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="global keys are Windows'")
ONE, TWO = "ctrl+alt+shift+f10", "ctrl+alt+shift+f11"          # keys nobody has


def save(path, **desktop):
    store.save_settings({"desktop": desktop}, config_module.load(path), path)
    return config_module.load(path).desktop


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "cuse.toml"
    p.write_text("# mine\n", encoding="utf-8")
    return p


def test_both_keys_are_saved_and_read_back(path):
    before = config_module.load(path).desktop
    assert (before["handover_key"], before["browser_takeover"]) == ("alt+x", "ctrl+alt+pause")
    after = save(path, handover_key="Ctrl + Alt + P", browser_takeover="alt+f8")
    assert (after["handover_key"], after["browser_takeover"]) == ("ctrl+alt+p", "alt+f8")
    assert store.settings(config_module.load(path))["desktop"]["browser_takeover"] == "alt+f8"


@pytest.mark.parametrize("name", ["handover_key", "browser_takeover"])
@pytest.mark.parametrize("key", ["x", "alt+", "hyper+x", "alt+banana", "shift+a", "shift+4", "ctrl+c", "ctrl+v", "alt+f4", "ctrl+esc", 5, ""])
def test_a_key_that_would_do_harm_or_is_none_is_refused(path, name, key):
    with pytest.raises(ValueError, match=name):
        save(path, **{name: key})
    assert "desktop" not in tomllib.loads(path.read_text(encoding="utf-8"))


def test_the_islands_own_key_is_refused_for_the_pc_only(path):
    with pytest.raises(ValueError, match="Stop command"):
        save(path, handover_key="alt+s")
    assert save(path, browser_takeover="alt+s")["browser_takeover"] == "alt+s"


def test_one_key_cannot_do_both(path):
    with pytest.raises(ValueError, match="same key"):
        save(path, browser_takeover="ALT+X")
    save(path, handover_key="alt+q")
    assert save(path, browser_takeover="alt+x")["browser_takeover"] == "alt+x"
    with pytest.raises(ValueError, match="same key"):
        save(path, handover_key="alt+x")
    both = save(path, handover_key="alt+x", browser_takeover="alt+q")          # the two swapped at once
    assert (both["handover_key"], both["browser_takeover"]) == ("alt+x", "alt+q")


def test_the_file_check_names_a_bad_browser_key():
    assert any("browser_takeover" in line for line in schema.check('[desktop]\nbrowser_takeover = "banana"\n'))
    assert not schema.check('[desktop]\nbrowser_takeover = "ctrl+alt+pause"\n')


def taken(key):
    """Does some program have the global key now?"""
    user32 = ctypes.WinDLL("user32")
    mods, vk = presence.parse_key(key)
    if not user32.RegisterHotKey(None, 77, mods, vk):
        return True
    user32.UnregisterHotKey(None, 77)
    return False


@WINDOWS
def test_a_new_key_is_taken_at_once_and_a_pause_stays(monkeypatch):
    monkeypatch.setattr(presence, "_shared", None)
    monkeypatch.setattr(presence, "_chosen", "")
    h = presence.shared(ONE)
    try:
        assert h.registered and taken(ONE)
        h.pause()
        presence.rekey(TWO)
        assert h.registered and h.key == TWO and taken(TWO) and not taken(ONE)
        assert h.paused
        assert presence.shared(ONE) is h and h.key == TWO       # a run that began with the old settings
    finally:
        h.stop()


def test_a_key_chosen_before_any_run_is_the_one_used(monkeypatch):
    monkeypatch.setattr(presence, "_shared", None)
    monkeypatch.setattr(presence, "_chosen", "")
    monkeypatch.setattr(presence.Handover, "start", lambda self: True)
    presence.rekey(TWO)
    assert presence.shared(ONE).key == TWO


def test_the_island_is_told_the_key_when_it_comes_and_when_it_changes():
    sent = []
    tasks = island.Tasks(send=sent.append, pressed=lambda: True)
    tasks.again()
    assert sent == [{"t": "key", "mods": 1, "vk": 0x58, "name": "Alt X"}]
    tasks.use_key("alt+x")
    assert len(sent) == 1
    tasks.use_key("ctrl+alt+p")
    assert sent[1:] == [{"t": "key", "mods": 3, "vk": 0x50, "name": "Ctrl Alt P"}]
    tasks.use_key("banana")                                     # a hand-written file: the last good one stays
    assert len(sent) == 2


def test_the_island_owns_the_chosen_key_and_no_other(monkeypatch):
    tasks = island.Tasks(send=lambda m: None, pressed=lambda: True)
    monkeypatch.setattr(island, "tasks", tasks)
    monkeypatch.setattr(island._link, "up", True)
    tasks.use_key("ctrl+alt+p")
    assert island.owns("Alt+Ctrl+P") and not island.owns("alt+x")


def test_a_save_in_the_app_reaches_the_key_and_the_island(path, monkeypatch):
    from types import SimpleNamespace
    from cuse.app import server
    told = []
    monkeypatch.setattr(presence, "rekey", lambda key: told.append(("pc", key)))
    monkeypatch.setattr(island, "use_key", lambda key: told.append(("island", key)))
    monkeypatch.setattr(store, "save_settings", lambda body, cfg: None)
    path.write_text('[desktop]\nhandover_key = "ctrl+alt+p"\n', encoding="utf-8")
    app = SimpleNamespace(config=lambda: config_module.load(path))
    server.put_settings(app, {"mode": "ask"})
    assert told == []
    server.put_settings(app, {"desktop": {"handover_key": "ctrl+alt+p"}})
    assert sorted(told) == [("island", "ctrl+alt+p"), ("pc", "ctrl+alt+p")]


def test_a_key_nobody_asked_for_yet_is_not_said_to_be_another_programs(path, monkeypatch):
    from types import SimpleNamespace
    from cuse.app import server
    app = SimpleNamespace(config=lambda: config_module.load(path))
    monkeypatch.setattr(presence, "_shared", None)
    assert server.handover_state(app)["registered"] is None
    h = presence.Handover("alt+x")                      # there, and the island has its key
    monkeypatch.setattr(presence, "_shared", h)
    assert server.handover_state(app)["registered"] is None
    h._thread = object()                                # it asked Windows, and was refused
    assert server.handover_state(app)["registered"] is False
