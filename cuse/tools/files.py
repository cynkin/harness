"""Files: read, write, edit, list, find and search, the way a person at a terminal would.

Paths are taken relative to the run's workdir. `~` is the home folder, and a path that starts
with Desktop, Documents, Downloads, Pictures, Music or Videos goes to where Windows really keeps
that folder (OneDrive moves some of them), unless the workdir has a folder of that name.
"""
from __future__ import annotations

import contextlib
import fnmatch
import functools
import hashlib
import mimetypes
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from .. import limits, platform_paths, replacing, undo
from ..replacing import write_bytes
from ..types import Context, Tool, ToolResult
from .registry import params, register


def _cap(ctx, key: str):
    """The limit `key` for this run (None: no limit), read when used."""
    return limits.get(getattr(ctx, "config", None), key)


def _over(n: int, cap) -> bool:
    return cap is not None and n > cap


SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache"}


def safe(hint: str):
    """Turn any exception from a tool into a one-line failure the model can act on."""
    def wrap(run):
        @functools.wraps(run)
        def guarded(args: dict, ctx: Context) -> ToolResult:
            direct = None
            try:
                if run.__name__ in ("write_file", "edit_file", "move_file"):
                    direct = undo.direct(ctx, run.__name__, args)
                result = run(args, ctx)
            except Exception as e:      # a tool never hands the loop a traceback
                cause = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
                result = ToolResult(f"failed: {cause}. {hint}", ok=False)
            if direct is not None:
                undo.settle(ctx, direct, result)
            return result
        return guarded
    return wrap


# ------------------------------------------------------------------ paths

_known: dict[str, Path] | None = None


def known_folders() -> dict[str, Path]:
    """The person's Desktop, Downloads... where Windows keeps them; looked up once."""
    global _known
    if _known is None:
        try:
            from agent.shell import known_folders as lookup
            _known = lookup()
        except Exception:
            _known = {}
    return _known


def resolve(path: str, ctx: Context) -> Path:
    """An absolute path for what the model wrote."""
    text = (path or "").strip().strip("\"'")
    if not text:
        return platform_paths.resolved(ctx.workdir)
    text = os.path.expandvars(text)
    parts = re.split(r"[\\/]", text, maxsplit=1)
    first, rest = parts[0], parts[1] if len(parts) > 1 else ""
    if first == "~" and rest:
        parts = re.split(r"[\\/]", rest, maxsplit=1)
        first, rest, home = parts[0], parts[1] if len(parts) > 1 else "", True
    else:
        home = False
    known = {k.lower(): v for k, v in known_folders().items()}
    workdir = Path(ctx.workdir)
    if first.lower() in known and (home or not platform_paths.exists(workdir / first)) and not Path(text).is_absolute():
        return platform_paths.resolved(known[first.lower()] / rest) if rest else known[first.lower()]
    p = Path(os.path.expanduser(text))
    return platform_paths.resolved(p if p.is_absolute() else workdir / p)      # a network path: its text (issue 114)


def _there(p: Path) -> bool:
    """Whether `p` exists, for the gate. A folder this account may not look into counts as holding it: the gate then judges the path,
    where an error would hide why it refuses (issue 88)."""
    try:
        return platform_paths.exists(p)
    except PermissionError:
        return True


def file_facts(args: dict, ctx: Context) -> dict:
    p = resolve(args.get("path", ""), ctx)
    return {"path": str(p), "exists": _there(p)}


def _shown(p: Path, ctx: Context) -> str:
    """A path as short as it can be said: relative to the workdir when inside it."""
    try:
        return str(p.relative_to(platform_paths.resolved(ctx.workdir)))
    except ValueError:
        return str(p)


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def _office_text(p: Path) -> str | None:
    from .. import office_text
    return office_text.text(p)


def _binary(head: bytes) -> bool:
    if head.startswith((b"\xff\xfe", b"\xfe\xff", b"\xef\xbb\xbf")):
        return False
    return b"\x00" in head


