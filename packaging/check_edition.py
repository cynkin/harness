"""A release is the public edition of cuse: the one whose bot checks always go to the person.

    python packaging/check_edition.py                      the source tree this file is in
    python packaging/check_edition.py <cuse-server.exe>    a built server (its --edition flag)

desktop/build.ps1 -Release runs both, before and after the server build; anything but a plain
"public" fails the build. The public source is the repository cynkin/harness (docs/app-build.md).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def of_source(root: Path = ROOT) -> str:
    """"public" or "private", from cuse/bot_checks.py as it is in `root`."""
    names: dict = {}
    exec(compile((root / "cuse" / "bot_checks.py").read_text(encoding="utf-8"), "bot_checks", "exec"), names)
    return "public" if names.get("AVAILABLE") is False and "PROMPT" not in names else "private"


def of_build(command: list[str]) -> str:
    """What a built server says; a build from before the flag, or one that hangs, is "unknown"."""
    try:
        r = subprocess.run([*command, "--edition"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    said = r.stdout.strip()
    return said if r.returncode == 0 and said in ("public", "private") else "unknown"


def main(argv: list[str]) -> int:
    edition = of_build(argv[:1]) if argv else of_source()
    print(f"edition: {edition}")
    if edition == "public":
        return 0
    print("CHECK FAILED: a release is built from the public source, a clone of cynkin/harness (docs/app-build.md).")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
