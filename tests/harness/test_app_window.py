"""app_window (docs/designs/free-mode.md, "Step 4"): minimise, restore, maximise, move and resize a
real window this test started, stopped by its process id at the end."""
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows windows")

TK = ("import tkinter as t; r = t.Tk(); r.title('cuse app_window fixture'); "
      "r.geometry('420x300+200+200'); t.Label(r, text='fixture').pack(); r.mainloop()")


@pytest.fixture
def window():
    from cuse.tools import app
    # The base interpreter, not the venv's launcher: the window then belongs to the process started.
    p = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", TK])
    try:
        hwnd = 0
        end = time.monotonic() + 15
        while not hwnd and time.monotonic() < end:
            time.sleep(0.2)
            hwnd = next((h for h in app.DESKTOP.windows_of(p.pid)
                         if app.DESKTOP.title(h) == "cuse app_window fixture"), 0)
        if not hwnd:
            pytest.skip("the fixture window did not appear")
        yield hwnd
    finally:
        p.kill()                                    # by the id this test started, never by name
        p.wait(timeout=10)


def ctx_for(hwnd):
    from cuse.config import Config
    from cuse.types import Context
    ctx = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
    ctx.state["app_list"] = {1: hwnd}
    return ctx


def call(ctx, **args):
    from cuse.tools.registry import get
    return get("app_window").run({"window": 1, **args}, ctx)


def test_registered():
    from cuse.tools.registry import get
    t = get("app_window")
    assert t.effect == "act" and t.parameters["required"] == ["window", "action"]


def test_minimise_restore_maximise(window):
    from cuse.tools import app
    ctx = ctx_for(window)
    r = call(ctx, action="minimize")
    assert r.ok and app.DESKTOP.placement(window) == "minimized" and "minimized" in r.text
    r = call(ctx, action="restore")
    assert r.ok and app.DESKTOP.placement(window) == "normal"
    r = call(ctx, action="maximize")
    assert r.ok and app.DESKTOP.placement(window) == "maximized"
    call(ctx, action="restore")


def test_move_and_resize(window):
    from cuse.tools import app
    ctx = ctx_for(window)
    before = app.DESKTOP.rect(window)
    r = call(ctx, action="move", x=300, y=260)
    after = app.DESKTOP.rect(window)
    assert r.ok and after != before
    assert abs(after[0] - 300) < 20 and abs(after[1] - 260) < 20
    r = call(ctx, action="resize", width=640, height=480)
    box = app.DESKTOP.rect(window)
    assert r.ok and box[2] - box[0] > 560 and box[3] - box[1] > 400
    assert "640" in r.text or "x" in r.text


def test_bad_arguments_are_refused(window):
    ctx = ctx_for(window)
    assert not call(ctx, action="close").ok
    assert not call(ctx, action="move", x=10).ok
    assert not call(ctx, action="resize", width=20, height=20).ok
