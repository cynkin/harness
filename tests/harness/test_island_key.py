"""The built island registers the interrupt key it is told, and lets go of the one before (docs/designs/island.md,
"The keys"). A real island on the probe's pipe, which no task uses. No key is sent."""
import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("the island is a Windows program", allow_module_level=True)

from agent import presence  # noqa: E402
from cuse import island  # noqa: E402

BUILT = Path(__file__).resolve().parents[2] / "island" / "bin" / "app" / "cuse-island.exe"
user32 = ctypes.WinDLL("user32")


def until(true, seconds):
    end = time.monotonic() + seconds
    while not (got := true()) and time.monotonic() < end:
        time.sleep(0.01)
    return got


def taken(key):
    mods, vk = presence.parse_key(key)
    if not user32.RegisterHotKey(None, 78, mods, vk):
        return True
    user32.UnregisterHotKey(None, 78)
    return False


def test_the_island_takes_the_key_it_is_told_and_frees_the_one_before(tmp_path):
    if not BUILT.is_file():
        pytest.skip("the island is not built (internal notes)")
    one, two = "ctrl+alt+shift+f7", "ctrl+alt+shift+f8"
    assert not taken(one) and not taken(two)
    program, connection = island.launch(BUILT, "--probe", str(tmp_path / "times.txt")), None
    try:
        found = until(lambda: island.connect(island.pipe_name("-probe"), [BUILT]), 15)
        assert found, "the island did not open its pipe"
        connection = found[0]
        tasks = island.Tasks(send=lambda m: connection.send_bytes(json.dumps(m).encode() + b"\n"), pressed=lambda: False)
        tasks.use_key(one)
        assert not taken(one)                                   # no task: the key is everybody's
        connection.send_bytes(json.dumps({"t": "task", "id": "k", "title": "Keys", "state": "working", "now": ""}).encode())
        assert until(lambda: taken(one), 5)
        tasks.use_key(two)                                      # while the task runs
        assert until(lambda: taken(two) and not taken(one), 5)
        connection.send_bytes(b'{"t": "key", "mods": 0, "vk": 65, "name": "A"}')        # no bare key, whoever says it
        time.sleep(0.3)
        assert taken(two)
    finally:
        if connection:
            connection.close()
        program.kill()
        try:
            program.wait(5)
        except subprocess.TimeoutExpired:
            pass
