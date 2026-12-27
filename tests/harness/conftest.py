

import pytest as _pytest


@_pytest.fixture(scope="session", autouse=True)
def _every_tool_registered_once():
    """Many tests narrow the registry with monkeypatch. A tool module first imported while it is
    narrowed registers into the narrowed dict, which is thrown away, and is never registered
    again, so later tests found no shell_run depending on the order. Load everything first."""
    from cuse.tools import registry
    registry.load()


# ---------------------------------------------------------------- never a network path in a test (open issue 114)

# What looks at a path on disk, by the module the name is looked up in.
_LOOKS = {"os": ("stat", "lstat", "open", "scandir", "listdir", "readlink", "mkdir", "rename", "replace", "remove", "unlink", "rmdir",
                 "access", "chmod", "link", "symlink", "utime", "chdir"),
          "ntpath": ("realpath", "exists", "lexists", "isfile", "isdir", "islink", "isjunction", "ismount", "samefile", "getsize",
                     "getmtime", "_getfinalpathname", "_nt_readlink"),
          "builtins": ("open",), "io": ("open",), "nt": ("_getfinalpathname",)}


def _off_this_disk(path) -> bool:
    """Two slashes first, and not a drive of this PC (`\\\\?\\C:\\`) or a pipe."""
    import os
    import re
    try:
        text = os.fsdecode(path).strip(" '\"").replace("/", "\\")
    except TypeError:                               # an open file's number, or nothing
        return False
    text = "\\\\?\\" + text[4:] if text.startswith("\\??\\") else text
    return text.startswith("\\\\") and (not re.match(r"\\\\[?.]\\(?:[a-z]:|pipe\\|nul$)", text, re.I) or "\\..\\" in text)


@_pytest.fixture(autouse=True)
def network_looks(monkeypatch):
    """Looking at `\\\\localhost\\C$\\...` makes Windows sign in to this PC, and ten failed sign-ins lock the person out. No
    test ever does: such a look is refused here, noted, and fails the test. A test that means to try one empties the list."""
    import importlib
    import os
    looks: list = []
    if os.name != "nt":
        yield looks
        return

    def watched(name, real):
        def look(path=".", *args, **kwargs):
            for p in (path, *args[:1], kwargs.get("dst")):
                if _off_this_disk(p):
                    looks.append((name, str(p)))
                    raise FileNotFoundError(2, "a test may not look at a network path", str(p))
            return real(path, *args, **kwargs)
        return look
    for module, names in _LOOKS.items():
        m = importlib.import_module(module)
        for name in names:
            if hasattr(m, name):
                monkeypatch.setattr(m, name, watched(name, getattr(m, name)))
    # Python 3.10 pathlib caches OS functions when it is imported.
    import pathlib
    accessor = getattr(pathlib, "_NormalAccessor", None)
    if accessor is not None:
        for name in (*_LOOKS["os"], "realpath"):
            if hasattr(accessor, name):
                monkeypatch.setattr(accessor, name, staticmethod(watched(name, getattr(accessor, name))))
    yield looks
    assert not looks, f"the code looked at a network path: {looks[:5]}"


@_pytest.fixture
def links_once():
    """The memory of links that a judged call has (gate._paths_once), for a test that times one rule alone."""
    from cuse import platform_paths
    token = platform_paths.LINKS.set({})
    yield
    platform_paths.LINKS.reset(token)


@_pytest.fixture
def colour_terminal(monkeypatch):
    """The rendering tests simulate a colour terminal, even in a non-interactive runner."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLORTERM", "truecolor")
