

import pytest as _pytest


@_pytest.fixture(scope="session", autouse=True)
def _every_tool_registered_once():
    """Many tests narrow the registry with monkeypatch. A tool module first imported while it is
    narrowed registers into the narrowed dict, which is thrown away, and is never registered
    again, so later tests found no shell_run depending on the order. Load everything first."""
    from cuse.tools import registry
    registry.load()
