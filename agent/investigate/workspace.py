"""The one folder an investigation writes to.

Everything outside it is read, never written: this module is the only place in
agent/investigate that opens a file for writing, and it refuses any path that
resolves outside its own root (docs/designs/investigator.md).
"""
import json
import os
import time
from pathlib import Path

from .. import config


class OutsideWorkspace(PermissionError):
    """A write was asked for outside the investigation's folder."""


class Workspace:
    def __init__(self, root=None):
        base = Path(root or config.INVESTIGATIONS)
        self.root = (base / time.strftime("%Y%m%d-%H%M%S")).resolve()
        n = 1
        while self.root.exists():               # two in one second: never reuse one
            n += 1
            self.root = (base / f"{time.strftime('%Y%m%d-%H%M%S')}-{n}").resolve()
        for part in ("evidence", "requests", "responses"):
            (self.root / part).mkdir(parents=True)

    def path(self, *parts):
        """The path of `parts` inside the workspace; OutsideWorkspace if it is not."""
        target = self.root.joinpath(*parts).resolve()
        if os.path.commonpath([target, self.root]) != str(self.root):
            raise OutsideWorkspace(f"{target} is outside {self.root}")
        return target

    def write(self, data, *parts):
        """Write `data` (str, bytes, or anything JSON can hold) at `parts`. Returns the path."""
        target = self.path(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            target.write_bytes(data)
        elif isinstance(data, str):
            target.write_text(data, encoding="utf-8")
        else:
            target.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        return target

    def save_image(self, image, *parts):
        """A PIL image saved as PNG at `parts`. Returns the path."""
        target = self.path(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        n = 1
        while target.exists():                  # a second picture of the same thing
            n += 1
            target = self.path(*parts[:-1], f"{Path(parts[-1]).stem}_{n}.png")
        image.save(target, "PNG")
        return target