def _encoding(data: bytes) -> str:
    """UTF-16 with a BOM (PowerShell 5.1's > writes it), UTF-8 with or without one, else ANSI."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "cp1252"


def _decode(data: bytes) -> str:
    return data.decode(_encoding(data), errors="replace")


def _read_marks(ctx: Context) -> set:
    return ctx.state.setdefault("files_read", set())


def _log_counts(ctx: Context) -> tuple[int, int]:
    """(model steps so far, compactions so far) from the session log."""
    try:
        events = ctx.session.events()
    except Exception:
        return 0, 0
    return (sum(1 for e in events if e.get("type") == "assistant"),
            sum(1 for e in events if e.get("type") == "compaction"))


def _seen_before(p: Path, data: bytes, span: tuple, ctx: Context) -> str:
    """O8: the step at which this same range of this unchanged file was read, or "". A compaction
    since then may have stubbed that result, so the file is sent again after one."""
    version = replacing.fingerprint(p, data)
    ctx.state.setdefault("file_versions", {})[str(p)] = version
    stamp = (version["mtime"], version["size"], version["sha256"])
    step, compactions = _log_counts(ctx)
    seen = ctx.state.setdefault("files_seen", {})
    old = seen.get(str(p))
    if old and old["stamp"] == stamp and span in old["ranges"] and old["compactions"] == compactions:
        return str(old["steps"][span])
    if not old or old["stamp"] != stamp or old["compactions"] != compactions:
        old = seen[str(p)] = {"stamp": stamp, "ranges": set(), "steps": {}, "compactions": compactions}
    old["ranges"].add(span)
    old["steps"][span] = step
    return ""


# ------------------------------------------------------------------ read_file

IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")
IMAGE_PROMPT = ("Describe this image for someone who cannot see it: every piece of text in it word for word, "
                "what it shows, the layout, numbers, charts and their values. Plain text.")


def _read_image(p, ctx: Context, question: str = "") -> ToolResult | None:
    """An image (an attachment, a screenshot): the `vision` role describes it, since the driver
    may not see. What comes back is the vision model's reading, marked as such."""
    if not (getattr(ctx.config, "models", None) or {}).get("vision"):
        return ToolResult(f"{p} is an image and no vision model is set ([models] vision), so it cannot be read.",
                          ok=False)
    from PIL import Image, UnidentifiedImageError
    try:
        Image.open(p).close()
    except (UnidentifiedImageError, OSError):
        return None
    try:
        with Image.open(p) as im:
            im.load()
            if max(im.size) > 2000:
                im.thumbnail((2000, 2000))
            from .screen import ask_vision
            text = ask_vision(ctx, im, (question + "\n\n" if question else "") + IMAGE_PROMPT)
    except Exception as e:  # noqa: BLE001
        return ToolResult(f"{p} could not be read as an image: {type(e).__name__}: {e}", ok=False)
    return ToolResult(f"{p} (an image, as the vision model reads it):\n{text.strip() or '(nothing described)'}")


@safe("Check the path with list_dir or find_files.")
def read_file(args: dict, ctx: Context) -> ToolResult:
    p = resolve(args["path"], ctx)
    if not p.exists():
        return ToolResult(f"{p} does not exist. Look for it with find_files or list_dir.", ok=False)
    if p.is_dir():
        return ToolResult(f"{p} is a folder. Use list_dir to see what is in it.", ok=False)
    offset = max(int(args.get("offset") or 0), 1)
    limit = int(args.get("limit") or 0) or _cap(ctx, "files.read_lines") or 10 ** 9
    suffix = p.suffix.lower()
    if suffix in IMAGES:
        got = _read_image(p, ctx, str(args.get("question") or ""))
        if got is not None:                 # None: not a picture after all; read as any file
            return got
    if suffix in (".pdf", ".docx"):
        from agent import files as documents
        text = documents.read(p)
        doc_cap = documents.max_chars()
        if text is None:
            return ToolResult(f"{p} ({_size(p.stat().st_size)}) gave no text: a scanned {suffix} or an "
                              f"unreadable one. Try look on it opened, or shell_run with another reader.",
                              ok=False)
        note = f" (its text as read; the first {doc_cap} characters at most)" if doc_cap else " (its text as read)"
    elif suffix in (".xlsx", ".xlsm", ".pptx") and (office := _office_text(p)) is not None:
        # Cells with their formulas and saved values, or each slide's text (cuse/office_text.py).
        data = p.read_bytes()
        text, note = office or "(no cells or text)", " (its cells as address: =formula -> saved value, or its slides)"
    else:
        data = p.read_bytes()
        if _binary(data[:8192]):
            kind = mimetypes.guess_type(p.name)[0] or "binary data"
            return ToolResult(f"{p} is a binary file ({kind}, {_size(len(data))}), not text. "
                              f"Open it with its program or inspect it with shell_run.", ok=False)
        text, note = _decode(data), ""
    lines = text.splitlines()
    _read_marks(ctx).add(str(p))
    if (step := _seen_before(p, data if suffix not in (".pdf", ".docx") else p.read_bytes(), (offset, limit), ctx)):
        return ToolResult(f"{p}: unchanged since you read it at step {step}; those lines "
                          f"({offset} on) are as that result showed.", data={"path": str(p), "unchanged": True})
    total = len(lines)
    if total == 0:
        return ToolResult(f"{p}: the file is empty.")
    if offset > total:
        return ToolResult(f"{p} has {total} lines; offset {offset} is past the end.", ok=False)
    end = min(offset - 1 + limit, total)
    line_cap = _cap(ctx, "files.line_chars")
    body = "\n".join(f"{n:>5}| {line if not _over(len(line), line_cap) else line[:line_cap] + ' [line cut]'}"
                     for n, line in enumerate(lines[offset - 1:end], offset))
    head = f"{p}: {total} lines{note}; lines {offset}-{end}."
    more = (f"\n[{total - end} more lines: read_file with offset {end + 1}]" if end < total else "")
    return ToolResult(f"{head}\n{body}{more}", data={"path": str(p), "lines": total})


