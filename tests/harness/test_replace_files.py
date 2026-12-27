"""Issue 86: a file that another program has open for a moment is still replaced, a progress file that cannot be
written never ends a run, and a run that does end in an unexpected error still closes what it opened."""
import importlib
import json
import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from cuse import loop, milestones
from cuse.config import Config
from cuse.session import Session
from cuse.types import Tool, ToolResult

from tests.harness.test_loop import (GOAL, PLAN, Driver, Gate, Strong, add, done, go,  # noqa: F401
                                     only_core_and_test_tools, reply)

REAL = os.replace
windows = pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")


def files(tmp_path):
    new, old = tmp_path / "a.tmp", tmp_path / "a.json"
    new.write_text("new"), old.write_text("old")
    return new, old


# ---------------------------------------------------------------- the helper

@windows
def test_a_file_open_for_a_moment_is_replaced(tmp_path):
    from cuse.replacing import replace
    new, old = files(tmp_path)
    held = old.open()                       # Python opens without FILE_SHARE_DELETE, as most programs do
    threading.Timer(0.08, held.close).start()
    replace(new, old)
    assert old.read_text() == "new" and not new.exists()


@windows
def test_a_file_that_stays_open_fails_soon_and_is_whole(tmp_path):
    from cuse.replacing import replace
    new, old = files(tmp_path)
    with old.open():
        t = time.monotonic()
        with pytest.raises(PermissionError):
            replace(new, old)
        assert time.monotonic() - t < 2
    assert old.read_text() == "old" and new.read_text() == "new"


def test_another_error_is_not_tried_again(tmp_path, monkeypatch):
    from cuse import replacing
    monkeypatch.setattr(replacing.time, "sleep", lambda s: pytest.fail("waited"))
    with pytest.raises(FileNotFoundError):
        replacing.replace(tmp_path / "none", tmp_path / "a.json")


def refuse(monkeypatch, times):
    """os.replace is refused `times` times, as while another program holds the file; returns the tries."""
    tries = []

    def replace(src, dst):
        tries.append(str(dst))
        if len(tries) <= times:
            raise PermissionError(13, "Access is denied", str(src), 5, str(dst))
        return REAL(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    return tries


SAVES = {
    "automations": lambda m, root: m.save(root, []),
    "schedule": lambda m, root: m.save(root, []),
    "plugins": lambda m, root: m._write_lock(root, {}),
    "trust": lambda m, root: m._write(root, []),
    "vault": lambda m, root: m._oauth_write(root, {}),
    "catalog": lambda m, root: m.refresh(root, get=lambda url: json.dumps(
        {"p": {"id": "p", "name": "P", "env": ["P_KEY"], "api": "https://p.example/v1", "npm": "@ai-sdk/openai-compatible",
               "models": {"m": {"id": "m", "name": "M", "tool_call": True, "limit": {"context": 1000, "output": 100}}}}}).encode()),
    "app.store": lambda m, root: m._save_toml(root / "cuse.toml", ""),
    "app.workspaces": lambda m, root: m._write(root, []),
    "app.devices": lambda m, root: m.Devices._save(SimpleNamespace(crypt=lambda raw, on: raw, data={}, root=root, path=root / "devices.dat")),
    "app.channels.telegram": lambda m, root: m.Store._write(SimpleNamespace(root=root, path=root / "channels.dat"), b"x"),
}


@pytest.mark.parametrize("name", SAVES)
def test_every_store_waits_for_a_file_held_for_a_moment(tmp_path, monkeypatch, name):
    if name == "vault" and os.name != "nt":
        pytest.skip("the vault needs Windows")
    module = importlib.import_module(f"cuse.{name}")
    tries = refuse(monkeypatch, 2)
    SAVES[name](module, tmp_path)
    assert len(tries) == 3 and os.path.exists(tries[-1])


# ---------------------------------------------------------------- the progress file

def test_progress_that_cannot_be_written_is_kept_and_written_later(tmp_path, monkeypatch):
    p = milestones.Progress(tmp_path)
    refuse(monkeypatch, 10**6)
    p.set([{"text": "one"}, {"text": "two"}])
    assert [m.text for m in p.items] == ["one", "two"] and "PermissionError" in p.unsaved
    tries = refuse(monkeypatch, 0)
    p.step()
    assert tries and not p.unsaved
    assert [m.text for m in milestones.Progress.load(tmp_path).items] == ["one", "two"]


def test_a_lasting_refusal_is_waited_for_once(tmp_path, monkeypatch):
    p = milestones.Progress(tmp_path)
    tries = refuse(monkeypatch, 10**6)
    p.save()
    assert len(tries) > 1
    tries.clear()
    p.save()
    assert len(tries) == 1                  # a run saves at every step: it does not wait at every one


def test_a_run_goes_on_without_its_progress_file_and_says_so_once(tmp_path, monkeypatch):
    refuse(monkeypatch, 10**6)
    out, _, s = go(tmp_path, reply(PLAN), reply(("echo", {"text": "a"})), reply(("echo", {"text": "b"})), reply(done()))
    assert out.status == "done"
    assert len([e for e in s.events() if e["type"] == "note" and "progress.json" in e["text"]]) == 1


# ---------------------------------------------------------------- after an unexpected error

class Page:
    closed = 0

    def close(self):
        self.closed += 1


def crash(tmp_path, monkeypatch, error, state):
    seen, page, stopped = {}, Page(), []

    def opened(args, ctx):
        ctx.state.update(browser=page, browser_isolated=True, browser_stop=lambda: stopped.append(1))
        seen["ctx"] = ctx
        return ToolResult("opened")
    add("open_it", opened, props={})
    config = Config(root=tmp_path)
    config.limits.update(bot_checks=0)

    def fail(*a):
        raise error
    monkeypatch.setattr(loop.Run, "review", fail)
    session = Session.new(GOAL, root=tmp_path / "runs" / "sessions", workdir=tmp_path)
    with pytest.raises(type(error)) as caught:
        loop.run(GOAL, config=config, driver=Driver(reply(("open_it", {}))), gate=Gate(), checker=None, strong=Strong(),
                 toolsets=["test"], session=session, state=state)
    return caught.value, page, stopped, seen["ctx"], session


@pytest.mark.parametrize("error", [RuntimeError("unexpected"), SystemExit(3)])
def test_an_unexpected_error_closes_what_the_run_opened_and_is_not_hidden(tmp_path, monkeypatch, error):
    control = {}
    raised, page, stopped, ctx, session = crash(tmp_path, monkeypatch, error, {"control": control})
    assert raised is error
    assert page.closed == 1 and stopped == [1] and "browser_isolated" not in ctx.state
    assert "run" not in control                 # a side chat is no longer charged to a run that is gone
    assert not [e for e in session.events() if e["type"] == "end"]      # the caller says how it ended


def test_a_failing_cleanup_does_not_hide_the_error(tmp_path, monkeypatch):
    from cuse.tools import tasks

    def broken(ctx):
        raise ValueError("cleanup")
    monkeypatch.setattr(tasks, "cancel_all", broken)
    error = RuntimeError("unexpected")
    raised, page, _, _, _ = crash(tmp_path, monkeypatch, error, {"board": object()})
    assert raised is error and page.closed == 1


def test_an_ordinary_end_closes_once(tmp_path, monkeypatch):
    calls, real = [], loop.Run.close
    monkeypatch.setattr(loop.Run, "close", lambda self: (calls.append(1), real(self))[1])
    out, _, _ = go(tmp_path, reply(done()))
    assert out.status == "done" and calls == [1]
