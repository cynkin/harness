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
"""
import ctypes
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uiautomation as auto  # noqa: E402
from PIL import ImageGrab  # noqa: E402
from agent import graph, primitives, vision  # noqa: E402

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