# ------------------------------------------------------------------ write_file, edit_file

@safe("Check the path and that the folder may be written.")
def write_file(args: dict, ctx: Context) -> ToolResult:
    p = resolve(args["path"], ctx)
    if p.is_dir():
        return ToolResult(f"{p} is a folder; give a file path.", ok=False)
    observed = replacing.stamp(p)
    undo.check_target(ctx, p, observed)
    seen = ctx.state.get("file_versions", {}).get(str(p))
    if seen and seen != replacing.fingerprint(p):
        return ToolResult(f"{p} changed since read_file. Read it again before writing.", ok=False)
    existed = observed is not None
    before = _text_or_none(p) if existed else None
    p.parent.mkdir(parents=True, exist_ok=True)
    data = (args.get("content") or "").encode("utf-8")
    if not (version := _write_verified(p, data, observed, ctx)):
        return ToolResult(f"Could not confirm the contents of {p} after writing.", uncertain=True)
    out = {"path": str(p), "replaced": existed, "file_evidence": {str(p): version}}
    if not existed or before is not None:
        out["diff"] = _diff(before, args.get("content") or "")
    return ToolResult(f"wrote {len(data)} bytes to {p}" + (" (replaced the file that was there)" if existed
                                                            else " (a new file)"),
                      changed=True, data=out, confidence="verified", evidence="Read back the exact written bytes.")


def _write_verified(path, data, observed, ctx):
    replacing.check(path, observed)
    try:
        with replacing.guarding(path, observed):
            published = write_bytes(path, data)
    except OSError:
        if replacing.stamp(path) != observed:
            return None    # possible lost acknowledgment
        raise
    try:
        version = replacing.fingerprint(path)
        if (not version or published != undo._metadata(version)
                or version.get("sha256") != hashlib.sha256(data).hexdigest()):
            return None
        _read_marks(ctx).add(str(path))
        ctx.state.setdefault("file_versions", {})[str(path)] = version
        return version
    except (ValueError, OSError):
        return None


def postcondition(args, ctx, result):
    """Verify that the exact files observed by the action are still in place."""
    evidence = result.data.get("file_evidence") or {}
    return bool(evidence) and all(replacing.stamp(Path(name)) == undo._metadata(expected)
                                  for name, expected in evidence.items())


def _text_or_none(p) -> str | None:
    """The file's text for a diff, or None when it is too large or cannot be read."""
    try:
        if p.stat().st_size > 1_000_000:
            return None
        data = p.read_bytes()
        return data.decode(_encoding(data), errors="replace")
    except OSError:
        return None


def _diff(before: str | None, after: str) -> dict | None:
    """The change as rows for the terminal and the app (diffview.py); never fails the tool."""
    try:
        from ..diffview import compute
        return compute(before, after)
    except Exception:
        return None


