"""The version is written in several files; the build takes pyproject.toml's (desktop/build.ps1), and the others say the same."""
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "desktop/src-tauri"


def toml(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def test_every_place_carries_the_same_version():
    lock = {p["name"]: p["version"] for p in toml(SHELL / "Cargo.lock")["package"]}
    changes = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    places = {
        "pyproject.toml": toml(ROOT / "pyproject.toml")["project"]["version"],
        "tauri.conf.json": json.loads((SHELL / "tauri.conf.json").read_text(encoding="utf-8"))["version"],
        "Cargo.toml": toml(SHELL / "Cargo.toml")["package"]["version"],
        "Cargo.lock": lock["cuse"],
        "CHANGELOG.md, newest": re.search(r"^## (\d+\.\d+\.\d+)", changes, re.M).group(1),
    }
    assert len(set(places.values())) == 1, places


def test_the_build_and_the_release_take_pyproject_s():
    for script in ("desktop/build.ps1", "scripts/release.ps1"):
        assert "pyproject.toml" in (ROOT / script).read_text(encoding="utf-8")
