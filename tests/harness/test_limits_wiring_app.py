"""Settings › Limits wired into the app's modules (docs/designs/limits.md): one sample per file,
stored phone-password verifiers survive an iterations change, a security counter can never be made
unlimited, Telegram sends a long answer whole in parts, and Settings has one Limits page."""
import re
import sys
import time
from pathlib import Path

import pytest

from cuse import limits
from cuse.app import devices as devices_module
from cuse.app import pane, remote, runs, server, updates
from cuse.app.channels import telegram as tg
from cuse.app.devices import Devices, phone_hash, unb64
from cuse.config import Config
from cuse.tui import app as tui_app

SETTINGS_JS = Path(__file__).resolve().parents[2] / "cuse" / "app" / "ui" / "views" / "settings.js"


@pytest.fixture
def use():
    """use(**{"remote.skew_ms": 5000}): makes those [limits] the current config."""
    before = limits.current()

    def put(values):
        cfg = Config()
        cfg.limits.update(values)
        limits.set_current(cfg)
        return cfg
    yield put
    limits.set_current(before)


def plain(data, protect):            # devices.dat without DPAPI, so a reload reads it back
    return data


def devices_with(tmp_path, *ids):
    d = Devices(tmp_path, crypt=plain)
    for did in ids:
        d.data["devices"][did] = {"id": did, "name": did, "pk": "", "level": "answer", "kinds": {}, "fails": 0,
                                  "lockouts": 0, "locked_until": None, "password": None, "pw_fails": 0,
                                  "pw_locked": False}
    return d


# ---------------------------------------------------------------- one sample per file

def test_remote_reads_its_limits_at_use_time(use):
    r = remote.Remote(None, None)
    old = time.time() * 1000 - 10_000                       # ten seconds old
    assert r.fresh("d", b"n1", old)                         # within today's two minutes
    use({"remote.skew_ms": 5000})
    assert not r.fresh("d", b"n2", old)                     # the window narrowed
    use({"remote.seen_cap": 1000})
    r = remote.Remote(None, None)
    now = time.time() * 1000
    assert all(r.fresh("d", str(i).encode(), now) for i in range(1000))
    assert not r.fresh("d", b"one more", now)               # full: refused, not forgotten
    use({"remote.text_chars": 50, "remote.string_chars": 30})
    assert remote._text_cap() == 50
    assert remote._clean("y" * 100, False) == "y" * 30 + "…"
    use({"remote.connections": 3})
    srv = remote._Server(("127.0.0.1", 0), remote.Handler,      # as Remote.start makes it
                         connections=remote._limit("remote.connections", remote.CONNECTIONS))
    try:
        assert srv.slots._value == 3
    finally:
        srv.server_close()


def test_devices_pairing_time_comes_from_settings(tmp_path, use):
    d = devices_with(tmp_path)
    assert d.start_pairing()["expires_in"] == devices_module.PAIR_SECONDS
    use({"devices.pair_seconds": 30.0})
    assert d.start_pairing()["expires_in"] == 30.0


def test_telegram_message_size_from_settings_and_never_above_4096(use):
    use({"telegram.message_chars": 1000})
    assert tg._message_cap() == 1000
    use({"telegram.message_chars": 99_999})
    assert tg._message_cap() == 4096                        # Telegram's own ceiling
    use({"telegram.button_chars": 50, "telegram.option_buttons": 2})
    assert tg._limit("telegram.button_chars", tg.BUTTON_CHARS) == 50


def test_pane_frames_per_second_from_settings(use):
    assert pane.Cast({}, fps=None).fps == pane.FPS
    use({"pane.fps": 3})
    assert pane.Cast({}, fps=None).fps == 3
    assert pane.Cast({}, fps=5).fps == 5                    # a caller's own number stands


def test_server_caps_from_settings(use):
    assert server.body_cap() == server.BODY_CAP
    app = server.App.__new__(server.App)
    app._keepalive = None
    assert app.keepalive == server.KEEPALIVE
    use({"server.body_cap": 2 * 1024 * 1024, "server.keepalive": 4.0})
    assert server.body_cap() == 2 * 1024 * 1024 and app.keepalive == 4.0
    use({"server.body_cap": 0})                             # 0 is the built-in maximum, never unlimited
    assert server.body_cap() == 64 * 1024 * 1024
    use({"server.body_cap": 1})
    assert server.body_cap() == 64 * 1024                   # the floor


