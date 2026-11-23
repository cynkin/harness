"""packaging/check_imports.py: the server imports nothing the frozen build excludes or lacks."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_imports", Path(__file__).resolve().parent.parent / "packaging" / "check_imports.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_the_server_imports_nothing_excluded_or_missing():
    problems, needed = check.check_source()
    assert problems == []
    assert "comtypes" in {n.split(".")[0] for n in needed}


def test_a_required_excluded_import_is_caught(tmp_path):
    f = check.ROOT / "cuse" / "_check_probe.py"
    f.write_text("def pick():\n    import tkinter\n\ndef opt():\n    try:\n        import torch\n    except ImportError:\n        pass\n", encoding="utf-8")
    try:
        problems, _ = check.check_source()
    finally:
        f.unlink()
    assert any("tkinter" in p for p in problems) and not any("torch" in p for p in problems)
