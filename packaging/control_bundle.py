"""The control program in cuse's build (internal notes, phase 8).

    python packaging/control_bundle.py pin <folder>       after control's scripts/bundle.ps1: this cuse carries exactly that one
    python packaging/control_bundle.py put <server>       the build: <server>/control, or a stop when it is not the pinned one

`pin` writes cuse/control_pin.py, which is committed, and copies the folder to packaging/control, which is not (control's source
is private and the folder is about 150 MB). `put` takes it from there. Without a pin the build carries no control."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from cuse.control_program import MANIFEST, files_of  # noqa: E402

KEPT = ROOT / "packaging" / "control"
PIN = ROOT / "cuse" / "control_pin.py"
NEEDED = ("controld.exe", "control-worker.exe")


def _pinned(pin_file: Path) -> str:
    return re.search(r'^MANIFEST_SHA256 = "([0-9a-f]*)"$', pin_file.read_text(encoding="utf-8"), re.M).group(1)


def _copy(source: Path, target: Path) -> None:
    """`target` becomes a copy; what is there is removed only when it is an earlier one."""
    if target.exists():
        if any(target.iterdir()) and not (target / MANIFEST).is_file():
            raise SystemExit(f"{target} is not a control folder: not touched")
        shutil.rmtree(target)
    shutil.copytree(source, target)


def pin(folder: Path, pin_file: Path = PIN) -> str:
    text = (folder / MANIFEST).read_bytes()
    about, digest = json.loads(text), hashlib.sha256(text).hexdigest()
    if about["dirty"]:
        raise SystemExit("it was made from work that is not committed")
    if missing := [n for n in NEEDED if n not in about["files"]]:
        raise SystemExit(f"it lacks {', '.join(missing)}")
    if files_of(folder, digest) is None:
        raise SystemExit(f"{folder} does not hold exactly the files of its list")
    now = pin_file.read_text(encoding="utf-8")
    for name, value in (("COMMIT", about["commit"]), ("CONTRACT", about["contract"]), ("MANIFEST_SHA256", digest)):
        if not re.fullmatch(r"[\w.-]+", value):
            raise SystemExit(f"{name} is not a plain word: {value!r}")
        now = re.sub(rf'^{name} = "[^"]*"$', f'{name} = "{value}"', now, flags=re.M)
    pin_file.write_text(now, encoding="utf-8", newline="\n")
    return digest


def put(folder: Path, server: Path, pin_file: Path = PIN) -> bool:
    digest = _pinned(pin_file)
    if not digest:
        print("control: no pin, so this build carries none")
        return False
    if files_of(folder, digest) is None:
        raise SystemExit(f"control: {folder} is not the pinned one ({digest[:12]}); make it with control's scripts/bundle.ps1 and pin it")
    _copy(folder, server / "control")
    if files_of(server / "control", digest) is None:
        raise SystemExit("control: the copy in the build differs")
    print(f"control: in {server / 'control'}")
    return True


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("pin", "put"):
        raise SystemExit(__doc__)
    if argv[0] == "pin":
        folder = Path(argv[1]).resolve()
        digest = pin(folder)
        if folder != KEPT:
            _copy(folder, KEPT)
        print(f"pinned {digest}")
    else:
        put(KEPT, Path(argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
