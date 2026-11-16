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


# The whole harness off Windows (docs/designs/terminal.md, "Ubuntu"): the loop and every tool
# module import with the Windows modules and ctypes.windll gone; only the app toolset is missing.
TOOLS_CODE = f"""
import sys, ctypes, json
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in {BLOCKED!r}:
            raise ImportError('blocked: ' + name)
sys.meta_path.insert(0, Block())
for m in list(sys.modules):
    if m.split('.')[0] in {BLOCKED!r}:
        del sys.modules[m]
for name in ('windll', 'WinDLL', 'WINFUNCTYPE', 'oledll'):
    if hasattr(ctypes, name):
        delattr(ctypes, name)
import cuse.loop
from cuse.tools import registry
registry.load()
every = {{t.toolset for t in registry._tools.values()}} | {{'app'}}
sets = sorted({{t.toolset for t in registry.tools_for(every)}})
from cuse import doctor
said = [f.what for f in doctor.missing_tools(None)]
import agent.browser, agent.shell, agent.web.hidden
print(json.dumps({{"sets": sets, "failed": sorted(registry.failed), "doctor": said}}))
"""


def test_tools_load_without_windows_modules():
    import json
    r = subprocess.run([sys.executable, "-c", TOOLS_CODE], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "app" not in out["sets"]
    # browser only where a Chrome or Edge is installed (none in a bare WSL)
    for s in ("core", "shell", "files", "web", "agents", "memory") + (("browser",) if sys.platform == "win32" else ()):
        assert s in out["sets"], out
    if sys.platform == "win32":     # here the app module fails to import; on Linux it imports, unavailable
        assert "cuse.tools.app" in out["failed"], out
        assert any("cuse.tools.app" in line for line in out["doctor"]), out
