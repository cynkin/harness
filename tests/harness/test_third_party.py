"""What cuse ships of other people's work: nothing under the GPL, and a notice for the rest
(THIRD_PARTY_NOTICES.md, written by packaging/notices.py)."""
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GPL = ("mouseinfo", "pymsgbox")         # pyautogui asks for both and works without them
NOTICES = ROOT / "THIRD_PARTY_NOTICES.md"
WINDOWS = pytest.mark.skipif(os.name != "nt", reason="the release is built on Windows")


def _python(code: str) -> str:
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=ROOT,
                       env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip().splitlines()[-1]


def _listed(heading: str) -> set[str]:
    """The names in the first column of the table under `heading`."""
    part = NOTICES.read_text(encoding="utf-8").split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    return {m.lower() for m in re.findall(r"^\| ([^|]+?) \|", part, re.M)} - {"name"}


@WINDOWS
def test_real_input_works_without_the_gpl_packages():
    said = json.loads(_python(
        "import json, sys\nfrom agent import primitives as p\n"
        "print(json.dumps([[n for n in ('mouseinfo', 'pymsgbox', 'tkinter') if sys.modules.get(n)],"
        " all(callable(getattr(p.pyautogui, n)) for n in ('click', 'moveTo', 'dragTo', 'press', 'hotkey', 'scroll')),"
        " list(p.pyautogui.position()) != []]))"))
    assert said == [[], True, True]


def test_the_fast_build_leaves_the_gpl_packages_out():
    sys.path.insert(0, str(ROOT / "packaging"))
    import check_imports
    assert set(GPL) <= set(check_imports.excludes())


@WINDOWS
def test_the_release_ships_no_gpl_package_and_names_the_rest():
    said = json.loads(_python(
        "import json, sys, importlib.metadata as md\nsys.path.insert(0, 'packaging')\nimport site_bundle as s\n"
        "s.load_everything()\n"
        "print(json.dumps({d: [md.metadata(d).get('License-Expression') or '', *(md.metadata(d).get_all('Classifier') or [])]"
        " for d in s.needed_dists()}))"))
    assert "pyautogui" in said and not set(GPL) & set(said)
    assert not [d for d, words in said.items() if re.search(r"\bA?GPL|General Public License", " ".join(words))]
    listed = {re.sub(r"[-_.]+", "-", n) for n in _listed("Python packages")}
    assert not set(said) - listed, "run packaging/notices.py"


@pytest.mark.parametrize("frozen, there, fails", [(True, True, True), (True, False, False), (False, True, False)])
def test_a_built_server_that_holds_one_fails_its_selftest(monkeypatch, tmp_path, frozen, there, fails):
    sys.path.insert(0, str(ROOT / "packaging"))
    import server_entry
    if there:
        (tmp_path / "gplthing.py").write_text("")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(server_entry, "NOT_SHIPPED", ("gplthing",))
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    monkeypatch.setitem(sys.modules, "gplthing", None)          # as agent/primitives.py leaves it
    assert bool(server_entry.wrongly_shipped()) is fails


def test_every_crate_of_the_window_is_named():
    listed = _listed("Rust crates")
    lock = tomllib.loads((ROOT / "desktop/src-tauri/Cargo.toml").read_text(encoding="utf-8"))
    assert {n for n in lock["dependencies"]} <= listed


@pytest.mark.parametrize("font", sorted(p.relative_to(ROOT).as_posix() for d in ("cuse/app/ui/fonts", "island/fonts")
                                        for p in (ROOT / d).iterdir() if p.suffix in (".woff2", ".ttf")))
def test_each_font_has_its_licence_beside_it(font):
    family = re.match(r"[A-Za-z]+", Path(font).stem).group(0)
    texts = [p.read_text(encoding="utf-8") for p in (ROOT / font).parent.glob("OFL*.txt")]
    mine = [t for t in texts if family.lower() in t.split("\n", 1)[0].replace(" ", "").lower()]
    assert mine and "SIL OPEN FONT LICENSE Version 1.1" in mine[0] and "PERMISSION & CONDITIONS" in mine[0]


def test_the_vendored_scripts_are_named():
    text = NOTICES.read_text(encoding="utf-8")
    for words in ("Kazuhiko Arase", "Paul Miller", "Thomas Pornin", "JetBrains Mono", "Silkscreen", "Mozilla"):
        assert words in text


def test_both_builds_carry_the_notices():
    for script in ("build_server.ps1", "build_server_nuitka.ps1"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8-sig")
        assert re.search(r"Copy-Item .*THIRD_PARTY_NOTICES\.md.*LICENSE", text), script


def test_the_readme_credits_what_cuse_learned_from():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for repo in ("browser-use/browser-use", "browser-use/jev-ultrafast", "awlevin/typesafe-computer-use", "trycua/cua"):
        assert f"https://github.com/{repo}" in text
    assert "THIRD_PARTY_NOTICES.md" in text


def test_a_build_carries_the_island_only_when_asked():
    """The owner, 26 Dec: 0.3.1 goes out without it, a later one with it. It is 132 MB; without it a task runs as before."""
    for script in ("build_server.ps1", "build_server_nuitka.ps1"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8-sig")
        assert "[switch]$Island" in text and re.search(r"^if \(\$Island\) \{ & .*build_island\.ps1.* \}$", text, re.M), script
    assert (ROOT / "desktop/build.ps1").read_text(encoding="utf-8-sig").count("-Island:$Island") == 2
