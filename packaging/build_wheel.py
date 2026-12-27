"""Build the cuse-cli wheel by hand from the compiled release folder (docs/designs/packages.md, 2).

    python packaging/build_wheel.py [--release dist/cuse-server-release] [--out dist]

Writes dist/cuse_cli-<version>-py3-none-win_amd64.whl: the launcher cuse_cli/__init__.py, the
compiled folder as cuse_cli/bin/ (cuse-cli.exe is its console-subsystem copy), and the metadata (WHEEL, METADATA, entry_points.txt, RECORD with
sha256 hashes). A plain zip, no setuptools, so no source can slip in. Version and licence come
from pyproject.toml. Run packaging/check_wheel.py on the result."""
from __future__ import annotations

import argparse
import base64
import hashlib
import sys
import time
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_cli_exe  # noqa: E402
NAME = "cuse_cli"
DIST_NAME = "cuse-cli"
TAG = "py3-none-win_amd64"
SUMMARY = "cuse: a general agent harness for a Windows PC (compiled program, command line)"
EPOCH = (1980, 1, 1, 0, 0, 0)


def _digest(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def project() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def metadata(proj: dict, license_file: str | None) -> str:
    lines = ["Metadata-Version: 2.4", f"Name: {DIST_NAME}", f"Version: {proj['version']}", f"Summary: {SUMMARY}"]
    lic = proj.get("license")
    if isinstance(lic, dict):            # the old table form
        lic = lic.get("text") or lic.get("file")
    if lic:
        lines.append(f"License-Expression: {lic}")
    if license_file:
        lines.append(f"License-File: {license_file}")
    lines += ["Requires-Python: >=3.9",
              "Classifier: Operating System :: Microsoft :: Windows",
              "Classifier: Programming Language :: Python :: 3",
              "Classifier: Environment :: Console",
              "Description-Content-Type: text/plain", "", SUMMARY + ".", "",
              "This wheel carries the compiled program for Windows x64; the only Python in it is a launcher.",
              "Command: cuse", ""]
    return "\n".join(lines)


def build(release: Path, out: Path, launcher: Path | None = None, proj: dict | None = None,
          license_path: Path | None = None) -> Path:
    proj = proj or project()
    version = proj["version"]
    launcher = launcher or Path(__file__).resolve().parent / NAME / "__init__.py"
    if not (release / "cuse-server.exe").is_file():
        raise SystemExit(f"{release}\\cuse-server.exe not found: build the release server first")
    if license_path is None:
        files = proj.get("license-files") or []
        license_path = ROOT / files[0] if files and (ROOT / files[0]).is_file() else None
    dist_info = f"{NAME}-{version}.dist-info"
    wheel = out / f"{NAME}-{version}-{TAG}.whl"
    out.mkdir(parents=True, exist_ok=True)
    record: list[tuple[str, str, int]] = []

    def put(z: zipfile.ZipFile, arc: str, data: bytes | Path, mtime: float | None = None) -> None:
        t = time.localtime(mtime)[:6] if mtime and mtime > 315532800 else EPOCH
        info = zipfile.ZipInfo(arc, t)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        h = hashlib.sha256()
        n = 0
        with z.open(info, "w", force_zip64=True) as dst:
            if isinstance(data, Path):
                with data.open("rb") as src:
                    for chunk in iter(lambda: src.read(1 << 20), b""):
                        h.update(chunk)
                        n += len(chunk)
                        dst.write(chunk)
            else:
                h.update(data)
                n = len(data)
                dst.write(data)
        record.append((arc, "sha256=" + base64.urlsafe_b64encode(h.digest()).rstrip(b"=").decode(), n))

    tmp = wheel.with_suffix(".whl.part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        put(z, f"{NAME}/__init__.py", launcher)
        for f in sorted(p for p in release.rglob("*") if p.is_file()):
            if f.relative_to(release).as_posix() == "VERSION":
                continue                                # written below, from this wheel's version
            put(z, f"{NAME}/bin/" + f.relative_to(release).as_posix(), f, f.stat().st_mtime)
        put(z, f"{NAME}/bin/VERSION", version.encode("ascii"))   # the update check reads it (update_notice.py)
        if not (release / "cuse-cli.exe").is_file():     # an older build: make the console copy here
            put(z, f"{NAME}/bin/cuse-cli.exe", make_cli_exe.console_copy((release / "cuse-server.exe").read_bytes()))
        license_arc = None
        if license_path:
            license_arc = f"licenses/{license_path.name}"
            put(z, f"{dist_info}/{license_arc}", license_path)
        put(z, f"{dist_info}/METADATA", metadata(proj, license_arc).encode("utf-8"))
        put(z, f"{dist_info}/WHEEL", ("Wheel-Version: 1.0\nGenerator: cuse packaging/build_wheel.py\n"
                                       f"Root-Is-Purelib: false\nTag: {TAG}\n").encode())
        put(z, f"{dist_info}/entry_points.txt", f"[console_scripts]\ncuse = {NAME}:main\n".encode())
        rows = "".join(f"{_q(p)},{h},{n}\n" for p, h, n in record) + f"{dist_info}/RECORD,,\n"
        info = zipfile.ZipInfo(f"{dist_info}/RECORD", EPOCH)
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, rows.encode("utf-8"))
    tmp.replace(wheel)
    return wheel


def _q(path: str) -> str:
    """RECORD is CSV: quote a path with a comma or a quote."""
    return '"' + path.replace('"', '""') + '"' if any(c in path for c in ',"\n') else path


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--release", default=str(ROOT / "dist" / "cuse-server-release"))
    ap.add_argument("--out", default=str(ROOT / "dist"))
    a = ap.parse_args(argv)
    wheel = build(Path(a.release), Path(a.out))
    print(f"{wheel}  {wheel.stat().st_size / 1048576:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
