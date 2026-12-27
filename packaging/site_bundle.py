"""Third-party packages for the release build, shipped as bytecode beside the compiled binary.

Nuitka compiles only cuse/ and agent/ (the code to keep private); the libraries they use go into
<build>/site-packages as .pyc, which packaging/server_entry.py puts on sys.path at start.

    python packaging/site_bundle.py args            # Nuitka options, one per line
    python packaging/site_bundle.py copy <folder>   # fill <folder>/site-packages

What is needed comes from a real import: the server, cuse.loop, every tool module and the
libraries imported inside functions (server_entry.LAZY). Their distributions are copied whole,
with what those distributions require (closure over Requires-Dist, extras left out)."""
import compileall
import importlib
import importlib.metadata as md
import re
import shutil
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packaging"))
from server_entry import NOT_SHIPPED  # noqa: E402
OWN = {"cuse", "agent", "cuse_keys"}
SKIP_DISTS = {"cuse", "setuptools", "pip", "wheel", "nuitka", "ordered-set", "zstandard", "pyinstaller",
              "pyinstaller-hooks-contrib", "pywebview", *NOT_SHIPPED}
# Never needed at run time: tests, demos, pywin32's help file and its Pythonwin IDE, type stubs.
DROP_DIRS = {"test", "tests", "demos", "pythonwin"}
DROP_SUFFIXES = {".chm", ".pyi", ".exe"}
SITE = Path(sysconfig.get_paths()["purelib"]).resolve()
STDLIB = Path(sysconfig.get_paths()["stdlib"]).resolve()


def load_everything() -> None:
    from server_entry import LAZY
    import cuse.app.server  # noqa: F401
    import cuse.loop  # noqa: F401
    import cuse.cli  # noqa: F401      # `cuse-server.exe cli`: the terminal interface (rich, prompt_toolkit)
    import cuse.tui.app  # noqa: F401
    from cuse.tools import registry
    registry.load()
    for name in LAZY:
        importlib.import_module(name)


def where(mod) -> Path | None:
    f = getattr(mod, "__file__", None)
    return Path(f).resolve() if f else None


def third_party_tops() -> set[str]:
    """Top-level names that live in site-packages (listed, plus loaded ones from .pth paths)."""
    tops = set()
    for p in SITE.iterdir():
        name = p.name.split(".")[0] if p.is_file() else p.name
        if p.is_dir() and (p.name.endswith((".dist-info", ".egg-info")) or p.name == "__pycache__"):
            continue
        if p.is_file() and p.suffix not in (".py", ".pyd"):
            continue
        if name.isidentifier():
            tops.add(name)
    for name, mod in list(sys.modules.items()):
        f = where(mod)
        if f and SITE in f.parents:
            tops.add(name.split(".")[0])
    return tops - OWN


def stdlib_loaded() -> tuple[set[str], set[str]]:
    """(packages, modules) of the standard library the loaded code uses."""
    pkgs, mods = set(), set()
    for name, mod in list(sys.modules.items()):
        f = where(mod)
        if f is None or SITE in f.parents or STDLIB not in f.parents or name.startswith("_distutils"):
            continue
        top = name.split(".")[0]
        if hasattr(sys.modules.get(top), "__path__"):
            pkgs.add(top)
        else:
            mods.add(name)
    return pkgs, mods


def needed_dists() -> set[str]:
    owners = md.packages_distributions()
    roots, unowned = set(), set()
    for name, mod in list(sys.modules.items()):
        f = where(mod)
        if f and SITE in f.parents:
            top = name.split(".")[0]
            roots.update(owners.get(top, []))
            if not owners.get(top):     # pywin32 modules on .pth paths (win32api, pywintypes ...)
                owner = _owner_of_file(f)
                if owner:
                    roots.add(owner)
                elif top not in OWN:
                    unowned.add(top)
    if unowned:                         # a broken install (dist-info without METADATA/RECORD) would ship without it
        sys.exit(f"site_bundle: loaded but owned by no installed distribution (reinstall them): {sorted(unowned)}")
    seen, todo = set(), [d for d in roots]
    while todo:
        d = norm(todo.pop())
        if d in seen or d in SKIP_DISTS:
            continue
        try:
            dist = md.distribution(d)
        except md.PackageNotFoundError:
            continue
        seen.add(d)
        for req in dist.requires or []:
            if "extra ==" in req:
                continue
            if ";" in req and not _marker_ok(req.split(";", 1)[1]):
                continue
            todo.append(re.split(r"[\s<>=!~\[;(]", req, maxsplit=1)[0])
    return seen


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _marker_ok(marker: str) -> bool:
    try:
        from packaging.markers import Marker
        return Marker(marker).evaluate({"extra": ""})
    except Exception:  # noqa: BLE001 - no packaging: keep the requirement
        return True


_file_owner: dict[Path, str] = {}


def _owner_of_file(f: Path) -> str | None:
    if not _file_owner:
        for dist in md.distributions():
            for rel in dist.files or []:
                _file_owner[Path(dist.locate_file(rel)).resolve()] = dist.metadata["Name"]
    return _file_owner.get(f)


def copy(folder: Path) -> None:
    out = folder / "site-packages"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for d in sorted(needed_dists()):
        dist = md.distribution(d)
        for rel in dist.files or []:
            src = Path(dist.locate_file(rel)).resolve()
            if SITE not in src.parents or "__pycache__" in src.parts or not src.is_file():
                continue
            rel_parts = {p.lower() for p in src.relative_to(SITE).parts[:-1]}
            if rel_parts & DROP_DIRS or src.suffix.lower() in DROP_SUFFIXES:
                continue
            dst = out / src.relative_to(SITE)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    compileall.compile_dir(out, quiet=1, legacy=True, workers=0)
    for py in out.rglob("*.py"):
        if py.with_suffix(".pyc").exists():
            py.unlink()
    for cache in list(out.rglob("__pycache__")):
        shutil.rmtree(cache, ignore_errors=True)
    # Stable-ABI extensions (cryptography's _rust, psutil) link python3.dll, which Nuitka's
    # folder lacks (it ships python3XX.dll only).
    shutil.copy2(Path(sys.base_prefix) / "python3.dll", folder / "python3.dll")
    for own in OWN:
        assert not (out / own).exists(), f"{own} must not ship as source"


def main(argv: list[str]) -> int:
    load_everything()
    if argv[0] == "args":
        for t in sorted(third_party_tops()):
            print(f"--nofollow-import-to={t}")
        pkgs, mods = stdlib_loaded()
        for p in sorted(pkgs):
            print(f"--include-package={p}")
        for m in sorted(mods):
            if m.split(".")[0] not in pkgs:
                print(f"--include-module={m}")
        return 0
    if argv[0] == "copy":
        copy(Path(argv[1]))
        print("\n".join(sorted(needed_dists())))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
