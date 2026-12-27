"""The tests' own Chrome is stopped whole, also when the process started is not the one that stays."""
import subprocess
import sys

import web_chrome
from agent.web import hidden


def test_every_process_of_the_profile_and_no_other(tmp_path):
    def stand_in(folder):
        return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", f"--user-data-dir={folder}"],
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    mine, other = stand_in(tmp_path / "a"), stand_in(tmp_path / "ab")
    try:
        found = web_chrome.on_profile(str(tmp_path / "a"))
        assert mine.pid in [p.pid for p in found] and other.pid not in [p.pid for p in found]
        hidden._stop(found)
        assert mine.wait(5) is not None and other.poll() is None
    finally:
        for p in (mine, other):
            p.kill()
