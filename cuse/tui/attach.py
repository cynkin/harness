"""Files and pictures in the terminal (docs/designs/multimodal.md, section 6): the terminal attaches
what the app's paperclip does, and the request carries the same "Attached: a, b" line, so a
seeing driver gets the images, and audio or documents turn the media tools on.

- `/attach <path> ...` and `@path` in a message: a file outside the working folder is copied into
  <working folder>/attachments/, as the app saves an upload; a file inside it is named as it is.
- `/paste`: the clipboard's picture is saved as a PNG there; files copied in Explorer are attached.
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from ..driver_images import ATTACHED

MENTION = re.compile(r"(?:^|\s)@(\"[^\"]+\"|'[^']+'|\S+)")


def _unique(folder: Path, name: str) -> Path:
    name = re.sub(r"[^A-Za-z0-9._ ()-]", "_", name).strip(" .") or "file"
    target, n = folder / name, 1
    while target.exists():
        stem, dot, ext = name.rpartition(".")
        target = folder / (f"{stem} ({n}).{ext}" if dot else f"{name} ({n})")
        n += 1
    return target


def _rel(path: Path, workdir: Path) -> str:
    return path.resolve().relative_to(workdir.resolve()).as_posix()


def add(path: str | Path, workdir: Path) -> str:
    """Attach the file at `path` (relative to the working folder or absolute): its path as the
    request names it. Raises FileNotFoundError when it is not a file."""
    workdir = Path(workdir)
    p = Path(str(path).strip().strip("\"'")).expanduser()
    p = p if p.is_absolute() else workdir / p
    if not p.is_file():
        raise FileNotFoundError(f"{path} is not a file")
    try:
        return _rel(p, workdir)
    except ValueError:                       # outside the working folder: a copy, as an upload is
        folder = workdir / "attachments"
        folder.mkdir(parents=True, exist_ok=True)
        target = _unique(folder, p.name)
        shutil.copy2(p, target)
        return _rel(target, workdir)


def paste(workdir: Path, grab=None) -> list[str]:
    """The clipboard's picture (saved as a PNG) or copied files, attached. [] when it holds neither."""
    if grab is None:
        from PIL import ImageGrab
        grab = ImageGrab.grabclipboard
    got = grab()
    if got is None:
        return []
    if isinstance(got, list):                # files copied in Explorer
        return [add(f, workdir) for f in got if Path(f).is_file()]
    folder = Path(workdir) / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    target = _unique(folder, time.strftime("pasted-%Y%m%d-%H%M%S.png"))
    got.save(target, "PNG")
    return [_rel(target, Path(workdir))]


def mentions(text: str, workdir: Path) -> list[str]:
    """The files `@path` names in a message that exist, attached."""
    out = []
    for m in MENTION.finditer(text or ""):
        name = m.group(1).strip("\"'").rstrip(".,;:!?)")
        try:
            out.append(add(name, workdir))
        except (FileNotFoundError, OSError):
            continue
    return list(dict.fromkeys(out))


def suffix(text: str, names: list[str]) -> str:
    """The request with its "Attached: ..." line, as the app writes it."""
    names = list(dict.fromkeys(n for n in names if n))
    return f"{text}{ATTACHED}{', '.join(names)}" if names else text
