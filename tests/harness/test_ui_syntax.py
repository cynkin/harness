"""Every script of the app parses: one syntax error leaves the whole window on its placeholders
(20 Nov: an escaped newline in views/task.js had become a real line break)."""
import shutil
import subprocess
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[2] / "cuse" / "app" / "ui"
FILES = sorted(p for p in UI.rglob("*.js") if "vendor" not in p.parts)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(UI)))
def test_the_script_parses(path):
    r = subprocess.run(["node", "--experimental-default-type=module", "--check", str(path)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:500]
