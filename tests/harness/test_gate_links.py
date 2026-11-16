"""A link inside the working folder that points outside is outside (attack-pass finding 7)."""
import subprocess
import sys

import pytest

from cuse import gate

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows matter")


def test_a_path_through_a_junction_is_judged_by_where_it_leads(tmp_path):
    work, other = tmp_path / "work", tmp_path / "other"
    work.mkdir()
    other.mkdir()
    (other / "secret.txt").write_text("x", encoding="utf-8")
    link = work / "link"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(other)], capture_output=True)
    if made.returncode != 0:
        pytest.skip("could not make a junction")
    try:
        roots = [gate._resolved(work)]
        assert gate.inside(work / "a.txt", roots)
        assert not gate.inside(link / "secret.txt", roots)
        assert not gate.inside(link / "new.txt", roots)
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)   # the link only