def test_runs_at_once_and_stop_wait_from_settings(use):
    r = runs.Runs(runs.Hub())
    assert r.max_running == runs.MAX_RUNNING
    use({"server.runs_at_once": 5, "run.stop_wait": 1.5})
    assert r.max_running == 5
    assert runs._limit("run.stop_wait", runs.STOP_WAIT) == 1.5
    assert runs.Runs(runs.Hub(), max_running=2).max_running == 2


def test_tui_stop_wait_from_settings(use):
    assert tui_app._stop_wait() == tui_app.STOP_WAIT
    use({"run.stop_wait": 2.0})
    assert tui_app._stop_wait() == 2.0


def test_updates_check_interval_from_settings(use, monkeypatch):
    monkeypatch.setenv("CUSE_UPDATE_URL", "file:///nowhere.json")
    calls = []
    u = updates.Updates("0.1.0", fetcher=lambda url: calls.append(url) or {"version": "0.1.0"})
    u.status()
    u.at = time.time() - 120
    u.status()
    assert len(calls) == 1                                  # three hours between checks
    use({"updates.every": 60})
    u.status()
    assert len(calls) == 2


# ---------------------------------------------------------------- the phone password survives

def _no_argon2(monkeypatch):
    for name in ("argon2", "argon2.low_level", "cryptography.hazmat.primitives.kdf.argon2"):
        monkeypatch.setitem(sys.modules, name, None)


def test_changing_the_iterations_keeps_old_verifiers_working(tmp_path, use, monkeypatch):
    _no_argon2(monkeypatch)                                 # the PBKDF2 verifier, whose rounds are a setting
    monkeypatch.setattr(devices_module, "PHONE_ITERATIONS", 1000)       # unset: the (fast) module values
    monkeypatch.setattr(devices_module, "PBKDF2_ITERATIONS", 1000)
    d = devices_with(tmp_path, "old", "new")
    d.set_password("old", "correct horse")
    info = d.password_info("old")
    assert info["iterations"] == 1000 and d.data["devices"]["old"]["password"]["params"] == {"iterations": 1000}
    old_proof = phone_hash("correct horse", unb64(info["salt"]), info["iterations"])

    use({"devices.phone_iterations": 650_000, "devices.pbkdf2_iterations": 650_000})
    assert d.check_proof("old", old_proof)                  # stored with its own count: still right
    d.set_password("new", "battery staple")
    info2 = d.password_info("new")
    assert info2["iterations"] == 650_000
    assert d.data["devices"]["new"]["password"]["params"] == {"iterations": 650_000}
    assert d.check_proof("new", phone_hash("battery staple", unb64(info2["salt"]), info2["iterations"]))

    use({"devices.phone_iterations": 700_000, "devices.pbkdf2_iterations": 700_000})
    again = Devices(tmp_path, crypt=plain)                  # read back from devices.dat
    assert again.check_proof("old", old_proof)
    assert again.check_proof("new", phone_hash("battery staple", unb64(info2["salt"]), 650_000))
    assert not again.check_proof("new", phone_hash("battery staple", unb64(info2["salt"]), 700_000))


def test_iterations_never_go_below_600k(tmp_path, use, monkeypatch):
    _no_argon2(monkeypatch)
    use({"devices.phone_iterations": 1, "devices.pbkdf2_iterations": 1})
    assert devices_module._best_alg() == ("pbkdf2-sha256", {"iterations": 600_000})
    assert devices_module._limit("devices.phone_iterations", 1000) == 600_000


# ---------------------------------------------------------------- security counters

COUNTERS = ["devices.max_unseal_fails", "devices.confirm_tries", "devices.max_proof_fails", "devices.max_pair_fails"]


@pytest.mark.parametrize("key", COUNTERS)
def test_a_security_counter_cannot_be_set_to_unlimited(key, use):
    with pytest.raises(ValueError):
        limits.check(key, 0)                                # refused on save
    use({key: 0})                                           # and a hand-written 0 is the floor, not "never"
    assert devices_module.counter(key, 5) == 1
    use({key: -3})
    assert devices_module.counter(key, 5) == limits.get_default(key)    # nonsense: the catalogue default


