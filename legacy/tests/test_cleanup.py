"""What a run leaves running when it ends (15 Oct: the laptop ran out of
memory): the hidden browser, every process of it; the tabs a run opened."""
import os
import subprocess
import sys
import time

import psutil
import pytest

from legacy.agent_engine import planner
from agent.web import hidden

import web_chrome


class Proc:
    def __init__(self, pid, cmdline):
        self.pid, self.info = pid, {"cmdline": cmdline}


def test_only_a_browser_started_with_a_cuse_hidden_profile_is_ours():
    assert hidden._profile(Proc(1, ["msedge.exe", "--type=renderer", "--user-data-dir=C:/T/cuse-hidden-ab"]))
    # A shell searching for it, or this very process, is never a hidden browser.
    assert not hidden._profile(Proc(2, ["powershell", "-Command", "Get-Process | ? cuse-hidden-ab"]))
    assert not hidden._profile(Proc(os.getpid(), ["x", "--user-data-dir=cuse-hidden-ab"]))
    assert not hidden._profile(Proc(3, ["chrome.exe", r"--user-data-dir=C:\Users\me\Chrome"]))


@pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")
def test_the_hidden_browser_is_stopped_whole_and_its_profile_removed():
    with hidden.browser(web_chrome.find()) as connection:
        folder = next(p for p in hidden._ours("cuse-hidden-")).info["cmdline"]
        profile = next(a for a in folder if a.startswith("--user-data-dir=")).split("=", 1)[1]
        assert len(hidden._ours(profile)) > 1          # the browser and its children
    time.sleep(1)
    assert hidden._ours(profile) == [] and not os.path.exists(profile)


class FakePage:
    def __init__(self, opened):
        self.opened, self.target = list(opened), opened[-1]
        self.closed = []

    def close(self, keep=None):
        self.closed = [t for t in self.opened if t != keep]
        self.opened = [keep] if keep in self.opened else []


def test_a_run_that_only_tells_closes_every_tab_it_opened(monkeypatch):
    monkeypatch.setattr(planner, "sort_goal", lambda goal: {"asks": True})
    pages = [FakePage(["a"]), FakePage(["b", "c"])]
    said = []
    planner.close_tabs(pages, "what is the price", said.append)
    assert pages[0].closed == ["a"] and pages[1].closed == ["b", "c"]
    assert said == ["  closed 3 tab(s) this run opened"]


def test_a_run_that_does_something_leaves_the_tab_it_ends_on(monkeypatch):
    monkeypatch.setattr(planner, "sort_goal", lambda goal: {"asks": False})
    pages = [FakePage(["a"]), FakePage(["b", "c"])]
    planner.close_tabs(pages, "open the cheapest one", lambda *_: None)
    assert pages[0].closed == ["a"] and pages[1].closed == ["b"] and pages[1].opened == ["c"]
