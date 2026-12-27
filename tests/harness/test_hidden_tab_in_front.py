"""In cuse's own browser without a window the tab worked in is in front of its others: behind them Chrome draws it about once a
second, and each click, fill and picture waits for that. In any other browser a tab that is not shown stays behind."""
import subprocess
from types import SimpleNamespace

import pytest

from agent.web import cdp as cdp_module
from agent.web import hidden
from agent.web.page import Page


class FakeCDP:
    def __init__(self, *a, **k):
        self.calls, self.dialogs, self.events, self.url = [], {}, {}, "ws://fake"

    def call(self, method, session=None, timeout=15, **p):
        self.calls.append((method, p))
        if method == "Runtime.evaluate":
            return {"result": {"value": ["complete", 1] if "readyState, " in p["expression"] or "[document.readyState" in p["expression"] else "complete"}}
        return {"Target.getTargets": {"targetInfos": []}, "Target.createTarget": {"targetId": "T"},
                "Target.attachToTarget": {"sessionId": "S"}}.get(method, {})

    def close(self):
        pass


@pytest.fixture(autouse=True)
def still(monkeypatch):
    monkeypatch.setattr(Page, "settle", lambda self, *a, **k: 0.0)
    monkeypatch.setattr(Page, "_wait_loaded", lambda self, timeout: None)


def activated(cdp):
    return [p["targetId"] for m, p in cdp.calls if m == "Target.activateTarget"]


def test_in_front_in_cuses_own_hidden_browser(monkeypatch, tmp_path):
    process = SimpleNamespace(kill=lambda: None, wait=lambda *a: 0, poll=lambda: None)
    folder = tmp_path / "cuse-hidden-x"

    def started(*a, **k):
        (folder / "DevToolsActivePort").write_text("1\n/x")
        return process
    monkeypatch.setattr(hidden, "sweep", lambda: 0)
    monkeypatch.setattr(hidden, "seed_profile", lambda f: True)
    monkeypatch.setattr(hidden.tempfile, "mkdtemp", lambda prefix: folder.mkdir() or str(folder))
    monkeypatch.setattr(subprocess, "Popen", started)
    monkeypatch.setattr(cdp_module, "browser_url", lambda port: "ws://fake")
    monkeypatch.setattr(cdp_module, "CDP", FakeCDP)
    with hidden.browser("chrome.exe") as cdp:
        page = Page(cdp, "https://a.test/", visible=False)
        assert activated(cdp) == ["T"]
        page._attach("T2")
        assert activated(cdp) == ["T", "T2"]            # and each tab it moves to
        assert "Page.bringToFront" not in [m for m, _ in cdp.calls]
        assert "Emulation.setDeviceMetricsOverride" in [m for m, _ in cdp.calls]


@pytest.mark.parametrize("visible, front", [(False, []), (True, ["T"])])
def test_in_any_other_browser_only_a_shown_tab_comes_to_the_front(visible, front):
    cdp = FakeCDP()
    Page(cdp, "https://a.test/", visible=visible)
    assert activated(cdp) == front
