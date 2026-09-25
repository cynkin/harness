"""What the vision model says about the whole screen against the task's window alone.

    python scripts/probe_window.py

Starts tests/fixtures/desktop/two.ps1, finds its window by the process it started
(never by name), reads its rectangle three ways, crops a screenshot to it, and asks
MAI-UI to describe the full screen and the crop three times each. Then closes that
process and nothing else. No mouse, no keyboard.

Measured on 18 September 2026 (docs/designs/task-window.md), the owner's chat
window open behind the fixture:
  UIA BoundingRectangle == GetWindowRect (924, 609, 2274, 1389): the window plus
    its invisible resize border; DWM extended frame bounds (935, 609, 2263, 1378)
    is what is visible. Screenshot 3200x2000 == SCREEN_W/H: no scaling to undo.
  TransformPattern on the window: CanMove True, CanResize True.
  FULL screen, 3/3: "A web browser displays the Gemini AI chat interface, with a
    local window overlay titled 'Code: 4817' ... The user's input in the chat box
    reads: '<the owner's own typed text>'".
  CROP, 3/3: "A window titled '[cuse] Two windows' is open. It displays the text
    'Code: 4817' and a button labeled 'Open second window.'"
  A look, "What code is shown in the main window?": 4817 on both.
Since task-window: `graph.seen` gives perceive exactly the CROP (the line
"graph.seen: ... same pixels as CROP: True").

    python scripts/probe_window.py covered

The two measurements docs/designs/several-windows.md asks for first. Opens the
second window through its button's InvokePattern (no mouse), then reads the main
window, now covered, with PrintWindow and asks MAI-UI for the code three times;
and moves the pointer one pixel and back to see whether pyautogui's own input
resets GetLastInputInfo (the idle counter the person check reads).

Measured on 18 September 2026, the second window covering 35% of the main one:
  PrintWindow(PW_RENDERFULLCONTENT) drew the main window (bitmap 1350x780, not
    one colour), but at the window's own 96 DPI against the screen's 144: the
    window in the top-left two thirds, the rest black. primitives.window_image
    cuts it out and scales it back to 1328x769.
  window_image, "What code is shown in the main window?": 4817, 3/3.
  The screenshot's crop, the same question: "There is no code shown in the main
    window.", 3/3.
  Idle counter: a one-pixel pyautogui move and back does NOT reset it (74.56s
    before, 74.67s after, 3/3: pyautogui moves with SetCursorPos, not input). A
    pyautogui click (80.88s -> 0.06s) and a key press (2.06s -> 0.05s) DO. The
    agent's clicks and keys count as input, so the person check needs acted_at.
"""
import ctypes
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import uiautomation as auto  # noqa: E402
from PIL import ImageGrab  # noqa: E402
from agent import primitives, vision  # noqa: E402
from legacy import graph  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "desktop" / "two.ps1"


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def visible_rect(handle):
    """The window's visible rectangle (DWM extended frame bounds), or GetWindowRect."""
    r = _Rect()
    try:
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(handle, 9, ctypes.byref(r),
                                                      ctypes.sizeof(r)) == 0:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    ctypes.windll.user32.GetWindowRect(handle, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]


def idle_seconds():
    info = _LastInput(ctypes.sizeof(_LastInput))
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000


