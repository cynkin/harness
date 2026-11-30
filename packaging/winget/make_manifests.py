"""Write the winget manifests for a cuse installer (docs/designs/packages.md, section 3).

    python packaging/winget/make_manifests.py --installer dist/release/cuse_0.1.1_x64-setup.exe \\
        [--url https://updates.cynkin.in/cuse/cuse_0.1.1_x64-setup.exe] [--version 0.1.1]

Writes packaging/winget/<version>/ with Cynkin.Cuse.yaml (version), Cynkin.Cuse.installer.yaml and
Cynkin.Cuse.locale.en-US.yaml, schema 1.9.0. The SHA-256 is read from the local installer file, so
it is the file that was uploaded. Nothing is uploaded or submitted. `winget validate <folder>` checks
the result; the owner opens the pull request to microsoft/winget-pkgs (docs/releasing.md)."""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
import tomllib
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "1.9.0"
BASE = "https://updates.cynkin.in/cuse"
SCHEMA_URL = "https://aka.ms/winget-manifest.{kind}.{ver}.schema.json"
IDENTIFIER = "Cynkin.Cuse"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def q(value: str) -> str:
    """A YAML scalar: plain when it is safe, double-quoted otherwise."""
    if re.fullmatch(r"[A-Za-z0-9_./:+-][A-Za-z0-9_ ./:+,()-]*", value) and not re.fullmatch(r"[0-9.]+|true|false|null|yes|no", value, re.I) \
            and not value.endswith(" ") and ": " not in value:
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def header(kind: str) -> str:
    return (f"# yaml-language-server: $schema={SCHEMA_URL.format(kind=kind, ver=SCHEMA)}\n"
            "# Created by packaging/winget/make_manifests.py\n\n")


def project() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def write(installer: Path, url: str, version: str, out_root: Path, scope: str = "machine",
          identifier: str = IDENTIFIER, license_name: str = "", release_date: str = "") -> Path:
    if not installer.is_file():
        raise SystemExit(f"installer not found: {installer}")
    if not url.startswith("https://"):
        raise SystemExit(f"installer URL must be https: {url}")
    proj = project()
    license_name = license_name or str(proj.get("license") or "Proprietary")
    release_date = release_date or date.today().isoformat()
    folder = out_root / version
    folder.mkdir(parents=True, exist_ok=True)
    pid = identifier

    (folder / f"{pid}.yaml").write_text(header("version") + (
        f"PackageIdentifier: {pid}\nPackageVersion: {q(version)}\nDefaultLocale: en-US\n"
        f"ManifestType: version\nManifestVersion: {SCHEMA}\n"), encoding="utf-8", newline="\n")

    (folder / f"{pid}.installer.yaml").write_text(header("installer") + (
        f"PackageIdentifier: {pid}\nPackageVersion: {q(version)}\nInstallerLocale: en-US\n"
        f"InstallerType: nullsoft\nScope: {scope}\n"
        "InstallModes:\n- silent\n- silentWithProgress\n"
        "InstallerSwitches:\n  Silent: /S\n  SilentWithProgress: /S\n"
        "Commands:\n- cuse\n"
        f"ReleaseDate: {release_date}\n"
        "Installers:\n"
        f"- Architecture: x64\n  InstallerUrl: {url}\n  InstallerSha256: {sha256(installer)}\n"
        f"ManifestType: installer\nManifestVersion: {SCHEMA}\n"), encoding="utf-8", newline="\n")

    desc = "A general agent harness for a Windows PC: a model drives typed tools (browser, apps, files, shell) behind a policy gate."
    (folder / f"{pid}.locale.en-US.yaml").write_text(header("defaultLocale") + (
        f"PackageIdentifier: {pid}\nPackageVersion: {q(version)}\nPackageLocale: en-US\n"
        f"Publisher: Cynkin\nPackageName: cuse\nLicense: {q(license_name)}\n"
        f"ShortDescription: {q('A general agent harness for a Windows PC')}\n"
        f"Description: {q(desc)}\nMoniker: cuse\n"
        "Tags:\n- agent\n- automation\n- cli\n- ai\n"
        f"ManifestType: defaultLocale\nManifestVersion: {SCHEMA}\n"), encoding="utf-8", newline="\n")
    return folder


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--installer", required=True, help="the local NSIS installer (for the SHA-256)")
    ap.add_argument("--url", help=f"where it is uploaded (default {BASE}/<file name>)")
    ap.add_argument("--version", help="default: pyproject.toml's")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--scope", default="machine", choices=["user", "machine"],
                    help="machine while tauri.conf.json installs per machine")
    ap.add_argument("--identifier", default=IDENTIFIER)
    ap.add_argument("--license", default="")
    a = ap.parse_args(argv)
    installer = Path(a.installer)
    folder = write(installer, a.url or f"{BASE}/{installer.name.replace(' ', '_')}", a.version or project()["version"],
                   Path(a.out), a.scope, a.identifier, a.license)
    print(folder)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
