"""Files: read, write, edit, list, find and search, the way a person at a terminal would.

Paths are taken relative to the run's workdir. `~` is the home folder, and a path that starts
with Desktop, Documents, Downloads, Pictures, Music or Videos goes to where Windows really keeps
that folder (OneDrive moves some of them), unless the workdir has a folder of that name.
"""
from __future__ import annotations

import fnmatch
import functools
import mimetypes
import os
import re
import time
from datetime import datetime
from pathlib import Path

from ..types import Context, Tool, ToolResult
from .registry import params, register

READ_LINES = 400                # lines read_file gives when no limit is asked
LINE_CHARS = 2000               # one very long line (minified code) is cut
LIST_ENTRIES = 300
FIND_RESULTS = 200
SEARCH_MATCHES = 100
SEARCH_FILE_BYTES = 5_000_000   # bigger files are skipped by search_text
SECONDS = 30                    # find_files and search_text stop walking after this
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache"}


def safe(hint: str):
    """Turn any exception from a tool into a one-line failure the model can act on."""
    def wrap(run):
        @functools.wraps(run)
        def guarded(args: dict, ctx: Context) -> ToolResult:
            try:
                return run(args, ctx)
            except Exception as e:      # a tool never hands the loop a traceback
                cause = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
                return ToolResult(f"failed: {cause}. {hint}", ok=False)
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
        return Path(ctx.workdir).resolve()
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
    if first.lower() in known and (home or not (workdir / first).exists()) and not Path(text).is_absolute():
        return (known[first.lower()] / rest).resolve() if rest else known[first.lower()]
    p = Path(os.path.expanduser(text))
    return (p if p.is_absolute() else workdir / p).resolve()


def file_facts(args: dict, ctx: Context) -> dict:
    p = resolve(args.get("path", ""), ctx)
    return {"path": str(p), "exists": p.exists()}


def _shown(p: Path, ctx: Context) -> str:
    """A path as short as it can be said: relative to the workdir when inside it."""
    try:
        return str(p.relative_to(Path(ctx.workdir).resolve()))
    except ValueError:
        return str(p)


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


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


# ------------------------------------------------------------------ read_file

