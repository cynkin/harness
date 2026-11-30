"""The pip/uv wheel and the winget manifests (docs/designs/packages.md): the launcher, the wheel's
structure, the checker and the manifest writer. No real build is needed; a tiny fake release folder."""
import base64
import csv
import hashlib
import importlib.util
import io
import sys
import zipfile
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2] / "packaging"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


build_wheel = _load("pk_build_wheel", PKG / "build_wheel.py")
check_wheel = _load("pk_check_wheel", PKG / "check_wheel.py")
manifests = _load("pk_make_manifests", PKG / "winget" / "make_manifests.py")
launcher = _load("pk_cuse_cli", PKG / "cuse_cli" / "__init__.py")

make_cli_exe = _load("pk_make_cli_exe", PKG / "make_cli_exe.py")


def fake_pe(subsystem=2):
    """The smallest thing that parses as a PE header: MZ, e_lfanew=0x80, PE00, COFF, optional header."""
    import struct
    b = bytearray(0x200)
    b[0:2] = b"MZ"
    struct.pack_into("<I", b, 0x3C, 0x80)
    b[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", b, 0x80 + 4 + 20 + 68, subsystem)
    return bytes(b)


PROJ = {"name": "cuse", "version": "9.8.7", "license": "MIT", "license-files": []}


@pytest.fixture
def release(tmp_path):
    r = tmp_path / "rel"
    (r / "cuse" / "app" / "ui").mkdir(parents=True)
    (r / "site-packages" / "pkg").mkdir(parents=True)
    (r / "cuse-server.exe").write_bytes(fake_pe(2))
    (r / "python314.dll").write_bytes(b"dll")
    (r / "cuse" / "app" / "ui" / "app.min.js").write_text("var a=1")
    (r / "site-packages" / "pkg" / "mod.pyc").write_bytes(b"\x00\x00pyc")
    (r / "site-packages" / "pkg" / "__init__.py").write_text("# package marker\n")
    return r


def _wheel(tmp_path, release):
    return build_wheel.build(release, tmp_path / "out", proj=PROJ, license_path=None)


# ---- the launcher -------------------------------------------------------------------------------

def test_launcher_passes_args_and_exit_code(tmp_path):
    fake = tmp_path / "fake.cmd"
    fake.write_text('@echo off\r\necho %* > "%~dp0seen.txt"\r\nexit /b 7\r\n')
    code = launcher.run(str(fake), ["doctor", "--x", "a b"])
    assert code == 7
    assert (tmp_path / "seen.txt").read_text().strip() == 'cli doctor --x "a b"'


def test_launcher_restores_sigint_and_ignores_it_meanwhile(tmp_path, monkeypatch):
    import signal
    seen = []
    real = signal.signal

    def spy(sig, handler):
        seen.append((sig, handler))
        return real(sig, handler)
    monkeypatch.setattr(launcher.signal, "signal", spy)
    monkeypatch.setattr(launcher.subprocess, "call", lambda argv: (seen.append(("call", argv)), 3)[1])
    assert launcher.run("x.exe", ["a"]) == 3
    assert seen[0] == (signal.SIGINT, signal.SIG_IGN)
    assert seen[1] == ("call", ["x.exe", "cli", "a"])
    assert seen[2][0] == signal.SIGINT and seen[2][1] is not signal.SIG_IGN


def test_launcher_main_uses_the_package_relative_exe(monkeypatch, tmp_path):
    exe = tmp_path / "bin" / "cuse-cli.exe"
    monkeypatch.setattr(launcher, "_HERE", str(tmp_path))
    assert launcher.exe_path() == str(exe)
    monkeypatch.setattr(sys, "argv", ["cuse", "sessions"])
    assert launcher.main() == 1                       # missing: a message, exit 1
    exe.parent.mkdir()
    exe.write_bytes(b"x")
    got = []
    monkeypatch.setattr(launcher, "run", lambda e, a: got.append((e, a)) or 0)
    assert launcher.main() == 0 and got == [(str(exe), ["sessions"])]


# ---- the wheel ----------------------------------------------------------------------------------

def test_wheel_structure_and_record(tmp_path, release):
    whl = _wheel(tmp_path, release)
    assert whl.name == "cuse_cli-9.8.7-py3-none-win_amd64.whl"
    z = zipfile.ZipFile(whl)
    names = z.namelist()
    di = "cuse_cli-9.8.7.dist-info/"
    assert "cuse_cli/__init__.py" in names and "cuse_cli/bin/cuse-cli.exe" in names and "cuse_cli/bin/cuse-server.exe" in names
    assert "cuse_cli/bin/cuse/app/ui/app.min.js" in names
    meta = z.read(di + "METADATA").decode()
    assert "Name: cuse-cli" in meta and "Version: 9.8.7" in meta
    assert "Requires-Python: >=3.9" in meta and "License-Expression: MIT" in meta
    assert "Requires-Dist" not in meta
    wheel = z.read(di + "WHEEL").decode()
    assert "Tag: py3-none-win_amd64" in wheel and "Root-Is-Purelib: false" in wheel
    assert z.read(di + "entry_points.txt").decode() == "[console_scripts]\ncuse = cuse_cli:main\n"
    rows = {r[0]: r for r in csv.reader(io.StringIO(z.read(di + "RECORD").decode())) if r}
    assert set(rows) == set(names)
    assert rows[di + "RECORD"][1:] == ["", ""]
    for n in names:
        if n.endswith("RECORD"):
            continue
        data = z.read(n)
        want = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        assert rows[n][1] == want and int(rows[n][2]) == len(data), n


def test_launcher_in_wheel_is_the_packaging_file(tmp_path, release):
    z = zipfile.ZipFile(_wheel(tmp_path, release))
    assert z.read("cuse_cli/__init__.py") == (PKG / "cuse_cli" / "__init__.py").read_bytes()


def test_license_file_is_carried_when_given(tmp_path, release):
    lic = tmp_path / "LICENSE"
    lic.write_text("terms")
    whl = build_wheel.build(release, tmp_path / "o2", proj=PROJ, license_path=lic)
    z = zipfile.ZipFile(whl)
    assert z.read("cuse_cli-9.8.7.dist-info/licenses/LICENSE") == b"terms"
    assert "License-File: licenses/LICENSE" in z.read("cuse_cli-9.8.7.dist-info/METADATA").decode()


def test_build_needs_the_exe(tmp_path):
    with pytest.raises(SystemExit):
        build_wheel.build(tmp_path, tmp_path / "o", proj=PROJ)


def test_console_copy_changes_only_the_subsystem():
    gui = fake_pe(2)
    con = make_cli_exe.console_copy(gui)
    assert len(con) == len(gui)
    diff = [i for i, (a, b) in enumerate(zip(gui, con)) if a != b]
    assert diff == [0x80 + 4 + 20 + 68] and con[diff[0]] == 3
    assert make_cli_exe.console_copy(con) == con
    with pytest.raises(ValueError):
        make_cli_exe.console_copy(b"not a program")


def test_wheel_makes_the_console_exe_when_the_build_has_none(tmp_path, release):
    z = zipfile.ZipFile(_wheel(tmp_path, release))
    assert z.read("cuse_cli/bin/cuse-cli.exe") == make_cli_exe.console_copy(fake_pe(2))
    (release / "cuse-cli.exe").write_bytes(b"built one")
    z = zipfile.ZipFile(build_wheel.build(release, tmp_path / "o3", proj=PROJ, license_path=None))
    assert z.read("cuse_cli/bin/cuse-cli.exe") == b"built one"


# ---- the checker --------------------------------------------------------------------------------

def test_check_passes_a_clean_wheel(tmp_path, release):
    assert check_wheel.problems(_wheel(tmp_path, release)) == []


@pytest.mark.parametrize("rel,content,fragment", [
    ("cuse/loop.py", "x = 1", "source file"),
    ("agent/x.py", "x = 1", "source file"),
    ("site-packages/pkg/code.py", "import os", "source file"),
    ("cuse/loop.pyc", "b", "bytecode"),
    ("site-packages/cuse/loop.pyc", "b", "bytecode"),
    ("docs/design.md", "d", "docs or tests"),
    ("tests/test_x.txt", "t", "docs or tests"),
])
def test_check_catches_leaks(tmp_path, release, rel, content, fragment):
    p = release / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    found = check_wheel.problems(_wheel(tmp_path, release))
    assert any(fragment in f for f in found), found


def test_check_catches_a_bad_record(tmp_path, release):
    whl = _wheel(tmp_path, release)
    bad = tmp_path / "bad.whl"
    with zipfile.ZipFile(whl) as zin, zipfile.ZipFile(bad, "w") as zout:
        for i in zin.infolist():
            data = zin.read(i.filename)
            if i.filename == "cuse_cli/bin/python314.dll":
                data = b"tampered"
            zout.writestr(i, data)
    assert any("RECORD hash" in f for f in check_wheel.problems(bad))


def test_check_reports_size_over_the_limit(tmp_path, release, monkeypatch):
    monkeypatch.setattr(check_wheel, "LIMIT", 10)
    assert any("100 MB" in f for f in check_wheel.problems(_wheel(tmp_path, release)))


# ---- winget manifests ---------------------------------------------------------------------------

def test_manifest_fields(tmp_path):
    inst = tmp_path / "cuse_9.8.7_x64-setup.exe"
    inst.write_bytes(b"installer bytes")
    url = "https://updates.cynkin.in/cuse/cuse_9.8.7_x64-setup.exe"
    folder = manifests.write(inst, url, "9.8.7", tmp_path / "w", scope="machine", release_date="2026-12-01")
    assert folder == tmp_path / "w" / "9.8.7"
    assert sorted(p.name for p in folder.iterdir()) == ["Cynkin.Cuse.installer.yaml", "Cynkin.Cuse.locale.en-US.yaml", "Cynkin.Cuse.yaml"]
    digest = hashlib.sha256(b"installer bytes").hexdigest().upper()
    installer = (folder / "Cynkin.Cuse.installer.yaml").read_text()
    for want in ("PackageIdentifier: Cynkin.Cuse", 'PackageVersion: "9.8.7"', "InstallerType: nullsoft",
                 "Scope: machine", "Silent: /S", "SilentWithProgress: /S", "Commands:\n- cuse",
                 f"InstallerUrl: {url}", f"InstallerSha256: {digest}", "Architecture: x64",
                 "ManifestType: installer", "ManifestVersion: 1.9.0", "ReleaseDate: 2026-12-01"):
        assert want in installer, want
    ver = (folder / "Cynkin.Cuse.yaml").read_text()
    assert "ManifestType: version" in ver and "DefaultLocale: en-US" in ver and "ManifestVersion: 1.9.0" in ver
    loc = (folder / "Cynkin.Cuse.locale.en-US.yaml").read_text()
    assert "PackageLocale: en-US" in loc and "PackageName: cuse" in loc and "Publisher: Cynkin" in loc
    assert "ManifestType: defaultLocale" in loc and "License: MIT" in loc and "Moniker: cuse" in loc


def test_manifest_refuses_http_and_missing_file(tmp_path):
    f = tmp_path / "a.exe"
    f.write_bytes(b"x")
    with pytest.raises(SystemExit):
        manifests.write(f, "http://example.com/a.exe", "1.0.0", tmp_path)
    with pytest.raises(SystemExit):
        manifests.write(tmp_path / "none.exe", "https://example.com/a.exe", "1.0.0", tmp_path)
