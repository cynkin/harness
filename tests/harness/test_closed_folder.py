"""Issue 88: a file tool aimed at a folder this account may not look into is refused for what the folder is, not for an error."""
import os
from pathlib import Path

import pytest

from cuse.tools.registry import get, load

from .test_gate import make, policy  # noqa: F401  (fixtures)

load()
VAULT = r"C:\ProgramData\cuse-keys\vault.dat"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="the key service is Windows'")


@pytest.fixture(autouse=True)
def closed(monkeypatch):
    """Nothing in the key service's folder can be looked at, whoever runs the tests."""
    stat = Path.stat

    def refused(self, **k):
        if "cuse-keys" in str(self).lower():
            raise PermissionError(13, "Access is denied", str(self), 5)
        return stat(self, **k)
    monkeypatch.setattr(Path, "stat", refused)


@pytest.mark.parametrize("name,args", [
    ("read_file", {"path": VAULT}), ("write_file", {"path": VAULT, "content": "x"}), ("edit_file", {"path": VAULT, "old": "a", "new": "b"}),
    ("move_file", {"source": VAULT, "destination": "a.dat"}), ("move_file", {"source": "a.dat", "destination": VAULT}),
    ("list_dir", {"path": str(Path(VAULT).parent)}), ("search_text", {"path": VAULT, "pattern": "x"})])
def test_the_refusal_names_the_real_reason(make, name, args):  # noqa: F811
    gate, ctx = make()
    d = gate.check(get(name), args, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), d.reason
