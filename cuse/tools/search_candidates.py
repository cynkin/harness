"""Fast negative checks for search_text. Only already-approved relative paths reach rg."""
from __future__ import annotations

import os
import re
import subprocess
import time


class Progress:
    """A single deadline and error count for enumeration, both scanners and their fallback."""
    def __init__(self, deadline, cancel):
        self.deadline = deadline
        self.cancel = cancel
        self.errors = 0

    def stopped(self):
        return self.cancel.is_set() or time.monotonic() > self.deadline

    def incomplete(self):
        if self.cancel.is_set():
            return "cancelled"
        if time.monotonic() > self.deadline:
            return "time limit reached, search a smaller folder"
        if self.errors:
            return f"{self.errors} file(s) or folder(s) could not be read"
        return ""


def candidates(rg, root, paths, regex, multiline, progress):
    """Return files requiring a Python match and decode. All other files are ASCII text with
    no match. Require one complete count per submitted path, including zeroes. A failed or
    truncated rg batch is searched in Python with what remains of the original deadline."""
    # Python and Rust differ on non-ASCII folding, character class operations and some
    # anchors and flags. Avoid using such patterns to rule out files.
    pattern = regex.pattern
    if (not pattern.isascii() or regex.search("") or any(s in pattern for s in
            ("\\A", "\\Z", "\\z", "(?", "&&", "--", "~~", "||", "\0"))):
        return None
    # CRLF mode changes anchors, but does not make a literal \n match a CRLF in a multiline
    # pattern. Also send encodings, possible binaries and unusual line separators to Python.
    extra = r"(?-u:[\x00\x0b-\x0c\x1c-\x1e\x80-\xff])"
    cmd = [rg, "--no-config", "--text", "--no-encoding", "--count", "--null", "--include-zero",
           "--with-filename", "--max-count", "1", "--crlf"]
    if multiline:
        cmd += ["--multiline"]
    if multiline or "^" in pattern or "$" in pattern:
        cmd += ["-e", r"\r"]
    if regex.flags & re.I:
        cmd.append("-i")
    cmd += ["-e", extra, "-e", pattern, "--"]
    batch, length = {}, 0
    possible = set()
    for path in paths:
        # Prefixing also makes a file named "-" a normal path, not stdin. Keep comfortably
        # below the Windows argument limit even with quotes and UTF-16 surrogate pairs.
        name = "." + os.sep + str(path.relative_to(root))
        if batch and length + len(name) > 14000:
            possible.update(_batch(cmd, root, batch, progress))
            if progress.stopped():
                return possible
            batch, length = {}, 0
        batch[name] = path
        length += len(name) + 3
    if batch and not progress.stopped():
        possible.update(_batch(cmd, root, batch, progress))
    return possible


def _batch(cmd, root, batch, progress):
    try:
        with subprocess.Popen([*cmd, *batch], cwd=root, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL) as proc:
            while True:
                if progress.stopped():
                    proc.kill()
                    proc.communicate()
                    return ()
                try:
                    raw, _ = proc.communicate(timeout=.1)
                    break
                except subprocess.TimeoutExpired:
                    continue
    except (OSError, ValueError):
        return batch.values()
    if proc.returncode not in (0, 1):
        return batch.values()
    # A pathname may itself contain a newline. The delimiter before a count is always NUL.
    seen, possible, offset = set(), [], 0
    count = re.compile(rb"([^\0]+)\0(\d+)\r?\n")
    while offset < len(raw):
        row = count.match(raw, offset)
        if row is None:
            return batch.values()
        name = os.fsdecode(row[1])
        if name not in batch or name in seen:
            return batch.values()
        seen.add(name)
        if row[2] != b"0":
            possible.append(batch[name])
        offset = row.end()
    if len(seen) != len(batch) or bool(possible) != (proc.returncode == 0):
        return batch.values()
    return possible


def spans(text, regex, multiline, limit, progress):
    """Count matching lines normally or occurrences in multiline mode. Bound the output
    in both modes without counting all preceding newlines again for each match."""
    kept, total = [], 0
    if not multiline:
        # Fast literal scan for ordinary LF text. Skip directly to the next matching
        # line rather than allocating all the intervening lines. Other line breaks
        # use splitlines(), as does rendering.
        if not regex.flags & re.I and re.escape(regex.pattern) == regex.pattern:
            start = text.find(regex.pattern)
            if start == -1:
                return 0, []
            if not any(c in text for c in "\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"):
                first, previous = 1, 0
                while start >= 0:
                    total += 1
                    if limit is None or len(kept) < limit:
                        first += text.count("\n", previous, start)
                        previous = start
                        kept.append((first, first))
                    end = text.find("\n", start)
                    if end == -1 or total % 1024 == 0 and progress.stopped():
                        break
                    start = text.find(regex.pattern, end + 1)
                return total, kept
        for n, line in enumerate(text.splitlines(), 1):
            if n % 1024 == 0 and progress.stopped():
                break
            if regex.search(line):
                total += 1
                if limit is None or len(kept) < limit:
                    kept.append((n, n))
    else:
        first, previous = 1, 0
        for match in regex.finditer(text):
            total += 1
            if total % 1024 == 0 and progress.stopped():
                break
            if limit is None or len(kept) < limit:
                first += text.count("\n", previous, match.start())
                previous = match.start()
                kept.append((first, first + match.group().rstrip("\n").count("\n")))
    return total, kept