@safe("Read the file again with read_file and retry with text copied from it.")
def edit_file(args: dict, ctx: Context) -> ToolResult:
    p = resolve(args["path"], ctx)
    old, new = args.get("old") or "", args.get("new") or ""
    if not p.is_file():
        return ToolResult(f"{p} is not a file. Create it with write_file.", ok=False)
    if str(p) not in _read_marks(ctx):
        return ToolResult(f"read {p} with read_file first, then edit it with text copied from what you read.",
                          ok=False)
    edits = [(str(e.get("old") or ""), str(e.get("new") or "")) for e in args.get("edits") or []
             if isinstance(e, dict)]
    if old or not edits:
        edits = [(old, new)] + edits
    data = p.read_bytes()
    observed = replacing.fingerprint(p, data)
    undo.check_target(ctx, p, observed)
    seen = ctx.state.get("file_versions", {}).get(str(p))
    if seen and observed != seen:
        return ToolResult(f"{p} changed since read_file. Read it again before editing.", ok=False)
    encoding = _encoding(data)          # written back the way it was
    if encoding == "utf-16":
        encoding = "utf-16-be" if data.startswith(b"\xfe\xff") else "utf-16-le"
        bom, data = data[:2], data[2:]
    else:
        bom = b""
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        return ToolResult(f"Invalid {encoding} data in {p}. Nothing was changed.", ok=False)
    original = text
    lines = []
    for n, (old, new) in enumerate(edits, 1):   # all or nothing: the file is written once, at the end
        which = f"edit {n} of {len(edits)}: " if len(edits) > 1 else ""
        if not old:
            return ToolResult(f"{which}old is empty: give the exact text to replace (use write_file to write a "
                              f"whole file). Nothing was changed.", ok=False)
        count = text.count(old)
        if count == 0 and "\r\n" in text and "\r\n" not in old:
            # The file has Windows line ends; the model wrote plain \n.
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
            count = text.count(old)
        if count != 1:
            why = "does not occur" if count == 0 else f"occurs {count} times"
            return ToolResult(f"{which}old {why} in {p}; it must occur exactly once. "
                              + ("Copy it exactly from read_file's output (without the line numbers)."
                                 if count == 0 else "Include more surrounding text so it is unique.")
                              + (" Nothing was changed." if len(edits) > 1 else ""), ok=False)
        lines.append(text[:text.index(old)].count("\n") + 1)
        text = text.replace(old, new, 1)
    try:
        encoded = text.encode(encoding)
    except UnicodeEncodeError:
        return ToolResult(f"The replacement cannot be encoded as {encoding}. Nothing was changed.", ok=False)
    if not (version := _write_verified(p, bom + encoded, observed, ctx)):
        return ToolResult(f"Could not confirm the contents of {p} after editing.", uncertain=True)
    where = f"line {lines[0]}" if len(lines) == 1 else "lines " + ", ".join(map(str, lines))
    return ToolResult(f"edited {p}: replaced {len(lines)} occurrence{'s' if len(lines) > 1 else ''} at {where}",
                      changed=True, data={"path": str(p), "diff": _diff(original, text),
                                          "file_evidence": {str(p): version}},
                      confidence="verified", evidence="Read back the exact edited bytes.")


def edit_facts(args: dict, ctx: Context) -> dict:
    """Each replacement's new text is judged as the gate judges edit_file's `new`."""
    out = file_facts(args, ctx)
    news = [args.get("new") or ""] + [str(e.get("new") or "") for e in args.get("edits") or []
                                      if isinstance(e, dict)]
    return dict(out, parts=[({"new": n}, dict(out)) for n in news]) if len(news) > 1 else out


def move_facts(args: dict, ctx: Context) -> dict:
    """move_file is judged as two calls: a write of the destination and a delete of the source."""
    src, dst = resolve(args.get("source", ""), ctx), resolve(args.get("destination", ""), ctx)
    with contextlib.suppress(PermissionError):
        if platform_paths.is_dir(dst):
            dst = dst / src.name
    write = {"path": str(dst), "exists": _there(dst)}
    # On the network it is not known whether `dst` is a folder: both readings are judged.
    into = [({}, {"path": str(dst / src.name), "exists": True})] if platform_paths.unseen(dst) else []
    return dict(write, parts=[({}, write), *into, ({}, {"path": str(src), "exists": _there(src), "deletes": True})])


@safe("Check both paths with list_dir.")
def move_file(args: dict, ctx: Context) -> ToolResult:
    src, dst = resolve(args["source"], ctx), resolve(args["destination"], ctx)
    if not src.exists():
        return ToolResult(f"{src} does not exist. Look for it with find_files or list_dir.", ok=False)
    if dst.is_dir():
        dst = dst / src.name
    if src.is_dir() and src in dst.parents:
        return ToolResult("Cannot move a folder inside itself.", ok=False)
    if dst == src:
        return ToolResult(f"source and destination are the same: {src}.", ok=False)
    if dst.is_dir() or (src.is_dir() and dst.exists()):
        return ToolResult(f"{dst} is a folder that is there already; give a new name.", ok=False)
    original = replacing.fingerprint(src)
    previous = replacing.stamp(dst)
    undo.check_target(ctx, src, original)
    undo.check_target(ctx, dst, previous)
    replaced = previous is not None
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        if src.is_dir():
            src.rename(dst)
        else:
            replacing.check(src, original)
            with replacing.guarding(dst, previous):
                replacing.replace(src, dst)
        if os.path.lexists(src) or replacing.stamp(dst) != undo._metadata(original):
            return ToolResult(f"Could not confirm the move from {src} to {dst}.", uncertain=True)
    except (ValueError, OSError):
        if not os.path.lexists(src) or replacing.stamp(dst) != previous:
            return ToolResult(f"Could not confirm the move from {src} to {dst}.", uncertain=True)
        raise
    marks = _read_marks(ctx)
    ctx.state.get("file_versions", {}).pop(str(src), None)
    if str(src) in marks:
        marks.discard(str(src))
        marks.add(str(dst))
        ctx.state.setdefault("file_versions", {})[str(dst)] = original
    return ToolResult(f"moved {src} to {dst}" + (" (replaced the file that was there)" if replaced else ""),
                      changed=True, data={"source": str(src), "path": str(dst), "replaced": replaced,
                                          "file_evidence": {str(src): None, str(dst): original}},
                      confidence="verified", evidence="Source absent and destination has the source file identity.")


