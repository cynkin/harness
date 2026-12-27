"""No test run with this plugin can start a browser: `-p no_browser`, with tests/ on PYTHONPATH."""
import subprocess, sys, pytest
sys.path.insert(0, "tests")
_real = subprocess.Popen.__init__
def guarded(self, args, *a, **k):
    line = args if isinstance(args, str) else " ".join(map(str, args))
    if any(n in line.lower() for n in ("chrome.exe", "msedge.exe")):
        pytest.skip("NOBROWSER: " + line[:80])
    return _real(self, args, *a, **k)
subprocess.Popen.__init__ = guarded
def pytest_configure(config):
    import web_chrome
    web_chrome.find = lambda: None