@safe("Check the path with list_dir or find_files.")
def read_file(args: dict, ctx: Context) -> ToolResult:
    p = resolve(args["path"], ctx)
    if not p.exists():
        return ToolResult(f"{p} does not exist. Look for it with find_files or list_dir.", ok=False)
    if p.is_dir():
        return ToolResult(f"{p} is a folder. Use list_dir to see what is in it.", ok=False)
    offset = max(int(args.get("offset") or 0), 1)
    limit = int(args.get("limit") or 0) or READ_LINES
    suffix = p.suffix.lower()
    if suffix in (".pdf", ".docx"):
        from agent import files as documents
        text = documents.read(p)
        if text is None:
            return ToolResult(f"{p} ({_size(p.stat().st_size)}) gave no text: a scanned {suffix} or an "
                              f"unreadable one. Try look on it opened, or shell_run with another reader.",
                              ok=False)
        note = f" (its text as read; the first {documents.MAX_CHARS} characters at most)"
    else:
        data = p.read_bytes()
        if _binary(data[:8192]):
            kind = mimetypes.guess_type(p.name)[0] or "binary data"
            return ToolResult(f"{p} is a binary file ({kind}, {_size(len(data))}), not text. "
                              f"Open it with its program or inspect it with shell_run.", ok=False)
        text, note = _decode(data), ""
    lines = text.splitlines()
    _read_marks(ctx).add(str(p))
    total = len(lines)
    if total == 0:
        return ToolResult(f"{p}: the file is empty.")
    if offset > total:
        return ToolResult(f"{p} has {total} lines; offset {offset} is past the end.", ok=False)
    end = min(offset - 1 + limit, total)
    body = "\n".join(f"{n:>5}| {line if len(line) <= LINE_CHARS else line[:LINE_CHARS] + ' [line cut]'}"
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
    existed = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = (args.get("content") or "").encode("utf-8")
    p.write_bytes(data)
    _read_marks(ctx).add(str(p))
    return ToolResult(f"wrote {len(data)} bytes to {p}" + (" (replaced the file that was there)" if existed
                                                            else " (a new file)"),
                      changed=True, data={"path": str(p), "replaced": existed})


@safe("Read the file again with read_file and retry with text copied from it.")
def edit_file(args: dict, ctx: Context) -> ToolResult:
    p = resolve(args["path"], ctx)
    old, new = args.get("old") or "", args.get("new") or ""
    if not p.is_file():
        return ToolResult(f"{p} is not a file. Create it with write_file.", ok=False)
    if str(p) not in _read_marks(ctx):
        return ToolResult(f"read {p} with read_file first, then edit it with text copied from what you read.",
                          ok=False)
    if not old:
        return ToolResult("old is empty: give the exact text to replace (use write_file to write a whole file).",
                          ok=False)
    data = p.read_bytes()
    encoding = _encoding(data)          # written back the way it was
    text = data.decode(encoding, errors="replace")
    count = text.count(old)
    if count == 0 and "\r\n" in text and "\r\n" not in old:
        # The file has Windows line ends; the model wrote plain \n.
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        count = text.count(old)
    if count != 1:
        why = "does not occur" if count == 0 else f"occurs {count} times"
        return ToolResult(f"old {why} in {p}; it must occur exactly once. "
                          + ("Copy it exactly from read_file's output (without the line numbers)."
                             if count == 0 else "Include more surrounding text so it is unique."), ok=False)
    line = text[:text.index(old)].count("\n") + 1
    text = text.replace(old, new, 1)
    p.write_bytes(text.encode(encoding, errors="replace"))
    return ToolResult(f"edited {p}: replaced 1 occurrence at line {line}", changed=True, data={"path": str(p)})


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
    lines = [f"{name}/" if is_dir else f"{name}  ({_size(size)}, {datetime.fromtimestamp(mtime):%Y-%m-%d %H:%M})"
             for _, _, name, is_dir, size, mtime in entries[:LIST_ENTRIES]]
    dirs = sum(1 for e in entries if e[3])
    head = f"{p}: {dirs} folders, {len(entries) - dirs} files"
    if len(entries) > LIST_ENTRIES:
        head += f" (first {LIST_ENTRIES} shown; use find_files to narrow)"
    return ToolResult(head + ("\n" + "\n".join(lines) if lines else "\n(empty)"))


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
    deadline = time.monotonic() + SECONDS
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
    lines = [f"{_shown(f, ctx)}  ({datetime.fromtimestamp(m):%Y-%m-%d %H:%M})" for m, f in stamped[:FIND_RESULTS]]
    head = f"{len(stamped)} files match {pattern} under {root}, newest first"
    if len(stamped) > FIND_RESULTS:
        head += f" (first {FIND_RESULTS} shown; narrow the pattern or the folder)"
    if timed_out:
        head += f" (stopped after {SECONDS} s: the folder is large, search a smaller one)"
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
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return out


@safe("Check the regex and the folder.")
def search_text(args: dict, ctx: Context) -> ToolResult:
    root = resolve(args.get("path", ""), ctx)
    try:
        regex = re.compile(args.get("pattern") or "")
    except re.error as e:
        return ToolResult(f"the pattern is not a valid regex ({e}). Escape special characters with \\.", ok=False)
    if not regex.pattern:
        return ToolResult("pattern is empty.", ok=False)
    if not root.exists():
        return ToolResult(f"{root} does not exist.", ok=False)
    deadline = time.monotonic() + SECONDS
    files = [root] if root.is_file() else _walk(root, deadline)
    matches, searched, total = [], 0, 0
    keys = _harness_keys(ctx)
    for f in files:
        if _never_read(f, keys):
            continue
        try:
            if f.stat().st_size > SEARCH_FILE_BYTES:
                continue
            data = f.read_bytes()
        except OSError:
            continue
        if _binary(data[:8192]):
            continue
        searched += 1
        for n, line in enumerate(_decode(data).splitlines(), 1):
            if regex.search(line):
                total += 1
                if len(matches) < SEARCH_MATCHES:
                    matches.append(f"{_shown(f, ctx)}:{n}: {line.strip()[:300]}")
    head = f"{total} matches in {searched} text files under {root}"
    if total > SEARCH_MATCHES:
        head += f" (first {SEARCH_MATCHES} shown; narrow the pattern or the folder)"
    if time.monotonic() > deadline:
        head += f" (stopped after {SECONDS} s: search a smaller folder)"
    return ToolResult(head + ("\n" + "\n".join(matches) if matches else ""))


def _harness_keys(ctx: Context) -> set:
    """The harness's key files (keys.dat, its .env), normalised: never read, not even by a search."""
    from .. import gate
    return {k for k, p in gate.harness_files(getattr(ctx, "config", None)).items() if gate._secret_harness(p)}


def _never_read(p: Path, keys: set) -> bool:
    """A file a folder-wide search passes over: the harness's keys and saved-login stores, which
    the gate refuses to read by name (gaps item 9)."""
    from .. import gate
    return bool(gate.cred_path(p)) or gate._key(p) in keys


# ------------------------------------------------------------------ registration

def _path(desc: str) -> dict:
    return {"type": "string", "description": desc}


register(Tool(
    name="read_file",
    description="Read a text, code, PDF or Word (.docx) file, with line numbers. Long files come in pages: "
                "the result says how many lines there are and which offset reads on.",
    parameters=params({
        "path": _path("File path; relative paths start in the working folder; ~ and Desktop, Downloads... work."),
        "offset": {"type": "integer", "description": "First line to show (1-based); 0 = from the start."},
        "limit": {"type": "integer", "description": "How many lines; 0 = 400."}}),
    run=read_file, toolset="files", effect="read", parallel_safe=True, facts=file_facts))

register(Tool(
    name="write_file",
    description="Write a whole file (UTF-8), creating its folders. Replaces a file that is there; "
                "for a small change to an existing file use edit_file.",
    parameters=params({"path": _path("File path to write."), "content": {"type": "string",
                                                                         "description": "The full content."}}),
    run=write_file, toolset="files", effect="write", facts=file_facts))

register(Tool(
    name="edit_file",
    description="Replace one exact piece of text in a file you read with read_file this run. `old` must "
                "occur exactly once; copy it from read_file's output without the line numbers.",
    parameters=params({"path": _path("File path to edit."),
                       "old": {"type": "string", "description": "Exact text to replace (unique in the file)."},
                       "new": {"type": "string", "description": "The text to put in its place."}}),
    run=edit_file, toolset="files", effect="write", facts=file_facts))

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
    description="Search the text of files for a regular expression (case-sensitive; start with (?i) to "
                "ignore case). Gives path:line: text. Skips binary files and .git, .venv, node_modules.",
    parameters=params({"pattern": {"type": "string", "description": "Python regular expression."},
                       "path": _path("File or folder to search; \"\" = the working folder.")}),
    run=search_text, toolset="files", effect="read", parallel_safe=True, facts=file_facts))