# ------------------------------------------------------------------ list_dir, find_files, search_text

@safe("Check the path with list_dir on its parent.")
def list_dir(args: dict, ctx: Context) -> ToolResult:
    p = resolve(args.get("path", ""), ctx)
    if not p.is_dir():
        return ToolResult(f"{p} is not a folder" + (" (it is a file: use read_file)" if p.is_file() else
                                                    " (it does not exist)") + ".", ok=False)
    entries = []
    for e in os.scandir(p):
        try:
            st = e.stat()
            is_dir = e.is_dir()
        except OSError:
            continue
        entries.append((not is_dir, e.name.lower(), e.name, is_dir, st.st_size, st.st_mtime))
    entries.sort()
    shown = _cap(ctx, "files.list_entries")
    lines = [f"{name}/" if is_dir else f"{name}  ({_size(size)}, {datetime.fromtimestamp(mtime):%Y-%m-%d %H:%M})"
             for _, _, name, is_dir, size, mtime in entries[:shown]]
    dirs = sum(1 for e in entries if e[3])
    head = f"{p}: {dirs} folders, {len(entries) - dirs} files"
    if _over(len(entries), shown):
        head += f" (first {shown} shown; use find_files to narrow)"
    return ToolResult(head + ("\n" + "\n".join(lines) if lines else "\n(empty)"))


def _deadline(seconds) -> float:
    return time.monotonic() + seconds if seconds else float("inf")


def _walk(root: Path, deadline: float):
    """Every file under root, skipping tool and dependency folders; stops at the deadline."""
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if time.monotonic() > deadline:
                return
            yield Path(folder) / name


@safe("Check the pattern and the folder.")
def find_files(args: dict, ctx: Context) -> ToolResult:
    root = resolve(args.get("path", ""), ctx)
    pattern = (args.get("pattern") or "").replace("\\", "/").strip()
    if not root.is_dir():
        return ToolResult(f"{root} is not a folder.", ok=False)
    if not pattern:
        return ToolResult("pattern is empty: give a glob such as **/*.pdf.", ok=False)
    seconds = _cap(ctx, "files.seconds")
    deadline = _deadline(seconds)
    recursive = "/" in pattern or "**" in pattern
    if recursive:
        regex = re.compile(_glob_regex(pattern), re.I)
        found = [f for f in _walk(root, deadline) if regex.fullmatch(f.relative_to(root).as_posix())]
    else:
        found = [Path(e.path) for e in os.scandir(root) if e.is_file() and fnmatch.fnmatch(e.name.lower(),
                                                                                           pattern.lower())]
    timed_out = time.monotonic() > deadline
    stamped = []
    for f in found:
        try:
            stamped.append((f.stat().st_mtime, f))
        except OSError:
            continue
    stamped.sort(reverse=True)
    shown = _cap(ctx, "files.find_results")
    lines = [f"{_shown(f, ctx)}  ({datetime.fromtimestamp(m):%Y-%m-%d %H:%M})" for m, f in stamped[:shown]]
    head = f"{len(stamped)} files match {pattern} under {root}, newest first"
    if _over(len(stamped), shown):
        head += f" (first {shown} shown; narrow the pattern or the folder)"
    if timed_out:
        head += f" (stopped after {seconds} s: the folder is large, search a smaller one)"
    if not stamped:
        head += "" if recursive else ". Only this folder was searched: use **/" + pattern + " for subfolders"
    return ToolResult(head + ("\n" + "\n".join(lines) if lines else ""))


