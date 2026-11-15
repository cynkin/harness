"""The terminal interface imports nothing Windows-only at module level (docs/designs/terminal.md,
"Ubuntu"): cuse.cli and cuse.tui import with the Windows modules blocked."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOCKED = ["uiautomation", "winocr", "webview", "win32api", "win32con", "win32gui", "pythoncom",
           "pywintypes", "winreg", "comtypes", "pyautogui"]

CODE = f"""
import sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in {BLOCKED!r}:
            raise ImportError('blocked: ' + name)
sys.meta_path.insert(0, Block())
import cuse.cli, cuse.summary, cuse.tui.app, cuse.tui.render, cuse.tui.banner, cuse.tui.commands
import cuse.tui.approver, cuse.tui.theme
print('ok')
"""


def test_imports_without_windows_modules():
    r = subprocess.run([sys.executable, "-c", CODE], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr[-2000:]
