"""packaging/control_bundle.py: the control program put into cuse's build, exactly as it is pinned (internal notes, phase 8)."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packaging"))
import control_bundle as cb  # noqa: E402

from cuse import control_program  # noqa: E402


def bundle(folder: Path, dirty=False, files=("controld.exe", "control-worker.exe", "x/y.dll")) -> Path:
    listed = {}
    for name in files:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(name.encode())
        listed[name] = hashlib.sha256(name.encode()).hexdigest()
    (folder / control_program.MANIFEST).write_text(json.dumps({"commit": "a" * 40, "dirty": dirty, "contract": "0.72.0", "files": listed}))
    return folder


@pytest.fixture
def pin(tmp_path):
    p = tmp_path / "control_pin.py"
    p.write_text('"""Notes."""\n\nCOMMIT = ""\nCONTRACT = ""\nMANIFEST_SHA256 = ""\n', encoding="utf-8")
    return p


def read(pin: Path) -> dict:
    out = {}
    exec(pin.read_text(encoding="utf-8"), out)
    return out


def test_pinned_and_put_it_is_the_one_that_is_started(tmp_path, pin):
    made = bundle(tmp_path / "made")
    cb.pin(made, pin)
    got = read(pin)
    assert got["COMMIT"] == "a" * 40 and got["CONTRACT"] == "0.72.0" and got["__doc__"] == "Notes."
    server = tmp_path / "server"
    server.mkdir()
    cb.put(made, server, pin)
    assert control_program.files_of(server / "control", got["MANIFEST_SHA256"])


def test_an_older_one_in_the_build_is_replaced(tmp_path, pin):
    made = bundle(tmp_path / "made")
    cb.pin(made, pin)
    old = bundle(tmp_path / "server" / "control", files=("controld.exe", "old.dll"))
    cb.put(made, tmp_path / "server", pin)
    assert not (old / "old.dll").exists() and (old / "x/y.dll").exists()


def test_a_folder_that_is_no_control_is_never_removed(tmp_path, pin):
    made = bundle(tmp_path / "made")
    cb.pin(made, pin)
    other = tmp_path / "server" / "control"
    other.mkdir(parents=True)
    (other / "mine.txt").write_text("x")
    with pytest.raises(SystemExit):
        cb.put(made, tmp_path / "server", pin)
    assert (other / "mine.txt").exists()


def test_one_that_is_not_the_pinned_one_stops_the_build(tmp_path, pin):
    made = bundle(tmp_path / "made")
    cb.pin(made, pin)
    (made / "x/y.dll").write_bytes(b"other")
    with pytest.raises(SystemExit):
        cb.put(made, tmp_path / "server", pin)
    assert not (tmp_path / "server" / "control").exists()


def test_a_pin_without_its_bundle_stops_the_build(tmp_path, pin):
    cb.pin(bundle(tmp_path / "made"), pin)
    with pytest.raises(SystemExit):
        cb.put(tmp_path / "nowhere", tmp_path / "server", pin)


def test_without_a_pin_the_build_carries_none(tmp_path, pin):
    cb.put(bundle(tmp_path / "made"), tmp_path / "server", pin)
    assert not (tmp_path / "server" / "control").exists()


@pytest.mark.parametrize("wrong", [{"dirty": True}, {"files": ("controld.exe",)}])
def test_what_is_not_pinned(tmp_path, pin, wrong):
    """Work that is not committed cannot be built again, and both programs are needed."""
    before = pin.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        cb.pin(bundle(tmp_path / "made", **wrong), pin)
    assert pin.read_text(encoding="utf-8") == before


def test_both_builds_put_it_in_only_when_asked():
    for script in ("build_server.ps1", "build_server_nuitka.ps1"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8-sig")
        assert "[switch]$Control" in text and "if ($Control) {" in text[:text.index("control_bundle.py")], script
    assert (ROOT / "desktop" / "build.ps1").read_text(encoding="utf-8-sig").count("-Control:$Control") == 2


def test_the_installers_stop_only_their_own_control_before_they_replace_it():
    hooks = (ROOT / "desktop/src-tauri/installer-hooks.nsh").read_text(encoding="utf-8")
    assert "NSIS_HOOK_PREINSTALL" in hooks and hooks.count("CuseStopControl") >= 3
    wix = (ROOT / "desktop/src-tauri/wix/uninstall-cleanup.wxs").read_text(encoding="utf-8")
    assert "CuseStopControl" in wix
