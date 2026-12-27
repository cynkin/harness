"""A release build is the public edition, or it fails (packaging/check_edition.py, docs/app-build.md)."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packaging"))
import check_edition  # noqa: E402

from cuse import bot_checks  # noqa: E402


@pytest.mark.parametrize("text, edition", [
    ("AVAILABLE = False\n", "public"),
    ("AVAILABLE = True\n", "private"),
    ('AVAILABLE = False\nPROMPT = "x"\n', "private"),           # switched off is not taken out
    ("", "private"),
])
def test_the_source_s_edition(tmp_path, text, edition):
    (tmp_path / "cuse").mkdir()
    (tmp_path / "cuse/bot_checks.py").write_text(text, encoding="utf-8")
    assert check_edition.of_source(tmp_path) == edition


def test_the_server_says_the_edition_it_was_built_from():
    said = subprocess.run([sys.executable, str(ROOT / "packaging/server_entry.py"), "--edition"], capture_output=True,
                          text=True, timeout=60, cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}).stdout.strip()
    assert said == check_edition.of_source() == ("private" if bot_checks.AVAILABLE else "public")


@pytest.mark.parametrize("code, edition", [
    ("print('public')", "public"), ("print('private')", "private"),
    ("raise SystemExit(2)", "unknown"), ("print('public'); raise SystemExit(1)", "unknown"), ("pass", "unknown")])
def test_a_build_that_does_not_plainly_say_public_fails(code, edition):
    assert check_edition.of_build([sys.executable, "-c", code]) == edition


def test_the_release_build_checks_the_source_first_and_the_server_after():
    text = (ROOT / "desktop/build.ps1").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    source, build, built, shell = (text.index(s) for s in (
        "& $py $edition\n", 'build_server_nuitka.ps1")', "& $py $edition (Join-Path $root", 'tauri.cmd") build'))
    assert source < build < built < shell
    assert 'build.ps1") -Release' in (ROOT / "scripts/release.ps1").read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "nt", reason="the release is built on Windows")
def test_the_compiled_server_is_moved_in_a_fresh_clone(tmp_path):
    """A fresh clone has no dist folder: the move failed, and the build went on without the server."""
    text = (ROOT / "packaging" / "build_server_nuitka.ps1").read_text(encoding="utf-8-sig")
    moving = re.search(r"^if \(Test-Path \$out\).*?(?=^# The minified UI)", text, re.S | re.M).group(0)
    (tmp_path / "work" / "server_entry.dist").mkdir(parents=True)
    (tmp_path / "work" / "server_entry.dist" / "cuse-server.exe").write_text("x")
    head = f"$work = '{tmp_path / 'work'}'; $out = '{tmp_path / 'dist' / 'cuse-server-release'}'\n"
    r = subprocess.run(["powershell", "-NoProfile", "-Command", head + moving], capture_output=True, text=True, timeout=60)
    assert (tmp_path / "dist" / "cuse-server-release" / "cuse-server.exe").is_file(), r.stderr
    r = subprocess.run(["powershell", "-NoProfile", "-Command", head + moving], capture_output=True, text=True, timeout=60)
    assert r.returncode != 0                     # nothing compiled to move: the build stops there
