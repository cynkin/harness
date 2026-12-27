"""Check a cuse-cli wheel for source that must not ship (docs/designs/packages.md, section 2).

    python packaging/check_wheel.py dist/cuse_cli-0.1.1-py3-none-win_amd64.whl

Fails (exit 1) on: any .py other than the launcher cuse_cli/__init__.py (a comment-only package
marker inside bin/site-packages, no code, is let through); any .pyc of cuse or agent; anything under
a docs/ or tests/ folder of ours; a RECORD that does not match the files; a wheel over 100 MB
(PyPI's default limit). Prints the size either way."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import sys
import zipfile
from pathlib import Path

LIMIT = 100 * 1024 * 1024
LAUNCHER = "cuse_cli/__init__.py"
SITE = "cuse_cli/bin/site-packages/"
OWN = ("cuse", "agent", "cuse_keys")


def _comment_only(data: bytes) -> bool:
    return all(not ln.strip() or ln.strip().startswith(b"#") for ln in data.splitlines())


def problems(wheel: Path) -> list[str]:
    out: list[str] = []
    with zipfile.ZipFile(wheel) as z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        for n in names:
            low = n.lower()
            parts = n.split("/")
            if low.endswith(".py") and n != LAUNCHER:
                if not (n.startswith(SITE) and _comment_only(z.read(n))):
                    out.append(f"source file: {n}")
            elif low.endswith((".pyc", ".pyo")):
                # Third-party bytecode lives in bin/site-packages; nothing else is loose bytecode,
                # and our own packages must not appear there either.
                if not n.startswith(SITE) or n[len(SITE):].split("/")[0] in OWN:
                    out.append(f"bytecode of our code: {n}")
            if any(p in ("docs", "tests") for p in parts[:-1]) and not n.startswith(SITE):
                out.append(f"docs or tests folder: {n}")
        out += _record_problems(z, names)
    size = wheel.stat().st_size
    if size > LIMIT:
        out.append(f"wheel is {size / 1048576:.1f} MB, over PyPI's 100 MB default limit")
    return out


def _record_problems(z: zipfile.ZipFile, names: list[str]) -> list[str]:
    records = [n for n in names if n.count("/") == 1 and n.endswith(".dist-info/RECORD")]
    if len(records) != 1:
        return ["no single *.dist-info/RECORD"]
    out: list[str] = []
    listed: set[str] = set()
    for row in csv.reader(io.StringIO(z.read(records[0]).decode("utf-8"))):
        if not row:
            continue
        path, digest, size = (row + ["", ""])[:3]
        listed.add(path)
        if path == records[0]:
            continue
        if path not in names:
            out.append(f"RECORD lists a missing file: {path}")
            continue
        h = hashlib.sha256()
        n = 0
        with z.open(path) as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
                n += len(chunk)
        want = "sha256=" + base64.urlsafe_b64encode(h.digest()).rstrip(b"=").decode()
        if digest != want or (size and int(size) != n):
            out.append(f"RECORD hash or size wrong: {path}")
    out += [f"not in RECORD: {n}" for n in names if n not in listed]
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    wheel = Path(argv[0])
    found = problems(wheel)
    print(f"{wheel.name}: {wheel.stat().st_size / 1048576:.1f} MB")
    for p in found:
        print("FAIL", p)
    print("wheel check:", "FAILED" if found else "ok (only the launcher is Python)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