def test_a_zero_setting_never_turns_a_lock_out_off(tmp_path, use):
    use({"devices.max_unseal_fails": 0, "devices.lock_first": 0.0, "devices.lock_max": 0.0})
    now = [1000.0]
    d = Devices(tmp_path, crypt=plain, clock=lambda: now[0])
    d.data["devices"]["p"] = {"id": "p", "fails": 0, "lockouts": 0, "locked_until": None}
    assert d.note_unseal_failure("p")                       # one failure locks (floor 1)
    assert d.data["devices"]["p"]["locked_until"] >= now[0] + 1.0      # for at least a second


def test_wrong_proofs_still_lock_with_a_zero_setting(tmp_path, use, monkeypatch):
    _no_argon2(monkeypatch)
    monkeypatch.setattr(devices_module, "PHONE_ITERATIONS", 1000)
    monkeypatch.setattr(devices_module, "PBKDF2_ITERATIONS", 1000)
    d = devices_with(tmp_path, "p")
    d.set_password("p", "correct horse")
    use({"devices.max_proof_fails": 0, "devices.min_password": 0})
    assert not d.check_proof("p", b"\0" * 32)
    assert d.data["devices"]["p"]["pw_locked"]              # locked at the first wrong one
    with pytest.raises(ValueError):
        d.set_password("p", "short")                        # the password never shorter than 8


def test_remote_caps_are_never_unlimited(use):
    use({"remote.seen_cap": 0, "remote.body_cap": 0, "remote.pair_cap": 0, "remote.connections": 0,
         "remote.skew_ms": 10_000_000})
    assert remote._limit("remote.seen_cap", remote.SEEN_CAP) == 200_000
    assert remote._limit("remote.body_cap", remote.BODY_CAP) == 1024 * 1024
    assert remote._limit("remote.pair_cap", remote.PAIR_CAP) == 16 * 1024
    assert remote._limit("remote.connections", remote.CONNECTIONS) == 64
    assert remote._limit("remote.skew_ms", remote.SKEW_MS) == 120_000          # may only narrow


# ---------------------------------------------------------------- Telegram: the whole answer

class FakeChannel:
    def __init__(self):
        self.sent = []
        self.store = type("S", (), {"settings": staticmethod(lambda: {"owner": 1})})()

    def _call(self, method, payload, timeout=None):
        self.sent.append(payload)
        return {"message_id": len(self.sent)}

    def send(self, text, buttons=None, reply_to=None):
        return tg.Telegram.send(self, text, buttons, reply_to)

    def _goal(self, sid):
        return "the goal"

    def _remember(self, mid, info):
        pass

    def _log(self, *a, **k):
        pass


def test_telegram_sends_a_long_answer_whole_in_parts_by_default():
    assert limits.get_default("telegram.answer_chars") is None
    c = FakeChannel()
    tg.Telegram._end(c, "s1", {"status": "done", "answer": "x" * 9000})
    assert len(c.sent) >= 3 and all(len(p["text"]) <= 4096 for p in c.sent)
    assert sum(p["text"].count("x") for p in c.sent) == 9000
    assert not any("whole answer is at the PC" in p["text"] for p in c.sent)


def test_telegram_answer_cap_when_set(use):
    use({"telegram.answer_chars": 3500})
    c = FakeChannel()
    tg.Telegram._end(c, "s1", {"status": "done", "answer": "x" * 9000})
    assert sum(p["text"].count("x") for p in c.sent) == 3500 and "whole answer is at the PC" in c.sent[-1]["text"]


# ---------------------------------------------------------------- one Limits page

def test_settings_has_one_limits_page():
    js = SETTINGS_JS.read_text(encoding="utf-8")
    sections = re.search(r"const SECTIONS = \[(.*?)\];", js, re.S).group(1)
    labels = re.findall(r"\['(\w+)', '([^']*)'", sections)
    assert [k for k, label in labels if "limit" in label.lower() or "limit" in k] == ["limits"]
    assert "alllimits" not in js
    # The run's budget (steps, minutes, tokens, cost, limit_by) opens the Run group, saved as before.
    assert "runBudget()" in js and "saveSettings({ limits: out }" in js
    assert "BUDGET_KEYS" in js and "'cost'" in js and "'limit_by'" in js
