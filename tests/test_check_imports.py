"""packaging/check_imports.py: the server imports nothing the frozen build excludes or lacks."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_imports", Path(__file__).resolve().parent.parent / "packaging" / "check_imports.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_the_server_imports_nothing_excluded_or_missing():
    problems, needed = check.check_source()
    assert problems == []
    import sys
    names = {n.split(".")[0] for n in needed}
    if sys.platform == "win32":
        assert "comtypes" in names and "fcntl" not in names
    else:
        assert "fcntl" in names and "comtypes" not in names


def test_a_required_excluded_import_is_caught(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "ROOT", tmp_path)
    f = tmp_path / "cuse" / "_check_probe.py"
    f.parent.mkdir()
    f.write_text("def pick():\n    import tkinter\n\ndef opt():\n    try:\n        import torch\n    except ImportError:\n        pass\n", encoding="utf-8")
    try:
        problems, _ = check.check_source()
    finally:
        f.unlink()
    assert any("tkinter" in p for p in problems) and not any("torch" in p for p in problems)


def test_only_inactive_literal_branches_are_optional(tmp_path, monkeypatch):
    import sys
    monkeypatch.setattr(check, "ROOT", tmp_path)
    probe = tmp_path / "fixture.py"
    probe.write_text("""if sys.version_info < (3, 11):
    import tomli
else:
    import tomllib
if os.name == 'nt':
    import msvcrt
else:
    import fcntl
if unknown.enabled:
    import still_required
""")
    active = {name for name, optional, _ in check.imports(probe) if not optional}
    assert active == {"tomllib" if sys.version_info >= (3, 11) else "tomli",
                      "msvcrt" if sys.platform == "win32" else "fcntl", "still_required"}


def test_a_windows_dependency_outside_its_backend_still_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check.sys, "platform", "linux")
    monkeypatch.setattr(check.importlib.util, "find_spec", lambda name: None)
    folder = tmp_path / "cuse"
    folder.mkdir()
    for module in ("keys_install", "shared"):
        (folder / (module + ".py")).write_text("import winreg\n")
    problems, _ = check.check_source()
    assert len(problems) == 1 and "shared.py" in problems[0]