def covered(window, app):
    """The main window behind the second: PrintWindow against the crop, then the idle counter."""
    out = ROOT / "runs" / "probe"
    out.mkdir(parents=True, exist_ok=True)
    main_handle = window.NativeWindowHandle
    button = window.ButtonControl(Name="Open second window")
    button.GetInvokePattern().Invoke()
    second = None
    for _ in range(20):
        second = next((w for w in auto.GetRootControl().GetChildren()
                       if w.ProcessId == app.pid and w.NativeWindowHandle != main_handle), None)
        if second is not None:
            break
        time.sleep(0.5)
    if second is None:
        return print("the second window never opened") or 1
    time.sleep(1.0)
    front = primitives.active_window()
    print(f"second: {second.Name!r}  in front: {front == second.NativeWindowHandle}  "
          f"main in front: {front == main_handle}")
    m, s = visible_rect(main_handle), visible_rect(second.NativeWindowHandle)
    overlap = (max(m[0], s[0]), max(m[1], s[1]), min(m[2], s[2]), min(m[3], s[3]))
    area = lambda r: max(r[2] - r[0], 0) * max(r[3] - r[1], 0)
    print(f"main visible {m}, second visible {s}: overlap {overlap}, "
          f"{100 * area(overlap) / area(m):.0f}% of the main window covered")
    full = ImageGrab.grab().convert("RGB")
    drawn = primitives._printed(main_handle)
    print(f"PrintWindow drew: {drawn is not None}"
          + (f"; bitmap {drawn[0].size}, one colour: {drawn[0].getcolors(1) is not None}; "
             f"window DPI over screen DPI: {primitives._dpi_scale(main_handle):.3f}" if drawn else ""))
    printed = primitives.window_image(main_handle, full)
    crop = full.crop(m)
    printed.save(out / "covered-printwindow.png")
    crop.save(out / "covered-crop.png")
    print(f"saved {out / 'covered-printwindow.png'} and covered-crop.png ({printed.size}, {crop.size})")
    for label, frame in (("PRINTWINDOW", printed), ("CROP", crop)):
        for i in range(3):
            print(f"{label} look {i + 1}: "
                  f"{vision.ask(frame, 'What code is shown in the main window?')}".replace("\n", " | "))
    import pyautogui
    for i in range(3):
        time.sleep(2.0)
        before = idle_seconds()
        pyautogui.moveRel(1, 0)
        pyautogui.moveRel(-1, 0)
        print(f"idle {i + 1}: {before:.2f}s before a one-pixel move, {idle_seconds():.2f}s after")
    # The agent's own input is clicks and keys, not only moves: a click on an empty
    # part of the second window (this script's own) and a shift press, which types
    # nothing. Only while the second window is still in front.
    s = visible_rect(second.NativeWindowHandle)
    empty = (s[2] - 60, s[3] - 40)
    for what, do in (("click", lambda: pyautogui.click(*empty)), ("shift", lambda: pyautogui.press("shift"))):
        time.sleep(2.0)
        if primitives.active_window() != second.NativeWindowHandle:
            print(f"idle {what}: the second window is no longer in front; not measured")
            continue
        before = idle_seconds()
        do()
        print(f"idle {what}: {before:.2f}s before, {idle_seconds():.2f}s after")
    return 0


def main():
    app = subprocess.Popen(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                            "-File", str(FIXTURE)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        window = None
        for _ in range(60):
            window = next((w for w in auto.GetRootControl().GetChildren()
                           if w.ProcessId == app.pid), None)
            if window is not None:
                break
            time.sleep(0.5)
        if window is None:
            return print("the fixture never opened") or 1
        time.sleep(1.5)
        if sys.argv[1:] == ["covered"]:
            return covered(window, app)
        handle = window.NativeWindowHandle
        r = window.BoundingRectangle
        print(f"title: {window.Name!r}  in front: {primitives.active_window() == handle}")
        print(f"UIA rect: {(r.left, r.top, r.right, r.bottom)}  visible: {visible_rect(handle)}")
        full = ImageGrab.grab().convert("RGB")
        print(f"screenshot: {full.size}  SCREEN_W/H: {primitives.SCREEN_W}x{primitives.SCREEN_H}")
        crop = full.crop(visible_rect(handle))
        # What perceive gives the vision model, through the graph's own helper.
        view = graph.seen({"windows": [handle]}, full)
        print(f"graph.seen: {view.size}  same pixels as CROP: "
              f"{view.size == crop.size and view.tobytes() == crop.tobytes()}")
        try:
            tp = window.GetTransformPattern()
            print(f"TransformPattern: CanMove {tp.CanMove}, CanResize {tp.CanResize}")
        except Exception as e:
            print(f"TransformPattern: {e!r}")
        for label, frame in (("FULL", full), ("CROP", crop)):
            for i in range(3):
                print(f"{label} describe {i + 1}: {vision.describe(frame)}".replace("\n", " | "))
            print(f"{label} look: {vision.ask(frame, 'What code is shown in the main window?')}")
        return 0
    finally:
        app.kill()                          # the process this script started, and only it
        app.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(main())
