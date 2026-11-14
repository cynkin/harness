"""Fill the desktop form through UI Automation alone: no mouse, no keyboard.

    python scripts/probe_native.py

Starts tests/fixtures/desktop/form.ps1, finds its window by the process it
started (never by name), and runs the engine's own primitives on it: the walk,
the hit test, a value set and read back, and Save through its InvokePattern.
Then closes that process and nothing else. The accessibility API as an
actuator, checked by reading each value back through the same interface.
"""
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uiautomation as auto  # noqa: E402
from agent import marks, primitives  # noqa: E402

FORM = ROOT / "tests" / "fixtures" / "desktop" / "form.ps1"


def main():
    app = subprocess.Popen(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                            "-File", str(FORM)],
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
            return print("the form never opened") or 1
        time.sleep(1)                      # let it lay its controls out
        found = marks.enumerate_elements(primitives.SCREEN_W, primitives.SCREEN_H, root=window)
        for e in found:
            print(f"  {e.name or '(no label)'} [{e.kind}]  in front: {primitives._in_front(e)}")
        by = {(e.name, e.kind): e.control for e in found}
        for name, kind, value in [("Name", "EditControl", "Ana"),
                                  ("Delivery", "ComboBoxControl", "express"),
                                  ("Delivery", "ComboBoxControl", "Overnight")]:
            got, why = primitives._set_value(by[(name, kind)], value)
            print(f"  set {name} to {value!r}: reads back {got!r}" + (f" ({why})" if why else ""))
        by[("Save changes", "ButtonControl")].GetInvokePattern().Invoke()
        time.sleep(1)
        print(f"  title: {window.Name}")
        return 0
    finally:
        app.kill()                         # the process this script started, and only it
        app.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(main())
