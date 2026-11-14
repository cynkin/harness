"""The frozen server's entry: `cuse.app` with --no-window always on (the Tauri shell is the window).

On first run it also copies the bundled skills into the home (%APPDATA%\\cuse\\skills) when the
home has none; existing files are never touched."""
import shutil
import sys
from pathlib import Path


def seed_skills() -> None:
    from cuse.app import store
    bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "defaults" / "skills"
    target = store.home() / "skills"
    if bundled.is_dir() and not target.exists():
        shutil.copytree(bundled, target)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--no-window"]
    try:
        seed_skills()
    except OSError:
        pass
    from cuse.app.__main__ import main
    sys.exit(main(["--no-window", *args]))