def _glob_regex(pattern: str) -> str:
    """A glob with ** (any folders), * and ? as a regex over a relative posix path."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        elif pattern[i] == "[" and (end := pattern.find("]", i + 2)) >= 0:
            # Let fnmatch handle ranges and negation. Remove its final end-of-string anchor.
            out += "(?=[^/])" + fnmatch.translate(pattern[i:end + 1])[:-2]
            i = end + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return out


SEARCH_MODES = ("lines", "files", "counts")


def _flag(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _brace_expand(glob: str) -> list[str]:
    """`a.{js,ts}` as ["a.js", "a.ts"]; nested and repeated groups work."""
    m = re.search(r"\{([^{}]*)\}", glob)
    if not m:
        return [glob]
    out = []
    for alt in m.group(1).split(","):
        out += _brace_expand(glob[:m.start()] + alt + glob[m.end():])
    return out


def _glob_filter(glob: str):
    """Compile once. Paths always start at the search root, including ./, / and Windows
    forms. Bare names match at any depth; a trailing slash selects a whole subtree."""
    keep, drop = [], []
    for item in glob.replace("\\", "/").split():
        for raw in _brace_expand(item):
            exclude = raw.startswith("!")
            path = raw.removeprefix("!")
            anchored = "/" in path.rstrip("/")
            path = path.removeprefix("./").lstrip("/")
            directory = path.endswith("/")
            path = path.rstrip("/")
            expr = ("" if anchored else "(?:.*/)?") + _glob_regex(path)
            if directory:
                expr += "/.*"
            elif exclude:
                expr += "(?:/.*)?"
            (drop if exclude else keep).append(re.compile(expr).fullmatch)

    def accept(relative):
        return (not keep or any(p(relative) for p in keep)) and not any(p(relative) for p in drop)
    return accept


def _searchable(root, opts, keys, progress):
    """Apply exclusions before opening files or handing their names to a subprocess."""
    import stat
    accept = _glob_filter(opts["glob"]) if opts["glob"] else None

    def visit(folder):
        try:
            with os.scandir(folder) as entries:
                children = []
                for entry in entries:
                    if progress.stopped():
                        return
                    children.append(entry)
        except OSError:
            progress.errors += 1
            return
        for entry in children:
            if progress.stopped():
                return
            try:
                info = entry.stat(follow_symlinks=False)
                if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                path = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    if entry.name not in SKIP_DIRS:
                        yield from visit(path)
                elif stat.S_ISREG(info.st_mode) and not _over(info.st_size, opts["file_bytes"]):
                    if (not accept or accept(path.relative_to(root).as_posix())) and not _never_read(path, keys):
                        yield path
            except OSError:
                progress.errors += 1

    if root.is_dir():
        yield from visit(root)
    elif root.is_file():
        if not _over(root.stat().st_size, opts["file_bytes"]) and not _never_read(root, keys):
            yield root
    else:
        progress.errors += 1


def _scan_ripgrep(rg, root, paths, regex, multiline, progress):
    from .search_candidates import candidates
    return candidates(rg, root, paths, regex, multiline, progress)


def _scan_python(paths, possible, regex, opts, progress, ctx, context):
    """Use one decoder and counter for both engines. Render from the observed bytes, so a
    replacement between a match and its display cannot substitute another file's contents."""
    from .search_candidates import spans
    found, searched = {}, 0
    budget = opts["matches"] if opts["mode"] == "lines" else 0
    for path in paths:
        if progress.stopped():
            break
        if possible is not None and path not in possible:
            searched += 1
            continue
        try:
            data = path.read_bytes()
        except OSError:
            progress.errors += 1
            continue
        if _over(len(data), opts["file_bytes"]):
            progress.errors += 1
            continue
        if b"\0" in data and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        text = _decode(data).replace("\r\n", "\n")
        if "\0" in text:
            continue
        searched += 1
        total, kept = spans(text, regex, opts["multiline"], budget, progress)
        if total:
            lines = _match_lines(path, kept, context, ctx, text.splitlines()) if kept else []
            found[path] = total, lines
            if budget is not None:
                budget -= len(kept)
    return found, searched


def _match_lines(f: Path, spans: list, context: int, ctx: Context, lines: list[str]) -> list[str]:
    """path:n: text for each matching line, path-n- text for the lines around them."""
    name = _shown(f, ctx)
    span_cap = _cap(ctx, "files.span_lines")
    mark: dict[int, str] = {}
    for first, last in spans:
        if span_cap:
            last = min(last, first + span_cap - 1)
        for n in range(max(1, first - context), min(len(lines), last + context) + 1):
            if first <= n <= last:
                mark[n] = ":"
            else:
                mark.setdefault(n, "-")
    out, prev = [], None
    for n in sorted(mark):
        if context and prev is not None and n > prev + 1:
            out.append("--")
        text = lines[n - 1].strip()[:300]
        out.append(f"{name}:{n}: {text}" if mark[n] == ":" else f"{name}-{n}- {text}")
        prev = n
    return out


