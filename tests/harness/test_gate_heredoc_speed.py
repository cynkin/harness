"""A long heredoc is judged quickly, and just as before (issue 91). Nothing here is run: the gate only reads the lines."""
import time

import pytest

from cuse import gate as g
from tests.harness.test_gate import make, policy, shell  # noqa: F401  (fixtures)

BODIES = {
    "prose": "The report says that values went up (see table 3); prices = 10 | next item / part of a/b/c.txt, and so on.\n",
    "code": "def f(x):\n    return {'a': x, \"b\": [1, 2]}  # it adds\nfor i in range(10):\n    print(f(i))\n",
    "table": "name,amount,note\nann,12,ok\nbob,33,late\n"}


def heredoc(kind, size):
    line = BODIES[kind]
    return "cat > out.txt <<'EOF'\n" + (line * (size // len(line) + 1))[:size] + "\nEOF\n"


@pytest.mark.parametrize("kind", BODIES)
def test_a_long_heredoc_is_judged_quickly(make, kind):
    gate, ctx = make(mode="goal")
    took = []
    for _ in range(3):
        t = time.perf_counter()
        gate.check(shell(), {"command": heredoc(kind, 8192)}, ctx)
        took.append(time.perf_counter() - t)
    assert min(took) < 1.2, took                    # it was 2.5 to 5 s


@pytest.mark.parametrize("command", [
    heredoc("prose", 900), heredoc("code", 900), "cat > cuse.toml <<'EOF'\na = 1\nEOF", "cd .. ; rm -rf work/a.txt", "cat a.txt b.txt a.txt > c.txt; rm a.txt",
    "rm -rf /", "type .env", "cd C:\\Windows; del system.ini"])
def test_remembering_paths_changes_nothing(make, command):
    _, ctx = make(mode="goal")
    args = {"command": command}
    assert g.classify(shell(), args, ctx) == g.classify.__wrapped__(shell(), args, ctx)


def test_paths_are_forgotten_after_the_call(make):
    _, ctx = make(mode="goal")
    g.classify(shell(), {"command": "type a.txt"}, ctx)
    assert g._SEEN_PATHS.get() is None
    with pytest.raises(TypeError):
        g.classify(shell(), None, ctx)
    assert g._SEEN_PATHS.get() is None
