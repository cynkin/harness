"""How long the gate's control rule (test_gate_control.py) takes for a script near the cap. A file of its own
because it takes most of the time: scripts/test_shards.py runs it beside the rest."""
import time

import pytest

from tests.harness.test_gate import make, policy  # noqa: F401  (fixtures)
from tests.harness.test_gate_control import local  # noqa: F401  (its folders, for every test)


@pytest.mark.parametrize("name,body", [
    ("a.py", "import urllib\nX = '" + "a" * 190_000 + ":7431'\n"),
    ("a.ps1", "Get-Item x -ErrorAction Stop # control\n" * 4000),
    ("a.ps1", "$a = 'control'\n" * 9000),
    ("a.sh", "cat <<X control\n" * 9000), ("a.sh", "A=ctlx;" + "A=$A$A;" * 40), ("a.ps1", "@'\n" * 60_000),
    ("a.py", "import_module('control_tree' " * 6000), ("a.py", "from control_tree import (a,\n" * 6000), ("a.py", "a = control_tree\n" * 9000),
    ("a.py", "".join(f"a{i} = control_tree\n" for i in range(9000))), ("a.py", "from control_tree import x; getattr(" * 5000),
    ("a.py", "import control_tree client\n" + "<<X\n" * 45_000), ("a.py", "import control_tree client " + '\\"' * 95_000), ("a.py", "import control_tree client <<" + "a" * 190_000),
    ("a.py", "import control_tree client " + "<<X " * 48_000), ("a.py", "import control_tree client (\n" + '{"a": "b", "c": 5}\n' * 9000), ("a.sh", "echo control_tree.read import;" * 6000), ("a.sh", "echo control_tree.read import | wc\n" * 5000), ("a.py", "x = (" * 90 + "control_tree.client import" + ")" * 90),
    ("a.sh", 'env A=1 B=2 echo control \\"x\\"\n' * 6000), ("a.sh", "echo ctl 'x'\n" * 9000),
])
def test_a_long_script_is_judged_quickly(make, monkeypatch, links_once, name, body):
    """What this rule adds to splitting the lines (which the gate's other rules pay too), for a script near the cap.
    The slowest takes 1.7 s on a quiet PC and up to 2.6 s of real work beside others (issue 122); the limit is for time that grows with the square."""
    from cuse import gate as g
    _, ctx = make()
    (ctx.workdir / name).write_text(body, encoding="utf-8")
    split = []

    def segments(command, cwd, real=g.segments):
        start = time.perf_counter()
        try:
            return real(command, cwd)
        finally:
            split.append(time.perf_counter() - start)
    monkeypatch.setattr(g, "segments", segments)
    start = time.perf_counter()
    g._control_shell({".py": "python ", ".sh": "bash "}.get(name[1:], "./") + name, str(ctx.workdir))
    assert time.perf_counter() - start - sum(split) < 6
    assert len(split) < 20_000                       # and the lines are not split again and again