@safe("Check the regex and the folder.")
def search_text(args: dict, ctx: Context) -> ToolResult:
    root = resolve(args.get("path", ""), ctx)
    mode = str(args.get("mode") or "lines").strip().lower()
    if mode not in SEARCH_MODES:
        return ToolResult(f"mode {mode!r} is not one of {', '.join(SEARCH_MODES)}.", ok=False)
    try:
        context = max(0, int(args.get("context") or 0))
        if (context_cap := _cap(ctx, "files.context_max")) is not None:
            context = min(context_cap, context)
    except (TypeError, ValueError):
        context = 0
    opts = {"glob": str(args.get("glob") or "").strip(), "ignore_case": _flag(args.get("ignore_case")),
            "multiline": _flag(args.get("multiline"))}
    try:
        regex = re.compile(args.get("pattern") or "", (re.I if opts["ignore_case"] else 0)
                           | (re.M if opts["multiline"] else 0))
    except re.error as e:
        return ToolResult(f"the pattern is not a valid regex ({e}). Escape special characters with \\.", ok=False)
    if not regex.pattern:
        return ToolResult("pattern is empty.", ok=False)
    if not root.exists():
        return ToolResult(f"{root} does not exist.", ok=False)
    seconds = _cap(ctx, "files.seconds")
    deadline = _deadline(seconds)
    matches = _cap(ctx, "files.search_matches")
    opts["matches"] = matches
    opts["file_bytes"] = _cap(ctx, "files.search_file_bytes")
    from .search_candidates import Progress
    opts["mode"] = mode
    progress = Progress(deadline, ctx.cancel)
    # Scope the gate's existing directory-link cache to this one enumeration.
    links = platform_paths.LINKS.set({})
    try:
        paths = sorted(_searchable(root, opts, _harness_keys(ctx), progress), key=str)
    finally:
        platform_paths.LINKS.reset(links)
    possible = None
    rg = shutil.which("rg") if root.is_dir() else None     # a single file is quicker read here
    resolver = ctx.state.get("resolver")
    if resolver:
        from ..strategy import Option, digest
        bucket = digest([str(ctx.workdir), len(paths).bit_length(), opts["multiline"], regex.flags])
        native = Option(bucket, "search_text", "python", "search", 1., recoverable=True)
        assisted = Option(bucket, "search_text", "ripgrep", "search", 1., bool(rg), True)
        chosen = resolver.best([assisted, native] if len(paths) > 32 else [native, assisted])
        if chosen != assisted:
            rg = None
        began = time.monotonic()
    if rg and paths and not progress.stopped():
        possible = _scan_ripgrep(rg, root, paths, regex, opts["multiline"], progress)
    found, searched = _scan_python(paths, possible, regex, opts, progress, ctx, context)
    metadata = {}
    if resolver and not progress.stopped():
        engine = assisted if possible is not None else native
        resolver.observe(engine, not progress.errors, time.monotonic() - began)
        metadata.update(engine=engine.method)
    total = sum(c for c, _ in found.values())
    if mode == "lines":
        head, size = f"{total} matches in {searched} text files under {root}", total
    elif mode == "files":
        head, size = f"{len(found)} files match among {searched} text files under {root}", len(found)
    else:
        head = f"{total} matches in {len(found)} files ({searched} text files searched) under {root}"
        size = len(found)
    if _over(size, matches):
        head += f" (first {matches} shown; narrow the pattern or the folder)"
    incomplete = progress.incomplete()
    if incomplete:
        head += f" (search incomplete: {incomplete})"
    out: list[str] = []
    if mode == "files":
        out = [_shown(f, ctx) for f in list(found)[:matches]]
    elif mode == "counts":
        out = [f"{_shown(f, ctx)}: {c}" for f, (c, _) in list(found.items())[:matches]]
    else:
        for _, lines in found.values():
            if context and out and lines:
                out.append("--")
            out.extend(lines)
    return ToolResult(head + ("\n" + "\n".join(out) if out else ""), ok=not incomplete,
                      data={"partial": True, "reason": incomplete} if incomplete else metadata)


def _harness_keys(ctx: Context) -> set:
    """The harness's key files (keys.dat, its .env), normalised: never read, not even by a search."""
    from .. import gate
    return {k for k, p in gate.harness_files(getattr(ctx, "config", None)).items() if gate._secret_harness(p)}


def _never_read(p: Path, keys: set) -> bool:
    """A file a folder-wide search passes over: the harness's keys, control's token and key, and saved-login
    stores, which the gate refuses to read by name (gaps item 9)."""
    from .. import gate
    return bool(gate.cred_path(p)) or gate.control_secret(p) or gate._key(p) in keys


