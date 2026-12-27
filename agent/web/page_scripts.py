"""The page scripts control runs, the same to the byte as cuse's own (unified control, phase 6).

control is built with a copy (src/Control.Web/Scripts/cuse-page.json) and says its hash with every page it opens. cuse
drives a page through control only when that hash is `digest()`: the ids, the guards and what counts as covered come
from these scripts, so two versions of them must never work on one page.

    python -m agent.web.page_scripts <control's checkout>     write the copy, after changing SCRIPTS or observe.js
"""
import hashlib
import json
import sys
from pathlib import Path

from .page import AIM, POINTER, SCRIPTS

PLACE = Path("src") / "Control.Web" / "Scripts" / "cuse-page.json"


def content() -> bytes:
    """One line, so that no checkout can change its line ends."""
    return json.dumps({"aim": AIM, "pointer": POINTER, "scripts": SCRIPTS}, sort_keys=True).encode("ascii")


def digest() -> str:
    return hashlib.sha256(content()).hexdigest()


if __name__ == "__main__":
    place = Path(sys.argv[1]) / PLACE
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_bytes(content())
    print(f"wrote {place} {digest()}")
