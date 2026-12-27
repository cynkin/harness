"""computer-use-next.md section 6: the isolated browser, safely.

Never an unseeded profile: each unseeded Chrome or Edge start is a failed Windows sign-in, and ten
lock the owner out. The live test runs only with CUSE_LIVE_BROWSER=1 and checks the counter.
"""
import os
import subprocess
import sys

import pytest

from agent.web import hidden

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows")


def test_an_unseedable_profile_starts_nothing(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(hidden, "seed_profile", lambda folder: False)
    monkeypatch.setattr(hidden, "sweep", lambda: 0)
    monkeypatch.setattr(hidden.subprocess, "Popen", lambda *a, **k: started.append(a))
    monkeypatch.setattr(hidden, "ISOLATED_LOCK", tmp_path / "lock")
    with pytest.raises(hidden.NotStarted):
        with hidden.isolated("chrome.exe"):
            pass
    assert started == [] and not (tmp_path / "lock").exists()


class Handed:
    """The process started, which hands over to a copy and exits at once."""

    def poll(self):
        return 0

    def kill(self):
        pass

    def wait(self):
        pass


def hand_over(monkeypatch, copy_after):
    """A start whose copy is seen only after `copy_after` seconds (never: None), on a clock that no test waits for."""
    now, folders = [0.0], []
    monkeypatch.setattr(hidden, "sweep", lambda: 0)
    monkeypatch.setattr(hidden, "_stop", lambda processes: None)
    monkeypatch.setattr(hidden, "seed_profile", lambda folder: folders.append(folder) or True)
    monkeypatch.setattr(hidden.subprocess, "Popen", lambda *a, **k: Handed())
    monkeypatch.setattr(hidden.time, "time", lambda: now[0])
    there = lambda: copy_after is not None and now[0] >= copy_after

    def sleep(seconds):
        now[0] += seconds
        if there() and now[0] >= copy_after + 0.4:
            hidden.Path(folders[0], "DevToolsActivePort").write_text("9333\n/devtools/browser/x")
    monkeypatch.setattr(hidden.time, "sleep", sleep)
    monkeypatch.setattr(hidden, "_ours", lambda folder: ["copy"] if there() else [])
    monkeypatch.setattr(hidden.cdp, "browser_url", lambda port: f"ws://127.0.0.1:{port}")

    class CDP:
        def __init__(self, url):
            self.url = url

        def close(self):
            pass
    monkeypatch.setattr(hidden.cdp, "CDP", CDP)
    return now


def test_a_browser_that_hands_over_is_waited_for(monkeypatch):
    """25 Dec 2026: Chrome and Edge exited within 0.2 s of the start, before their copy could be seen, and
    were taken for not started."""
    hand_over(monkeypatch, copy_after=0.6)
    with hidden.browser("chrome.exe") as connection:
        assert connection.url.endswith(":9333")


def test_a_browser_that_really_ended_is_given_up_soon(monkeypatch):
    now = hand_over(monkeypatch, copy_after=None)
    with pytest.raises(hidden.NotStarted):
        with hidden.browser("chrome.exe"):
            pass
    assert now[0] < 4                       # not the whole start_timeout of 20


def test_one_isolated_browser_at_a_time(monkeypatch, tmp_path):
    monkeypatch.setattr(hidden, "ISOLATED_LOCK", tmp_path / "lock")
    hidden._take_isolated_lock()
    with pytest.raises(hidden.Busy):
        hidden._take_isolated_lock()
    hidden._drop_isolated_lock()
    hidden._take_isolated_lock()                    # free again
    hidden._drop_isolated_lock()


def test_a_lock_left_by_an_ended_process_is_taken_over(monkeypatch, tmp_path):
    lock = tmp_path / "lock"
    monkeypatch.setattr(hidden, "ISOLATED_LOCK", lock)
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    lock.write_text(str(p.pid))
    hidden._take_isolated_lock()
    assert lock.read_text() == str(os.getpid())
    hidden._drop_isolated_lock()


def test_browser_open_isolated_reports_a_refusal(monkeypatch):
    from types import SimpleNamespace
    from cuse.tools import browser

    def refuse(ctx, url):
        raise hidden.NotStarted("no older browser profile could seed a new one")
    monkeypatch.setattr(browser, "_open_isolated", refuse)
    ctx = SimpleNamespace(state={})
    r = browser.browser_open({"url": "https://example.com", "isolated": True}, ctx)
    assert not r.ok and "not started" in r.text


def _bad_passwords():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          '([ADSI]"WinNT://$env:COMPUTERNAME/$env:USERNAME,user").BadPasswordAttempts.Value'],
                         capture_output=True, text=True, timeout=30)
    return int(out.stdout.strip() or -1)


@pytest.mark.skipif(os.environ.get("CUSE_LIVE_BROWSER") != "1", reason="live: CUSE_LIVE_BROWSER=1")
def test_live_isolated_start_costs_no_failed_sign_in():
    from agent import browser as chrome
    from agent.web.page import Page
    before = _bad_passwords()
    with hidden.isolated(chrome.find("chrome")) as cdp:
        page = Page(cdp, "data:text/html,<title>iso</title><p>isolated</p>", visible=False)
        assert page.observe().get("title") == "iso"
        page.close()
    folders = list(__import__("pathlib").Path(__import__("tempfile").gettempdir()).glob(hidden.PREFIX + "*"))
    after = _bad_passwords()
    assert after == before, f"failed Windows sign-ins went from {before} to {after}"
    assert not hidden.ISOLATED_LOCK.exists()
    assert all(f.stat().st_mtime < __import__("time").time() - 60 for f in folders)   # ours is gone
