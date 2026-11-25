"""The text of a file the goal names, read as data for a form: cua's recipe
"fill a form from a local file", and browser-use's read_file.

"Fill in this form from E:\\cv\\resume.pdf": the file's text becomes one more
place a field's value may come from, beside the goal, the pages and what the
person said. What it holds stays on this machine: values drawn from it are
written by the local model only (engine.Run.value_for), and Jev is never sent
the file, only the page.

Text formats are read as they are; a PDF through pypdf when it is installed;
a .docx from its XML, with no extra package. Anything else is not read.
"""
import re
import zipfile
from pathlib import Path

TEXT = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".log", ".yaml", ".yml"}
MAX_CHARS = 6000                # a resume or a row of data, not a book (the default of files.document_chars)


def max_chars():
    """Characters read of a document: the limit files.document_chars (None: all of it)."""
    try:
        from cuse import limits         # read lazily: agent/ is imported before cuse in places
        return limits.get(None, "files.document_chars")
    except ImportError:
        return MAX_CHARS


def read(path):
    """The text of `path`, or None when it cannot be read as text."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix in TEXT:
            text = path.read_text(encoding="utf-8", errors="replace")
        elif suffix == ".pdf":
            text = _pdf(path)
        elif suffix == ".docx":
            text = _docx(path)
        else:
            return None
    except (OSError, ValueError, zipfile.BadZipFile):
        return None
    text = (text or "").strip()
    return text[:max_chars()] if text else None


def _pdf(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages[:10])


def _docx(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def sources(paths):
    """["--- the file NAME ---\\n<its text>"] for each readable file in `paths`."""
    return [f"--- the file {Path(p).name} ---\n{text}" for p in paths if (text := read(p))]
