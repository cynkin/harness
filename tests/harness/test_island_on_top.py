"""The built island stays above every ordinary window (docs/designs/island-ui.md, section 1). A real island is started on the
probe's pipe, which no task uses, and real windows are put over it without taking the keyboard. No key or click is sent."""
import ctypes
import json
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("the island is a Windows program", allow_module_level=True)

from cuse import island  # noqa: E402

BUILT = Path(__file__).resolve().parents[2] / "island" / "bin" / "app" / "cuse-island.exe"
TOPMOST, QUIET = 0x8, 0x80 | 0x08000000         # QUIET: no taskbar button, never activated
GW_HWNDNEXT, HWND_TOPMOST = 2, -1
Handle = ctypes.c_void_p

user32 = ctypes.WinDLL("user32")                # an instance of its own: these signatures are nobody else's
user32.CreateWindowExW.restype = user32.GetTopWindow.restype = user32.GetWindow.restype = Handle
user32.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   *[ctypes.c_int] * 4, *[Handle] * 4)
user32.GetWindow.argtypes = (Handle, wintypes.UINT)
user32.GetTopWindow.argtypes = user32.DestroyWindow.argtypes = user32.IsWindowVisible.argtypes = (Handle,)
user32.SetWindowPos.argtypes = (Handle, Handle, *[ctypes.c_int] * 4, wintypes.UINT)
user32.GetWindowRect.argtypes = (Handle, ctypes.POINTER(wintypes.RECT))
user32.GetWindowThreadProcessId.argtypes = (Handle, ctypes.POINTER(wintypes.DWORD))


def until(true, seconds):
    end = time.monotonic() + seconds
    while not (got := true()) and time.monotonic() < end:
        time.sleep(0.01)
    return got


def stack():
    """Every top-level window, the topmost first."""
    window = user32.GetTopWindow(None)
    while window:
        yield window
        window = user32.GetWindow(window, GW_HWNDNEXT)


def is_above(one, other):
    order = list(stack())
    return one in order and other in order and order.index(one) < order.index(other)


def window_of(pid):
    owner = wintypes.DWORD()
    for window in stack():
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(window):
            return window
    return None


@pytest.fixture(scope="module")
def shown(tmp_path_factory):
    """The island's window, with a task on it."""
    if not BUILT.is_file():
        pytest.skip("the island is not built (internal notes)")
    log = tmp_path_factory.mktemp("island") / "times.txt"
    program = island.launch(BUILT, "--probe", str(log))
    connection = None
    try:
        found = until(lambda: island.connect(island.pipe_name("-probe"), [BUILT]), 15)
        assert found, "the island did not open its pipe"
        connection, pid = found
        task = {"t": "task", "id": "top", "title": "Staying on top", "state": "working", "now": ""}
        connection.send_bytes(json.dumps(task).encode() + b"\n")
        assert until(lambda: "-key " in log.read_text(encoding="utf-8"), 5)      # has-key or no-key: it knows of the task
        yield window_of(pid)
    finally:
        if connection:
            connection.close()
        program.kill()
        try:
            program.wait(5)
        except subprocess.TimeoutExpired:
            pass


def put_over(window):
    user32.SetWindowPos(window, HWND_TOPMOST, 0, 0, 0, 0, 0x13)       # no size, no move, no activation


@pytest.fixture
def cover(shown):
    made = []

    def put(whole_screen=False):
        r = wintypes.RECT()
        user32.GetWindowRect(shown, ctypes.byref(r))
        place = (0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)) if whole_screen else (r.left, r.top, r.right - r.left, 60)
        made.append(user32.CreateWindowExW(TOPMOST | QUIET, "Static", "cover", 0x90000000, *place, None, None, None, None))
        put_over(made[-1])
        return made[-1]
    yield put
    for window in made:
        user32.DestroyWindow(window)


@pytest.mark.parametrize("whole_screen", [False, True], ids=["over it", "the whole screen"])
def test_a_topmost_window_that_never_takes_the_keyboard_does_not_cover_the_island(shown, cover, whole_screen):
    window = cover(whole_screen)
    assert until(lambda: is_above(shown, window), 2)


def test_the_island_comes_back_each_time_a_window_goes_over_it(shown, cover):
    window = cover()
    for _ in range(3):
        put_over(window)
        assert until(lambda: is_above(shown, window), 2)