# ------------------------------------------------------------------ registration

def _path(desc: str) -> dict:
    return {"type": "string", "description": desc}


register(Tool(
    name="read_file",
    description="Read a text, code, PDF, Word (.docx), Excel (.xlsx: cells with formulas) or PowerPoint (.pptx) file, with line numbers, or an image (png, jpg...), "
                "which a vision model describes (question: what to look for). Long files come in pages: "
                "the result says how many lines there are and which offset reads on.",
    parameters=params({
        "path": _path("File path; relative paths start in the working folder; ~ and Desktop, Downloads... work."),
        "offset": {"type": "integer", "description": "First line to show (1-based); 0 = from the start."},
        "limit": {"type": "integer", "description": "How many lines; 0 = 400."},
        "question": {"type": "string", "description": "for an image: what to look for; \"\" otherwise"}}),
    run=read_file, toolset="files", effect="read", parallel_safe=True, facts=file_facts))

register(Tool(
    name="write_file",
    description="Write a whole file (UTF-8), creating its folders. Replaces a file that is there; "
                "for a small change to an existing file use edit_file.",
    parameters=params({"path": _path("File path to write."), "content": {"type": "string",
                                                                         "description": "The full content."}}),
    run=write_file, toolset="files", effect="write", postcondition=postcondition, facts=file_facts))

register(Tool(
    name="edit_file",
    description="Edit the text contents of a file you read with read_file this run (to rename or move a "
                "file, use move_file). Replaces `old` with `new`; `old` must occur exactly once; copy it from "
                "read_file's output without the line numbers. Several changes at once: put them in `edits`, "
                "applied in order, all or nothing (leave old and new empty then).",
    parameters=params({"path": _path("File path to edit."),
                       "old": {"type": "string", "description": "Exact text to replace (unique in the file)."},
                       "new": {"type": "string", "description": "The text to put in its place."},
                       "edits": {"type": "array", "description": "More replacements, in order; [] for none.",
                                 "items": {"type": "object", "properties": {"old": {"type": "string"},
                                                                            "new": {"type": "string"}},
                                           "required": ["old", "new"], "additionalProperties": False}}}),
    run=edit_file, toolset="files", effect="write", postcondition=postcondition, facts=edit_facts))

register(Tool(
    name="move_file",
    description="Move or rename a file or folder. A destination that is a folder keeps the name; a file "
                "already at the destination is replaced (a copy is kept first).",
    parameters=params({"source": _path("File or folder to move."),
                       "destination": _path("New path, or a folder to move it into.")}),
    run=move_file, toolset="files", effect="write", postcondition=postcondition, facts=move_facts))

register(Tool(
    name="list_dir",
    description="List a folder: subfolders first, then files with size and date.",
    parameters=params({"path": _path("Folder; \"\" = the working folder.")}),
    run=list_dir, toolset="files", effect="read", parallel_safe=True, facts=file_facts))

register(Tool(
    name="find_files",
    description="Find files by name with a glob, newest first. \"*.pdf\" searches the folder only; "
                "\"**/*.pdf\" searches all its subfolders.",
    parameters=params({"pattern": {"type": "string", "description": "Glob, e.g. **/*report*.docx."},
                       "path": _path("Folder to search; \"\" = the working folder.")}),
    run=find_files, toolset="files", effect="read", parallel_safe=True, facts=file_facts))

register(Tool(
    name="search_text",
    description="Search the text of files for a regular expression (case-sensitive unless ignore_case, "
                "or start with (?i)). Gives path:line: text (mode lines), the matching paths (files) or "
                "path: count (counts). Skips binary files and .git, .venv, node_modules. Uses ripgrep "
                "when it is installed.",
    parameters=params({"pattern": {"type": "string", "description": "Regular expression."},
                       "path": _path("File or folder to search; \"\" = the working folder."),
                       "glob": {"type": "string", "description": "Only files matching this glob, e.g. *.py or "
                                "**/*.{js,ts}; ! at the start excludes. Omit for all files."},
                       "mode": {"type": "string", "enum": list(SEARCH_MODES),
                                "description": "lines (default), files (paths only) or counts."},
                       "context": {"type": "integer", "description": "Lines to show before and after each "
                                   "match (lines mode); 0 = none."},
                       "ignore_case": {"type": "boolean", "description": "Match without regard to case."},
                       "multiline": {"type": "boolean", "description": "The pattern may span lines."}},
                      optional=("glob", "mode", "context", "ignore_case", "multiline")),
    run=search_text, toolset="files", effect="read", parallel_safe=True, facts=file_facts))
